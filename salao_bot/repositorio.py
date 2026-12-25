"""Persistência dual SQLite / Postgres (Etapas 2, 3, 7, 11 e 13).

Usa Postgres (`psycopg` 3) quando `DATABASE_URL` está definida (`postgres://`
ou `postgresql://`) e SQLite (`DATABASE_PATH`, padrão local/testes) caso
contrário, mantendo a mesma API pública para sessões, agendamentos com trava
transacional, idempotência por `message_id`, notificações, handoffs,
profissionais e outbox do calendário.
"""

from __future__ import annotations

import json
import logging
import os
import secrets
import sqlite3
import threading
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field

from salao_bot.config import ConfigSalao
from salao_bot.disponibilidade import AgendamentoExistente, horario_esta_livre

logger = logging.getLogger(__name__)

_ALFABETO_CODIGO = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


class ConflitoReservaError(Exception):
    """Levantada quando o slot deixa de estar livre dentro da trava transacional."""


class ErroConexaoBanco(RuntimeError):
    """Levantada quando a conexão configurada via `DATABASE_URL` falha ou é inválida."""


def eh_url_postgres(valor: str | None) -> bool:
    """Retorna True se a string for uma connection string Postgres."""
    if not valor:
        return False
    return valor.strip().lower().startswith(("postgres://", "postgresql://"))


def _sanitizar_url_banco(url: str) -> str:
    """Remove credenciais da URL do banco antes de logar ou expor em erro."""
    try:
        partes = urlsplit(url.strip())
    except ValueError:
        return "<database-url-invalida>"
    esquema = partes.scheme or "postgres"
    host = partes.hostname or "<host>"
    porta = f":{partes.port}" if partes.port else ""
    caminho = partes.path or ""
    prefixo_auth = "***@" if (partes.username or partes.password) else ""
    return f"{esquema}://{prefixo_auth}{host}{porta}{caminho}"


def _conectar_postgres_padrao(database_url: str) -> Any:
    """Abre conexão Postgres usando psycopg 3 com `dict_row` e `autocommit=True`."""
    try:
        import psycopg
        from psycopg.rows import dict_row
    except ImportError as exc:  # pragma: no cover - psycopg está em requirements.txt
        raise ErroConexaoBanco(
            "Driver 'psycopg' não instalado. Instale `psycopg[binary]` para usar DATABASE_URL."
        ) from exc
    return psycopg.connect(database_url, autocommit=True, row_factory=dict_row)


def criar_repositorio(
    *,
    database_url: str | None = None,
    caminho_banco: str | Path | None = None,
    env: Mapping[str, str] | None = None,
    conector_postgres: Callable[[str], Any] | None = None,
) -> RepositorioSQLite:
    """Cria o repositório escolhendo Postgres (`DATABASE_URL`) ou SQLite (`DATABASE_PATH`).

    Se `DATABASE_URL` estiver definida e for inválida ou inacessível, falha alto
    com `ErroConexaoBanco` e **nunca** cai silenciosamente para SQLite efêmero.
    """
    fonte = os.environ if env is None else env
    url_resolvida = (
        database_url if database_url is not None else (fonte.get("DATABASE_URL") or "")
    ).strip()

    if url_resolvida:
        if not eh_url_postgres(url_resolvida):
            alvo = _sanitizar_url_banco(url_resolvida)
            logger.error(
                "DATABASE_URL inválida (%s). Esperado esquema postgres:// ou postgresql://.",
                alvo,
            )
            raise ErroConexaoBanco(
                f"DATABASE_URL inválida ({alvo}): use esquema postgres:// ou postgresql://."
            )
        return RepositorioSQLite(
            database_url=url_resolvida,
            conector_postgres=conector_postgres,
        )

    db_destino = caminho_banco or fonte.get("DATABASE_PATH") or "simulador_local.db"
    db_str = str(db_destino)
    if db_str != ":memory:":
        Path(db_str).parent.mkdir(parents=True, exist_ok=True)
    return RepositorioSQLite(db_str)


def gerar_codigo_curto(tamanho: int = 6) -> str:
    """Gera código de confirmação curto e legível (sem caracteres ambíguos)."""
    return "".join(secrets.choice(_ALFABETO_CODIGO) for _ in range(tamanho))


class SessaoConversa(BaseModel):
    """Estado persistido da máquina de estados para um número de telefone."""

    model_config = ConfigDict(extra="forbid")

    telefone: str = Field(min_length=1)
    estado: str = "inicio"
    dados: dict[str, Any] = Field(default_factory=dict)
    atualizado_em: datetime


class AgendamentoRegistro(BaseModel):
    """Agendamento persistido no banco (SQLite ou Postgres)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: int
    codigo: str
    telefone: str
    servico_id: str
    profissional_id: str
    inicio: datetime
    duracao_minutos: int
    status: Literal["confirmado", "cancelado"]
    criado_em: datetime
    cancelado_em: datetime | None = None
    cancelado_por: str | None = None

    def para_existente(self) -> AgendamentoExistente:
        return AgendamentoExistente(
            profissional_id=self.profissional_id,
            inicio=self.inicio,
            duracao_minutos=self.duracao_minutos,
            status=self.status,
        )


class NotificacaoRegistro(BaseModel):
    """Notificação registrada para a recepcionista do caixa."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: int
    agendamento_id: int
    codigo: str
    tipo: Literal["novo_agendamento", "remarcacao"]
    mensagem: str
    criado_em: datetime


class HandoffRegistro(BaseModel):
    """Pedido de atendimento humano pendente para a dona/recepção."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: int
    telefone: str
    motivo: str
    contexto: dict[str, Any]
    status: Literal["pendente", "resolvido"]
    criado_em: datetime


class DuvidaRAGRegistro(BaseModel):
    """Dúvida recebida em texto livre e atendida (ou não) pelo RAG local (Etapa 18)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: int
    telefone_mascarado: str
    pergunta: str
    respondida: bool
    fontes: list[str]
    criado_em: datetime


class AvaliacaoRegistro(BaseModel):
    """Avaliação (1 a 5) registrada após encerramento por inatividade (Etapa 18)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: int
    telefone_mascarado: str
    nota: int
    houve_agendamento: bool
    duvida_rag_respondida: bool | None = None
    criado_em: datetime


class OutboxCalendarioItem(BaseModel):
    """Item da fila/outbox de sincronização com espelho de agenda (Etapa 7)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: int
    operacao: Literal["criar", "atualizar", "remover"]
    agendamento_codigo: str
    payload: dict[str, Any]
    status: Literal["pendente", "enviado"]
    tentativas: int
    ultimo_erro: str | None = None
    criado_em: datetime
    atualizado_em: datetime


