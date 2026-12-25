"""Testes automatizados da Etapa 8: adapter Vonage Messages Sandbox (sem rede real)."""

from __future__ import annotations

import base64
import json
import os
import unittest
from datetime import datetime
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from salao_bot.config import carregar_config_salao
from salao_bot.repositorio import RepositorioSQLite
from salao_bot.servidor import criar_app_servidor
from salao_bot.vonage_sandbox import (
    VONAGE_SANDBOX_URL,
    ClienteVonageSandbox,
    ClienteVonageSandboxHTTP,
    ConfigVonageError,
    ConfigVonageSandbox,
    NotificadorVonageSandbox,
    VonageEnvioError,
    obter_config_vonage_env,
)

RAIZ = Path(__file__).resolve().parent.parent
SALAO_YAML = RAIZ / "salao.yaml"

AGORA_REF = datetime(2026, 12, 25, 9, 0)
TELEFONE_CLIENTE = "5585900000501"
TELEFONE_RECEPCAO = "5585900009999"
PANEL_TOKEN_TESTE = "panel-token-teste-etapa8"


class _ClienteVonageFake(ClienteVonageSandbox):
    def __init__(self, *, falhar: bool = False) -> None:
        self.falhar = falhar
        self.enviados: list[dict[str, str]] = []

    def enviar_texto(self, destinatario: str, texto: str) -> dict[str, Any]:
        if self.falhar:
            raise VonageEnvioError("Rate limit sandbox atingido", http_status=429)
        self.enviados.append({"to": destinatario, "text": texto})
        return {"message_uuid": f"vonage-out-{len(self.enviados)}"}


def _payload_vonage_inbound(
    *,
    remetente: str,
    texto: str,
    message_uuid: str,
    canal: str = "whatsapp",
    message_type: str = "text",
) -> dict[str, Any]:
    return {
        "from": remetente,
        "to": "14157386102",
        "channel": canal,
        "message_type": message_type,
        "text": texto,
        "message_uuid": message_uuid,
        "timestamp": "2026-12-25T12:00:00Z",
    }


