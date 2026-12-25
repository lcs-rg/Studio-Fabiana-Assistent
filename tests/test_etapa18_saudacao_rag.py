"""Testes da Etapa 18 — saudação curta com nome + RAG local sobre documentos."""

from __future__ import annotations

import json
import unittest
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from salao_bot.config import carregar_config_salao
from salao_bot.conversa import MotorConversa
from salao_bot.painel import criar_app_painel
from salao_bot.rag import IndiceRAGLocal
from salao_bot.repositorio import RepositorioSQLite
from salao_bot.vonage_sandbox import ClienteVonageSandbox, registrar_rotas_vonage_sandbox
from salao_bot.whatsapp import (
    ClienteWhatsApp,
    calcular_assinatura_meta,
    criar_app_whatsapp,
    extrair_mensagens_webhook,
)

RAIZ = Path(__file__).resolve().parent.parent
SALAO_YAML = RAIZ / "salao.yaml"
AGORA_REF = datetime(2026, 12, 26, 8, 30)


class _ClienteWhatsAppFake(ClienteWhatsApp):
    def __init__(self) -> None:
        self.enviados: list[dict[str, Any]] = []

    def enviar_payload(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.enviados.append(payload)
        return {"messages": [{"id": f"wamid.out.{len(self.enviados)}"}]}


class _ClienteVonageFake(ClienteVonageSandbox):
    def __init__(self) -> None:
        self.enviados: list[tuple[str, str]] = []

    def enviar_texto(self, para: str, texto: str) -> dict[str, Any]:
        self.enviados.append((para, texto))
        return {"message_uuid": f"v-out-{len(self.enviados)}"}


class Etapa18SaudacaoERAGTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = carregar_config_salao(SALAO_YAML)
        self.repo = RepositorioSQLite(":memory:")
        self.motor = MotorConversa(self.config, self.repo)

    def tearDown(self) -> None:
        self.repo.fechar()

    def test_saudacao_curta_com_e_sem_nome_sem_opcoes_em_uma_unica_mensagem(self) -> None:
        # Com nome completo -> chama pelo primeiro nome, sem lista de opções
        r_com = self.motor.processar_mensagem(
            "5585999991801",
            "oi",
            agora=AGORA_REF,
            nome_cliente="Lucas Rocha",
        )
        self.assertEqual(r_com.estado, "aguardando_intencao")
        self.assertEqual(r_com.opcoes, [])
        self.assertIn("Olá, Lucas!", r_com.texto)
        self.assertIn("Studio Fabiana Rocha", r_com.texto)
        self.assertIn("assistente virtual", r_com.texto.lower())
        self.assertIn("menu", r_com.texto.lower())
        self.assertNotIn("1. Corte feminino", r_com.texto)

        # Sem nome -> saudação curta sem nome e sem opções
        r_sem = self.motor.processar_mensagem(
            "5585999991802",
            "olá",
            agora=AGORA_REF,
        )
        self.assertEqual(r_sem.estado, "aguardando_intencao")
        self.assertEqual(r_sem.opcoes, [])
        self.assertTrue(r_sem.texto.startswith("Olá!"))
        self.assertIn("Studio Fabiana Rocha", r_sem.texto)
        self.assertNotIn("1. Corte feminino", r_sem.texto)

    def test_menu_ou_agendar_apos_saudacao_abre_lista_de_10_opcoes(self) -> None:
        tel = "5585999991803"
        self.motor.processar_mensagem(tel, "oi", agora=AGORA_REF, nome_cliente="Maria")
        r_menu = self.motor.processar_mensagem(tel, "agendar", agora=AGORA_REF)
        self.assertEqual(r_menu.estado, "escolhendo_servico")
        self.assertEqual(len(r_menu.opcoes), 10)
        self.assertEqual(r_menu.opcoes[-1].label, "Falar com uma atendente")

    def test_rag_responde_duvida_pelo_documento_certo_e_registra_no_painel(self) -> None:
        tel = "5585988881804"
        self.motor.processar_mensagem(tel, "oi", agora=AGORA_REF, nome_cliente="Ana")

        # Pergunta sobre horário de funcionamento -> horarios-e-endereco.md
        r_hor = self.motor.processar_mensagem(
            tel,
            "Qual o horário de funcionamento aos sábados?",
            agora=AGORA_REF,
        )
        self.assertEqual(r_hor.estado, "aguardando_intencao")
        self.assertEqual(r_hor.opcoes, [])
        self.assertIn("09:00 às 18:00", r_hor.texto)
        self.assertIn("menu", r_hor.texto.lower())
        self.assertIn("atendente", r_hor.texto.lower())

        # Pergunta sobre cancelamento -> agendamento-e-cancelamento.md
        r_canc = self.motor.processar_mensagem(
            tel,
            "Com quantas horas de antecedência posso cancelar?",
            agora=AGORA_REF,
        )
        self.assertIn("3 horas", r_canc.texto)

        duvidas = self.repo.listar_duvidas_rag(limite=10)
        self.assertEqual(len(duvidas), 2)
        self.assertTrue(all(d.respondida for d in duvidas))
        # Telefone completo nunca armazenado nem exibido no painel
        self.assertTrue(all(tel not in d.telefone_mascarado for d in duvidas))

        # Painel exibe o card de curadoria RAG sem expor telefone completo
        app_painel = criar_app_painel(
            config=self.config,
            repositorio=self.repo,
            panel_token="tok-etapa18-painel",
            relogio=lambda: AGORA_REF,
        )
        resp_p = TestClient(app_painel).get(
            "/painel",
            params={"token": "tok-etapa18-painel", "data": "2026-12-26"},
        )
        self.assertEqual(resp_p.status_code, 200)
        self.assertIn('data-card-duvidas-rag="true"', resp_p.text)
        self.assertIn("Respondida", resp_p.text)
        self.assertNotIn(tel, resp_p.text)

    def test_pergunta_fora_da_base_cai_em_nao_sei_com_oferta_de_atendente_e_menu(self) -> None:
        tel = "5585988881805"
        self.motor.processar_mensagem(tel, "oi", agora=AGORA_REF)
        r = self.motor.processar_mensagem(
            tel,
            "Vocês vendem ração para cachorro ou consertam bicicleta?",
            agora=AGORA_REF,
        )
        self.assertEqual(r.estado, "aguardando_intencao")
        self.assertIn("não encontrei", r.texto.lower())
        self.assertIn("atendente", r.texto.lower())
        self.assertIn("menu", r.texto.lower())

        duvidas = self.repo.listar_duvidas_rag(limite=5)
        self.assertEqual(len(duvidas), 1)
        self.assertFalse(duvidas[0].respondida)
        self.assertEqual(duvidas[0].fontes, [])

    def test_pergunta_de_preco_fora_da_tabela_nao_inventa_valor_e_orienta_atendente(self) -> None:
        tel = "5585988881806"
        self.motor.processar_mensagem(tel, "oi", agora=AGORA_REF)
        r = self.motor.processar_mensagem(
            tel,
            "Quanto custa uma tatuagem ou piercing?",
            agora=AGORA_REF,
        )
        self.assertEqual(r.estado, "aguardando_intencao")
        self.assertNotIn("R$", r.texto)
        self.assertIn("atendente", r.texto.lower())
        self.assertIn("menu", r.texto.lower())

    def test_texto_incompreensivel_repete_orientacao_uma_vez_e_depois_mostra_menu(self) -> None:
        tel = "5585988881807"
        self.motor.processar_mensagem(tel, "oi", agora=AGORA_REF)

        r1 = self.motor.processar_mensagem(tel, "???", agora=AGORA_REF)
        self.assertEqual(r1.estado, "aguardando_intencao")
        self.assertEqual(r1.opcoes, [])
        self.assertIn("menu", r1.texto.lower())

        r2 = self.motor.processar_mensagem(tel, "12345", agora=AGORA_REF)
        self.assertEqual(r2.estado, "escolhendo_servico")
        self.assertEqual(len(r2.opcoes), 10)

    def test_webhooks_meta_e_vonage_extraem_primeiro_nome_do_perfil(self) -> None:
        # 1) Meta Cloud API: contacts[].profile.name
        payload_meta = {
            "object": "whatsapp_business_account",
            "entry": [
                {
                    "changes": [
                        {
                            "field": "messages",
                            "value": {
                                "contacts": [
                                    {
                                        "wa_id": "5585999991810",
                                        "profile": {"name": "Lucas Rocha"},
                                    }
                                ],
                                "messages": [
                                    {
                                        "from": "5585999991810",
                                        "id": "wamid.META.NOME.1",
                                        "type": "text",
                                        "text": {"body": "oi"},
                                    }
                                ],
                            },
                        }
                    ]
                }
            ],
        }
        msgs = extrair_mensagens_webhook(payload_meta)
        self.assertEqual(len(msgs), 1)
        self.assertEqual(msgs[0].nome_contato, "Lucas Rocha")

        cli_meta = _ClienteWhatsAppFake()
        app_meta = criar_app_whatsapp(
            config=self.config,
            repo=self.repo,
            cliente_whatsapp=cli_meta,
            verify_token="ver",
            app_secret="sec",
            relogio=lambda: AGORA_REF,
        )
        raw = json.dumps(payload_meta).encode("utf-8")
        sig = calcular_assinatura_meta(raw, "sec")
        resp_m = TestClient(app_meta).post(
            "/webhook",
            content=raw,
            headers={"Content-Type": "application/json", "X-Hub-Signature-256": sig},
        )
        self.assertEqual(resp_m.status_code, 200)
        self.assertEqual(len(cli_meta.enviados), 1)
        self.assertEqual(cli_meta.enviados[0]["type"], "text")
        self.assertIn("Olá, Lucas!", cli_meta.enviados[0]["text"]["body"])

        # 2) Vonage Sandbox: profile.name
        from fastapi import FastAPI

        cli_vonage = _ClienteVonageFake()
        app_v = FastAPI()
        registrar_rotas_vonage_sandbox(
            app_v,
            motor=self.motor,
            cliente_vonage=cli_vonage,
            relogio=lambda: AGORA_REF,
        )
        resp_v = TestClient(app_v).post(
            "/webhook/vonage",
            json={
                "from": "5585999991811",
                "to": "14157386102",
                "channel": "whatsapp",
                "message_type": "text",
                "text": "oi",
                "message_uuid": "von-nome-1",
                "profile": {"name": "Fabiana Silva"},
            },
        )
        self.assertEqual(resp_v.status_code, 200)
        self.assertEqual(len(cli_vonage.enviados), 1)
        self.assertIn("Olá, Fabiana!", cli_vonage.enviados[0][1])

    def test_indice_rag_carrega_quatro_documentos_e_guardrail_disponibilidade(self) -> None:
        rag = IndiceRAGLocal()
        arquivos = {t.arquivo for t in rag.trechos}
        self.assertTrue(
            {
                "servicos.md",
                "horarios-e-endereco.md",
                "agendamento-e-cancelamento.md",
                "pagamento.md",
            }.issubset(arquivos)
        )
        resp_disp = rag.responder("Tem vaga livre amanhã às 14h?")
        self.assertTrue(resp_disp.respondida)
        self.assertIn("menu", resp_disp.texto.lower())


class Etapa18InatividadeAvaliacaoTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = carregar_config_salao(SALAO_YAML)
        self.repo = RepositorioSQLite(":memory:")
        self.motor = MotorConversa(self.config, self.repo)

    def tearDown(self) -> None:
        self.repo.fechar()

    def test_inatividade_dispara_encerramento_uma_unica_vez_e_nota_valida_registra_e_aparece_no_painel(
        self,
    ) -> None:
        from datetime import timedelta

        tel = "5585988881820"
        # Cliente tira dúvida via RAG e agenda
        self.motor.processar_mensagem(tel, "oi", agora=AGORA_REF, nome_cliente="Lucas")
        self.motor.processar_mensagem(tel, "Qual o horário de funcionamento?", agora=AGORA_REF)
        self.motor.processar_mensagem(tel, "menu", agora=AGORA_REF)
        self.motor.processar_mensagem(tel, "1", agora=AGORA_REF)
        self.motor.processar_mensagem(tel, "1", agora=AGORA_REF)
        self.motor.processar_mensagem(tel, "26/12 11:00", agora=AGORA_REF)
        r_conf = self.motor.processar_mensagem(tel, "1", agora=AGORA_REF)
        self.assertIn("Agendamento confirmado!", r_conf.texto)

        # 10 min após confirmação -> conversa ainda ativa, NÃO encerra
        self.assertEqual(
            self.motor.encerrar_conversas_inativas(agora=AGORA_REF + timedelta(minutes=10)),
            [],
        )

        # 31 min após última interação -> dispara encerramento + pedido de nota 1-5 uma vez
        disparos = self.motor.encerrar_conversas_inativas(agora=AGORA_REF + timedelta(minutes=31))
        self.assertEqual(len(disparos), 1)
        self.assertEqual(disparos[0][0], tel)
        self.assertIn("Atendimento finalizado!", disparos[0][1])
        self.assertIn("nota de 1 a 5", disparos[0][1])

        # Nova varredura depois (se cliente não respondeu) NÃO repete o pedido
        self.assertEqual(
            self.motor.encerrar_conversas_inativas(agora=AGORA_REF + timedelta(minutes=90)),
            [],
        )

        # Cliente responde nota 5 -> agradece curto e registra com metadados corretos
        r_nota = self.motor.processar_mensagem(tel, "5", agora=AGORA_REF + timedelta(minutes=35))
        self.assertIn("obrigado", r_nota.texto.lower())
        self.assertEqual(r_nota.opcoes, [])

        avaliacoes = self.repo.listar_avaliacoes(limite=5)
        self.assertEqual(len(avaliacoes), 1)
        self.assertEqual(avaliacoes[0].nota, 5)
        self.assertTrue(avaliacoes[0].houve_agendamento)
        self.assertTrue(avaliacoes[0].duvida_rag_respondida)
        self.assertNotIn(tel, avaliacoes[0].telefone_mascarado)

        # Painel exibe média e última avaliação sem expor telefone completo
        app_painel = criar_app_painel(
            config=self.config,
            repositorio=self.repo,
            panel_token="tok-av-18",
            relogio=lambda: AGORA_REF,
        )
        resp = TestClient(app_painel).get("/painel", params={"token": "tok-av-18", "data": "2026-12-26"})
        self.assertEqual(resp.status_code, 200)
        self.assertIn('data-card-avaliacoes="true"', resp.text)
        self.assertIn("Média 5,0/5 (1)", resp.text)
        self.assertIn("Nota 5/5", resp.text)
        card_av = resp.text.split('data-card-avaliacoes="true"', 1)[1].split("</section>", 1)[0]
        self.assertNotIn(tel, card_av)

    def test_nota_invalida_nao_registra_e_trata_como_conversa_nova(self) -> None:
        from datetime import timedelta

        tel = "5585988881821"
        self.motor.processar_mensagem(tel, "oi", agora=AGORA_REF, nome_cliente="Carla")
        disparos = self.motor.encerrar_conversas_inativas(agora=AGORA_REF + timedelta(minutes=35))
        self.assertEqual(len(disparos), 1)

        # Nota fora de 1-5 ("9") -> não registra e inicia conversa nova com saudação curta
        r = self.motor.processar_mensagem(tel, "9", agora=AGORA_REF + timedelta(minutes=40))
        self.assertEqual(self.repo.listar_avaliacoes(), [])
        self.assertEqual(r.estado, "aguardando_intencao")
        self.assertEqual(r.opcoes, [])
        self.assertIn("Olá, Carla!", r.texto)

    def test_aguardando_humano_e_conversa_ativa_nao_encerram(self) -> None:
        from datetime import timedelta

        tel_handoff = "5585988881822"
        tel_ativa = "5585988881823"

        self.motor.processar_mensagem(tel_handoff, "atendente", agora=AGORA_REF)
        self.motor.processar_mensagem(tel_ativa, "oi", agora=AGORA_REF + timedelta(minutes=25))

        # Aos +35 min: tel_handoff está em aguardando_humano (nunca encerra);
        # tel_ativa teve interação há apenas 10 min (não encerra).
        disparos = self.motor.encerrar_conversas_inativas(agora=AGORA_REF + timedelta(minutes=35))
        self.assertEqual(disparos, [])

    def test_rota_interna_encerrar_inativas_exige_token_e_dispara_mensagens(self) -> None:
        from datetime import timedelta

        from salao_bot.notificacao import NotificadorLogPainel
        from salao_bot.servidor import criar_app_servidor

        relogio_atual = [AGORA_REF]
        cli_fake = _ClienteWhatsAppFake()
        app = criar_app_servidor(
            config=self.config,
            repositorio=self.repo,
            panel_token="tok-cron-18",
            cliente_whatsapp=cli_fake,
            notificador=NotificadorLogPainel(),
            verify_token="ver",
            app_secret="sec",
            relogio=lambda: relogio_atual[0],
        )
        http = TestClient(app)

        # Sem token -> 401
        self.assertEqual(http.post("/interno/encerrar-inativas").status_code, 401)

        # Inicia conversa no motor do servidor e avança relógio em 31 min
        app.state.motor.processar_mensagem("5585988881824", "oi", agora=AGORA_REF)
        relogio_atual[0] = AGORA_REF + timedelta(minutes=31)

        resp = http.post("/interno/encerrar-inativas", params={"token": "tok-cron-18"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"encerradas": 1, "enviadas": 1})
        self.assertEqual(len(cli_fake.enviados), 1)
        self.assertIn("Atendimento finalizado!", cli_fake.enviados[0]["text"]["body"])


if __name__ == "__main__":
    unittest.main()
