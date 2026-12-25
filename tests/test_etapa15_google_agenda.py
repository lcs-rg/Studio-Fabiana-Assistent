"""Testes da Etapa 15 — Feed ICS (/agenda.ics) + botão 'Adicionar ao Google Agenda'."""

from __future__ import annotations

import html as html_lib
import re
import unittest
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient

from salao_bot.config import carregar_config_salao
from salao_bot.ics_feed import dobrar_linha_ics, escapar_texto_ics
from salao_bot.painel import criar_app_painel
from salao_bot.repositorio import RepositorioSQLite
from salao_bot.ui_tema import mascarar_telefone

RAIZ = Path(__file__).resolve().parent.parent
SALAO_YAML = RAIZ / "salao.yaml"
HOJE_REF = datetime(2026, 12, 24, 14, 0)
PANEL_TOKEN_TESTE = "tok-etapa15-seguro"


def _desdobrar_ics(conteudo: str) -> str:
    return conteudo.replace("\r\n ", "")


class Etapa15GoogleAgendaTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = carregar_config_salao(SALAO_YAML)
        self.repo = RepositorioSQLite(":memory:")
        self.repo.semear_profissionais_se_vazio(self.config, agora=HOJE_REF)
        self.app = criar_app_painel(
            config=self.config,
            repositorio=self.repo,
            panel_token=PANEL_TOKEN_TESTE,
            relogio=lambda: HOJE_REF,
        )
        self.http = TestClient(self.app)

    def tearDown(self) -> None:
        self.repo.fechar()

    def test_agenda_ics_exige_panel_token(self) -> None:
        r_sem = self.http.get("/agenda.ics")
        self.assertEqual(r_sem.status_code, 401)

        r_invalido = self.http.get("/agenda.ics", params={"token": "errado"})
        self.assertEqual(r_invalido.status_code, 401)

        r_ok = self.http.get("/agenda.ics", params={"token": PANEL_TOKEN_TESTE})
        self.assertEqual(r_ok.status_code, 200)
        self.assertEqual(r_ok.headers["content-type"], "text/calendar; charset=utf-8")
        self.assertIn("BEGIN:VCALENDAR", r_ok.text)
        self.assertIn("END:VCALENDAR", r_ok.text)

    def test_agenda_ics_inclui_futuros_confirmados_e_exclui_cancelados_e_passados(self) -> None:
        # 1) Passado (ontem 23/12) -> fora do feed
        ag_passado, _ = self.repo.criar_agendamento_com_notificacao(
            telefone="5585999991111",
            servico_id="corte_feminino",
            profissional_id="prof_a",
            inicio=datetime(2026, 12, 23, 10, 0),
            duracao_minutos=60,
            agora=HOJE_REF,
            montar_mensagem_notificacao=lambda c: f"Passado {c}",
        )
        # 2) Futuro confirmado (26/12 10:00, 60 min) -> dentro do feed
        ag_futuro, _ = self.repo.criar_agendamento_com_notificacao(
            telefone="5585988887766",
            servico_id="corte_feminino",
            profissional_id="prof_a",
            inicio=datetime(2026, 12, 26, 10, 0),
            duracao_minutos=60,
            agora=HOJE_REF,
            montar_mensagem_notificacao=lambda c: f"Futuro {c}",
        )
        # 3) Futuro cancelado (27/12 14:00) -> fora do feed
        ag_cancelado, _ = self.repo.criar_agendamento_com_notificacao(
            telefone="5585977776655",
            servico_id="escova",
            profissional_id="prof_c",
            inicio=datetime(2026, 12, 27, 14, 0),
            duracao_minutos=45,
            agora=HOJE_REF,
            montar_mensagem_notificacao=lambda c: f"Cancelado {c}",
        )
        self.repo.cancelar_agendamento(ag_cancelado.codigo, HOJE_REF, origem="cliente")

        resp = self.http.get("/agenda.ics", params={"token": PANEL_TOKEN_TESTE})
        self.assertEqual(resp.status_code, 200)
        ics = _desdobrar_ics(resp.text)

        self.assertIn("BEGIN:VTIMEZONE", ics)
        self.assertIn("TZID:America/Fortaleza", ics)
        self.assertIn(f"UID:{ag_futuro.codigo}@studio-fabiana-rocha", ics)
        self.assertIn("DTSTART;TZID=America/Fortaleza:20261226T100000", ics)
        self.assertIn("DTEND;TZID=America/Fortaleza:20261226T110000", ics)
        self.assertIn("SUMMARY:Corte feminino — Profissional A — cabelo (exemplo) (Studio Fabiana Rocha)", ics)
        self.assertIn("STATUS:CONFIRMED", ics)
        self.assertIn(f"Código: {ag_futuro.codigo}", ics)
        self.assertIn(mascarar_telefone("5585988887766"), ics)

        # Telefone completo nunca aparece no feed ICS
        self.assertNotIn("5585988887766", ics)
        # Passado e cancelado fora do feed
        self.assertNotIn(ag_passado.codigo, ics)
        self.assertNotIn(ag_cancelado.codigo, ics)

    def test_escaping_e_dobramento_rfc5545(self) -> None:
        bruto = "Corte, escova; brilho\\top\nLinha 2"
        escapado = escapar_texto_ics(bruto)
        self.assertEqual(escapado, r"Corte\, escova\; brilho\\top\nLinha 2")

        linha_longa = "SUMMARY:" + ("Ação com acento e texto bem longo " * 4)
        dobrada = dobrar_linha_ics(linha_longa)
        self.assertIn("\r\n ", dobrada)
        for parte in dobrada.split("\r\n"):
            self.assertLessEqual(len(parte.encode("utf-8")), 75)
        self.assertEqual(dobrada.replace("\r\n ", ""), linha_longa)

    def test_painel_exibe_instrucao_feed_ics_e_botao_google_agenda_com_datas_corretas(self) -> None:
        ag, _ = self.repo.criar_agendamento_com_notificacao(
            telefone="5585988884321",
            servico_id="terapia_capilar",
            profissional_id="prof_c",
            inicio=datetime(2026, 12, 26, 14, 30),
            duracao_minutos=90,
            agora=HOJE_REF,
            montar_mensagem_notificacao=lambda c: f"Ag {c}",
        )

        # Abre o painel na própria data do agendamento (2026-12-26) -> botão aparece
        # tanto na agenda do dia quanto no card Próximos agendamentos
        resp = self.http.get(
            "/painel",
            params={"token": PANEL_TOKEN_TESTE, "data": "2026-12-26"},
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.text

        # Instrução + link do feed ICS no card Próximos
        self.assertIn('data-feed-ics="true"', body)
        self.assertIn(f"/agenda.ics?token={PANEL_TOKEN_TESTE}", body)
        self.assertIn("Adicionar por URL", body)
        self.assertIn("atualiza periodicamente", body)

        # Extrai todos os links "Adicionar ao Google Agenda" (agenda do dia + Próximos)
        links = re.findall(r'data-gcal-link="true" href="([^"]+)" target="_blank" rel="noopener"', body)
        self.assertEqual(len(links), 2)

        for href_escaped in links:
            href = html_lib.unescape(href_escaped)
            parsed = urlparse(href)
            self.assertEqual(parsed.scheme, "https")
            self.assertEqual(parsed.netloc, "calendar.google.com")
            self.assertEqual(parsed.path, "/calendar/render")

            qs = parse_qs(parsed.query)
            self.assertEqual(qs["action"], ["TEMPLATE"])
            self.assertEqual(qs["dates"], ["20261226T143000/20261226T160000"])
            self.assertEqual(qs["ctz"], ["America/Fortaleza"])
            self.assertIn("Terapia capilar", qs["text"][0])
            self.assertIn("Studio Fabiana Rocha", qs["text"][0])
            self.assertIn(ag.codigo, qs["details"][0])
            self.assertIn(mascarar_telefone("5585988884321"), qs["details"][0])
            # Nunca expor telefone completo no link do Google Agenda
            self.assertNotIn("5585988884321", href)


if __name__ == "__main__":
    unittest.main()
