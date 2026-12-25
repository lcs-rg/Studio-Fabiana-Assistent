"""Simulador local em terminal do bot de agendamento (Etapa 2).

Permite testar toda a conversa offline (sem Meta e sem LLM), exibindo as
respostas do bot, as notificações que seriam enviadas à recepcionista do caixa
e os pedidos de handoff registrados no SQLite.

Uso interativo:
    python scripts/simulador.py
    python scripts/simulador.py --telefone 5511999990001 --db simulador.db

Uso demonstrativo (conversa simulada completa em memória):
    python scripts/simulador.py --demo
"""

from __future__ import annotations

import argparse
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path

RAIZ_PROJETO = Path(__file__).resolve().parent.parent
if str(RAIZ_PROJETO) not in sys.path:
    sys.path.insert(0, str(RAIZ_PROJETO))

from salao_bot.config import carregar_config_salao
from salao_bot.conversa import MotorConversa, RespostaBot, agora_no_fuso_salao
from salao_bot.repositorio import RepositorioSQLite

DATA_DEMO_PADRAO = date(2026, 12, 26)


def _remover_arquivos_sqlite(caminho_db: Path) -> None:
    for sufixo in ("", "-wal", "-shm"):
        alvo = Path(f"{caminho_db}{sufixo}")
        if alvo.exists():
            alvo.unlink()


def _imprimir_resposta(resposta: RespostaBot) -> None:
    print(f"\n[BOT | estado={resposta.estado}]")
    print(resposta.texto)
    for notif in resposta.notificacoes:
        print("\n" + "=" * 68)
        print("[NOTIFICAÇÃO → RECEPCIONISTA DO CAIXA]")
        print(notif.mensagem)
        print("=" * 68)
    if resposta.handoff is not None:
        print("\n" + "-" * 68)
        print(
            f"[HANDOFF PENDENTE #{resposta.handoff.id}] "
            f"motivo={resposta.handoff.motivo} | telefone={resposta.handoff.telefone}"
        )
        print("-" * 68)


def executar_demo_simulada(
    caminho_config: Path,
    caminho_db: str | Path = ":memory:",
    *,
    data_demo: date = DATA_DEMO_PADRAO,
    limpar_banco: bool = False,
) -> None:
    """Executa uma conversa simulada completa (caminho feliz + conflito resolvido).

    Respeita `caminho_db` para que o painel do dia exiba os agendamentos gerados.
    """
    config = carregar_config_salao(caminho_config)
    caminho_str = str(caminho_db)
    if limpar_banco and caminho_str != ":memory:":
        _remover_arquivos_sqlite(Path(caminho_str))

    repo = RepositorioSQLite(caminho_db)
    motor = MotorConversa(config=config, repositorio=repo)

    # Relógio simulado no dia anterior às 08:00 (fuso do salão) para respeitar
    # antecedência mínima e janela máxima na data demonstrável (padrão: sáb 26/12/2026).
    agora_ref = datetime.combine(data_demo - timedelta(days=1), time(8, 0))
    data_br = data_demo.strftime("%d/%m")

    print("=== CONVERSA SIMULADA COMPLETA (OFFLINE / SEM META / SEM LLM) ===")
    print(f"Salão: {config.salao.nome} | Fuso: {config.salao.fuso_horario}")
    print(f"Banco SQLite: {caminho_str}")
    print(f"Data da demo: {data_demo.strftime('%d/%m/%Y')} | Relógio simulado: {agora_ref.strftime('%d/%m/%Y %H:%M')}\n")

    # Cena 1: Cliente 1 agenda Corte feminino com Profissional A na data da demo às 10:00
    print(f"--- CENA 1: Cliente 1 faz agendamento direto ({data_br} às 10:00) ---")
    cena_1 = [
        ("5585900000001", "oi"),
        ("5585900000001", "menu"),
        ("5585900000001", "1"),                  # Corte feminino (60 min)
        ("5585900000001", "1"),                  # Profissional A — cabelo (exemplo)
        ("5585900000001", f"{data_br} 10:00"),   # Data da demo às 10:00
        ("5585900000001", "1"),                  # Confirmar
    ]
    for tel, msg in cena_1:
        print(f"\n[CLIENTE {tel}] {msg}")
        resp = motor.processar_mensagem(tel, msg, agora=agora_ref)
        _imprimir_resposta(resp)

    # Cena 2: Cliente 2 tenta o mesmo horário (10:00 com Profissional A)
    # -> Conflito! Prioriza HORÁRIO -> bot oferece Profissional C livre às 10:00 -> confirma
    print(f"\n--- CENA 2: Cliente 2 pede horário ocupado ({data_br} às 10:00) e prioriza HORÁRIO ---")
    cena_2 = [
        ("5585900000002", "oi"),
        ("5585900000002", "menu"),
        ("5585900000002", "1"),                  # Corte feminino
        ("5585900000002", "1"),                  # Profissional A (ocupada às 10:00)
        ("5585900000002", f"{data_br} 10:00"),   # Dispara conflito horário-ou-profissional
        ("5585900000002", "1"),                  # Prioriza HORÁRIO
        ("5585900000002", "1"),                  # Escolhe Profissional C às 10:00
        ("5585900000002", "1"),                  # Confirmar
    ]
    for tel, msg in cena_2:
        print(f"\n[CLIENTE {tel}] {msg}")
        resp = motor.processar_mensagem(tel, msg, agora=agora_ref)
        _imprimir_resposta(resp)

    print("\n=== RESUMO FINAL NO SQLITE ===")
    print(f"Banco SQLite:             {caminho_str}")
    print(f"Agendamentos confirmados: {len(repo.listar_agendamentos(apenas_confirmados=True))}")
    print(f"Notificações à recepção:  {len(repo.listar_notificacoes())}")
    print(f"Handoffs pendentes:       {len(repo.listar_handoffs(apenas_pendentes=True))}")
    if caminho_str != ":memory:":
        print(
            f"\nPara ver no painel: PANEL_TOKEN=seu_token_local python scripts/rodar_painel.py "
            f"--db {caminho_str}"
        )
        print(
            f"URL: http://127.0.0.1:8000/painel?token=<PANEL_TOKEN>&data={data_demo.isoformat()}"
        )
    repo.fechar()


