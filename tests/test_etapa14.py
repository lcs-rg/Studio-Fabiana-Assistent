"""Testes da Etapa 14 — card 'Próximos agendamentos' no painel + catálogo [INSTAGRAM]."""

from __future__ import annotations

import unittest
from datetime import datetime, time
from pathlib import Path

from fastapi.testclient import TestClient

from salao_bot.config import carregar_config_salao
from salao_bot.conversa import MotorConversa
from salao_bot.painel import criar_app_painel
from salao_bot.repositorio import RepositorioSQLite
from salao_bot.ui_tema import mascarar_telefone

RAIZ = Path(__file__).resolve().parent.parent
SALAO_YAML = RAIZ / "salao.yaml"
HOJE_REF = datetime(2026, 12, 26, 8, 30)
PANEL_TOKEN_TESTE = "tok-etapa14-seguro"


class Etapa14PainelProximosECatalogoTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = carregar_config_salao(SALAO_YAML)
        self.repo = RepositorioSQLite(":memory:")
        self.repo.semear_profissionais_se_vazio(self.config, agora=HOJE_REF)

    def tearDown(self) -> None:
        self.repo.fechar()

    def test_repositorio_listar_proximos_agendamentos_filtra_confirmados_e_ordena(self) -> None:
        # Passado (ontem) -> não deve entrar
        self.repo.criar_agendamento_com_notificacao(
            telefone="5585999990001",
            servico_id="corte_feminino",
            profissional_id="prof_a",
            inicio=datetime(2026, 12, 25, 10, 0),
            duracao_minutos=60,
            agora=HOJE_REF,
            montar_mensagem_notificacao=lambda c: f"Passado {c}",
        )
        # Futuro 2 (dia 29/12)
        ag2, _ = self.repo.criar_agendamento_com_notificacao(
            telefone="5585999990002",
            servico_id="iluminado_mechas",
            profissional_id="prof_a",
            inicio=datetime(2026, 12, 29, 14, 0),
            duracao_minutos=240,
            agora=HOJE_REF,
            montar_mensagem_notificacao=lambda c: f"Futuro2 {c}",
        )
        # Futuro 1 (dia 28/12) -> deve vir antes de ag2
        ag1, _ = self.repo.criar_agendamento_com_notificacao(
            telefone="5585999990003",
            servico_id="manicure",
            profissional_id="prof_b",
            inicio=datetime(2026, 12, 28, 10, 30),
            duracao_minutos=45,
            agora=HOJE_REF,
            montar_mensagem_notificacao=lambda c: f"Futuro1 {c}",
        )
        # Futuro cancelado -> não deve entrar
        ag_canc, _ = self.repo.criar_agendamento_com_notificacao(
            telefone="5585999990004",
            servico_id="escova",
            profissional_id="prof_c",
            inicio=datetime(2026, 12, 28, 15, 0),
            duracao_minutos=45,
            agora=HOJE_REF,
            montar_mensagem_notificacao=lambda c: f"Canc {c}",
        )
        self.repo.cancelar_agendamento(ag_canc.codigo, HOJE_REF, origem="cliente")

        proximos = self.repo.listar_proximos_agendamentos(
            datetime.combine(HOJE_REF.date(), time.min),
            limite=20,
        )
        self.assertEqual([a.codigo for a in proximos], [ag1.codigo, ag2.codigo])

    def test_painel_exibe_agendamento_futuro_em_proximos_mesmo_vendo_outro_dia(self) -> None:
        ag_futuro, _ = self.repo.criar_agendamento_com_notificacao(
            telefone="5585988887766",
            servico_id="terapia_capilar",
            profissional_id="prof_c",
            inicio=datetime(2026, 12, 30, 15, 30),
            duracao_minutos=90,
            agora=HOJE_REF,
            montar_mensagem_notificacao=lambda c: f"Ag {c}",
        )

        app = criar_app_painel(
            config=self.config,
            repositorio=self.repo,
            panel_token=PANEL_TOKEN_TESTE,
            relogio=lambda: HOJE_REF,
        )
        http = TestClient(app)

        # Abre o painel em HOJE (2026-12-26), que não tem marcações no dia
        resp = http.get(
            "/painel",
            params={"token": PANEL_TOKEN_TESTE, "data": "2026-12-26"},
        )
        self.assertEqual(resp.status_code, 200)
        html = resp.text

        self.assertIn('data-card-proximos="true"', html)
        self.assertIn("Próximos agendamentos", html)
        self.assertIn("30/12", html)
        self.assertIn("15:30", html)
        self.assertIn("Terapia capilar", html)
        self.assertIn("Profissional C", html)
        self.assertIn(mascarar_telefone("5585988887766"), html)
        self.assertIn(ag_futuro.codigo, html)
        # Link para abrir o painel naquela data preservando o token
        self.assertIn(f"/painel?data=2026-12-30&amp;token={PANEL_TOKEN_TESTE}", html)

    def test_painel_exibe_estado_vazio_quando_nao_ha_agendamentos_futuros(self) -> None:
        app = criar_app_painel(
            config=self.config,
            repositorio=self.repo,
            panel_token=PANEL_TOKEN_TESTE,
            relogio=lambda: HOJE_REF,
        )
        resp = TestClient(app).get(
            "/painel",
            params={"token": PANEL_TOKEN_TESTE, "data": "2026-12-26"},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertIn('data-card-proximos="true"', resp.text)
        self.assertIn("Nenhum agendamento futuro confirmado no momento.", resp.text)

    def test_catalogo_instagram_tem_9_servicos_precos_null_profissionais_e_expediente_18h(self) -> None:
        esperados = [
            ("corte_feminino", "Corte feminino", 60),
            ("escova", "Escova", 45),
            ("coloracao", "Coloração", 120),
            ("iluminado_mechas", "Iluminado / mechas", 240),
            ("alisamento_sealing", "Alisamento / sealing", 180),
            ("terapia_capilar", "Terapia capilar", 90),
            ("manicure", "Manicure", 45),
            ("pedicure", "Pedicure", 45),
            ("design_sobrancelha", "Design de sobrancelha", 30),
        ]
        self.assertEqual(len(self.config.servicos), 9)
        self.assertEqual(
            [(s.id, s.nome, s.duracao_minutos) for s in self.config.servicos],
            esperados,
        )
        # Valores oficiais preenchidos na Etapa 19; requer_avaliacao false nesta fase
        for srv in self.config.servicos:
            self.assertIsNotNone(srv.preco)
            self.assertFalse(srv.requer_avaliacao)
            profs = self.config.profissionais_do_servico(srv.id)
            self.assertGreaterEqual(
                len(profs),
                1,
                f"Serviço '{srv.id}' precisa de pelo menos uma profissional.",
            )

        # Novos serviços citam [INSTAGRAM] na observação
        for sid in ("iluminado_mechas", "alisamento_sealing", "terapia_capilar"):
            srv = self.config.obter_servico(sid)
            self.assertIn("[INSTAGRAM]", srv.observacao or "")

        # Expediente seg–sáb 09:00–18:00, domingo fechado
        for dia in ("seg", "ter", "qua", "qui", "sex", "sab"):
            exp = self.config.expediente[dia]
            self.assertIsNotNone(exp)
            self.assertEqual(exp.inicio, time(9, 0))
            self.assertEqual(exp.fim, time(18, 0))
        self.assertIsNone(self.config.expediente["dom"])

    def test_menu_numerado_tem_atendente_como_opcao_10_e_saudacao_acolhedora(self) -> None:
        motor = MotorConversa(self.config, self.repo)
        r_saud = motor.processar_mensagem("5585999991414", "oi", agora=HOJE_REF)
        self.assertEqual(r_saud.estado, "aguardando_intencao")
        self.assertEqual(r_saud.opcoes, [])
        self.assertIn("Studio Fabiana Rocha", r_saud.texto)
        self.assertIn("assistente virtual", r_saud.texto.lower())

        r = motor.processar_mensagem("5585999991414", "menu", agora=HOJE_REF)
        self.assertEqual(r.estado, "escolhendo_servico")
        self.assertEqual(len(r.opcoes), 10)
        self.assertEqual(r.opcoes[-1].numero, 10)
        self.assertEqual(r.opcoes[-1].id, "humano")
        self.assertEqual(r.opcoes[-1].label, "Falar com uma atendente")
        self.assertIn("10. Falar com uma atendente", r.texto)

        # Escolher opção 10 aciona handoff registrado
        r_handoff = motor.processar_mensagem("5585999991414", "10", agora=HOJE_REF)
        self.assertIsNotNone(r_handoff.handoff)
        self.assertEqual(r_handoff.handoff.motivo, "pediu_atendente_menu")


if __name__ == "__main__":
    unittest.main()
