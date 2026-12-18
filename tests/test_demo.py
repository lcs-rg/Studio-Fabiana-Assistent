"""Testes automatizados da Etapa 5: seed demonstrável e persistência de simulador --demo."""

from __future__ import annotations

import io
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date, datetime
from pathlib import Path

from fastapi.testclient import TestClient

from salao_bot.config import carregar_config_salao
from salao_bot.disponibilidade import horario_esta_livre
from salao_bot.painel import criar_app_painel
from salao_bot.repositorio import RepositorioSQLite
from scripts.seed_demo import DATA_DEMO_PADRAO, popular_dia_demo
from scripts.simulador import executar_demo_simulada

RAIZ = Path(__file__).resolve().parent.parent
SALAO_YAML = RAIZ / "salao.yaml"


class Etapa5DemoNatalTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = carregar_config_salao(SALAO_YAML)

    def test_seed_demo_cria_conflito_proposital_handoff_e_aparece_no_painel(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "demo_natal.db"
            resultado = popular_dia_demo(
                caminho_config=SALAO_YAML,
                caminho_banco=db_path,
                data_demo=DATA_DEMO_PADRAO,
                limpar=True,
            )

            self.assertTrue(db_path.is_file())
            self.assertEqual(len(resultado.agendamentos), 3)

            repo = RepositorioSQLite(db_path)
            try:
                existentes = repo.listar_agendamentos_existentes()
                agora_antes = datetime(2026, 12, 25, 9, 0)

                # Conflito proposital da Cena 2: prof_a ocupada às 10:00, prof_c livre às 10:00
                self.assertFalse(
                    horario_esta_livre(
                        config=self.config,
                        servico_id="corte_feminino",
                        profissional_id="prof_a",
                        inicio=datetime(2026, 12, 26, 10, 0),
                        agendamentos=existentes,
                        agora=agora_antes,
                    )
                )
                self.assertTrue(
                    horario_esta_livre(
                        config=self.config,
                        servico_id="corte_feminino",
                        profissional_id="prof_c",
                        inicio=datetime(2026, 12, 26, 10, 0),
                        agendamentos=existentes,
                        agora=agora_antes,
                    )
                )
                # Espaço livre para Cena 1: prof_b livre às 14:00 para Manicure
                self.assertTrue(
                    horario_esta_livre(
                        config=self.config,
                        servico_id="manicure",
                        profissional_id="prof_b",
                        inicio=datetime(2026, 12, 26, 14, 0),
                        agendamentos=existentes,
                        agora=agora_antes,
                    )
                )
                self.assertEqual(len(repo.listar_handoffs(apenas_pendentes=True)), 1)
            finally:
                repo.fechar()

            # Painel lê o mesmo banco e exibe os agendamentos e o handoff pendente
            app = criar_app_painel(
                caminho_config=SALAO_YAML,
                caminho_banco=db_path,
                panel_token="token-demo-teste",
            )
            client = TestClient(app)
            resp = client.get(
                "/painel",
                params={"token": "token-demo-teste", "data": DATA_DEMO_PADRAO.isoformat()},
            )
            self.assertEqual(resp.status_code, 200)
            for ag in resultado.agendamentos:
                self.assertIn(ag.codigo, resp.text)
            self.assertIn("5585900000104", resp.text)

    def test_seed_demo_cli_imprime_resumo_e_sai_com_zero(self) -> None:
        # Regressão: o CLI quebrava ao imprimir o resumo (ag.fim inexistente)
        # depois de já ter criado os agendamentos; os testes da função não viam.
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "demo_natal.db"
            proc = subprocess.run(
                [
                    sys.executable,
                    str(RAIZ / "scripts" / "seed_demo.py"),
                    "--db",
                    str(db_path),
                    "--data",
                    DATA_DEMO_PADRAO.isoformat(),
                    "--limpar",
                ],
                cwd=str(RAIZ),
                capture_output=True,
                text=True,
                check=False,
                env={**os.environ},
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            self.assertIn("Agendamentos criados: 3", proc.stdout)
            self.assertIn("10:00–11:00", proc.stdout)
            self.assertIn("Conflito proposital pronto para a Cena 2", proc.stdout)

    def test_seed_demo_rejeita_dia_fechado(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "domingo.db"
            # 2026-12-27 é domingo (fechado no salao.yaml)
            with self.assertRaises(ValueError):
                popular_dia_demo(
                    caminho_config=SALAO_YAML,
                    caminho_banco=db_path,
                    data_demo=date(2026, 12, 27),
                    limpar=True,
                )

    def test_simulador_demo_respeita_db_e_aparece_no_painel(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "simulador_demo.db"

            # Executa via CLI real garantindo que `--demo` respeita `--db`
            proc = subprocess.run(
                [
                    sys.executable,
                    str(RAIZ / "scripts" / "simulador.py"),
                    "--demo",
                    "--db",
                    str(db_path),
                    "--data",
                    DATA_DEMO_PADRAO.isoformat(),
                    "--limpar",
                ],
                cwd=str(RAIZ),
                capture_output=True,
                text=True,
                check=False,
                env={**os.environ},
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            self.assertTrue(db_path.is_file())

            repo = RepositorioSQLite(db_path)
            try:
                ags = repo.listar_agendamentos_do_dia(DATA_DEMO_PADRAO)
                notifs = repo.listar_notificacoes()
            finally:
                repo.fechar()

            self.assertEqual(len(ags), 2)
            self.assertEqual({a.profissional_id for a in ags}, {"prof_a", "prof_c"})
            self.assertEqual(len(notifs), 2)

            # Painel lendo o mesmo banco exibe os dois agendamentos da demo
            app = criar_app_painel(
                caminho_config=SALAO_YAML,
                caminho_banco=db_path,
                panel_token="token-demo-teste",
            )
            client = TestClient(app)
            resp = client.get(
                "/painel",
                params={"token": "token-demo-teste", "data": DATA_DEMO_PADRAO.isoformat()},
            )
            self.assertEqual(resp.status_code, 200)
            for ag in ags:
                self.assertIn(ag.codigo, resp.text)

    def test_executar_demo_simulada_em_memoria_continua_funcionando(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            executar_demo_simulada(SALAO_YAML, ":memory:", data_demo=DATA_DEMO_PADRAO)
        saida = buf.getvalue()
        self.assertIn("Agendamentos confirmados: 2", saida)
        self.assertIn("Notificações à recepção:  2", saida)


if __name__ == "__main__":
    unittest.main()
