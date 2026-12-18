"""Seed de um dia demonstrável para a Demo de Natal (Etapa 5).

Popula o banco SQLite que o painel do dia lê com dados fictícios rotulados e
um **conflito proposital** pronto para a Cena 2:
- Profissional A (cabelo — exemplo) ocupada às 10:00 com Corte feminino (60 min)
- Profissional C (cabelo e sobrancelha — exemplo) LIVRE às 10:00 (e ocupada às 14:30)
- Profissional B (unhas — exemplo) ocupada às 09:30 com Manicure (e LIVRE às 14:00 para a Cena 1)
- 1 pedido de handoff pendente em destaque no painel

Nenhum dado real do salão, nenhum preço, nenhuma chamada à Meta.

Uso:
    python scripts/seed_demo.py --db demo_natal.db --limpar
    python scripts/seed_demo.py --db demo_natal.db --data 2026-12-26 --limpar
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path

RAIZ_PROJETO = Path(__file__).resolve().parent.parent
if str(RAIZ_PROJETO) not in sys.path:
    sys.path.insert(0, str(RAIZ_PROJETO))

from salao_bot.config import carregar_config_salao, dia_semana_de_data
from salao_bot.repositorio import AgendamentoRegistro, HandoffRegistro, RepositorioSQLite

# Sábado pós-Natal: todas as 3 profissionais trabalham (sábado é dia forte)
# e fica dentro da janela de 30 dias tanto em 18/12 quanto no Natal (25/12).
DATA_DEMO_PADRAO = date(2026, 12, 26)


@dataclass(frozen=True)
class ResultadoSeedDemo:
    """Resumo dos registros fictícios criados pelo seed da demo."""

    data_demo: date
    caminho_banco: str
    agendamentos: list[AgendamentoRegistro]
    handoff: HandoffRegistro


def _remover_arquivos_sqlite(caminho_db: Path) -> None:
    """Remove o arquivo SQLite e arquivos auxiliares WAL/SHM se existirem."""
    for sufixo in ("", "-wal", "-shm"):
        alvo = Path(f"{caminho_db}{sufixo}")
        if alvo.exists():
            alvo.unlink()


def popular_dia_demo(
    *,
    caminho_config: Path = RAIZ_PROJETO / "salao.yaml",
    caminho_banco: str | Path = RAIZ_PROJETO / "demo_natal.db",
    data_demo: date = DATA_DEMO_PADRAO,
    limpar: bool = True,
) -> ResultadoSeedDemo:
    """Popula um dia demonstrável no SQLite com conflito proposital incluído."""
    config = carregar_config_salao(caminho_config)
    dia_sigla = dia_semana_de_data(data_demo)
    if config.expediente[dia_sigla] is None:
        raise ValueError(
            f"A data {data_demo.isoformat()} ({dia_sigla}) está fechada no salao.yaml. "
            "Escolha um dia aberto (ex.: sábado 2026-12-26)."
        )

    caminho_str = str(caminho_banco)
    if limpar and caminho_str != ":memory:":
        _remover_arquivos_sqlite(Path(caminho_str))

    # Relógio de referência anterior à data da demo para respeitar antecedência mínima
    agora_seed = datetime.combine(data_demo - timedelta(days=1), time(9, 0))

    repo = RepositorioSQLite(caminho_banco)
    try:
        reservas_seed = [
            # CONFLITO PROPOSITAL DA CENA 2:
            # Profissional A ocupada às 10:00 (Corte feminino, 60 min);
            # Profissional C fica livre às 10:00 para ser oferecida se a cliente priorizar HORÁRIO.
            (
                "5585900000101",
                "corte_feminino",
                "prof_a",
                time(10, 0),
                "[DEMO FICTÍCIA] Ocupação proposital para conflito da Cena 2",
            ),
            # Profissional B ocupada de manhã (09:30), livre à tarde (14:00) para a Cena 1
            (
                "5585900000102",
                "manicure",
                "prof_b",
                time(9, 30),
                "[DEMO FICTÍCIA] Agenda da manhã",
            ),
            # Profissional C ocupada à tarde (14:30), mantendo 10:00 livre para o conflito
            (
                "5585900000103",
                "design_sobrancelha",
                "prof_c",
                time(14, 30),
                "[DEMO FICTÍCIA] Agenda da tarde",
            ),
        ]

        agendamentos_criados: list[AgendamentoRegistro] = []
        for telefone, servico_id, profissional_id, hora_inicio, rotulo in reservas_seed:
            srv = config.obter_servico(servico_id)
            prof = config.obter_profissional(profissional_id)
            inicio = datetime.combine(data_demo, hora_inicio)

            def _montar_msg(
                codigo: str,
                tel: str = telefone,
                s_nome: str = srv.nome,
                s_dur: int = srv.duracao_minutos,
                p_nome: str = prof.nome,
                dt_ini: datetime = inicio,
                nota: str = rotulo,
            ) -> str:
                return (
                    f"[NOVO AGENDAMENTO] Código {codigo} | Cliente: {tel} | "
                    f"{s_nome} ({s_dur} min) | {p_nome} | "
                    f"{dt_ini.strftime('%d/%m/%Y às %H:%M')} | {nota}"
                )

            ag, _notif = repo.reservar_com_trava(
                config=config,
                telefone=telefone,
                servico_id=servico_id,
                profissional_id=profissional_id,
                inicio=inicio,
                duracao_minutos=srv.duracao_minutos,
                agora=agora_seed,
                montar_mensagem_notificacao=_montar_msg,
            )
            agendamentos_criados.append(ag)

        handoff = repo.registrar_handoff(
            telefone="5585900000104",
            motivo="solicitacao_cliente",
            contexto={
                "ultima_mensagem": "Quero tirar dúvida sobre penteado para evento (cliente fictícia de demo)"
            },
            agora=agora_seed,
        )
    finally:
        repo.fechar()

    return ResultadoSeedDemo(
        data_demo=data_demo,
        caminho_banco=caminho_str,
        agendamentos=agendamentos_criados,
        handoff=handoff,
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Popula um dia demonstrável no SQLite para a Demo de Natal (dados fictícios)."
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=RAIZ_PROJETO / "salao.yaml",
        help="Caminho para o arquivo salao.yaml.",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=RAIZ_PROJETO / "demo_natal.db",
        help="Caminho do banco SQLite que o simulador e o painel vão ler.",
    )
    parser.add_argument(
        "--data",
        default=DATA_DEMO_PADRAO.isoformat(),
        help=f"Data da demo no formato YYYY-MM-DD (padrão: {DATA_DEMO_PADRAO.isoformat()}).",
    )
    parser.add_argument(
        "--limpar",
        action="store_true",
        help="Remove o banco anterior antes de popular (recomendado antes de cada ensaio).",
    )
    args = parser.parse_args()

    data_alvo = date.fromisoformat(args.data)
    resultado = popular_dia_demo(
        caminho_config=args.config,
        caminho_banco=args.db,
        data_demo=data_alvo,
        limpar=args.limpar,
    )

    print("=== SEED DA DEMO DE NATAL CONCLUÍDO (DADOS FICTÍCIOS / EXEMPLO) ===")
    print(f"Banco SQLite: {resultado.caminho_banco}")
    print(f"Data da demo: {resultado.data_demo.strftime('%d/%m/%Y')} ({resultado.data_demo.isoformat()})")
    print(f"Agendamentos criados: {len(resultado.agendamentos)}")
    for ag in resultado.agendamentos:
        fim = ag.inicio + timedelta(minutes=ag.duracao_minutos)
        print(
            f"  - [{ag.codigo}] {ag.inicio.strftime('%H:%M')}–{fim.strftime('%H:%M')} | "
            f"{ag.profissional_id} | {ag.servico_id} | cliente={ag.telefone}"
        )
    print(f"Handoff pendente em destaque: #{resultado.handoff.id} ({resultado.handoff.telefone})")
    print("\nConflito proposital pronto para a Cena 2:")
    print(
        f"  Profissional A ocupada em {resultado.data_demo.strftime('%d/%m')} às 10:00 (Corte feminino); "
        "Profissional C livre às 10:00."
    )
    print("\nPróximo passo — abrir o painel do dia:")
    print(
        f"  PANEL_TOKEN=seu_token_local python scripts/rodar_painel.py --db {resultado.caminho_banco}"
    )
    print(
        f"  URL: http://127.0.0.1:8000/painel?token=<PANEL_TOKEN>&data={resultado.data_demo.isoformat()}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
