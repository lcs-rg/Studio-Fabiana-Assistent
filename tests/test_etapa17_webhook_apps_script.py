"""Testes da Etapa 17 — espelho imediato via webhook Google Apps Script."""

from __future__ import annotations

import json
import unittest
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx

from salao_bot.calendario import (
    EspelhoWebhookAppsScript,
    EventoAgenda,
    GoogleCalendarError,
    SincronizadorCalendario,
    criar_sincronizador_calendario_env,
)
from salao_bot.config import carregar_config_salao
from salao_bot.conversa import MotorConversa
from salao_bot.repositorio import RepositorioSQLite

RAIZ = Path(__file__).resolve().parent.parent
SALAO_YAML = RAIZ / "salao.yaml"
AGORA_REF = datetime(2026, 12, 26, 8, 0)
WEBHOOK_URL_TESTE = "https://script.google.com/macros/s/FAKE_DEPLOYMENT_ID/exec"
WEBHOOK_SECRET_TESTE = "segredo-super-confidencial-17"


class Etapa17WebhookAppsScriptTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = carregar_config_salao(SALAO_YAML)
        self.repo = RepositorioSQLite(":memory:")

    def tearDown(self) -> None:
        self.repo.fechar()

    def test_payload_e_header_corretos_para_criar_atualizar_e_remover(self) -> None:
        chamadas: list[tuple[dict[str, str], dict[str, Any]]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            self.assertEqual(str(request.url), WEBHOOK_URL_TESTE)
            self.assertEqual(request.method, "POST")
            body = json.loads(request.content.decode("utf-8"))
            chamadas.append((dict(request.headers), body))
            return httpx.Response(200, json={"ok": True, "event_id": body.get("codigo")})

        client = httpx.Client(transport=httpx.MockTransport(handler))
        try:
            espelho = EspelhoWebhookAppsScript(
                WEBHOOK_URL_TESTE,
                WEBHOOK_SECRET_TESTE,
                http_client=client,
            )
            ev = EventoAgenda(
                agendamento_codigo="ABC123",
                calendar_id="lucasrochag9@gmail.com",
                titulo="Corte feminino — [ABC123]",
                descricao="Cliente: ••••7766",
                inicio=datetime(2026, 12, 26, 10, 0),
                fim=datetime(2026, 12, 26, 11, 0),
                fuso_horario="America/Fortaleza",
                profissional_id="prof_a",
            )

            ev_id = espelho.criar_evento(ev)
            self.assertEqual(ev_id, "ABC123")

            ev_remarcado = ev.model_copy(
                update={
                    "agendamento_codigo": "DEF456",
                    "codigo_substituido": "ABC123",
                    "inicio": datetime(2026, 12, 26, 14, 0),
                    "fim": datetime(2026, 12, 26, 15, 0),
                }
            )
            espelho.atualizar_evento("lucasrochag9@gmail.com", "ABC123", ev_remarcado)
            espelho.remover_evento("lucasrochag9@gmail.com", "DEF456")

            self.assertEqual(len(chamadas), 3)

            # 1) criar
            headers_1, body_1 = chamadas[0]
            self.assertEqual(headers_1.get("x-webhook-secret"), WEBHOOK_SECRET_TESTE)
            self.assertEqual(body_1["acao"], "criar")
            self.assertEqual(body_1["codigo"], "ABC123")
            self.assertEqual(body_1["titulo"], "Corte feminino — [ABC123]")
            self.assertEqual(body_1["descricao"], "Cliente: ••••7766")
            self.assertEqual(body_1["inicio_iso"], "2026-12-26T10:00:00-03:00")
            self.assertEqual(body_1["fim_iso"], "2026-12-26T11:00:00-03:00")
            self.assertEqual(body_1["fuso_horario"], "America/Fortaleza")
            self.assertEqual(body_1["calendar_id"], "lucasrochag9@gmail.com")

            # 2) atualizar
            headers_2, body_2 = chamadas[1]
            self.assertEqual(headers_2.get("x-webhook-secret"), WEBHOOK_SECRET_TESTE)
            self.assertEqual(body_2["acao"], "atualizar")
            self.assertEqual(body_2["codigo"], "ABC123")
            self.assertEqual(body_2["novo_codigo"], "DEF456")

            # 3) remover
            headers_3, body_3 = chamadas[2]
            self.assertEqual(headers_3.get("x-webhook-secret"), WEBHOOK_SECRET_TESTE)
            self.assertEqual(body_3["acao"], "remover")
            self.assertEqual(body_3["codigo"], "DEF456")
            self.assertEqual(body_3["calendar_id"], "lucasrochag9@gmail.com")
        finally:
            client.close()

    def test_segredo_nao_aparece_em_erro_http_ou_rede(self) -> None:
        # 1) Erro HTTP 500 cujo corpo ecoa o segredo
        def handler_500(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(500, text=f"Erro interno com {WEBHOOK_SECRET_TESTE}")

        client_500 = httpx.Client(transport=httpx.MockTransport(handler_500))
        try:
            espelho = EspelhoWebhookAppsScript(
                WEBHOOK_URL_TESTE,
                WEBHOOK_SECRET_TESTE,
                http_client=client_500,
            )
            with self.assertRaises(GoogleCalendarError) as ctx:
                espelho.remover_evento("lucasrochag9@gmail.com", "XYZ999")
            self.assertNotIn(WEBHOOK_SECRET_TESTE, str(ctx.exception))
            self.assertIn("[REDACTED]", str(ctx.exception))
        finally:
            client_500.close()

        # 2) Erro de rede cujo texto menciona o segredo
        def handler_rede(_request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError(f"falha com {WEBHOOK_SECRET_TESTE}")

        client_rede = httpx.Client(transport=httpx.MockTransport(handler_rede))
        try:
            espelho_rede = EspelhoWebhookAppsScript(
                WEBHOOK_URL_TESTE,
                WEBHOOK_SECRET_TESTE,
                http_client=client_rede,
            )
            with self.assertRaises(GoogleCalendarError) as ctx_rede:
                espelho_rede.remover_evento("lucasrochag9@gmail.com", "XYZ999")
            self.assertNotIn(WEBHOOK_SECRET_TESTE, str(ctx_rede.exception))
            self.assertIn("[REDACTED]", str(ctx_rede.exception))
        finally:
            client_rede.close()

    def test_fabrica_escolhe_webhook_quando_env_presente_e_ignora_quando_ausente(self) -> None:
        sinc_vazio = criar_sincronizador_calendario_env(self.config, self.repo, env={})
        self.assertFalse(sinc_vazio.ativo)
        self.assertIsNone(sinc_vazio.espelho)

        # Só URL sem segredo -> continua desligado
        sinc_incompleto = criar_sincronizador_calendario_env(
            self.config,
            self.repo,
            env={"CALENDAR_WEBHOOK_URL": WEBHOOK_URL_TESTE},
        )
        self.assertFalse(sinc_incompleto.ativo)

        # Com ambos presentes -> prioriza EspelhoWebhookAppsScript mesmo com outras envs
        sinc_wh = criar_sincronizador_calendario_env(
            self.config,
            self.repo,
            env={
                "CALENDAR_WEBHOOK_URL": WEBHOOK_URL_TESTE,
                "CALENDAR_WEBHOOK_SECRET": WEBHOOK_SECRET_TESTE,
                "GOOGLE_SERVICE_ACCOUNT_JSON": '{"client_email":"x","private_key":"y"}',
            },
        )
        self.assertTrue(sinc_wh.ativo)
        self.assertIsInstance(sinc_wh.espelho, EspelhoWebhookAppsScript)

    def test_confirmacao_segue_mesmo_se_webhook_falhar_e_fica_na_outbox(self) -> None:
        def handler_falha(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(503, text=f"Indisponível {WEBHOOK_SECRET_TESTE}")

        client = httpx.Client(transport=httpx.MockTransport(handler_falha))
        try:
            sinc = criar_sincronizador_calendario_env(
                self.config,
                self.repo,
                env={
                    "CALENDAR_WEBHOOK_URL": WEBHOOK_URL_TESTE,
                    "CALENDAR_WEBHOOK_SECRET": WEBHOOK_SECRET_TESTE,
                },
                http_client_webhook=client,
            )
            motor = MotorConversa(self.config, self.repo, sincronizador_calendario=sinc)

            telefone = "5585988883322"
            motor.processar_mensagem(telefone, "menu", agora=AGORA_REF)
            motor.processar_mensagem(telefone, "1", agora=AGORA_REF)  # Corte feminino
            motor.processar_mensagem(telefone, "1", agora=AGORA_REF)  # prof_a
            motor.processar_mensagem(telefone, "26/12 10:00", agora=AGORA_REF)
            resp = motor.processar_mensagem(telefone, "1", agora=AGORA_REF)

            # Confirmação não é bloqueada
            self.assertIn("Agendamento confirmado!", resp.texto)
            self.assertEqual(len(self.repo.listar_agendamentos(apenas_confirmados=True)), 1)

            # Item permanece pendente na outbox para retry posterior e sem vazar segredo
            pendentes = self.repo.listar_outbox_calendario(apenas_pendentes=True)
            self.assertEqual(len(pendentes), 1)
            self.assertEqual(pendentes[0].operacao, "criar")
            self.assertEqual(pendentes[0].tentativas, 1)
            self.assertNotIn(WEBHOOK_SECRET_TESTE, pendentes[0].ultimo_erro or "")
        finally:
            client.close()


if __name__ == "__main__":
    unittest.main()
