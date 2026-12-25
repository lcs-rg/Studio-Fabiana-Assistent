"""Testes automatizados da Etapa 4: adapter WhatsApp Cloud API (sem rede real).

Todos os testes usam payloads falsos no formato oficial da Meta, cliente mockável
(`_ClienteWhatsAppFake`) ou `httpx.MockTransport` — nenhuma requisição real é feita.
"""

from __future__ import annotations

import json
import unittest
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient

from salao_bot.config import carregar_config_salao
from salao_bot.conversa import OpcaoResposta, RespostaBot
from salao_bot.notificacao import NotificadorLogPainel
from salao_bot.repositorio import RepositorioSQLite
from salao_bot.whatsapp import (
    ClienteWhatsApp,
    ClienteWhatsAppCloudAPI,
    ConfigClienteWhatsApp,
    ConfigWhatsAppError,
    NotificadorComposto,
    NotificadorWhatsApp,
    WhatsAppEnvioError,
    calcular_assinatura_meta,
    criar_app_whatsapp,
    montar_payload_whatsapp,
    obter_config_cliente_whatsapp_env,
    obter_config_webhook_env,
    obter_numero_recepcionista_env,
)

RAIZ = Path(__file__).resolve().parent.parent
SALAO_YAML = RAIZ / "salao.yaml"

# Sexta 18/12/2026 às 08:00 — sábado 19/12/2026 tem todas as 3 profissionais ativas
AGORA_REF = datetime(2026, 12, 18, 8, 0)

VERIFY_TOKEN_TESTE = "verify-token-teste-etapa4"
APP_SECRET_TESTE = "app-secret-teste-etapa4"
TELEFONE_CLIENTE = "5585900000101"
TELEFONE_RECEPCAO = "5585900009999"


class _ClienteWhatsAppFake(ClienteWhatsApp):
    """Cliente fake em memória que grava todos os payloads enviados sem tocar na rede."""

    def __init__(self) -> None:
        self.enviados: list[dict[str, Any]] = []

    def enviar_payload(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.enviados.append(payload)
        return {"messages": [{"id": f"wamid.OUT_{len(self.enviados)}"}]}


def _payload_meta_texto(
    *,
    telefone: str,
    message_id: str,
    texto: str,
) -> dict[str, Any]:
    return {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "WABA_TESTE",
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {
                                "display_phone_number": "15550000000",
                                "phone_number_id": "100000000001",
                            },
                            "messages": [
                                {
                                    "from": telefone,
                                    "id": message_id,
                                    "timestamp": "1766055600",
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


def _payload_meta_interativo(
    *,
    telefone: str,
    message_id: str,
    subtipo: str,
    reply_id: str,
    reply_title: str,
) -> dict[str, Any]:
    return {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "WABA_TESTE",
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {
                                "display_phone_number": "15550000000",
                                "phone_number_id": "100000000001",
                            },
                            "messages": [
                                {
                                    "from": telefone,
                                    "id": message_id,
                                    "timestamp": "1766055601",
                                    "type": "interactive",
                                    "interactive": {
                                        "type": subtipo,
                                        subtipo: {
                                            "id": reply_id,
                                            "title": reply_title,
                                        },
                                    },
                                }
                            ],
                        },
                    }
                ],
            }
        ],
    }


def _payload_meta_status() -> dict[str, Any]:
    return {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "WABA_TESTE",
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "messaging_product": "whatsapp",
                            "statuses": [
                                {
                                    "id": "wamid.STATUS_1",
                                    "status": "delivered",
                                    "timestamp": "1766055602",
                                    "recipient_id": TELEFONE_CLIENTE,
                                }
                            ],
                        },
                    }
                ],
            }
        ],
    }


