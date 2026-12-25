"""Testes automatizados da Etapa 6: servidor único FastAPI (webhook + painel + /healthz)."""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from salao_bot.config import carregar_config_salao
from salao_bot.notificacao import NotificadorLogPainel
from salao_bot.repositorio import RepositorioSQLite
from salao_bot.servidor import criar_app_servidor
from salao_bot.whatsapp import ClienteWhatsApp, calcular_assinatura_meta

RAIZ = Path(__file__).resolve().parent.parent
SALAO_YAML = RAIZ / "salao.yaml"

PANEL_TOKEN_TESTE = "panel-token-teste-etapa6"
VERIFY_TOKEN_TESTE = "verify-token-teste-etapa6"
APP_SECRET_TESTE = "app-secret-teste-etapa6"
AGORA_REF = datetime(2026, 12, 25, 9, 0)


class _ClienteWhatsAppFake(ClienteWhatsApp):
    def __init__(self) -> None:
        self.enviados: list[dict[str, Any]] = []

    def enviar_payload(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.enviados.append(payload)
        return {"messages": [{"id": f"wamid.SRV_{len(self.enviados)}"}]}


def _payload_texto(telefone: str, message_id: str, texto: str) -> dict[str, Any]:
    return {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "WABA_SRV",
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "messaging_product": "whatsapp",
                            "messages": [
                                {
                                    "from": telefone,
                                    "id": message_id,
                                    "timestamp": "1766664000",
                                    "type": "text",
                                    "text": {"body": texto},
                                }
                            ],
                        },
                    }
                ],
            }
        ],
    }


class Etapa6ServidorUnicoTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = carregar_config_salao(SALAO_YAML)
        self.repo = RepositorioSQLite(":memory:")
        self.cliente_fake = _ClienteWhatsAppFake()
        self.app = criar_app_servidor(
            config=self.config,
            repositorio=self.repo,
            panel_token=PANEL_TOKEN_TESTE,
            cliente_whatsapp=self.cliente_fake,
            notificador=NotificadorLogPainel(),
            verify_token=VERIFY_TOKEN_TESTE,
            app_secret=APP_SECRET_TESTE,
            relogio=lambda: AGORA_REF,
        )
        self.http = TestClient(self.app)

    def tearDown(self) -> None:
        self.repo.fechar()

    def test_healthz_responde_ok_com_fuso_america_fortaleza(self) -> None:
        resp = self.http.get("/healthz")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(
            resp.json(),
            {"status": "ok", "fuso_horario": "America/Fortaleza", "banco": "sqlite"},
        )

    def test_painel_sem_token_ou_token_invalido_retorna_401_e_com_token_200(self) -> None:
        resp_sem_token = self.http.get("/painel")
        self.assertEqual(resp_sem_token.status_code, 401)

        resp_invalido = self.http.get("/painel", params={"token": "token-errado"})
        self.assertEqual(resp_invalido.status_code, 401)

        resp_ok = self.http.get(
            "/painel",
            params={"token": PANEL_TOKEN_TESTE, "data": "2026-12-26"},
        )
        self.assertEqual(resp_ok.status_code, 200)
        self.assertIn("America/Fortaleza", resp_ok.text)

    def test_webhook_get_verificacao_funciona_no_app_montado(self) -> None:
        resp_ok = self.http.get(
            "/webhook",
            params={
                "hub.mode": "subscribe",
                "hub.verify_token": VERIFY_TOKEN_TESTE,
                "hub.challenge": "desafio-etapa6",
            },
        )
        self.assertEqual(resp_ok.status_code, 200)
        self.assertEqual(resp_ok.text, "desafio-etapa6")

        resp_invalido = self.http.get(
            "/webhook",
            params={
                "hub.mode": "subscribe",
                "hub.verify_token": "token-errado",
                "hub.challenge": "desafio-etapa6",
            },
        )
        self.assertEqual(resp_invalido.status_code, 403)

    def test_webhook_e_painel_compartilham_mesmo_banco_sqlite(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "dados" / "salao_bot.db"
            cliente_fake = _ClienteWhatsAppFake()
            app = criar_app_servidor(
                caminho_config=SALAO_YAML,
                caminho_banco=db_path,
                panel_token=PANEL_TOKEN_TESTE,
                cliente_whatsapp=cliente_fake,
                notificador=NotificadorLogPainel(),
                verify_token=VERIFY_TOKEN_TESTE,
                app_secret=APP_SECRET_TESTE,
                relogio=lambda: AGORA_REF,
            )
            try:
                http = TestClient(app)
                telefone = "5585900000301"
                turnos = [
                    ("wamid.S1", "menu"),
                    ("wamid.S2", "1"),            # Corte feminino
                    ("wamid.S3", "1"),            # Profissional A
                    ("wamid.S4", "26/12 10:00"),  # Sábado 26/12 às 10:00
                    ("wamid.S5", "1"),            # Confirmar
                ]
                for msg_id, texto in turnos:
                    raw = json.dumps(
                        _payload_texto(telefone, msg_id, texto),
                        separators=(",", ":"),
                    ).encode("utf-8")
                    resp = http.post(
                        "/webhook",
                        content=raw,
                        headers={
                            "Content-Type": "application/json",
                            "X-Hub-Signature-256": calcular_assinatura_meta(raw, APP_SECRET_TESTE),
                        },
                    )
                    self.assertEqual(resp.status_code, 200)

                ags = app.state.repo.listar_agendamentos_cliente(telefone)
                self.assertEqual(len(ags), 1)

                resp_painel = http.get(
                    "/painel",
                    params={"token": PANEL_TOKEN_TESTE, "data": "2026-12-26"},
                )
                self.assertEqual(resp_painel.status_code, 200)
                self.assertIn(ags[0].codigo, resp_painel.text)
                self.assertIn(telefone, resp_painel.text)
            finally:
                app.state.repo.fechar()

    def test_dockerfile_e_dockerignore_configurados_para_deploy_seguro(self) -> None:
        dockerfile = (RAIZ / "Dockerfile").read_text(encoding="utf-8")
        dockerignore = (RAIZ / ".dockerignore").read_text(encoding="utf-8")

        self.assertIn("python:3.12-slim", dockerfile)
        self.assertIn("USER appuser", dockerfile)
        self.assertIn('VOLUME ["/data"]', dockerfile)
        self.assertIn("DATABASE_PATH=/data/salao_bot.db", dockerfile)
        self.assertIn("scripts/rodar_servidor.py", dockerfile)
        self.assertIn(".env", dockerignore)
        self.assertIn("*.db", dockerignore)


if __name__ == "__main__":
    unittest.main()