def executar_interativo(
    caminho_config: Path,
    caminho_db: str,
    telefone: str,
) -> None:
    config = carregar_config_salao(caminho_config)
    repo = RepositorioSQLite(caminho_db)
    motor = MotorConversa(config=config, repositorio=repo)

    print("=== Simulador local do Bot do Salão (Etapa 2 — offline) ===")
    print(f"Salão: {config.salao.nome} | Fuso: {config.salao.fuso_horario}")
    print(f"Cliente simulado: {telefone} | Banco: {caminho_db}")
    print("Comandos extras do simulador: /sair, /notificacoes, /handoffs, /agenda")
    print("Comandos do bot: cancelar, remarcar, humano, menu\n")

    try:
        while True:
            try:
                entrada = input(f"[VOCÊ ({telefone})]> ").strip()
            except (EOFError, KeyboardInterrupt):
                print("\nEncerrando simulador.")
                break

            if not entrada:
                continue
            if entrada.lower() in {"/sair", "sair", "exit", "quit"}:
                print("Encerrando simulador.")
                break
            if entrada.lower() == "/notificacoes":
                notifs = repo.listar_notificacoes()
                print(f"\n--- Notificações à recepção ({len(notifs)}) ---")
                for n in notifs:
                    print(f"- #{n.id} ({n.criado_em.strftime('%d/%m %H:%M')}): {n.mensagem}")
                continue
            if entrada.lower() == "/handoffs":
                handoffs = repo.listar_handoffs(apenas_pendentes=True)
                print(f"\n--- Handoffs pendentes ({len(handoffs)}) ---")
                for h in handoffs:
                    print(f"- #{h.id} | {h.telefone} | motivo={h.motivo}")
                continue
            if entrada.lower() == "/agenda":
                ags = repo.listar_agendamentos(apenas_confirmados=True)
                print(f"\n--- Agendamentos confirmados ({len(ags)}) ---")
                for ag in ags:
                    print(
                        f"- [{ag.codigo}] {ag.inicio.strftime('%d/%m %H:%M')} | "
                        f"{ag.servico_id} | {ag.profissional_id} | {ag.telefone}"
                    )
                continue

            agora = agora_no_fuso_salao(config)
            resposta = motor.processar_mensagem(telefone, entrada, agora=agora)
            _imprimir_resposta(resposta)
    finally:
        repo.fechar()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Simulador local em terminal do bot de agendamento do salão."
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=RAIZ_PROJETO / "salao.yaml",
        help="Caminho para o arquivo salao.yaml.",
    )
    parser.add_argument(
        "--db",
        default=str(RAIZ_PROJETO / "simulador_local.db"),
        help="Caminho do banco SQLite local (ou ':memory:').",
    )
    parser.add_argument(
        "--telefone",
        default="5585900000001",
        help="Telefone fictício do cliente simulado.",
    )
    parser.add_argument(
        "--demo",
        action="store_true",
        help="Executa uma conversa simulada completa (caminho feliz + conflito) no banco --db e sai.",
    )
    parser.add_argument(
        "--data",
        default=DATA_DEMO_PADRAO.isoformat(),
        help=f"Data usada no modo --demo no formato YYYY-MM-DD (padrão: {DATA_DEMO_PADRAO.isoformat()}).",
    )
    parser.add_argument(
        "--limpar",
        action="store_true",
        help="Limpa o arquivo SQLite em --db antes de rodar o modo --demo.",
    )
    args = parser.parse_args()

    if args.demo:
        executar_demo_simulada(
            args.config,
            args.db,
            data_demo=date.fromisoformat(args.data),
            limpar_banco=args.limpar,
        )
    else:
        executar_interativo(args.config, args.db, args.telefone)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
