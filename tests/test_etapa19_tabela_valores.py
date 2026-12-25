"""Testes da Etapa 19 — tabela oficial de valores no RAG, menu e confirmação."""

from __future__ import annotations

import unittest
from datetime import datetime
from pathlib import Path

from salao_bot.config import ServicoConfig, carregar_config_salao
from salao_bot.conversa import MotorConversa
from salao_bot.rag import IndiceRAGLocal
from salao_bot.repositorio import RepositorioSQLite
from salao_bot.whatsapp import montar_payload_whatsapp

RAIZ = Path(__file__).resolve().parent.parent
SALAO_YAML = RAIZ / "salao.yaml"
AGORA_REF = datetime(2026, 12, 26, 8, 30)


class Etapa19TabelaValoresTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = carregar_config_salao(SALAO_YAML)
        self.repo = RepositorioSQLite(":memory:")
        self.motor = MotorConversa(self.config, self.repo)
        self.rag = IndiceRAGLocal()

    def tearDown(self) -> None:
        self.repo.fechar()

    def test_rag_responde_escova_por_tamanho_com_lembrete_promocoes(self) -> None:
        resp = self.rag.responder("quanto é a escova?")
        self.assertTrue(resp.respondida)
        self.assertIn("valores.md", resp.fontes)
        for trecho in ("PP: R$ 28", "P: R$ 34", "M: R$ 40", "G: R$ 46", "GG: R$ 52", "XGG: R$ 72"):
            self.assertIn(trecho, resp.texto)
        self.assertIn("segunda a quinta", resp.texto.lower())

    def test_rag_responde_loiro_iluminado_812_e_promocoes_segunda_a_quinta(self) -> None:
        r_loiro = self.rag.responder("quanto custa o loiro iluminado?")
        self.assertTrue(r_loiro.respondida)
        self.assertIn("valores.md", r_loiro.fontes)
        self.assertIn("812", r_loiro.texto)
        self.assertIn("Loiro iluminado", r_loiro.texto)

        r_promo = self.rag.responder("quais são as promoções?")
        self.assertTrue(r_promo.respondida)
        self.assertIn("segunda a quinta", r_promo.texto.lower())
        self.assertIn("R$ 140", r_promo.texto)
        self.assertIn("R$ 160", r_promo.texto)
        self.assertIn("R$ 100", r_promo.texto)

    def test_rag_nao_inventa_preco_para_servico_fora_da_tabela(self) -> None:
        r = self.rag.responder("quanto custa uma tatuagem realista?")
        self.assertFalse(r.respondida)
        self.assertNotIn("R$", r.texto)
        self.assertIn("atendente", r.texto.lower())
        self.assertIn("menu", r.texto.lower())

    def test_menu_exibe_valores_oficiais_no_texto_numerado_e_na_lista_whatsapp(self) -> None:
        r = self.motor.processar_mensagem("5585988881901", "menu", agora=AGORA_REF)
        self.assertEqual(r.estado, "escolhendo_servico")
        self.assertEqual(len(r.opcoes), 10)

        esperados = [
            ("Corte feminino", "R$ 100"),
            ("Escova", "R$ 28 a R$ 72 (por tamanho)"),
            ("Coloração", "R$ 105 a R$ 125"),
            ("Iluminado / mechas", "R$ 612 a R$ 862 (pacote completo)"),
            ("Alisamento / sealing", "R$ 350 a R$ 500"),
            ("Terapia capilar", "R$ 400 a R$ 600 (avaliação R$ 100)"),
            ("Manicure", "R$ 32"),
            ("Pedicure", "R$ 32"),
            ("Design de sobrancelha", "R$ 26 a R$ 28"),
        ]
        # Texto numerado (Vonage / texto)
        for nome, faixa in esperados:
            self.assertIn(nome, r.texto)
            self.assertIn(faixa, r.texto)

        # Lista interativa WhatsApp Cloud API (description com valor/faixa, title <= 24, desc <= 72)
        payload = montar_payload_whatsapp("5585988881901", r)
        self.assertEqual(payload["type"], "interactive")
        self.assertEqual(payload["interactive"]["type"], "list")
        rows = payload["interactive"]["action"]["sections"][0]["rows"]
        self.assertEqual(len(rows), 10)
        for idx, (_nome, faixa) in enumerate(esperados):
            row = rows[idx]
            self.assertLessEqual(len(row["title"]), 24)
            self.assertIn("description", row)
            self.assertLessEqual(len(row["description"]), 72)
            self.assertIn(faixa, row["description"])

    def test_confirmacao_exibe_valor_ou_faixa_do_servico_escolhido(self) -> None:
        tel = "5585988881902"
        self.motor.processar_mensagem(tel, "menu", agora=AGORA_REF)
        self.motor.processar_mensagem(tel, "2", agora=AGORA_REF)  # Escova (R$ 28 a R$ 72)
        self.motor.processar_mensagem(tel, "1", agora=AGORA_REF)  # Profissional A
        self.motor.processar_mensagem(tel, "26/12 11:00", agora=AGORA_REF)
        r_conf = self.motor.processar_mensagem(tel, "1", agora=AGORA_REF)

        self.assertIn("Agendamento confirmado!", r_conf.texto)
        self.assertIn("- Valor: R$ 28 a R$ 72 (por tamanho)", r_conf.texto)

    def test_servico_config_mantem_compatibilidade_com_preco_none(self) -> None:
        srv = ServicoConfig(id="teste", nome="Teste", duracao_minutos=30, preco=None)
        self.assertIsNone(srv.formatar_preco())


if __name__ == "__main__":
    unittest.main()