class Etapa4WhatsAppAdapterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = carregar_config_salao(SALAO_YAML)
        self.repo = RepositorioSQLite(":memory:")
        self.cliente_fake = _ClienteWhatsAppFake()
        self.notificador_log = NotificadorLogPainel()
        self.notificador_whatsapp = NotificadorWhatsApp(
            self.cliente_fake,
            numero_recepcionista=TELEFONE_RECEPCAO,
        )
        self.app = criar_app_whatsapp(
            config=self.config,
            repo=self.repo,
            cliente_whatsapp=self.cliente_fake,
            notificador=NotificadorComposto(self.notificador_log, self.notificador_whatsapp),
            verify_token=VERIFY_TOKEN_TESTE,
            app_secret=APP_SECRET_TESTE,
            relogio=lambda: AGORA_REF,
        )
        self.http = TestClient(self.app)

    def tearDown(self) -> None:
        self.repo.fechar()

    def _post_assinado(self, payload: dict[str, Any]):
        raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        assinatura = calcular_assinatura_meta(raw, APP_SECRET_TESTE)
        return self.http.post(
            "/webhook",
            content=raw,
            headers={
                "Content-Type": "application/json",
                "X-Hub-Signature-256": assinatura,
            },
        )

    def test_webhook_get_verificacao_valida_e_invalida(self) -> None:
        resp_ok = self.http.get(
            "/webhook",
            params={
                "hub.mode": "subscribe",
                "hub.verify_token": VERIFY_TOKEN_TESTE,
                "hub.challenge": "987654321",
            },
        )
        self.assertEqual(resp_ok.status_code, 200)
        self.assertEqual(resp_ok.text, "987654321")

        resp_token_errado = self.http.get(
            "/webhook",
            params={
                "hub.mode": "subscribe",
                "hub.verify_token": "token-errado",
                "hub.challenge": "987654321",
            },
        )
        self.assertEqual(resp_token_errado.status_code, 403)

        resp_mode_errado = self.http.get(
            "/webhook",
            params={
                "hub.mode": "unsubscribe",
                "hub.verify_token": VERIFY_TOKEN_TESTE,
                "hub.challenge": "987654321",
            },
        )
        self.assertEqual(resp_mode_errado.status_code, 403)

    def test_webhook_post_rejeita_assinatura_ausente_ou_invalida(self) -> None:
        payload = _payload_meta_texto(
            telefone=TELEFONE_CLIENTE,
            message_id="wamid.UNAUTH_1",
            texto="oi",
        )
        raw = json.dumps(payload).encode("utf-8")

        resp_sem_header = self.http.post(
            "/webhook",
            content=raw,
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(resp_sem_header.status_code, 401)

        resp_invalida = self.http.post(
            "/webhook",
            content=raw,
            headers={
                "Content-Type": "application/json",
                "X-Hub-Signature-256": "sha256=assinatura_falsa",
            },
        )
        self.assertEqual(resp_invalida.status_code, 401)
        self.assertEqual(self.cliente_fake.enviados, [])

    def test_webhook_post_ignora_eventos_de_status(self) -> None:
        resp = self._post_assinado(_payload_meta_status())
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"status": "ok", "processadas": 0, "duplicadas": 0})
        self.assertEqual(self.cliente_fake.enviados, [])

    def test_fluxo_interativo_conflito_com_dois_botoes_e_notificacao_whatsapp(self) -> None:
        # Ocupa Profissional A em 19/12/2026 10:00 para provocar conflito real
        self.repo.reservar_com_trava(
            config=self.config,
            telefone="5585900000222",
            servico_id="corte_feminino",
            profissional_id="prof_a",
            inicio=datetime(2026, 12, 19, 10, 0),
            duracao_minutos=60,
            agora=AGORA_REF,
            montar_mensagem_notificacao=lambda cod: f"[SEED] {cod}",
        )

        # 1. Cliente envia "oi" -> recebe lista interativa de serviços (6 serviços)
        r1 = self._post_assinado(
            _payload_meta_texto(
                telefone=TELEFONE_CLIENTE,
                message_id="wamid.F1",
                texto="menu",
            )
        )
        self.assertEqual(r1.status_code, 200)
        msg_servicos = self.cliente_fake.enviados[-1]
        self.assertEqual(msg_servicos["type"], "interactive")
        self.assertEqual(msg_servicos["interactive"]["type"], "list")
        rows_servicos = msg_servicos["interactive"]["action"]["sections"][0]["rows"]
        self.assertEqual(len(rows_servicos), 10)
        self.assertTrue(all(len(row["title"]) <= 24 for row in rows_servicos))

        # 2. Cliente escolhe serviço via list_reply -> recebe botões de profissionais (2 opções)
        id_servico_1 = rows_servicos[0]["id"]
        r2 = self._post_assinado(
            _payload_meta_interativo(
                telefone=TELEFONE_CLIENTE,
                message_id="wamid.F2",
                subtipo="list_reply",
                reply_id=id_servico_1,
                reply_title=rows_servicos[0]["title"],
            )
        )
        self.assertEqual(r2.status_code, 200)
        msg_profs = self.cliente_fake.enviados[-1]
        self.assertEqual(msg_profs["type"], "interactive")
        self.assertEqual(msg_profs["interactive"]["type"], "button")
        botoes_profs = msg_profs["interactive"]["action"]["buttons"]
        self.assertEqual(len(botoes_profs), 2)
        self.assertTrue(all(len(b["reply"]["title"]) <= 20 for b in botoes_profs))

        # 3. Cliente clica no botão da Profissional A -> pede dia/horário
        r3 = self._post_assinado(
            _payload_meta_interativo(
                telefone=TELEFONE_CLIENTE,
                message_id="wamid.F3",
                subtipo="button_reply",
                reply_id=botoes_profs[0]["reply"]["id"],
                reply_title=botoes_profs[0]["reply"]["title"],
            )
        )
        self.assertEqual(r3.status_code, 200)

        # 4. Cliente informa horário ocupado (19/12 10:00) -> conflito com EXATAMENTE 2 botões
        r4 = self._post_assinado(
            _payload_meta_texto(
                telefone=TELEFONE_CLIENTE,
                message_id="wamid.F4",
                texto="19/12 10:00",
            )
        )
        self.assertEqual(r4.status_code, 200)
        msg_conflito = self.cliente_fake.enviados[-1]
        self.assertEqual(msg_conflito["type"], "interactive")
        self.assertEqual(msg_conflito["interactive"]["type"], "button")
        botoes_conflito = msg_conflito["interactive"]["action"]["buttons"]
        self.assertEqual(len(botoes_conflito), 2)
        self.assertEqual(botoes_conflito[0]["reply"]["id"], "op:1:horario")
        self.assertEqual(botoes_conflito[1]["reply"]["id"], "op:2:profissional")
        self.assertEqual(botoes_conflito[0]["reply"]["title"], "Priorizar horário")
        self.assertEqual(botoes_conflito[1]["reply"]["title"], "Mesma profissional")
        self.assertTrue(all(len(b["reply"]["title"]) <= 20 for b in botoes_conflito))

        # 5. Cliente clica no botão "Priorizar horário" -> recebe alternativa real (Profissional C)
        r5 = self._post_assinado(
            _payload_meta_interativo(
                telefone=TELEFONE_CLIENTE,
                message_id="wamid.F5",
                subtipo="button_reply",
                reply_id=botoes_conflito[0]["reply"]["id"],
                reply_title=botoes_conflito[0]["reply"]["title"],
            )
        )
        self.assertEqual(r5.status_code, 200)
        msg_alts = self.cliente_fake.enviados[-1]
        self.assertEqual(msg_alts["type"], "interactive")
        self.assertEqual(msg_alts["interactive"]["type"], "button")
        botoes_alt = msg_alts["interactive"]["action"]["buttons"]
        self.assertEqual(len(botoes_alt), 1)
        self.assertIn("prof_c|2026-12-19T10:00:00", botoes_alt[0]["reply"]["id"])

        # 6. Cliente seleciona a alternativa via botão -> estado confirmando (2 botões)
        r6 = self._post_assinado(
            _payload_meta_interativo(
                telefone=TELEFONE_CLIENTE,
                message_id="wamid.F6",
                subtipo="button_reply",
                reply_id=botoes_alt[0]["reply"]["id"],
                reply_title=botoes_alt[0]["reply"]["title"],
            )
        )
        self.assertEqual(r6.status_code, 200)
        msg_conf = self.cliente_fake.enviados[-1]
        botoes_conf = msg_conf["interactive"]["action"]["buttons"]
        self.assertEqual(len(botoes_conf), 2)
        self.assertEqual(botoes_conf[0]["reply"]["title"], "Confirmar")

        # 7. Cliente clica em Confirmar -> grava reserva e notifica recepcionista via WhatsApp
        r7 = self._post_assinado(
            _payload_meta_interativo(
                telefone=TELEFONE_CLIENTE,
                message_id="wamid.F7",
                subtipo="button_reply",
                reply_id=botoes_conf[0]["reply"]["id"],
                reply_title=botoes_conf[0]["reply"]["title"],
            )
        )
        self.assertEqual(r7.status_code, 200)

        # Agendamento criado para Profissional C em 19/12 10:00
        agendamentos_cliente = self.repo.listar_agendamentos_cliente(TELEFONE_CLIENTE)
        self.assertEqual(len(agendamentos_cliente), 1)
        self.assertEqual(agendamentos_cliente[0].profissional_id, "prof_c")

        # Notificação enviada exatamente 1x à recepcionista via WhatsApp (número de env var)
        envios_recepcao = [p for p in self.cliente_fake.enviados if p["to"] == TELEFONE_RECEPCAO]
        self.assertEqual(len(envios_recepcao), 1)
        self.assertEqual(envios_recepcao[0]["type"], "text")
        self.assertIn(agendamentos_cliente[0].codigo, envios_recepcao[0]["text"]["body"])
        self.assertEqual(len(self.notificador_log.enviadas), 1)

        # Resposta final de confirmação enviada à cliente em texto simples
        ultimo_cliente = [p for p in self.cliente_fake.enviados if p["to"] == TELEFONE_CLIENTE][-1]
        self.assertEqual(ultimo_cliente["type"], "text")
        self.assertIn("Agendamento confirmado!", ultimo_cliente["text"]["body"])

    def test_mensagem_duplicada_nao_duplica_reserva_nem_notificacao(self) -> None:
        # Avança até o estado confirmando
        self._post_assinado(
            _payload_meta_texto(telefone=TELEFONE_CLIENTE, message_id="wamid.D1", texto="menu")
        )
        self._post_assinado(
            _payload_meta_texto(telefone=TELEFONE_CLIENTE, message_id="wamid.D2", texto="1")
        )
        self._post_assinado(
            _payload_meta_texto(telefone=TELEFONE_CLIENTE, message_id="wamid.D3", texto="1")
        )
        self._post_assinado(
            _payload_meta_texto(
                telefone=TELEFONE_CLIENTE,
                message_id="wamid.D4",
                texto="19/12 10:00",
            )
        )

        payload_confirmacao = _payload_meta_interativo(
            telefone=TELEFONE_CLIENTE,
            message_id="wamid.CONFIRMA_DUP",
            subtipo="button_reply",
            reply_id="op:1:confirmar",
            reply_title="Confirmar",
        )

        # Primeira entrega
        r_primeira = self._post_assinado(payload_confirmacao)
        self.assertEqual(r_primeira.status_code, 200)
        self.assertEqual(r_primeira.json(), {"status": "ok", "processadas": 1, "duplicadas": 0})
        total_envios_apos_primeira = len(self.cliente_fake.enviados)

        # Segunda entrega idêntica (retry da Meta com mesmo wamid)
        r_segunda = self._post_assinado(payload_confirmacao)
        self.assertEqual(r_segunda.status_code, 200)
        self.assertEqual(r_segunda.json(), {"status": "ok", "processadas": 0, "duplicadas": 1})

        # Nada duplicado: nem reserva, nem notificação, nem novo envio no cliente WhatsApp
        self.assertEqual(len(self.repo.listar_agendamentos(apenas_confirmados=True)), 1)
        self.assertEqual(len(self.repo.listar_notificacoes()), 1)
        self.assertEqual(len(self.cliente_fake.enviados), total_envios_apos_primeira)
        envios_recepcao = [p for p in self.cliente_fake.enviados if p["to"] == TELEFONE_RECEPCAO]
        self.assertEqual(len(envios_recepcao), 1)

    def test_botao_com_id_direto_sem_prefixo_vira_escolha_no_motor(self) -> None:
        self._post_assinado(
            _payload_meta_texto(telefone=TELEFONE_CLIENTE, message_id="wamid.B1", texto="menu")
        )
        # Envia button_reply com id direto ("corte_feminino") sem prefixo "op:<n>:"
        resp = self._post_assinado(
            _payload_meta_interativo(
                telefone=TELEFONE_CLIENTE,
                message_id="wamid.B2",
                subtipo="button_reply",
                reply_id="corte_feminino",
                reply_title="Corte feminino",
            )
        )
        self.assertEqual(resp.status_code, 200)
        sessao, _expirada = self.repo.carregar_sessao(TELEFONE_CLIENTE, AGORA_REF)
        self.assertEqual(sessao.estado, "escolhendo_profissional")
        self.assertEqual(sessao.dados["servico_id"], "corte_feminino")

    def test_montar_payload_respeita_limites_meta_com_mais_de_10_opcoes(self) -> None:
        opcoes = [
            OpcaoResposta(numero=i, id=f"2026-12-19T{8 + i:02d}:00:00", label=f"{8 + i:02d}:00 — Horário longo de exemplo")
            for i in range(1, 13)
        ]
        resposta = RespostaBot(
            texto="Escolha um horário:",
            opcoes=opcoes,
            estado="escolhendo_horario",
        )
        payload = montar_payload_whatsapp(TELEFONE_CLIENTE, resposta)
        self.assertEqual(payload["type"], "interactive")
        self.assertEqual(payload["interactive"]["type"], "list")
        self.assertLessEqual(len(payload["interactive"]["action"]["button"]), 20)
        rows = payload["interactive"]["action"]["sections"][0]["rows"]
        self.assertEqual(len(rows), 10)
        for row in rows:
            self.assertLessEqual(len(row["title"]), 24)
            if "description" in row:
                self.assertLessEqual(len(row["description"]), 72)

    def test_cliente_cloud_api_mock_transport_envio_e_sanitizacao_de_token(self) -> None:
        segredo = "EAAG_TOKEN_SUPER_SECRETO_TESTE"
        capturado: dict[str, Any] = {}

        def handler_ok(request: httpx.Request) -> httpx.Response:
            capturado["url"] = str(request.url)
            capturado["auth"] = request.headers.get("Authorization")
            capturado["body"] = json.loads(request.content.decode("utf-8"))
            return httpx.Response(200, json={"messages": [{"id": "wamid.MOCK_OK"}]})

        cfg = ConfigClienteWhatsApp(
            token=segredo,
            phone_number_id="1234567890",
            api_version="v22.0",
        )
        with httpx.Client(transport=httpx.MockTransport(handler_ok)) as http_client:
            cliente = ClienteWhatsAppCloudAPI(cfg, http_client=http_client)
            res = cliente.enviar_texto(TELEFONE_CLIENTE, "Olá!")

        self.assertEqual(res["messages"][0]["id"], "wamid.MOCK_OK")
        self.assertEqual(
            capturado["url"],
            "https://graph.facebook.com/v22.0/1234567890/messages",
        )
        self.assertEqual(capturado["auth"], f"Bearer {segredo}")
        self.assertEqual(capturado["body"]["type"], "text")

        def handler_erro(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                401,
                json={
                    "error": {
                        "message": f"Invalid OAuth access token {segredo}",
                        "code": 190,
                    }
                },
            )

        with httpx.Client(transport=httpx.MockTransport(handler_erro)) as http_client_err:
            cliente_err = ClienteWhatsAppCloudAPI(cfg, http_client=http_client_err)
            with self.assertRaises(WhatsAppEnvioError) as ctx:
                cliente_err.enviar_texto(TELEFONE_CLIENTE, "Olá!")

        msg_erro = str(ctx.exception)
        self.assertIn("401", msg_erro)
        self.assertIn("190", msg_erro)
        self.assertNotIn(segredo, msg_erro)
        self.assertIn("[REDACTED]", msg_erro)

    def test_validacao_env_vars_etapa4_rejeita_ausente_e_placeholder(self) -> None:
        with self.assertRaises(ConfigWhatsAppError):
            obter_config_webhook_env({})

        with self.assertRaises(ConfigWhatsAppError):
            obter_config_webhook_env(
                {
                    "WHATSAPP_VERIFY_TOKEN": "verify_token_ficticio_trocar",
                    "WHATSAPP_APP_SECRET": "segredo-ok",
                }
            )

        with self.assertRaises(ConfigWhatsAppError):
            obter_config_cliente_whatsapp_env(
                {
                    "WHATSAPP_TOKEN": "tok-ok",
                    "WHATSAPP_PHONE_NUMBER_ID": "000000000000000",
                }
            )

        with self.assertRaises(ConfigWhatsAppError):
            obter_numero_recepcionista_env({"RECEPTIONIST_WHATSAPP": "5511999999999"})

        cfg_ok = obter_config_webhook_env(
            {
                "WHATSAPP_VERIFY_TOKEN": "v-ok",
                "WHATSAPP_APP_SECRET": "s-ok",
            }
        )
        self.assertEqual(cfg_ok.verify_token, "v-ok")
        self.assertEqual(cfg_ok.app_secret, "s-ok")


if __name__ == "__main__":
    unittest.main()
