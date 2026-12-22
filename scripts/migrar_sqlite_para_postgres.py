"""Migração idempotente de um banco SQLite local para Postgres (`DATABASE_URL`).

Uso:
    DATABASE_URL="postgresql://..." python3 scripts/migrar_sqlite_para_postgres.py \\
        --sqlite simulador_local.db

Características:
- Cria o schema no Postgres automaticamente (via `RepositorioSQLite`).
- Idempotente: rodar mais de uma vez não duplica profissionais, agendamentos,
  notificações, handoffs, sessões, mensagens processadas nem eventos/outbox.
- Nunca imprime credenciais nem a `DATABASE_URL` crua no terminal.
"""

from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

RAIZ_PROJETO = Path(__file__).resolve().parent.parent
if str(RAIZ_PROJETO) not in sys.path:
    sys.path.insert(0, str(RAIZ_PROJETO))

from salao_bot.repositorio import (
    ErroConexaoBanco,
    RepositorioSQLite,
    _sanitizar_url_banco,
    eh_url_postgres,
)


def _tabela_existe_sqlite(conn: sqlite3.Connection, tabela: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        (tabela,),
    ).fetchone()
    return row is not None


def migrar_sqlite_para_postgres(
    caminho_sqlite: str | Path,
    database_url: str,
    *,
    conector_postgres: Callable[[str], Any] | None = None,
) -> dict[str, int]:
    """Copia os dados de `caminho_sqlite` para o Postgres em `database_url` de forma idempotente.

    Retorna um dicionário com a quantidade de registros inseridos por tabela.
    """
    origem_path = Path(caminho_sqlite)
    if not origem_path.is_file():
        raise FileNotFoundError(f"Arquivo SQLite não encontrado: {origem_path}")

    url = database_url.strip()
    if not eh_url_postgres(url):
        raise ErroConexaoBanco(
            "DATABASE_URL ausente ou inválida. Informe uma URL postgres:// ou postgresql://."
        )

    destino = RepositorioSQLite(database_url=url, conector_postgres=conector_postgres)
    origem = sqlite3.connect(str(origem_path))
    origem.row_factory = sqlite3.Row

    inseridos: dict[str, int] = {
        "profissionais": 0,
        "sessoes": 0,
        "agendamentos": 0,
        "notificacoes_recepcao": 0,
        "handoffs": 0,
        "mensagens_processadas": 0,
        "calendario_eventos": 0,
        "calendario_outbox": 0,
    }

    try:
        with destino._transacao_imediata():
            # 1) Profissionais
            if _tabela_existe_sqlite(origem, "profissionais"):
                for r in origem.execute("SELECT * FROM profissionais ORDER BY criado_em ASC, id ASC"):
                    cur = destino._exec(
                        """
                        INSERT INTO profissionais (
                            id, nome, servicos_json, folgas_json,
                            almoco_inicio, almoco_fim, ativa,
                            google_email, google_calendar_id, refresh_token_enc,
                            conexao_quebrada, convite_token_hash, convite_expira_em,
                            convite_usado_em, criado_em, atualizado_em
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT (id) DO NOTHING
                        """,
                        (
                            r["id"],
                            r["nome"],
                            r["servicos_json"],
                            r["folgas_json"],
                            r["almoco_inicio"],
                            r["almoco_fim"],
                            r["ativa"],
                            r["google_email"],
                            r["google_calendar_id"],
                            r["refresh_token_enc"],
                            r["conexao_quebrada"],
                            r["convite_token_hash"],
                            r["convite_expira_em"],
                            r["convite_usado_em"],
                            r["criado_em"],
                            r["atualizado_em"],
                        ),
                    )
                    if cur.rowcount == 1:
                        inseridos["profissionais"] += 1

            # 2) Sessões
            if _tabela_existe_sqlite(origem, "sessoes"):
                for r in origem.execute("SELECT * FROM sessoes"):
                    cur = destino._exec(
                        """
                        INSERT INTO sessoes (telefone, estado, dados_json, atualizado_em)
                        VALUES (?, ?, ?, ?)
                        ON CONFLICT (telefone) DO NOTHING
                        """,
                        (r["telefone"], r["estado"], r["dados_json"], r["atualizado_em"]),
                    )
                    if cur.rowcount == 1:
                        inseridos["sessoes"] += 1

            # 3) Agendamentos (mapeia id origem -> id destino pelo código único)
            mapa_ag_ids: dict[int, int] = {}
            if _tabela_existe_sqlite(origem, "agendamentos"):
                colunas_ag = {
                    c["name"] for c in origem.execute("PRAGMA table_info(agendamentos)").fetchall()
                }
                tem_cancelado_por = "cancelado_por" in colunas_ag
                for r in origem.execute("SELECT * FROM agendamentos ORDER BY id ASC"):
                    cur = destino._exec(
                        """
                        INSERT INTO agendamentos (
                            codigo, telefone, servico_id, profissional_id,
                            inicio, duracao_minutos, status, criado_em,
                            cancelado_em, cancelado_por
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT (codigo) DO NOTHING
                        """,
                        (
                            r["codigo"],
                            r["telefone"],
                            r["servico_id"],
                            r["profissional_id"],
                            r["inicio"],
                            r["duracao_minutos"],
                            r["status"],
                            r["criado_em"],
                            r["cancelado_em"],
                            r["cancelado_por"] if tem_cancelado_por else None,
                        ),
                    )
                    if cur.rowcount == 1:
                        inseridos["agendamentos"] += 1
                    row_dest = destino._exec(
                        "SELECT id FROM agendamentos WHERE codigo = ?",
                        (r["codigo"],),
                    ).fetchone()
                    if row_dest is not None:
                        mapa_ag_ids[int(r["id"])] = int(row_dest["id"])

            # 4) Notificações à recepção (unique por agendamento_id)
            if _tabela_existe_sqlite(origem, "notificacoes_recepcao"):
                for r in origem.execute("SELECT * FROM notificacoes_recepcao ORDER BY id ASC"):
                    ag_dest_id = mapa_ag_ids.get(int(r["agendamento_id"]))
                    if ag_dest_id is None:
                        continue
                    cur = destino._exec(
                        """
                        INSERT INTO notificacoes_recepcao (
                            agendamento_id, codigo, tipo, mensagem, criado_em
                        ) VALUES (?, ?, ?, ?, ?)
                        ON CONFLICT (agendamento_id) DO NOTHING
                        """,
                        (
                            ag_dest_id,
                            r["codigo"],
                            r["tipo"],
                            r["mensagem"],
                            r["criado_em"],
                        ),
                    )
                    if cur.rowcount == 1:
                        inseridos["notificacoes_recepcao"] += 1

            # 5) Handoffs (deduplicação por telefone + motivo + criado_em)
            if _tabela_existe_sqlite(origem, "handoffs"):
                for r in origem.execute("SELECT * FROM handoffs ORDER BY id ASC"):
                    existe = destino._exec(
                        """
                        SELECT 1 FROM handoffs
                        WHERE telefone = ? AND motivo = ? AND criado_em = ?
                        """,
                        (r["telefone"], r["motivo"], r["criado_em"]),
                    ).fetchone()
                    if existe is not None:
                        continue
                    destino._exec(
                        """
                        INSERT INTO handoffs (telefone, motivo, contexto_json, status, criado_em)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (
                            r["telefone"],
                            r["motivo"],
                            r["contexto_json"],
                            r["status"],
                            r["criado_em"],
                        ),
                    )
                    inseridos["handoffs"] += 1

            # 6) Mensagens processadas (idempotência por message_id)
            if _tabela_existe_sqlite(origem, "mensagens_processadas"):
                for r in origem.execute("SELECT * FROM mensagens_processadas"):
                    cur = destino._exec(
                        """
                        INSERT INTO mensagens_processadas (
                            message_id, telefone, resposta_json, processado_em
                        ) VALUES (?, ?, ?, ?)
                        ON CONFLICT (message_id) DO NOTHING
                        """,
                        (
                            r["message_id"],
                            r["telefone"],
                            r["resposta_json"],
                            r["processado_em"],
                        ),
                    )
                    if cur.rowcount == 1:
                        inseridos["mensagens_processadas"] += 1

            # 7) Eventos do Google Calendar
            if _tabela_existe_sqlite(origem, "calendario_eventos"):
                for r in origem.execute("SELECT * FROM calendario_eventos"):
                    cur = destino._exec(
                        """
                        INSERT INTO calendario_eventos (
                            agendamento_codigo, calendar_id, google_event_id, atualizado_em
                        ) VALUES (?, ?, ?, ?)
                        ON CONFLICT (agendamento_codigo) DO NOTHING
                        """,
                        (
                            r["agendamento_codigo"],
                            r["calendar_id"],
                            r["google_event_id"],
                            r["atualizado_em"],
                        ),
                    )
                    if cur.rowcount == 1:
                        inseridos["calendario_eventos"] += 1

            # 8) Outbox do Google Calendar (deduplicação por operacao + codigo + criado_em)
            if _tabela_existe_sqlite(origem, "calendario_outbox"):
                for r in origem.execute("SELECT * FROM calendario_outbox ORDER BY id ASC"):
                    existe = destino._exec(
                        """
                        SELECT 1 FROM calendario_outbox
                        WHERE operacao = ? AND agendamento_codigo = ? AND criado_em = ?
                        """,
                        (r["operacao"], r["agendamento_codigo"], r["criado_em"]),
                    ).fetchone()
                    if existe is not None:
                        continue
                    destino._exec(
                        """
                        INSERT INTO calendario_outbox (
                            operacao, agendamento_codigo, payload_json, status,
                            tentativas, ultimo_erro, criado_em, atualizado_em
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            r["operacao"],
                            r["agendamento_codigo"],
                            r["payload_json"],
                            r["status"],
                            r["tentativas"],
                            r["ultimo_erro"],
                            r["criado_em"],
                            r["atualizado_em"],
                        ),
                    )
                    inseridos["calendario_outbox"] += 1
    finally:
        origem.close()
        destino.fechar()

    return inseridos


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Copia um banco SQLite existente para o Postgres em DATABASE_URL (idempotente)."
    )
    parser.add_argument(
        "--sqlite",
        required=True,
        help="Caminho do arquivo SQLite de origem (ex.: simulador_local.db).",
    )
    parser.add_argument(
        "--database-url",
        default=os.environ.get("DATABASE_URL", ""),
        help="Connection string Postgres (padrão: variável de ambiente DATABASE_URL).",
    )
    args = parser.parse_args()

    url = (args.database_url or "").strip()
    if not url:
        print(
            "Erro: informe --database-url ou defina a variável de ambiente DATABASE_URL.",
            file=sys.stderr,
        )
        return 2

    alvo_sanitizado = _sanitizar_url_banco(url)
    print(f"Migrando SQLite ({args.sqlite}) -> Postgres ({alvo_sanitizado})...")
    inseridos = migrar_sqlite_para_postgres(args.sqlite, url)
    print("Migração concluída (registros inseridos nesta execução):")
    for tabela, qtd in inseridos.items():
        print(f"  - {tabela}: {qtd}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
