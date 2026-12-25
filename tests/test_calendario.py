"""Testes automatizados da Etapa 7: espelho Google Calendar com cliente falso (sem rede real)."""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from salao_bot.calendario import (
    ClienteGoogleCalendar,
    EspelhoGoogleCalendar,
    GoogleCalendarError,
    SincronizadorCalendario,
    carregar_credencial_google_env,
    criar_sincronizador_calendario_env,
)
from salao_bot.config import ConfigSalao, carregar_config_salao
from salao_bot.conversa import MotorConversa
from salao_bot.painel import criar_app_painel
from salao_bot.repositorio import RepositorioSQLite

RAIZ = Path(__file__).resolve().parent.parent
SALAO_YAML = RAIZ / "salao.yaml"

AGORA_REF = datetime(2026, 12, 25, 9, 0)
TELEFONE_CLIENTE = "5585900000401"


class _ClienteGoogleCalendarFake(ClienteGoogleCalendar):
    """Cliente fake em memória para Google Calendar API (zero chamadas reais)."""

    def __init__(self) -> None:
        self.falhar: bool = False
        self.eventos: dict[tuple[str, str], dict[str, Any]] = {}
        self.chamadas: list[tuple[str, str, str | None]] = []
        self._seq = 0

    def inserir_evento(self, calendar_id: str, corpo: dict[str, Any]) -> str:
        if self.falhar:
            raise GoogleCalendarError("Serviço Google Calendar temporariamente indisponível", http_status=503)
        self._seq += 1
        event_id = f"gcal_evt_{self._seq}"
        self.eventos[(calendar_id, event_id)] = corpo
        self.chamadas.append(("inserir", calendar_id, event_id))
        return event_id

    def atualizar_evento(self, calendar_id: str, event_id: str, corpo: dict[str, Any]) -> str:
        if self.falhar:
            raise GoogleCalendarError("Timeout ao atualizar evento", http_status=504)
        self.eventos[(calendar_id, event_id)] = corpo
        self.chamadas.append(("atualizar", calendar_id, event_id))
        return event_id

    def deletar_evento(self, calendar_id: str, event_id: str) -> None:
        if self.falhar:
            raise GoogleCalendarError("Erro ao remover evento", http_status=500)
        self.eventos.pop((calendar_id, event_id), None)
        self.chamadas.append(("deletar", calendar_id, event_id))


def _config_com_calendarios() -> ConfigSalao:
    base = carregar_config_salao(SALAO_YAML)
    profs_com_cal = [
        p.model_copy(update={"google_calendar_id": f"{p.id}@group.calendar.google.com"})
        for p in base.profissionais
    ]
    return base.model_copy(update={"profissionais": profs_com_cal})


class Etapa7GoogleCalendarEspelhoTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = _config_com_calendarios()
        self.repo = RepositorioSQLite(":memory:")
        self.cliente_fake = _ClienteGoogleCalendarFake()
        self.espelho = EspelhoGoogleCalendar(self.cliente_fake)
        self.sincronizador = SincronizadorCalendario(
            self.config,
            self.repo,
            espelho=self.espelho,
        )
        self.motor = MotorConversa(
            self.config,
            self.repo,
            sincronizador_calendario=self.sincronizador,
        )

    def tearDown(self) -> None:
        self.repo.fechar()

    def _agendar_via_motor(self, horario_str: str = "26/12 10:00") -> str:
        self.motor.processar_mensagem(TELEFONE_CLIENTE, "menu", agora=AGORA_REF)
        self.motor.processar_mensagem(TELEFONE_CLIENTE, "1", agora=AGORA_REF)  # Corte feminino
        self.motor.processar_mensagem(TELEFONE_CLIENTE, "1", agora=AGORA_REF)  # Profissional A
        self.motor.processar_mensagem(TELEFONE_CLIENTE, horario_str, agora=AGORA_REF)
        resp = self.motor.processar_mensagem(TELEFONE_CLIENTE, "1", agora=AGORA_REF)
        self.assertEqual(resp.estado, "inicio")
        ags = self.repo.listar_agendamentos_cliente(TELEFONE_CLIENTE)
        self.assertEqual(len(ags), 1)
        return ags[0].codigo

    def test_confirmar_cria_evento_no_calendario_da_profissional(self) -> None:
        codigo = self._agendar_via_motor("26/12 10:00")

        self.assertEqual(len(self.cliente_fake.eventos), 1)
        mapeado = self.repo.obter_evento_calendario(codigo)
        self.assertIsNotNone(mapeado)
        cal_id, ev_id = mapeado
        self.assertEqual(cal_id, "prof_a@group.calendar.google.com")

        evento_google = self.cliente_fake.eventos[(cal_id, ev_id)]
        self.assertIn(codigo, evento_google["summary"])
        self.assertEqual(evento_google["start"]["timeZone"], "America/Fortaleza")
        self.assertEqual(evento_google["end"]["timeZone"], "America/Fortaleza")
        self.assertIn("2026-12-26T10:00:00", evento_google["start"]["dateTime"])
        self.assertIn("2026-12-26T11:00:00", evento_google["end"]["dateTime"])
        self.assertEqual(self.repo.listar_outbox_calendario(apenas_pendentes=True), [])

    def test_cancelar_pela_cliente_e_pelo_painel_remove_evento(self) -> None:
        # 1. Cancelamento pela cliente via conversa
        codigo = self._agendar_via_motor("26/12 10:00")
        self.assertEqual(len(self.cliente_fake.eventos), 1)

        self.motor.processar_mensagem(TELEFONE_CLIENTE, "cancelar", agora=AGORA_REF)
        self.motor.processar_mensagem(TELEFONE_CLIENTE, "1", agora=AGORA_REF)
        resp_canc = self.motor.processar_mensagem(TELEFONE_CLIENTE, "1", agora=AGORA_REF)
        self.assertIn("cancelado com sucesso", resp_canc.texto)
        self.assertEqual(len(self.cliente_fake.eventos), 0)
        self.assertIsNone(self.repo.obter_evento_calendario(codigo))
        self.assertEqual(self.cliente_fake.chamadas[-1][0], "deletar")

        # 2. Cancelamento pelo painel do salão também remove o evento
        codigo2 = self._agendar_via_motor("26/12 14:00")
        self.assertEqual(len(self.cliente_fake.eventos), 1)

        app = criar_app_painel(
            config=self.config,
            repositorio=self.repo,
            panel_token="token-painel-cal",
            sincronizador_calendario=self.sincronizador,
        )
        http = TestClient(app)
        resp_painel = http.post(
            f"/painel/cancelar/{codigo2}",
            params={"token": "token-painel-cal", "data": "2026-12-26"},
            follow_redirects=False,
        )
        self.assertEqual(resp_painel.status_code, 303)
        self.assertEqual(len(self.cliente_fake.eventos), 0)
        self.assertIsNone(self.repo.obter_evento_calendario(codigo2))

    def test_remarcar_atualiza_evento_no_calendario(self) -> None:
        codigo_antigo = self._agendar_via_motor("26/12 10:00")
        mapeado_antes = self.repo.obter_evento_calendario(codigo_antigo)
        self.assertIsNotNone(mapeado_antes)
        cal_id, ev_id_original = mapeado_antes

        # Remarca via MotorConversa para 26/12 15:00
        self.motor.processar_mensagem(TELEFONE_CLIENTE, "remarcar", agora=AGORA_REF)
        self.motor.processar_mensagem(TELEFONE_CLIENTE, "1", agora=AGORA_REF)
        self.motor.processar_mensagem(TELEFONE_CLIENTE, "26/12 15:00", agora=AGORA_REF)
        resp_rem = self.motor.processar_mensagem(TELEFONE_CLIENTE, "1", agora=AGORA_REF)
        self.assertIn("Remarcação confirmada!", resp_rem.texto)

        ags_ativos = self.repo.listar_agendamentos_cliente(TELEFONE_CLIENTE)
        self.assertEqual(len(ags_ativos), 1)
        codigo_novo = ags_ativos[0].codigo
        self.assertNotEqual(codigo_novo, codigo_antigo)

        # Evento foi ATUALIZADO no mesmo event_id, sem duplicar no calendário
        self.assertEqual(len(self.cliente_fake.eventos), 1)
        self.assertEqual(self.cliente_fake.chamadas[-1], ("atualizar", cal_id, ev_id_original))
        self.assertIsNone(self.repo.obter_evento_calendario(codigo_antigo))
        self.assertEqual(self.repo.obter_evento_calendario(codigo_novo), (cal_id, ev_id_original))
        evento_atualizado = self.cliente_fake.eventos[(cal_id, ev_id_original)]
        self.assertIn("2026-12-26T15:00:00", evento_atualizado["start"]["dateTime"])
        self.assertIn(codigo_novo, evento_atualizado["summary"])

    def test_falha_da_api_nao_impede_agendamento_fica_na_outbox_e_retry_sincroniza(self) -> None:
        self.cliente_fake.falhar = True

        # Mesmo com a API do Google falhando, a confirmação no SQLite ocorre normalmente
        codigo = self._agendar_via_motor("26/12 10:00")
        self.assertEqual(len(self.repo.listar_agendamentos(apenas_confirmados=True)), 1)
        self.assertEqual(len(self.cliente_fake.eventos), 0)

        pendentes = self.repo.listar_outbox_calendario(apenas_pendentes=True)
        self.assertEqual(len(pendentes), 1)
        self.assertEqual(pendentes[0].operacao, "criar")
        self.assertEqual(pendentes[0].agendamento_codigo, codigo)
        self.assertEqual(pendentes[0].tentativas, 1)
        self.assertIn("indisponível", pendentes[0].ultimo_erro or "")

        # Quando a API volta, processar_outbox() conclui a sincronização
        self.cliente_fake.falhar = False
        enviados, falhas = self.sincronizador.processar_outbox(agora=AGORA_REF)
        self.assertEqual((enviados, falhas), (1, 0))
        self.assertEqual(self.repo.listar_outbox_calendario(apenas_pendentes=True), [])
        self.assertEqual(len(self.cliente_fake.eventos), 1)
        self.assertIsNotNone(self.repo.obter_evento_calendario(codigo))

    def test_sem_credencial_configurada_espelho_desligado_bot_funciona_igual(self) -> None:
        sinc_desligado = criar_sincronizador_calendario_env(self.config, self.repo, env={})
        self.assertFalse(sinc_desligado.ativo)

        motor = MotorConversa(
            self.config,
            self.repo,
            sincronizador_calendario=sinc_desligado,
        )
        motor.processar_mensagem(TELEFONE_CLIENTE, "menu", agora=AGORA_REF)
        motor.processar_mensagem(TELEFONE_CLIENTE, "1", agora=AGORA_REF)
        motor.processar_mensagem(TELEFONE_CLIENTE, "1", agora=AGORA_REF)
        motor.processar_mensagem(TELEFONE_CLIENTE, "26/12 10:00", agora=AGORA_REF)
        resp = motor.processar_mensagem(TELEFONE_CLIENTE, "1", agora=AGORA_REF)
        self.assertIn("Agendamento confirmado!", resp.texto)
        self.assertEqual(len(self.repo.listar_agendamentos(apenas_confirmados=True)), 1)
        self.assertEqual(self.repo.listar_outbox_calendario(apenas_pendentes=False), [])

    def test_carregar_credencial_google_env_json_e_arquivo(self) -> None:
        self.assertIsNone(carregar_credencial_google_env({}))

        dados_fake = {
            "client_email": "bot-teste@projeto-ficticio.iam.gserviceaccount.com",
            "private_key": "-----BEGIN PRIVATE KEY-----\nFICTICIO\n-----END PRIVATE KEY-----\n",
        }
        cred_json = carregar_credencial_google_env(
            {"GOOGLE_SERVICE_ACCOUNT_JSON": json.dumps(dados_fake)}
        )
        self.assertIsNotNone(cred_json)
        self.assertEqual(cred_json.client_email, dados_fake["client_email"])

        with tempfile.TemporaryDirectory() as tmpdir:
            caminho = Path(tmpdir) / "sa.json"
            caminho.write_text(json.dumps(dados_fake), encoding="utf-8")
            cred_arq = carregar_credencial_google_env(
                {"GOOGLE_APPLICATION_CREDENTIALS": str(caminho)}
            )
            self.assertIsNotNone(cred_arq)
            self.assertEqual(cred_arq.client_email, dados_fake["client_email"])


if __name__ == "__main__":
    unittest.main()
