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
from datetime import datetime
from pathlib import Path

RAIZ_PROJETO = Path(__file__).resolve().parent.parent
if str(RAIZ_PROJETO) not in sys.path:
    sys.path.insert(0, str(RAIZ_PROJETO))

from salao_bot.config import carregar_config_salao
from salao_bot.conversa import MotorConversa, RespostaBot, agora_no_fuso_salao
from salao_bot.repositorio import RepositorioSQLite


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


def executar_demo_simulada(caminho_config: Path) -> None:
    """Executa uma conversa simulada completa (caminho feliz + conflito resolvido)."""
    config = carregar_config_salao(caminho_config)
    repo = RepositorioSQLite(":memory:")
    motor = MotorConversa(config=config, repositorio=repo)

    # Data fixa de referência: sexta 18/12/2026 às 08:00 (fuso do salão)
    # Sábado 19/12/2026: todas as 3 profissionais trabalham (sábado é dia forte)
    agora_ref = datetime(2026, 12, 18, 8, 0)

    print("=== CONVERSA SIMULADA COMPLETA (OFFLINE / SEM META / SEM LLM) ===")
    print(f"Salão: {config.salao.nome} | Fuso: {config.salao.fuso_horario}")
    print(f"Relógio simulado: {agora_ref.strftime('%d/%m/%Y %H:%M')}\n")

    # Cena 1: Cliente 1 agenda Corte feminino com Profissional A no sábado 19/12 às 10:00
    print("--- CENA 1: Cliente 1 faz agendamento direto (sáb 19/12 às 10:00) ---")
    cena_1 = [
        ("5511900000001", "oi"),
        ("5511900000001", "1"),            # Corte feminino (60 min)
        ("5511900000001", "1"),            # Profissional A — cabelo (exemplo)
        ("5511900000001", "19/12 10:00"),  # Sábado 19/12 às 10:00
        ("5511900000001", "1"),            # Confirmar
    ]
    for tel, msg in cena_1:
        print(f"\n[CLIENTE {tel}] {msg}")
        resp = motor.processar_mensagem(tel, msg, agora=agora_ref)
        _imprimir_resposta(resp)

    # Cena 2: Cliente 2 tenta o mesmo horário (19/12 às 10:00 com Profissional A)
    # -> Conflito! Prioriza HORÁRIO -> bot oferece Profissional C livre às 10:00 -> confirma
    print("\n--- CENA 2: Cliente 2 pede horário ocupado e prioriza HORÁRIO ---")
    cena_2 = [
        ("5511900000002", "oi"),
        ("5511900000002", "1"),            # Corte feminino
        ("5511900000002", "1"),            # Profissional A (ocupada às 10:00)
        ("5511900000002", "19/12 10:00"),  # Dispara conflito horário-ou-profissional
        ("5511900000002", "1"),            # Prioriza HORÁRIO
        ("5511900000002", "1"),            # Escolhe Profissional C às 10:00
        ("5511900000002", "1"),            # Confirmar
    ]
    for tel, msg in cena_2:
        print(f"\n[CLIENTE {tel}] {msg}")
        resp = motor.processar_mensagem(tel, msg, agora=agora_ref)
        _imprimir_resposta(resp)

    print("\n=== RESUMO FINAL NO SQLITE ===")
    print(f"Agendamentos confirmados: {len(repo.listar_agendamentos(apenas_confirmados=True))}")
    print(f"Notificações à recepção:  {len(repo.listar_notificacoes())}")
    print(f"Handoffs pendentes:       {len(repo.listar_handoffs(apenas_pendentes=True))}")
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
        default="5511999990001",
        help="Telefone fictício do cliente simulado.",
    )
    parser.add_argument(
        "--demo",
        action="store_true",
        help="Executa uma conversa simulada completa (caminho feliz + conflito) e sai.",
    )
    args = parser.parse_args()

    if args.demo:
        executar_demo_simulada(args.config)
    else:
        executar_interativo(args.config, args.db, args.telefone)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
