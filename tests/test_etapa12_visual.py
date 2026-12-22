"""Testes automatizados da Etapa 12: presença dos elementos-chave do painel visual (sem teste de pixel)."""

from __future__ import annotations

import unittest
from datetime import datetime, time
from pathlib import Path

from fastapi.testclient import TestClient

from salao_bot.config import carregar_config_salao
from salao_bot.painel import criar_app_painel
from salao_bot.repositorio import RepositorioSQLite
from salao_bot.ui_tema import (
    avatar_profissional,
    calcular_ocupacao_dia,
    mascarar_telefone,
)

RAIZ = Path(__file__).resolve().parent.parent
SALAO_YAML = RAIZ / "salao.yaml"
AGORA_REF = datetime(2026, 12, 25, 9, 0)


class Etapa12PainelVisualTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = carregar_config_salao(SALAO_YAML)
        self.repo = RepositorioSQLite(":memory:")
        self.repo.semear_profissionais_se_vazio(self.config, agora=AGORA_REF)
        self.repo.reservar_com_trava(
            config=self.config,
            telefone="5585900000777",
            servico_id="corte_feminino",
            profissional_id="prof_a",
            inicio=datetime(2026, 12, 26, 10, 0),
            duracao_minutos=60,
            agora=AGORA_REF,
            montar_mensagem_notificacao=lambda cod: f"[NOVO] {cod}",
        )
        self.repo.registrar_handoff(
            telefone="5585900000888",
            motivo="pediu_atendente_menu",
            contexto={"estado_anterior": "escolhendo_servico"},
            agora=AGORA_REF,
        )
        self.app = criar_app_painel(
            config=self.config,
            repositorio=self.repo,
            panel_token="token-visual-etapa12",
        )
        self.http = TestClient(self.app)

    def tearDown(self) -> None:
        self.repo.fechar()

    def test_painel_contem_rail_alternancia_tema_handoffs_com_badge_avatar_e_anel(self) -> None:
        resp = self.http.get(
            "/painel",
            params={"token": "token-visual-etapa12", "data": "2026-12-26"},
        )
        self.assertEqual(resp.status_code, 200)
        html_txt = resp.text

        # Rail lateral de ícones e destaque azul #4468FB
        self.assertIn('class="rail"', html_txt)
        self.assertIn("#4468FB", html_txt)
        self.assertIn('aria-label="Agenda do dia"', html_txt)
        self.assertIn('aria-label="Equipe e profissionais"', html_txt)

        # Alternância de tema light/dark + localStorage + prefers-color-scheme + prefers-reduced-motion
        self.assertIn("data-theme-toggle", html_txt)
        self.assertIn("studio_panel_theme", html_txt)
        self.assertIn("prefers-color-scheme: dark", html_txt)
        self.assertIn("prefers-reduced-motion: reduce", html_txt)

        # Alternância segmentada Ontem / Hoje / Amanhã e eyebrows
        self.assertIn('class="segmented"', html_txt)
        self.assertIn("Ontem", html_txt)
        self.assertIn("Hoje", html_txt)
        self.assertIn("Amanhã", html_txt)
        self.assertIn("PRECISA DE ATENÇÃO", html_txt)
        self.assertIn("EQUIPE", html_txt)

        # Card de handoffs com badge numérico e ponto de não resolvido
        self.assertIn('data-card-handoffs="true"', html_txt)
        self.assertIn('data-handoff-badge="true"', html_txt)
        self.assertIn('class="dot-unread"', html_txt)

        # Avatar com iniciais e cor por profissional + anel circular de ocupação + cliente mascarado
        self.assertIn("data-avatar-cor=", html_txt)
        self.assertIn('class="anel-svg"', html_txt)
        self.assertIn("•••• 0777", html_txt)

    def test_login_usa_mesmo_sistema_visual_light_dark(self) -> None:
        resp = self.http.get("/login")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("data-theme-toggle", resp.text)
        self.assertIn("#4468FB", resp.text)
        self.assertIn("auth-card", resp.text)

    def test_helpers_avatar_deterministico_mascara_e_ocupacao(self) -> None:
        av1 = avatar_profissional("prof_a", "Profissional A")
        av2 = avatar_profissional("prof_a", "Profissional A")
        self.assertEqual(av1, av2)
        self.assertEqual(av1["iniciais"], "PA")
        self.assertIn(av1["cor"], {"roxo", "verde", "amarelo", "rosa", "azul"})

        self.assertEqual(mascarar_telefone("5585900000777"), "•••• 0777")
        # 60 min ocupados em expediente 09:00-19:00 com 1h de almoço (540 min úteis) = 11%
        pct = calcular_ocupacao_dia(60, time(9, 0), time(19, 0), time(12, 0), time(13, 0))
        self.assertEqual(pct, 11)


if __name__ == "__main__":
    unittest.main()
