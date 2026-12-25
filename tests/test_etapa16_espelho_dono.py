"""Testes da Etapa 16 — espelho imediato no Google Agenda do dono (service account)."""

from __future__ import annotations

import unittest
from datetime import datetime
from pathlib import Path
from typing import Any

from salao_bot.calendario import (
    ClienteGoogleCalendar,
    EspelhoGoogleCalendar,
    SincronizadorCalendario,
    criar_sincronizador_calendario_env,
)
from salao_bot.config import carregar_config_salao
from salao_bot.conversa import MotorConversa
from salao_bot.repositorio import RepositorioSQLite
from salao_bot.ui_tema import mascarar_telefone

RAIZ = Path(__file__).resolve().parent.parent
SALAO_YAML = RAIZ / "salao.yaml"
CALENDAR_DONO = "lucasrochag9@gmail.com"
AGORA_REF = datetime(2026, 12, 26, 8, 0)


class _ClienteGoogleFake(ClienteGoogleCalendar):
    def __init__(self) -> None:
        self.inseridos: list[tuple[str, dict[str, Any]]] = []

    def inserir_evento(self, calendar_id: str, corpo: dict[str, Any]) -> str:
        self.inseridos.append((calendar_id, corpo))
        return f"ev_{len(self.inseridos)}"

    def atualizar_evento(self, calendar_id: str, event_id: str, corpo: dict[str, Any]) -> str:
        return event_id

    def deletar_evento(self, calendar_id: str, event_id: str) -> None:
        return None


class Etapa16EspelhoImediatoDonoTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = carregar_config_salao(SALAO_YAML)
        self.repo = RepositorioSQLite(":memory:")

    def tearDown(self) -> None:
        self.repo.fechar()

    def test_salao_yaml_aponta_tres_profissionais_para_calendario_dono_demo(self) -> None:
        self.assertEqual(len(self.config.profissionais), 3)
        for prof in self.config.profissionais:
            self.assertEqual(prof.google_calendar_id, CALENDAR_DONO)

    def test_confirmar_espelha_imediatamente_para_calendario_dono_com_cliente_mascarada(self) -> None:
        cliente_fake = _ClienteGoogleFake()
        sinc = SincronizadorCalendario(
            self.config,
            self.repo,
            espelho=EspelhoGoogleCalendar(cliente_fake),
        )
        motor = MotorConversa(self.config, self.repo, sincronizador_calendario=sinc)

        telefone = "5585988887766"
        motor.processar_mensagem(telefone, "menu", agora=AGORA_REF)
        motor.processar_mensagem(telefone, "1", agora=AGORA_REF)  # Corte feminino
        motor.processar_mensagem(telefone, "1", agora=AGORA_REF)  # prof_a
        motor.processar_mensagem(telefone, "26/12 10:00", agora=AGORA_REF)
        resp = motor.processar_mensagem(telefone, "1", agora=AGORA_REF)

        self.assertIn("Agendamento confirmado!", resp.texto)
        self.assertEqual(len(cliente_fake.inseridos), 1)
        cal_id, corpo = cliente_fake.inseridos[0]
        self.assertEqual(cal_id, CALENDAR_DONO)
        self.assertIn(mascarar_telefone(telefone), corpo["description"])
        # Telefone completo não vaza na descrição do evento
        self.assertNotIn(telefone, corpo["description"])
        # Outbox já foi drenada imediatamente (nenhum item pendente)
        self.assertEqual(self.repo.listar_outbox_calendario(apenas_pendentes=True), [])

    def test_banco_ja_semeado_sem_calendar_id_faz_fallback_para_salao_yaml(self) -> None:
        # Simula banco Postgres/SQLite que já tinha sido semeado antes da Etapa 16
        # (com google_calendar_id=None na tabela profissionais)
        config_sem_cal = self.config.model_copy(
            update={
                "profissionais": [
                    p.model_copy(update={"google_calendar_id": None})
                    for p in self.config.profissionais
                ]
            }
        )
        self.repo.semear_profissionais_se_vazio(config_sem_cal, agora=AGORA_REF)
        self.assertIsNone(self.repo.obter_profissional("prof_a").google_calendar_id)

        cliente_fake = _ClienteGoogleFake()
        sinc = SincronizadorCalendario(
            self.config,
            self.repo,
            espelho=EspelhoGoogleCalendar(cliente_fake),
        )
        ag, _ = self.repo.criar_agendamento_com_notificacao(
            telefone="5585999994321",
            servico_id="corte_feminino",
            profissional_id="prof_a",
            inicio=datetime(2026, 12, 26, 11, 0),
            duracao_minutos=60,
            agora=AGORA_REF,
            montar_mensagem_notificacao=lambda c: f"Ag {c}",
        )
        sinc.ao_confirmar(ag, agora=AGORA_REF)

        self.assertEqual(len(cliente_fake.inseridos), 1)
        cal_id, corpo = cliente_fake.inseridos[0]
        self.assertEqual(cal_id, CALENDAR_DONO)
        self.assertIn(mascarar_telefone("5585999994321"), corpo["description"])
        self.assertNotIn("5585999994321", corpo["description"])

    def test_sem_google_service_account_json_bot_segue_funcionando_normalmente(self) -> None:
        sinc = criar_sincronizador_calendario_env(self.config, self.repo, env={})
        self.assertFalse(sinc.ativo)

        motor = MotorConversa(self.config, self.repo, sincronizador_calendario=sinc)
        telefone = "5585977771234"
        motor.processar_mensagem(telefone, "menu", agora=AGORA_REF)
        motor.processar_mensagem(telefone, "1", agora=AGORA_REF)
        motor.processar_mensagem(telefone, "1", agora=AGORA_REF)
        motor.processar_mensagem(telefone, "26/12 14:00", agora=AGORA_REF)
        resp = motor.processar_mensagem(telefone, "1", agora=AGORA_REF)

        self.assertIn("Agendamento confirmado!", resp.texto)
        self.assertEqual(len(self.repo.listar_agendamentos(apenas_confirmados=True)), 1)


if __name__ == "__main__":
    unittest.main()