class Etapa8VonageSandboxTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = carregar_config_salao(SALAO_YAML)
        self.repo = RepositorioSQLite(":memory:")
        self.cliente_fake = _ClienteVonageFake()
        self.app = criar_app_servidor(
            config=self.config,
            repositorio=self.repo,
            panel_token=PANEL_TOKEN_TESTE,
            canal_whatsapp="vonage_sandbox",
            cliente_vonage=self.cliente_fake,
            relogio=lambda: AGORA_REF,
        )
        self.http = TestClient(self.app)

    def tearDown(self) -> None:
        self.repo.fechar()

    def test_servidor_sobe_em_modo_vonage_sandbox_sem_segredos_da_meta(self) -> None:
        env_sem_meta = {
            "CANAL_WHATSAPP": "vonage_sandbox",
            "VONAGE_API_KEY": "key-teste-etapa8",
            "VONAGE_API_SECRET": "secret-teste-etapa8",
            "PANEL_TOKEN": PANEL_TOKEN_TESTE,
        }
        with patch.dict(os.environ, env_sem_meta, clear=True):
            repo_local = RepositorioSQLite(":memory:")
            try:
                app = criar_app_servidor(
                    config=self.config,
                    repositorio=repo_local,
                )
                self.assertEqual(app.state.canal_whatsapp, "vonage_sandbox")
                client = TestClient(app)
                self.assertEqual(client.get("/healthz").status_code, 200)
                self.assertEqual(
                    client.get("/painel", params={"token": PANEL_TOKEN_TESTE}).status_code,
                    200,
                )
            finally:
                repo_local.fechar()

    def test_webhook_vonage_ignora_canal_ou_tipo_nao_suportado(self) -> None:
        r_sms = self.http.post(
            "/webhook/vonage",
            json=_payload_vonage_inbound(
                remetente=TELEFONE_CLIENTE,
                texto="oi",
                message_uuid="v-sms-1",
                canal="sms",
                message_type="text",
            ),
        )
        self.assertEqual(r_sms.status_code, 200)
        self.assertEqual(r_sms.json()["status"], "ignored")

        r_img = self.http.post(
            "/webhook/vonage",
            json=_payload_vonage_inbound(
                remetente=TELEFONE_CLIENTE,
                texto="",
                message_uuid="v-img-1",
                canal="whatsapp",
                message_type="image",
            ),
        )
        self.assertEqual(r_img.status_code, 200)
        self.assertEqual(r_img.json()["status"], "ignored")
        self.assertEqual(self.cliente_fake.enviados, [])

    def test_webhook_vonage_fluxo_completo_idempotencia_e_notificacao_recepcao(self) -> None:
        env_recep = {"RECEPTIONIST_WHATSAPP": TELEFONE_RECEPCAO}
        with patch.dict(os.environ, env_recep, clear=False):
            repo_rec = RepositorioSQLite(":memory:")
            cli_rec = _ClienteVonageFake()
            app_rec = criar_app_servidor(
                config=self.config,
                repositorio=repo_rec,
                panel_token=PANEL_TOKEN_TESTE,
                canal_whatsapp="vonage_sandbox",
                cliente_vonage=cli_rec,
                relogio=lambda: AGORA_REF,
            )
            http_rec = TestClient(app_rec)
            try:
                turnos = [
                    ("v-msg-1", "menu"),
                    ("v-msg-2", "1"),            # Corte feminino
                    ("v-msg-3", "1"),            # Profissional A
                    ("v-msg-4", "26/12 10:00"),  # Sábado 26/12 às 10:00
                    ("v-msg-5", "1"),            # Confirmar
                ]
                for msg_id, texto in turnos:
                    resp = http_rec.post(
                        "/webhook/vonage",
                        json=_payload_vonage_inbound(
                            remetente=TELEFONE_CLIENTE,
                            texto=texto,
                            message_uuid=msg_id,
                        ),
                    )
                    self.assertEqual(resp.status_code, 200)
                    self.assertEqual(resp.json(), {"status": "ok", "processadas": 1, "duplicadas": 0})

                # Reentrega do mesmo message_uuid não duplica reserva nem notificação
                total_antes = len(cli_rec.enviados)
                resp_dup = http_rec.post(
                    "/webhook/vonage",
                    json=_payload_vonage_inbound(
                        remetente=TELEFONE_CLIENTE,
                        texto="1",
                        message_uuid="v-msg-5",
                    ),
                )
                self.assertEqual(resp_dup.status_code, 200)
                self.assertEqual(resp_dup.json(), {"status": "ok", "processadas": 0, "duplicadas": 1})
                self.assertEqual(len(cli_rec.enviados), total_antes)

                self.assertEqual(len(repo_rec.listar_agendamentos(apenas_confirmados=True)), 1)
                self.assertEqual(len(repo_rec.listar_notificacoes()), 1)

                envios_recepcao = [e for e in cli_rec.enviados if e["to"] == TELEFONE_RECEPCAO]
                self.assertEqual(len(envios_recepcao), 1)
                self.assertIn("NOVO AGENDAMENTO", envios_recepcao[0]["text"])
            finally:
                repo_rec.fechar()

    def test_notificador_vonage_falha_nao_bloqueia_resposta_ao_cliente(self) -> None:
        cli_falha = _ClienteVonageFake(falhar=True)
        notificador = NotificadorVonageSandbox(
            cli_falha,
            TELEFONE_RECEPCAO,
            ignorar_erro_envio=True,
        )
        repo_local = RepositorioSQLite(":memory:")
        try:
            _, notif = repo_local.reservar_com_trava(
                config=self.config,
                telefone=TELEFONE_CLIENTE,
                servico_id="corte_feminino",
                profissional_id="prof_a",
                inicio=datetime(2026, 12, 26, 10, 0),
                duracao_minutos=60,
                agora=AGORA_REF,
                montar_mensagem_notificacao=lambda cod: f"[NOVO AGENDAMENTO] {cod}",
            )
            # Não levanta exceção mesmo com erro 429 do sandbox
            notificador.notificar(notif)
        finally:
            repo_local.fechar()

    def test_webhook_vonage_status_registra_e_retorna_200(self) -> None:
        resp = self.http.post(
            "/webhook/vonage/status",
            json={"message_uuid": "v-st-1", "status": "delivered"},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"status": "ok"})

    def test_cliente_vonage_http_mock_transport_basic_auth_e_sanitizacao(self) -> None:
        api_key = "KEY_VONAGE_SECRETA"
        api_secret = "SECRET_VONAGE_SECRETA"
        capturado: dict[str, Any] = {}

        def handler_ok(request: httpx.Request) -> httpx.Response:
            capturado["url"] = str(request.url)
            capturado["auth"] = request.headers.get("Authorization")
            capturado["body"] = json.loads(request.content.decode("utf-8"))
            return httpx.Response(202, json={"message_uuid": "vonage-mock-1"})

        cfg = ConfigVonageSandbox(api_key=api_key, api_secret=api_secret)
        with httpx.Client(transport=httpx.MockTransport(handler_ok)) as http_client:
            cliente = ClienteVonageSandboxHTTP(cfg, http_client=http_client)
            res = cliente.enviar_texto(TELEFONE_CLIENTE, "Olá do sandbox!")

        self.assertEqual(res["message_uuid"], "vonage-mock-1")
        self.assertEqual(capturado["url"], VONAGE_SANDBOX_URL)
        esperado_b64 = base64.b64encode(f"{api_key}:{api_secret}".encode("utf-8")).decode("ascii")
        self.assertEqual(capturado["auth"], f"Basic {esperado_b64}")
        self.assertEqual(
            capturado["body"],
            {
                "from": "14157386102",
                "to": TELEFONE_CLIENTE,
                "channel": "whatsapp",
                "message_type": "text",
                "text": "Olá do sandbox!",
            },
        )

        def handler_erro(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(401, text=f"Invalid credentials {api_key} {api_secret}")

        with httpx.Client(transport=httpx.MockTransport(handler_erro)) as http_err:
            cliente_err = ClienteVonageSandboxHTTP(cfg, http_client=http_err)
            with self.assertRaises(VonageEnvioError) as ctx:
                cliente_err.enviar_texto(TELEFONE_CLIENTE, "Oi")

        msg_erro = str(ctx.exception)
        self.assertIn("401", msg_erro)
        self.assertNotIn(api_key, msg_erro)
        self.assertNotIn(api_secret, msg_erro)
        self.assertIn("[REDACTED]", msg_erro)

    def test_obter_config_vonage_env_rejeita_ausente_e_placeholder(self) -> None:
        with self.assertRaises(ConfigVonageError):
            obter_config_vonage_env({})

        with self.assertRaises(ConfigVonageError):
            obter_config_vonage_env(
                {
                    "VONAGE_API_KEY": "vonage_api_key_ficticio_trocar",
                    "VONAGE_API_SECRET": "segredo-ok",
                }
            )

        cfg = obter_config_vonage_env(
            {
                "VONAGE_API_KEY": "k-ok",
                "VONAGE_API_SECRET": "s-ok",
            }
        )
        self.assertEqual(cfg.sandbox_number, "14157386102")


if __name__ == "__main__":
    unittest.main()