class ProfissionalRegistro(BaseModel):
    """Profissional persistida no banco (Etapa 11 — YAML vira semente)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    nome: str
    servicos: list[str]
    folgas: list[str]
    almoco_inicio: str
    almoco_fim: str
    ativa: bool = True
    google_email: str | None = None
    google_calendar_id: str | None = None
    refresh_token_enc: str | None = None
    conexao_quebrada: bool = False
    convite_token_hash: str | None = None
    convite_expira_em: datetime | None = None
    convite_usado_em: datetime | None = None
    criado_em: datetime
    atualizado_em: datetime

    def para_config(self) -> Any:
        from datetime import time as dt_time

        from salao_bot.config import IntervaloHorario, ProfissionalConfig

        return ProfissionalConfig(
            id=self.id,
            nome=self.nome,
            servicos=list(self.servicos),
            folgas=list(self.folgas),  # type: ignore[arg-type]
            almoco=IntervaloHorario(
                inicio=dt_time.fromisoformat(self.almoco_inicio),
                fim=dt_time.fromisoformat(self.almoco_fim),
            ),
            google_calendar_id=self.google_calendar_id,
        )


def _normalizar_naive(dt: datetime) -> datetime:
    return dt.replace(tzinfo=None) if dt.tzinfo is not None else dt


class RepositorioSQLite:
    """Camada de persistência dual (SQLite local ou Postgres via `DATABASE_URL`)."""

    def __init__(
        self,
        caminho_banco: str | Path = ":memory:",
        *,
        database_url: str | None = None,
        conector_postgres: Callable[[str], Any] | None = None,
    ) -> None:
        self._lock = threading.RLock()
        url_pg = (database_url or "").strip()
        if not url_pg and isinstance(caminho_banco, str) and eh_url_postgres(caminho_banco):
            url_pg = caminho_banco.strip()

        if url_pg:
            if not eh_url_postgres(url_pg):
                alvo = _sanitizar_url_banco(url_pg)
                raise ErroConexaoBanco(
                    f"DATABASE_URL inválida ({alvo}): use esquema postgres:// ou postgresql://."
                )
            self.tipo_banco: Literal["sqlite", "postgres"] = "postgres"
            self.caminho_banco = _sanitizar_url_banco(url_pg)
            conector = conector_postgres or _conectar_postgres_padrao
            try:
                self._conn: Any = conector(url_pg)
            except ErroConexaoBanco:
                raise
            except Exception as exc:
                logger.error(
                    "Falha ao conectar no Postgres (%s): %s",
                    self.caminho_banco,
                    type(exc).__name__,
                )
                raise ErroConexaoBanco(
                    f"Falha ao conectar no Postgres ({self.caminho_banco}): {type(exc).__name__}"
                ) from exc
        else:
            self.tipo_banco = "sqlite"
            self.caminho_banco = str(caminho_banco)
            self._conn = sqlite3.connect(
                self.caminho_banco,
                timeout=30.0,
                isolation_level=None,
                check_same_thread=False,
            )
            self._conn.row_factory = sqlite3.Row
            self._conn.execute("PRAGMA foreign_keys = ON;")
            self._conn.execute("PRAGMA busy_timeout = 5000;")
            if self.caminho_banco != ":memory:":
                self._conn.execute("PRAGMA journal_mode = WAL;")

        try:
            self._criar_tabelas()
        except Exception as exc:
            if self.tipo_banco == "postgres":
                try:
                    self._conn.close()
                except Exception:
                    pass
                logger.error(
                    "Falha ao inicializar schema no Postgres (%s): %s",
                    self.caminho_banco,
                    type(exc).__name__,
                )
                raise ErroConexaoBanco(
                    f"Falha ao inicializar schema no Postgres ({self.caminho_banco}): {type(exc).__name__}"
                ) from exc
            raise

    def fechar(self) -> None:
        with self._lock:
            self._conn.close()

    def _traduzir_sql(self, sql: str) -> str:
        if self.tipo_banco == "postgres":
            return sql.replace("?", "%s")
        return sql

    def _exec(self, sql: str, params: Any = ()) -> Any:
        sql_final = self._traduzir_sql(sql)
        if params:
            return self._conn.execute(sql_final, params)
        return self._conn.execute(sql_final)

    def _insert_returning_id(self, sql: str, params: Any = ()) -> int:
        if self.tipo_banco == "postgres":
            row = self._exec(f"{sql.rstrip()} RETURNING id", params).fetchone()
            return int(row["id"])
        cur = self._exec(sql, params)
        return int(cur.lastrowid)

    @contextmanager
    def _transacao_imediata(self, chave_trava: str | None = None) -> Iterator[None]:
        """Abre transação serializada.

        - SQLite: `BEGIN IMMEDIATE` (serializa escritas entre conexões/threads).
        - Postgres: `BEGIN` + `pg_advisory_xact_lock(hashtext(chave_trava))`
          quando `chave_trava` é informada, evitando dupla marcação em slots vazios.
        """
        with self._lock:
            if self.tipo_banco == "postgres":
                self._conn.execute("BEGIN;")
                if chave_trava:
                    self._conn.execute(
                        "SELECT pg_advisory_xact_lock(hashtext(%s))",
                        (chave_trava,),
                    )
            else:
                self._conn.execute("BEGIN IMMEDIATE;")
            try:
                yield
            except Exception:
                self._conn.execute("ROLLBACK;")
                raise
            else:
                self._conn.execute("COMMIT;")

    def _criar_tabelas(self) -> None:
        pk_auto = (
            "SERIAL PRIMARY KEY"
            if self.tipo_banco == "postgres"
            else "INTEGER PRIMARY KEY AUTOINCREMENT"
        )
        with self._transacao_imediata():
            self._exec(
                """
                CREATE TABLE IF NOT EXISTS sessoes (
                    telefone TEXT PRIMARY KEY,
                    estado TEXT NOT NULL,
                    dados_json TEXT NOT NULL,
                    atualizado_em TEXT NOT NULL
                )
                """
            )
            self._exec(
                f"""
                CREATE TABLE IF NOT EXISTS agendamentos (
                    id {pk_auto},
                    codigo TEXT UNIQUE NOT NULL,
                    telefone TEXT NOT NULL,
                    servico_id TEXT NOT NULL,
                    profissional_id TEXT NOT NULL,
                    inicio TEXT NOT NULL,
                    duracao_minutos INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    criado_em TEXT NOT NULL,
                    cancelado_em TEXT,
                    cancelado_por TEXT
                )
                """
            )
            # Migração compatível com bancos criados na Etapa 2 sem `cancelado_por`
            if self.tipo_banco == "postgres":
                self._exec(
                    "ALTER TABLE agendamentos ADD COLUMN IF NOT EXISTS cancelado_por TEXT"
                )
            else:
                colunas = {
                    row["name"]
                    for row in self._exec("PRAGMA table_info(agendamentos)").fetchall()
                }
                if "cancelado_por" not in colunas:
                    self._exec("ALTER TABLE agendamentos ADD COLUMN cancelado_por TEXT")

            self._exec(
                """
                CREATE INDEX IF NOT EXISTS idx_agendamentos_prof_status
                    ON agendamentos (profissional_id, status)
                """
            )
            self._exec(
                """
                CREATE INDEX IF NOT EXISTS idx_agendamentos_telefone
                    ON agendamentos (telefone, status)
                """
            )
            self._exec(
                f"""
                CREATE TABLE IF NOT EXISTS notificacoes_recepcao (
                    id {pk_auto},
                    agendamento_id INTEGER UNIQUE NOT NULL,
                    codigo TEXT NOT NULL,
                    tipo TEXT NOT NULL,
                    mensagem TEXT NOT NULL,
                    criado_em TEXT NOT NULL,
                    FOREIGN KEY (agendamento_id) REFERENCES agendamentos (id)
                )
                """
            )
            self._exec(
                f"""
                CREATE TABLE IF NOT EXISTS handoffs (
                    id {pk_auto},
                    telefone TEXT NOT NULL,
                    motivo TEXT NOT NULL,
                    contexto_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    criado_em TEXT NOT NULL
                )
                """
            )
            self._exec(
                """
                CREATE TABLE IF NOT EXISTS mensagens_processadas (
                    message_id TEXT PRIMARY KEY,
                    telefone TEXT NOT NULL,
                    resposta_json TEXT NOT NULL,
                    processado_em TEXT NOT NULL
                )
                """
            )
            self._exec(
                """
                CREATE TABLE IF NOT EXISTS calendario_eventos (
                    agendamento_codigo TEXT PRIMARY KEY,
                    calendar_id TEXT NOT NULL,
                    google_event_id TEXT NOT NULL,
                    atualizado_em TEXT NOT NULL
                )
                """
            )
            self._exec(
                f"""
                CREATE TABLE IF NOT EXISTS calendario_outbox (
                    id {pk_auto},
                    operacao TEXT NOT NULL,
                    agendamento_codigo TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pendente',
                    tentativas INTEGER NOT NULL DEFAULT 0,
                    ultimo_erro TEXT,
                    criado_em TEXT NOT NULL,
                    atualizado_em TEXT NOT NULL
                )
                """
            )
            self._exec(
                """
                CREATE INDEX IF NOT EXISTS idx_calendario_outbox_status
                    ON calendario_outbox (status, id)
                """
            )
            self._exec(
                """
                CREATE TABLE IF NOT EXISTS profissionais (
                    id TEXT PRIMARY KEY,
                    nome TEXT NOT NULL,
                    servicos_json TEXT NOT NULL,
                    folgas_json TEXT NOT NULL,
                    almoco_inicio TEXT NOT NULL,
                    almoco_fim TEXT NOT NULL,
                    ativa INTEGER NOT NULL DEFAULT 1,
                    google_email TEXT,
                    google_calendar_id TEXT,
                    refresh_token_enc TEXT,
                    conexao_quebrada INTEGER NOT NULL DEFAULT 0,
                    convite_token_hash TEXT,
                    convite_expira_em TEXT,
                    convite_usado_em TEXT,
                    criado_em TEXT NOT NULL,
                    atualizado_em TEXT NOT NULL
                )
                """
            )
            self._exec(
                """
                CREATE INDEX IF NOT EXISTS idx_profissionais_convite_hash
                    ON profissionais (convite_token_hash)
                """
            )
            self._exec(
                f"""
                CREATE TABLE IF NOT EXISTS duvidas_rag (
                    id {pk_auto},
                    telefone_mascarado TEXT NOT NULL,
                    pergunta TEXT NOT NULL,
                    respondida INTEGER NOT NULL,
                    fontes_json TEXT NOT NULL,
                    criado_em TEXT NOT NULL
                )
                """
            )
            self._exec(
                f"""
                CREATE TABLE IF NOT EXISTS avaliacoes (
                    id {pk_auto},
                    telefone_mascarado TEXT NOT NULL,
                    nota INTEGER NOT NULL,
                    houve_agendamento INTEGER NOT NULL DEFAULT 0,
                    duvida_rag_respondida INTEGER,
                    criado_em TEXT NOT NULL
                )
                """
            )

    def _gerar_codigo_unico(self) -> str:
        for _ in range(20):
            codigo = gerar_codigo_curto()
            row = self._exec(
                "SELECT 1 FROM agendamentos WHERE codigo = ?",
                (codigo,),
            ).fetchone()
            if row is None:
                return codigo
        raise RuntimeError("Não foi possível gerar código único de agendamento.")

    # --- Idempotência por message_id ---

    def obter_mensagem_processada(self, message_id: str) -> dict[str, Any] | None:
        """Retorna payload da resposta anterior se `message_id` já tiver sido processado."""
        with self._lock:
            row = self._exec(
                "SELECT resposta_json FROM mensagens_processadas WHERE message_id = ?",
                (message_id,),
            ).fetchone()
        if row is None:
            return None
        return json.loads(row["resposta_json"])

    def registrar_mensagem_processada(
        self,
        *,
        message_id: str,
        telefone: str,
        resposta_payload: dict[str, Any],
        agora: datetime,
    ) -> bool:
        """Registra `message_id` de forma idempotente; retorna False se já existia."""
        ref_agora = _normalizar_naive(agora)
        with self._transacao_imediata():
            cur = self._exec(
                """
                INSERT INTO mensagens_processadas (
                    message_id, telefone, resposta_json, processado_em
                ) VALUES (?, ?, ?, ?)
                ON CONFLICT (message_id) DO NOTHING
                """,
                (
                    message_id,
                    telefone,
                    json.dumps(resposta_payload, ensure_ascii=False),
                    ref_agora.isoformat(),
                ),
            )
            return cur.rowcount == 1

    # --- Sessões ---

    def carregar_sessao(
        self,
        telefone: str,
        agora: datetime,
        expiracao_minutos: int = 30,
    ) -> tuple[SessaoConversa, bool]:
        """Carrega sessão do telefone; se expirada, reinicia limpa e retorna `expirou=True`."""
        ref_agora = _normalizar_naive(agora)
        with self._lock:
            row = self._exec(
                "SELECT telefone, estado, dados_json, atualizado_em FROM sessoes WHERE telefone = ?",
                (telefone,),
            ).fetchone()

        if row is None:
            return SessaoConversa(
                telefone=telefone,
                estado="inicio",
                dados={},
                atualizado_em=ref_agora,
            ), False

        atualizado_em = datetime.fromisoformat(row["atualizado_em"])
        expirou = (
            row["estado"] not in {"inicio", "aguardando_humano", "aguardando_avaliacao"}
            and (ref_agora - atualizado_em) > timedelta(minutes=expiracao_minutos)
        )
        if expirou:
            sessao_limpa = SessaoConversa(
                telefone=telefone,
                estado="inicio",
                dados={},
                atualizado_em=ref_agora,
            )
            self.salvar_sessao(sessao_limpa, ref_agora)
            return sessao_limpa, True

        return SessaoConversa(
            telefone=row["telefone"],
            estado=row["estado"],
            dados=json.loads(row["dados_json"]),
            atualizado_em=atualizado_em,
        ), False

    def salvar_sessao(self, sessao: SessaoConversa, agora: datetime) -> None:
        ref_agora = _normalizar_naive(agora)
        sessao.atualizado_em = ref_agora
        with self._transacao_imediata():
            self._exec(
                """
                INSERT INTO sessoes (telefone, estado, dados_json, atualizado_em)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(telefone) DO UPDATE SET
                    estado = excluded.estado,
                    dados_json = excluded.dados_json,
                    atualizado_em = excluded.atualizado_em
                """,
                (
                    sessao.telefone,
                    sessao.estado,
                    json.dumps(sessao.dados, ensure_ascii=False),
                    ref_agora.isoformat(),
                ),
            )

    def limpar_sessao(self, telefone: str, agora: datetime) -> None:
        self.salvar_sessao(
            SessaoConversa(
                telefone=telefone,
                estado="inicio",
                dados={},
                atualizado_em=_normalizar_naive(agora),
            ),
            agora,
        )

    # --- Agendamentos ---

    @staticmethod
    def _row_para_agendamento(row: Any) -> AgendamentoRegistro:
        return AgendamentoRegistro(
            id=row["id"],
            codigo=row["codigo"],
            telefone=row["telefone"],
            servico_id=row["servico_id"],
            profissional_id=row["profissional_id"],
            inicio=datetime.fromisoformat(row["inicio"]),
            duracao_minutos=row["duracao_minutos"],
            status=row["status"],
            criado_em=datetime.fromisoformat(row["criado_em"]),
            cancelado_em=(
                datetime.fromisoformat(row["cancelado_em"])
                if row["cancelado_em"] is not None
                else None
            ),
            cancelado_por=row["cancelado_por"],
        )

    def listar_agendamentos(
        self,
        *,
        apenas_confirmados: bool = False,
        excluir_codigo: str | None = None,
    ) -> list[AgendamentoRegistro]:
        clausulas: list[str] = []
        params: list[Any] = []
        if apenas_confirmados:
            clausulas.append("status = 'confirmado'")
        if excluir_codigo is not None:
            clausulas.append("codigo != ?")
            params.append(excluir_codigo)

        where = f"WHERE {' AND '.join(clausulas)}" if clausulas else ""
        with self._lock:
            rows = self._exec(
                f"SELECT * FROM agendamentos {where} ORDER BY inicio ASC, id ASC",
                params,
            ).fetchall()
        return [self._row_para_agendamento(r) for r in rows]

    def listar_agendamentos_do_dia(
        self,
        data_alvo: date,
        *,
        apenas_confirmados: bool = False,
    ) -> list[AgendamentoRegistro]:
        """Lista agendamentos de uma data específica para o painel do dia."""
        prefixo = data_alvo.isoformat()
        clausulas = ["inicio LIKE ?"]
        params: list[Any] = [f"{prefixo}%"]
        if apenas_confirmados:
            clausulas.append("status = 'confirmado'")
        with self._lock:
            rows = self._exec(
                f"SELECT * FROM agendamentos WHERE {' AND '.join(clausulas)} ORDER BY inicio ASC, id ASC",
                params,
            ).fetchall()
        return [self._row_para_agendamento(r) for r in rows]

    def listar_proximos_agendamentos(
        self,
        a_partir_de: datetime,
        limite: int | None = 20,
        *,
        ate: datetime | None = None,
    ) -> list[AgendamentoRegistro]:
        """Lista agendamentos confirmados com `inicio >= a_partir_de`, ordenados por início."""
        clausulas = ["status = 'confirmado'", "inicio >= ?"]
        params: list[Any] = [_normalizar_naive(a_partir_de).isoformat()]
        if ate is not None:
            clausulas.append("inicio <= ?")
            params.append(_normalizar_naive(ate).isoformat())

        sql = (
            f"SELECT * FROM agendamentos WHERE {' AND '.join(clausulas)} "
            "ORDER BY inicio ASC, id ASC"
        )
        if limite is not None:
            sql += " LIMIT ?"
            params.append(limite)

        with self._lock:
            rows = self._exec(sql, params).fetchall()
        return [self._row_para_agendamento(r) for r in rows]

    def listar_agendamentos_existentes(
        self,
        excluir_codigo: str | None = None,
    ) -> list[AgendamentoExistente]:
        return [
            ag.para_existente()
            for ag in self.listar_agendamentos(
                apenas_confirmados=True,
                excluir_codigo=excluir_codigo,
            )
        ]

    def listar_agendamentos_cliente(
        self,
        telefone: str,
        *,
        apenas_confirmados: bool = True,
        a_partir_de: datetime | None = None,
    ) -> list[AgendamentoRegistro]:
        clausulas = ["telefone = ?"]
        params: list[Any] = [telefone]
        if apenas_confirmados:
            clausulas.append("status = 'confirmado'")
        if a_partir_de is not None:
            clausulas.append("inicio >= ?")
            params.append(_normalizar_naive(a_partir_de).isoformat())

        with self._lock:
            rows = self._exec(
                f"SELECT * FROM agendamentos WHERE {' AND '.join(clausulas)} ORDER BY inicio ASC",
                params,
            ).fetchall()
        return [self._row_para_agendamento(r) for r in rows]

    def obter_agendamento_por_codigo(self, codigo: str) -> AgendamentoRegistro | None:
        with self._lock:
            row = self._exec(
                "SELECT * FROM agendamentos WHERE UPPER(codigo) = UPPER(?)",
                (codigo.strip(),),
            ).fetchone()
        return self._row_para_agendamento(row) if row is not None else None

    def reservar_com_trava(
        self,
        *,
        config: ConfigSalao,
        telefone: str,
        servico_id: str,
        profissional_id: str,
        inicio: datetime,
        duracao_minutos: int,
        agora: datetime,
        montar_mensagem_notificacao: Callable[[str], str],
        codigo_antigo: str | None = None,
    ) -> tuple[AgendamentoRegistro, NotificacaoRegistro]:
        """Reserva transacional com trava contra dupla marcação.

        No SQLite usa `BEGIN IMMEDIATE`; no Postgres usa advisory lock
        transacional (`pg_advisory_xact_lock`) por `profissional_id`.
        Revalida o slot (profissional, início, duração, respiro, expediente,
        almoço e agendamentos confirmados atuais) dentro da trava de escrita
        antes de gravar. Se outro atendimento ocupou o slot simultaneamente,
        levanta `ConflitoReservaError` sem gravar nada e sem perder `codigo_antigo`.
        """
        ref_agora = _normalizar_naive(agora)
        inicio_naive = _normalizar_naive(inicio)
        tipo_notificacao: Literal["novo_agendamento", "remarcacao"] = (
            "remarcacao" if codigo_antigo else "novo_agendamento"
        )

        with self._transacao_imediata(chave_trava=f"reserva:{profissional_id}"):
            antigo_id: int | None = None
            if codigo_antigo is not None:
                row_antigo = self._exec(
                    "SELECT id, status FROM agendamentos WHERE UPPER(codigo) = UPPER(?)",
                    (codigo_antigo.strip(),),
                ).fetchone()
                if row_antigo is None or row_antigo["status"] != "confirmado":
                    raise ValueError(f"Agendamento original '{codigo_antigo}' não está mais ativo.")
                antigo_id = int(row_antigo["id"])

            # Lê estado mais recente dentro da trava de escrita
            clausulas = ["status = 'confirmado'", "profissional_id = ?"]
            params: list[Any] = [profissional_id]
            if codigo_antigo is not None:
                clausulas.append("UPPER(codigo) != UPPER(?)")
                params.append(codigo_antigo.strip())

            rows_atuais = self._exec(
                f"SELECT * FROM agendamentos WHERE {' AND '.join(clausulas)}",
                params,
            ).fetchall()
            existentes = [self._row_para_agendamento(r).para_existente() for r in rows_atuais]

            if not horario_esta_livre(
                config=config,
                servico_id=servico_id,
                profissional_id=profissional_id,
                inicio=inicio_naive,
                agendamentos=existentes,
                agora=ref_agora,
            ):
                raise ConflitoReservaError(
                    f"Slot indisponível para {profissional_id} em {inicio_naive.isoformat()}."
                )

            if antigo_id is not None:
                self._exec(
                    """
                    UPDATE agendamentos
                    SET status = 'cancelado', cancelado_em = ?, cancelado_por = 'remarcacao'
                    WHERE id = ? AND status = 'confirmado'
                    """,
                    (ref_agora.isoformat(), antigo_id),
                )

            codigo = self._gerar_codigo_unico()
            mensagem = montar_mensagem_notificacao(codigo)

            ag_id = self._insert_returning_id(
                """
                INSERT INTO agendamentos (
                    codigo, telefone, servico_id, profissional_id,
                    inicio, duracao_minutos, status, criado_em, cancelado_em, cancelado_por
                ) VALUES (?, ?, ?, ?, ?, ?, 'confirmado', ?, NULL, NULL)
                """,
                (
                    codigo,
                    telefone,
                    servico_id,
                    profissional_id,
                    inicio_naive.isoformat(),
                    duracao_minutos,
                    ref_agora.isoformat(),
                ),
            )

            not_id = self._insert_returning_id(
                """
                INSERT INTO notificacoes_recepcao (
                    agendamento_id, codigo, tipo, mensagem, criado_em
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    ag_id,
                    codigo,
                    tipo_notificacao,
                    mensagem,
                    ref_agora.isoformat(),
                ),
            )

        agendamento = AgendamentoRegistro(
            id=ag_id,
            codigo=codigo,
            telefone=telefone,
            servico_id=servico_id,
            profissional_id=profissional_id,
            inicio=inicio_naive,
            duracao_minutos=duracao_minutos,
            status="confirmado",
            criado_em=ref_agora,
            cancelado_em=None,
            cancelado_por=None,
        )
        notificacao = NotificacaoRegistro(
            id=not_id,
            agendamento_id=ag_id,
            codigo=codigo,
            tipo=tipo_notificacao,
            mensagem=mensagem,
            criado_em=ref_agora,
        )
        return agendamento, notificacao

    def criar_agendamento_com_notificacao(
        self,
        *,
        telefone: str,
        servico_id: str,
        profissional_id: str,
        inicio: datetime,
        duracao_minutos: int,
        agora: datetime,
        montar_mensagem_notificacao: Callable[[str], str],
        tipo_notificacao: Literal["novo_agendamento", "remarcacao"] = "novo_agendamento",
    ) -> tuple[AgendamentoRegistro, NotificacaoRegistro]:
        """Cria agendamento confirmado e exatamente uma notificação para a recepcionista."""
        ref_agora = _normalizar_naive(agora)
        inicio_naive = _normalizar_naive(inicio)

        with self._transacao_imediata(chave_trava=f"reserva:{profissional_id}"):
            codigo = self._gerar_codigo_unico()
            mensagem = montar_mensagem_notificacao(codigo)
            ag_id = self._insert_returning_id(
                """
                INSERT INTO agendamentos (
                    codigo, telefone, servico_id, profissional_id,
                    inicio, duracao_minutos, status, criado_em, cancelado_em, cancelado_por
                ) VALUES (?, ?, ?, ?, ?, ?, 'confirmado', ?, NULL, NULL)
                """,
                (
                    codigo,
                    telefone,
                    servico_id,
                    profissional_id,
                    inicio_naive.isoformat(),
                    duracao_minutos,
                    ref_agora.isoformat(),
                ),
            )

            not_id = self._insert_returning_id(
                """
                INSERT INTO notificacoes_recepcao (
                    agendamento_id, codigo, tipo, mensagem, criado_em
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    ag_id,
                    codigo,
                    tipo_notificacao,
                    mensagem,
                    ref_agora.isoformat(),
                ),
            )

        agendamento = AgendamentoRegistro(
            id=ag_id,
            codigo=codigo,
            telefone=telefone,
            servico_id=servico_id,
            profissional_id=profissional_id,
            inicio=inicio_naive,
            duracao_minutos=duracao_minutos,
            status="confirmado",
            criado_em=ref_agora,
            cancelado_em=None,
            cancelado_por=None,
        )
        notificacao = NotificacaoRegistro(
            id=not_id,
            agendamento_id=ag_id,
            codigo=codigo,
            tipo=tipo_notificacao,
            mensagem=mensagem,
            criado_em=ref_agora,
        )
        return agendamento, notificacao

    def cancelar_agendamento(
        self,
        codigo: str,
        agora: datetime,
        *,
        origem: Literal["cliente", "salao"] = "cliente",
    ) -> AgendamentoRegistro | None:
        """Cancela um agendamento confirmado, liberando o slot na agenda."""
        ref_agora = _normalizar_naive(agora)
        with self._transacao_imediata():
            row = self._exec(
                "SELECT * FROM agendamentos WHERE UPPER(codigo) = UPPER(?)",
                (codigo.strip(),),
            ).fetchone()
            if row is None or row["status"] != "confirmado":
                return None

            self._exec(
                """
                UPDATE agendamentos
                SET status = 'cancelado', cancelado_em = ?, cancelado_por = ?
                WHERE id = ? AND status = 'confirmado'
                """,
                (ref_agora.isoformat(), origem, row["id"]),
            )
            atualizado = self._exec(
                "SELECT * FROM agendamentos WHERE id = ?",
                (row["id"],),
            ).fetchone()
            return self._row_para_agendamento(atualizado)

    def remarcar_agendamento(
        self,
        *,
        codigo_antigo: str,
        telefone: str,
        servico_id: str,
        profissional_id: str,
        novo_inicio: datetime,
        duracao_minutos: int,
        agora: datetime,
        montar_mensagem_notificacao: Callable[[str], str],
    ) -> tuple[AgendamentoRegistro, NotificacaoRegistro]:
        """Remarcação atômica: só cancela o original quando o novo agendamento é gravado."""
        ref_agora = _normalizar_naive(agora)
        inicio_naive = _normalizar_naive(novo_inicio)

        with self._transacao_imediata(chave_trava=f"reserva:{profissional_id}"):
            row_antigo = self._exec(
                "SELECT id, status FROM agendamentos WHERE UPPER(codigo) = UPPER(?)",
                (codigo_antigo.strip(),),
            ).fetchone()
            if row_antigo is None or row_antigo["status"] != "confirmado":
                raise ValueError(f"Agendamento original '{codigo_antigo}' não está mais ativo.")

            novo_codigo = self._gerar_codigo_unico()
            mensagem = montar_mensagem_notificacao(novo_codigo)

            self._exec(
                """
                UPDATE agendamentos
                SET status = 'cancelado', cancelado_em = ?, cancelado_por = 'remarcacao'
                WHERE id = ? AND status = 'confirmado'
                """,
                (ref_agora.isoformat(), row_antigo["id"]),
            )
            ag_id = self._insert_returning_id(
                """
                INSERT INTO agendamentos (
                    codigo, telefone, servico_id, profissional_id,
                    inicio, duracao_minutos, status, criado_em, cancelado_em, cancelado_por
                ) VALUES (?, ?, ?, ?, ?, ?, 'confirmado', ?, NULL, NULL)
                """,
                (
                    novo_codigo,
                    telefone,
                    servico_id,
                    profissional_id,
                    inicio_naive.isoformat(),
                    duracao_minutos,
                    ref_agora.isoformat(),
                ),
            )

            not_id = self._insert_returning_id(
                """
                INSERT INTO notificacoes_recepcao (
                    agendamento_id, codigo, tipo, mensagem, criado_em
                ) VALUES (?, ?, 'remarcacao', ?, ?)
                """,
                (
                    ag_id,
                    novo_codigo,
                    mensagem,
                    ref_agora.isoformat(),
                ),
            )

        novo_ag = AgendamentoRegistro(
            id=ag_id,
            codigo=novo_codigo,
            telefone=telefone,
            servico_id=servico_id,
            profissional_id=profissional_id,
            inicio=inicio_naive,
            duracao_minutos=duracao_minutos,
            status="confirmado",
            criado_em=ref_agora,
            cancelado_em=None,
            cancelado_por=None,
        )
        notificacao = NotificacaoRegistro(
            id=not_id,
            agendamento_id=ag_id,
            codigo=novo_codigo,
            tipo="remarcacao",
            mensagem=mensagem,
            criado_em=ref_agora,
        )
        return novo_ag, notificacao

    # --- Notificações ---

    def listar_notificacoes(self, *, limite: int | None = None) -> list[NotificacaoRegistro]:
        sql = "SELECT * FROM notificacoes_recepcao ORDER BY id DESC"
        params: list[Any] = []
        if limite is not None:
            sql += " LIMIT ?"
            params.append(limite)
        else:
            sql = "SELECT * FROM notificacoes_recepcao ORDER BY id ASC"
        with self._lock:
            rows = self._exec(sql, params).fetchall()
        return [
            NotificacaoRegistro(
                id=r["id"],
                agendamento_id=r["agendamento_id"],
                codigo=r["codigo"],
                tipo=r["tipo"],
                mensagem=r["mensagem"],
                criado_em=datetime.fromisoformat(r["criado_em"]),
            )
            for r in rows
        ]

    # --- Handoffs ---

    def registrar_handoff(
        self,
        *,
        telefone: str,
        motivo: str,
        contexto: dict[str, Any],
        agora: datetime,
    ) -> HandoffRegistro:
        ref_agora = _normalizar_naive(agora)
        with self._transacao_imediata():
            handoff_id = self._insert_returning_id(
                """
                INSERT INTO handoffs (telefone, motivo, contexto_json, status, criado_em)
                VALUES (?, ?, ?, 'pendente', ?)
                """,
                (
                    telefone,
                    motivo,
                    json.dumps(contexto, ensure_ascii=False),
                    ref_agora.isoformat(),
                ),
            )

        return HandoffRegistro(
            id=handoff_id,
            telefone=telefone,
            motivo=motivo,
            contexto=contexto,
            status="pendente",
            criado_em=ref_agora,
        )

    def listar_handoffs(self, *, apenas_pendentes: bool = True) -> list[HandoffRegistro]:
        where = "WHERE status = 'pendente'" if apenas_pendentes else ""
        with self._lock:
            rows = self._exec(
                f"SELECT * FROM handoffs {where} ORDER BY id DESC",
            ).fetchall()
        return [
            HandoffRegistro(
                id=r["id"],
                telefone=r["telefone"],
                motivo=r["motivo"],
                contexto=json.loads(r["contexto_json"]),
                status=r["status"],
                criado_em=datetime.fromisoformat(r["criado_em"]),
            )
            for r in rows
        ]

    def resolver_handoff(self, handoff_id: int) -> bool:
        """Marca um pedido de atendimento humano como resolvido pelo painel."""
        with self._transacao_imediata():
            cur = self._exec(
                "UPDATE handoffs SET status = 'resolvido' WHERE id = ? AND status = 'pendente'",
                (handoff_id,),
            )
            return cur.rowcount == 1

    # --- Dúvidas RAG (Etapa 18 — curadoria de documentos) ---

    def registrar_duvida_rag(
        self,
        *,
        telefone_mascarado: str,
        pergunta: str,
        respondida: bool,
        fontes: list[str],
        agora: datetime,
    ) -> DuvidaRAGRegistro:
        """Registra pergunta livre e se o RAG respondeu ou caiu em não-sei (sem telefone completo)."""
        ref_agora = _normalizar_naive(agora)
        pergunta_limpa = pergunta.strip()[:500]
        with self._transacao_imediata():
            duvida_id = self._insert_returning_id(
                """
                INSERT INTO duvidas_rag (
                    telefone_mascarado, pergunta, respondida, fontes_json, criado_em
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    telefone_mascarado,
                    pergunta_limpa,
                    1 if respondida else 0,
                    json.dumps(list(fontes), ensure_ascii=False),
                    ref_agora.isoformat(),
                ),
            )
        return DuvidaRAGRegistro(
            id=duvida_id,
            telefone_mascarado=telefone_mascarado,
            pergunta=pergunta_limpa,
            respondida=respondida,
            fontes=list(fontes),
            criado_em=ref_agora,
        )

    def listar_duvidas_rag(self, *, limite: int = 15) -> list[DuvidaRAGRegistro]:
        with self._lock:
            rows = self._exec(
                "SELECT * FROM duvidas_rag ORDER BY id DESC LIMIT ?",
                (limite,),
            ).fetchall()
        return [
            DuvidaRAGRegistro(
                id=r["id"],
                telefone_mascarado=str(r["telefone_mascarado"]),
                pergunta=str(r["pergunta"]),
                respondida=bool(r["respondida"]),
                fontes=json.loads(r["fontes_json"]),
                criado_em=datetime.fromisoformat(r["criado_em"]),
            )
            for r in rows
        ]

    # --- Encerramento por inatividade e avaliações 1-5 (Etapa 18) ---

    def listar_sessoes_para_encerrar(
        self,
        *,
        agora: datetime,
        inatividade_minutos: int,
        excluir_telefone: str | None = None,
    ) -> list[SessaoConversa]:
        """Lista sessões inativas elegíveis para encerramento + pedido único de avaliação.

        Exclui:
        - `aguardando_humano` (handoff em andamento)
        - `aguardando_avaliacao` (já recebeu pedido de avaliação uma vez)
        - `inicio` sem flag `conversa_ativa_para_encerrar` (conversa já finalizada)
        - sessões com última interação mais recente que `inatividade_minutos`
        """
        ref_agora = _normalizar_naive(agora)
        limite_dt = ref_agora - timedelta(minutes=inatividade_minutos)
        clausulas = [
            "estado NOT IN ('aguardando_humano', 'aguardando_avaliacao')",
            "atualizado_em <= ?",
        ]
        params: list[Any] = [limite_dt.isoformat()]
        if excluir_telefone:
            clausulas.append("telefone != ?")
            params.append(excluir_telefone)

        with self._lock:
            rows = self._exec(
                f"SELECT telefone, estado, dados_json, atualizado_em FROM sessoes WHERE {' AND '.join(clausulas)}",
                params,
            ).fetchall()

        elegiveis: list[SessaoConversa] = []
        for r in rows:
            dados = json.loads(r["dados_json"])
            estado = str(r["estado"])
            if estado == "inicio" and not dados.get("conversa_ativa_para_encerrar"):
                continue
            elegiveis.append(
                SessaoConversa(
                    telefone=str(r["telefone"]),
                    estado=estado,
                    dados=dados,
                    atualizado_em=datetime.fromisoformat(r["atualizado_em"]),
                )
            )
        return elegiveis

    def registrar_avaliacao(
        self,
        *,
        telefone_mascarado: str,
        nota: int,
        houve_agendamento: bool,
        duvida_rag_respondida: bool | None,
        agora: datetime,
    ) -> AvaliacaoRegistro:
        """Registra nota de 1 a 5 sem expor telefone completo."""
        if nota < 1 or nota > 5:
            raise ValueError("Nota de avaliação deve estar entre 1 e 5.")
        ref_agora = _normalizar_naive(agora)
        flag_rag = None if duvida_rag_respondida is None else (1 if duvida_rag_respondida else 0)
        with self._transacao_imediata():
            av_id = self._insert_returning_id(
                """
                INSERT INTO avaliacoes (
                    telefone_mascarado, nota, houve_agendamento, duvida_rag_respondida, criado_em
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    telefone_mascarado,
                    int(nota),
                    1 if houve_agendamento else 0,
                    flag_rag,
                    ref_agora.isoformat(),
                ),
            )
        return AvaliacaoRegistro(
            id=av_id,
            telefone_mascarado=telefone_mascarado,
            nota=int(nota),
            houve_agendamento=bool(houve_agendamento),
            duvida_rag_respondida=duvida_rag_respondida,
            criado_em=ref_agora,
        )

    def listar_avaliacoes(self, *, limite: int = 15) -> list[AvaliacaoRegistro]:
        with self._lock:
            rows = self._exec(
                "SELECT * FROM avaliacoes ORDER BY id DESC LIMIT ?",
                (limite,),
            ).fetchall()
        return [
            AvaliacaoRegistro(
                id=r["id"],
                telefone_mascarado=str(r["telefone_mascarado"]),
                nota=int(r["nota"]),
                houve_agendamento=bool(r["houve_agendamento"]),
                duvida_rag_respondida=(
                    None if r["duvida_rag_respondida"] is None else bool(r["duvida_rag_respondida"])
                ),
                criado_em=datetime.fromisoformat(r["criado_em"]),
            )
            for r in rows
        ]

    def resumo_avaliacoes(self) -> tuple[float | None, int]:
        """Retorna `(media_notas, total_avaliacoes)`."""
        with self._lock:
            row = self._exec(
                "SELECT AVG(nota) AS media, COUNT(*) AS total FROM avaliacoes"
            ).fetchone()
        total = int(row["total"]) if row is not None and row["total"] is not None else 0
        if total == 0 or row["media"] is None:
            return None, 0
        return round(float(row["media"]), 2), total

    # --- Espelho de agenda (mapeamento + outbox da Etapa 7) ---

    def salvar_evento_calendario(
        self,
        *,
        agendamento_codigo: str,
        calendar_id: str,
        google_event_id: str,
        agora: datetime,
    ) -> None:
        ref_agora = _normalizar_naive(agora)
        with self._transacao_imediata():
            self._exec(
                """
                INSERT INTO calendario_eventos (
                    agendamento_codigo, calendar_id, google_event_id, atualizado_em
                ) VALUES (?, ?, ?, ?)
                ON CONFLICT(agendamento_codigo) DO UPDATE SET
                    calendar_id = excluded.calendar_id,
                    google_event_id = excluded.google_event_id,
                    atualizado_em = excluded.atualizado_em
                """,
                (agendamento_codigo, calendar_id, google_event_id, ref_agora.isoformat()),
            )

    def obter_evento_calendario(self, agendamento_codigo: str) -> tuple[str, str] | None:
        with self._lock:
            row = self._exec(
                """
                SELECT calendar_id, google_event_id
                FROM calendario_eventos
                WHERE agendamento_codigo = ?
                """,
                (agendamento_codigo,),
            ).fetchone()
        if row is None:
            return None
        return str(row["calendar_id"]), str(row["google_event_id"])

    def remover_evento_calendario(self, agendamento_codigo: str) -> None:
        with self._transacao_imediata():
            self._exec(
                "DELETE FROM calendario_eventos WHERE agendamento_codigo = ?",
                (agendamento_codigo,),
            )

    def enfileirar_outbox_calendario(
        self,
        *,
        operacao: Literal["criar", "atualizar", "remover"],
        agendamento_codigo: str,
        payload: dict[str, Any],
        agora: datetime,
    ) -> int:
        ref_agora = _normalizar_naive(agora)
        with self._transacao_imediata():
            return self._insert_returning_id(
                """
                INSERT INTO calendario_outbox (
                    operacao, agendamento_codigo, payload_json, status,
                    tentativas, ultimo_erro, criado_em, atualizado_em
                ) VALUES (?, ?, ?, 'pendente', 0, NULL, ?, ?)
                """,
                (
                    operacao,
                    agendamento_codigo,
                    json.dumps(payload, ensure_ascii=False),
                    ref_agora.isoformat(),
                    ref_agora.isoformat(),
                ),
            )

    def listar_outbox_calendario(
        self,
        *,
        apenas_pendentes: bool = True,
    ) -> list[OutboxCalendarioItem]:
        where = "WHERE status = 'pendente'" if apenas_pendentes else ""
        with self._lock:
            rows = self._exec(
                f"SELECT * FROM calendario_outbox {where} ORDER BY id ASC",
            ).fetchall()
        return [
            OutboxCalendarioItem(
                id=r["id"],
                operacao=r["operacao"],
                agendamento_codigo=r["agendamento_codigo"],
                payload=json.loads(r["payload_json"]),
                status=r["status"],
                tentativas=r["tentativas"],
                ultimo_erro=r["ultimo_erro"],
                criado_em=datetime.fromisoformat(r["criado_em"]),
                atualizado_em=datetime.fromisoformat(r["atualizado_em"]),
            )
            for r in rows
        ]

    def marcar_outbox_enviado(self, item_id: int, agora: datetime) -> None:
        ref_agora = _normalizar_naive(agora)
        with self._transacao_imediata():
            self._exec(
                """
                UPDATE calendario_outbox
                SET status = 'enviado',
                    tentativas = tentativas + 1,
                    ultimo_erro = NULL,
                    atualizado_em = ?
                WHERE id = ?
                """,
                (ref_agora.isoformat(), item_id),
            )

    def registrar_falha_outbox(self, item_id: int, erro: str, agora: datetime) -> None:
        ref_agora = _normalizar_naive(agora)
        with self._transacao_imediata():
            self._exec(
                """
                UPDATE calendario_outbox
                SET tentativas = tentativas + 1,
                    ultimo_erro = ?,
                    atualizado_em = ?
                WHERE id = ?
                """,
                (erro[:500], ref_agora.isoformat(), item_id),
            )

    # --- Profissionais no banco (Etapa 11 — YAML vira semente) ---

    @staticmethod
    def _row_para_profissional(r: Any) -> ProfissionalRegistro:
        return ProfissionalRegistro(
            id=str(r["id"]),
            nome=str(r["nome"]),
            servicos=json.loads(r["servicos_json"]),
            folgas=json.loads(r["folgas_json"]),
            almoco_inicio=str(r["almoco_inicio"]),
            almoco_fim=str(r["almoco_fim"]),
            ativa=bool(r["ativa"]),
            google_email=r["google_email"],
            google_calendar_id=r["google_calendar_id"],
            refresh_token_enc=r["refresh_token_enc"],
            conexao_quebrada=bool(r["conexao_quebrada"]),
            convite_token_hash=r["convite_token_hash"],
            convite_expira_em=(
                datetime.fromisoformat(r["convite_expira_em"])
                if r["convite_expira_em"]
                else None
            ),
            convite_usado_em=(
                datetime.fromisoformat(r["convite_usado_em"])
                if r["convite_usado_em"]
                else None
            ),
            criado_em=datetime.fromisoformat(r["criado_em"]),
            atualizado_em=datetime.fromisoformat(r["atualizado_em"]),
        )

    def semear_profissionais_se_vazio(
        self,
        config: ConfigSalao,
        *,
        agora: datetime | None = None,
    ) -> int:
        """Na primeira subida (tabela vazia), semeia as profissionais do `salao.yaml`."""
        ref_agora = _normalizar_naive(agora or datetime.now())
        with self._transacao_imediata(chave_trava="seed:profissionais"):
            row = self._exec("SELECT COUNT(*) AS total FROM profissionais").fetchone()
            if int(row["total"]) > 0:
                return 0
            inseridas = 0
            for idx, prof in enumerate(config.profissionais):
                ts = (ref_agora + timedelta(microseconds=idx)).isoformat()
                cur = self._exec(
                    """
                    INSERT INTO profissionais (
                        id, nome, servicos_json, folgas_json,
                        almoco_inicio, almoco_fim, ativa,
                        google_email, google_calendar_id, refresh_token_enc,
                        conexao_quebrada, convite_token_hash, convite_expira_em,
                        convite_usado_em, criado_em, atualizado_em
                    ) VALUES (?, ?, ?, ?, ?, ?, 1, NULL, ?, NULL, 0, NULL, NULL, NULL, ?, ?)
                    ON CONFLICT (id) DO NOTHING
                    """,
                    (
                        prof.id,
                        prof.nome,
                        json.dumps(list(prof.servicos), ensure_ascii=False),
                        json.dumps(list(prof.folgas), ensure_ascii=False),
                        prof.almoco.inicio.strftime("%H:%M"),
                        prof.almoco.fim.strftime("%H:%M"),
                        prof.google_calendar_id,
                        ts,
                        ts,
                    ),
                )
                if cur.rowcount == 1:
                    inseridas += 1
            return inseridas

    def listar_profissionais(
        self,
        *,
        apenas_ativas: bool = False,
    ) -> list[ProfissionalRegistro]:
        where = "WHERE ativa = 1" if apenas_ativas else ""
        with self._lock:
            rows = self._exec(
                f"SELECT * FROM profissionais {where} ORDER BY criado_em ASC, id ASC",
            ).fetchall()
        return [self._row_para_profissional(r) for r in rows]

    def obter_profissional(self, profissional_id: str) -> ProfissionalRegistro | None:
        with self._lock:
            row = self._exec(
                "SELECT * FROM profissionais WHERE id = ?",
                (profissional_id,),
            ).fetchone()
        return self._row_para_profissional(row) if row is not None else None

    def criar_profissional(
        self,
        *,
        profissional_id: str,
        nome: str,
        servicos: list[str],
        folgas: list[str],
        almoco_inicio: str,
        almoco_fim: str,
        agora: datetime,
    ) -> ProfissionalRegistro:
        ref_agora = _normalizar_naive(agora)
        with self._transacao_imediata():
            self._exec(
                """
                INSERT INTO profissionais (
                    id, nome, servicos_json, folgas_json,
                    almoco_inicio, almoco_fim, ativa,
                    google_email, google_calendar_id, refresh_token_enc,
                    conexao_quebrada, convite_token_hash, convite_expira_em,
                    convite_usado_em, criado_em, atualizado_em
                ) VALUES (?, ?, ?, ?, ?, ?, 1, NULL, NULL, NULL, 0, NULL, NULL, NULL, ?, ?)
                """,
                (
                    profissional_id,
                    nome,
                    json.dumps(servicos, ensure_ascii=False),
                    json.dumps(folgas, ensure_ascii=False),
                    almoco_inicio,
                    almoco_fim,
                    ref_agora.isoformat(),
                    ref_agora.isoformat(),
                ),
            )
            row = self._exec(
                "SELECT * FROM profissionais WHERE id = ?",
                (profissional_id,),
            ).fetchone()
        return self._row_para_profissional(row)

    def atualizar_profissional(
        self,
        profissional_id: str,
        *,
        nome: str,
        servicos: list[str],
        folgas: list[str],
        almoco_inicio: str,
        almoco_fim: str,
        agora: datetime,
    ) -> ProfissionalRegistro | None:
        ref_agora = _normalizar_naive(agora)
        with self._transacao_imediata():
            cur = self._exec(
                """
                UPDATE profissionais
                SET nome = ?,
                    servicos_json = ?,
                    folgas_json = ?,
                    almoco_inicio = ?,
                    almoco_fim = ?,
                    atualizado_em = ?
                WHERE id = ?
                """,
                (
                    nome,
                    json.dumps(servicos, ensure_ascii=False),
                    json.dumps(folgas, ensure_ascii=False),
                    almoco_inicio,
                    almoco_fim,
                    ref_agora.isoformat(),
                    profissional_id,
                ),
            )
            if cur.rowcount == 0:
                return None
            row = self._exec(
                "SELECT * FROM profissionais WHERE id = ?",
                (profissional_id,),
            ).fetchone()
        return self._row_para_profissional(row)

    def desativar_profissional(
        self,
        profissional_id: str,
        agora: datetime,
    ) -> ProfissionalRegistro | None:
        """Desativa a profissional e revoga acesso/tokens Google armazenados."""
        ref_agora = _normalizar_naive(agora)
        with self._transacao_imediata():
            cur = self._exec(
                """
                UPDATE profissionais
                SET ativa = 0,
                    google_email = NULL,
                    google_calendar_id = NULL,
                    refresh_token_enc = NULL,
                    conexao_quebrada = 0,
                    convite_token_hash = NULL,
                    convite_expira_em = NULL,
                    atualizado_em = ?
                WHERE id = ?
                """,
                (ref_agora.isoformat(), profissional_id),
            )
            if cur.rowcount == 0:
                return None
            row = self._exec(
                "SELECT * FROM profissionais WHERE id = ?",
                (profissional_id,),
            ).fetchone()
        return self._row_para_profissional(row)

    def reativar_profissional(
        self,
        profissional_id: str,
        agora: datetime,
    ) -> ProfissionalRegistro | None:
        ref_agora = _normalizar_naive(agora)
        with self._transacao_imediata():
            cur = self._exec(
                """
                UPDATE profissionais
                SET ativa = 1,
                    atualizado_em = ?
                WHERE id = ?
                """,
                (ref_agora.isoformat(), profissional_id),
            )
            if cur.rowcount == 0:
                return None
            row = self._exec(
                "SELECT * FROM profissionais WHERE id = ?",
                (profissional_id,),
            ).fetchone()
        return self._row_para_profissional(row)

    def salvar_convite_profissional(
        self,
        profissional_id: str,
        *,
        token_hash: str,
        expira_em: datetime,
        agora: datetime,
    ) -> bool:
        ref_agora = _normalizar_naive(agora)
        ref_expira = _normalizar_naive(expira_em)
        with self._transacao_imediata():
            cur = self._exec(
                """
                UPDATE profissionais
                SET convite_token_hash = ?,
                    convite_expira_em = ?,
                    convite_usado_em = NULL,
                    atualizado_em = ?
                WHERE id = ? AND ativa = 1
                """,
                (token_hash, ref_expira.isoformat(), ref_agora.isoformat(), profissional_id),
            )
            return cur.rowcount == 1

    def obter_profissional_por_convite_hash(
        self,
        token_hash: str,
    ) -> ProfissionalRegistro | None:
        with self._lock:
            row = self._exec(
                "SELECT * FROM profissionais WHERE convite_token_hash = ?",
                (token_hash,),
            ).fetchone()
        return self._row_para_profissional(row) if row is not None else None

    def concluir_conexao_google_profissional(
        self,
        profissional_id: str,
        *,
        google_email: str,
        google_calendar_id: str,
        refresh_token_enc: str,
        agora: datetime,
    ) -> ProfissionalRegistro | None:
        ref_agora = _normalizar_naive(agora)
        with self._transacao_imediata():
            cur = self._exec(
                """
                UPDATE profissionais
                SET google_email = ?,
                    google_calendar_id = ?,
                    refresh_token_enc = ?,
                    conexao_quebrada = 0,
                    convite_usado_em = ?,
                    atualizado_em = ?
                WHERE id = ? AND ativa = 1
                """,
                (
                    google_email,
                    google_calendar_id,
                    refresh_token_enc,
                    ref_agora.isoformat(),
                    ref_agora.isoformat(),
                    profissional_id,
                ),
            )
            if cur.rowcount == 0:
                return None
            row = self._exec(
                "SELECT * FROM profissionais WHERE id = ?",
                (profissional_id,),
            ).fetchone()
        return self._row_para_profissional(row)

    def marcar_conexao_google_quebrada(
        self,
        profissional_id: str,
        agora: datetime,
    ) -> None:
        ref_agora = _normalizar_naive(agora)
        with self._transacao_imediata():
            self._exec(
                """
                UPDATE profissionais
                SET conexao_quebrada = 1,
                    atualizado_em = ?
                WHERE id = ?
                """,
                (ref_agora.isoformat(), profissional_id),
            )

    def config_efetiva(self, config_base: ConfigSalao) -> ConfigSalao:
        """Retorna `ConfigSalao` usando as profissionais ativas do banco (ou fallback do YAML)."""
        ativas = self.listar_profissionais(apenas_ativas=True)
        if not ativas:
            # Se a tabela ainda está vazia (não semeada), usa config_base;
            # se há profissionais no banco mas todas desativadas, retorna lista vazia via model_construct.
            todas = self.listar_profissionais(apenas_ativas=False)
            if not todas:
                return config_base
            return ConfigSalao.model_construct(
                salao=config_base.salao,
                regras=config_base.regras,
                expediente=config_base.expediente,
                servicos=config_base.servicos,
                profissionais=[],
            )
        profs_cfg = [p.para_config() for p in ativas]
        return ConfigSalao.model_construct(
            salao=config_base.salao,
            regras=config_base.regras,
            expediente=config_base.expediente,
            servicos=config_base.servicos,
            profissionais=profs_cfg,
        )
