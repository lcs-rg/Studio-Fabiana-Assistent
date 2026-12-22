"""Testes da Etapa 13 — camada dual SQLite/Postgres (Neon), /healthz e migração."""

from __future__ import annotations

import os
import sqlite3
import tempfile
import threading
import unittest
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from salao_bot.config import carregar_config_salao
from salao_bot.notificacao import NotificadorLogPainel
from salao_bot.repositorio import (
    ConflitoReservaError,
    ErroConexaoBanco,
    RepositorioSQLite,
    SessaoConversa,
    criar_repositorio,
)
from salao_bot.servidor import criar_app_servidor
from salao_bot.whatsapp import ClienteWhatsApp
from scripts.migrar_sqlite_para_postgres import migrar_sqlite_para_postgres

RAIZ = Path(__file__).resolve().parent.parent
AGORA_REF = datetime(2026, 12, 26, 8, 0)


class _ClienteWhatsAppFake(ClienteWhatsApp):
    def enviar_payload(self, payload: dict[str, Any]) -> dict[str, Any]:
        return {"messages": [{"id": "wamid.fake"}]}


class _ConexaoPostgresSimulada:
    """Simula uma conexão psycopg 3 sobre SQLite em memória (zero rede).

    Permite testar todo o dialeto Postgres de `RepositorioSQLite` (`%s`,
    `SERIAL PRIMARY KEY`, `RETURNING id`, `pg_advisory_xact_lock`, `ON CONFLICT`)
    e a migração idempotente sem depender de servidor Postgres externo.
    """

    def __init__(self) -> None:
        self._sqlite = sqlite3.connect(":memory:", isolation_level=None, check_same_thread=False)
        self._sqlite.row_factory = sqlite3.Row
        self._sqlite.execute("PRAGMA foreign_keys = ON;")
        self.travas_advisory: list[str] = []
        self.sqls_executados: list[str] = []

    def execute(self, sql: str, params: Any = ()) -> Any:
        sql_strip = sql.strip()
        self.sqls_executados.append(sql_strip)

        if sql_strip.startswith("SELECT pg_advisory_xact_lock"):
            if params:
                self.travas_advisory.append(str(params[0]))
            return self._sqlite.execute("SELECT 1")

        if sql_strip == "BEGIN;":
            return self._sqlite.execute("BEGIN IMMEDIATE;")

        if sql_strip == "ALTER TABLE agendamentos ADD COLUMN IF NOT EXISTS cancelado_por TEXT":
            return self._sqlite.execute("SELECT 1")

        sql_adaptado = sql.replace("SERIAL PRIMARY KEY", "INTEGER PRIMARY KEY AUTOINCREMENT")
        sql_adaptado = sql_adaptado.replace("%s", "?")
        if params:
            return self._sqlite.execute(sql_adaptado, params)
        return self._sqlite.execute(sql_adaptado)

    def close(self) -> None:
        self._sqlite.close()


class TestEtapa13DialetoEHealthcheck(unittest.TestCase):
    def setUp(self) -> None:
        self.config = carregar_config_salao(RAIZ / "salao.yaml")

    def test_sem_database_url_seleciona_sqlite(self) -> None:
        repo = criar_repositorio(env={}, caminho_banco=":memory:")
        try:
            self.assertEqual(repo.tipo_banco, "sqlite")
            self.assertEqual(repo.caminho_banco, ":memory:")
        finally:
            repo.fechar()

    def test_com_database_url_seleciona_postgres_e_executa_fluxo_completo(self) -> None:
        conn_fake = _ConexaoPostgresSimulada()
        urls_recebidas: list[str] = []

        def conector_fake(url: str) -> _ConexaoPostgresSimulada:
            urls_recebidas.append(url)
            return conn_fake

        url_fake = "postgresql://usuario:senha_secreta@ep-demo.neon.tech/neondb?sslmode=require"
        repo = criar_repositorio(
            env={"DATABASE_URL": url_fake},
            conector_postgres=conector_fake,
        )
        try:
            self.assertEqual(repo.tipo_banco, "postgres")
            self.assertEqual(urls_recebidas, [url_fake])
            # URL armazenada no repositório nunca contém a senha
            self.assertNotIn("senha_secreta", repo.caminho_banco)
            self.assertIn("ep-demo.neon.tech", repo.caminho_banco)

            # Seed de profissionais (Etapa 11)
            inseridas = repo.semear_profissionais_se_vazio(self.config, agora=AGORA_REF)
            self.assertGreaterEqual(inseridas, 1)
            self.assertEqual(repo.semear_profissionais_se_vazio(self.config, agora=AGORA_REF), 0)

            # Reserva com trava aciona pg_advisory_xact_lock por profissional
            prof_id = self.config.profissionais[0].id
            srv_id = self.config.profissionais[0].servicos[0]
            ag, notif = repo.reservar_com_trava(
                config=self.config,
                telefone="5585999990001",
                servico_id=srv_id,
                profissional_id=prof_id,
                inicio=datetime(2026, 12, 26, 10, 0),
                duracao_minutos=45,
                agora=AGORA_REF,
                montar_mensagem_notificacao=lambda cod: f"Novo {cod}",
            )
            self.assertGreater(ag.id, 0)
            self.assertGreater(notif.id, 0)
            self.assertIn(f"reserva:{prof_id}", conn_fake.travas_advisory)

            # Idempotência por message_id (ON CONFLICT DO NOTHING)
            self.assertTrue(
                repo.registrar_mensagem_processada(
                    message_id="msg-pg-1",
                    telefone="5585999990001",
                    resposta_payload={"texto": "ok"},
                    agora=AGORA_REF,
                )
            )
            self.assertFalse(
                repo.registrar_mensagem_processada(
                    message_id="msg-pg-1",
                    telefone="5585999990001",
                    resposta_payload={"texto": "ok"},
                    agora=AGORA_REF,
                )
            )

            # Handoff + outbox com RETURNING id
            ho = repo.registrar_handoff(
                telefone="5585999990001",
                motivo="teste_pg",
                contexto={"etapa": 13},
                agora=AGORA_REF,
            )
            self.assertGreater(ho.id, 0)
            out_id = repo.enfileirar_outbox_calendario(
                operacao="criar",
                agendamento_codigo=ag.codigo,
                payload={"codigo": ag.codigo},
                agora=AGORA_REF,
            )
            self.assertGreater(out_id, 0)
        finally:
            repo.fechar()

    def test_database_url_invalida_falha_alto_sem_fallback_e_sem_vazar_senha(self) -> None:
        with self.assertRaises(ErroConexaoBanco) as ctx:
            criar_repositorio(
                env={"DATABASE_URL": "mysql://user:segredo123@host.exemplo/db"},
            )
        self.assertNotIn("segredo123", str(ctx.exception))

    def test_falha_conexao_postgres_falha_alto_sem_fallback_e_sem_vazar_senha(self) -> None:
        def conector_quebrado(_url: str) -> Any:
            raise ConnectionError("connection refused")

        with self.assertRaises(ErroConexaoBanco) as ctx:
            criar_repositorio(
                env={
                    "DATABASE_URL": "postgresql://admin:minha_senha_ultra@db.neon.tech/neondb?sslmode=require"
                },
                conector_postgres=conector_quebrado,
            )
        self.assertNotIn("minha_senha_ultra", str(ctx.exception))
        self.assertIn("db.neon.tech", str(ctx.exception))

    def test_healthz_reporta_banco_sqlite_e_postgres_sem_expor_url(self) -> None:
        # Caso SQLite
        repo_sqlite = RepositorioSQLite(":memory:")
        try:
            app_sqlite = criar_app_servidor(
                config=self.config,
                repositorio=repo_sqlite,
                panel_token="tok-teste",
                cliente_whatsapp=_ClienteWhatsAppFake(),
                notificador=NotificadorLogPainel(),
                verify_token="ver-teste",
                app_secret="sec-teste",
                relogio=lambda: AGORA_REF,
            )
            resp = TestClient(app_sqlite).get("/healthz")
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(
                resp.json(),
                {"status": "ok", "fuso_horario": "America/Fortaleza", "banco": "sqlite"},
            )
        finally:
            repo_sqlite.fechar()

        # Caso Postgres
        conn_fake = _ConexaoPostgresSimulada()
        repo_pg = criar_repositorio(
            env={"DATABASE_URL": "postgresql://u:segredo@ep.neon.tech/neondb?sslmode=require"},
            conector_postgres=lambda _u: conn_fake,
        )
        try:
            app_pg = criar_app_servidor(
                config=self.config,
                repositorio=repo_pg,
                panel_token="tok-teste",
                cliente_whatsapp=_ClienteWhatsAppFake(),
                notificador=NotificadorLogPainel(),
                verify_token="ver-teste",
                app_secret="sec-teste",
                relogio=lambda: AGORA_REF,
            )
            resp = TestClient(app_pg).get("/healthz")
            self.assertEqual(resp.status_code, 200)
            body = resp.json()
            self.assertEqual(
                body,
                {"status": "ok", "fuso_horario": "America/Fortaleza", "banco": "postgres"},
            )
            self.assertNotIn("segredo", resp.text)
            self.assertNotIn("neon.tech", resp.text)
        finally:
            repo_pg.fechar()

    def test_migracao_sqlite_para_postgres_eh_idempotente(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            caminho_sqlite = Path(tmpdir) / "origem.db"
            repo_origem = RepositorioSQLite(caminho_sqlite)
            try:
                repo_origem.semear_profissionais_se_vazio(self.config, agora=AGORA_REF)
                repo_origem.salvar_sessao(
                    SessaoConversa(
                        telefone="5585999991111",
                        estado="escolhendo_dia",
                        dados={"servico_id": "corte"},
                        atualizado_em=AGORA_REF,
                    ),
                    AGORA_REF,
                )
                prof_id = self.config.profissionais[0].id
                srv_id = self.config.profissionais[0].servicos[0]
                ag, _ = repo_origem.reservar_com_trava(
                    config=self.config,
                    telefone="5585999991111",
                    servico_id=srv_id,
                    profissional_id=prof_id,
                    inicio=datetime(2026, 12, 26, 11, 0),
                    duracao_minutos=45,
                    agora=AGORA_REF,
                    montar_mensagem_notificacao=lambda cod: f"Migrado {cod}",
                )
                repo_origem.registrar_handoff(
                    telefone="5585999991111",
                    motivo="pediu_atendente",
                    contexto={"estado": "inicio"},
                    agora=AGORA_REF,
                )
                repo_origem.registrar_mensagem_processada(
                    message_id="wamid.mig.1",
                    telefone="5585999991111",
                    resposta_payload={"texto": "oi"},
                    agora=AGORA_REF,
                )
                repo_origem.salvar_evento_calendario(
                    agendamento_codigo=ag.codigo,
                    calendar_id="cal-1",
                    google_event_id="ev-1",
                    agora=AGORA_REF,
                )
                repo_origem.enfileirar_outbox_calendario(
                    operacao="criar",
                    agendamento_codigo=ag.codigo,
                    payload={"codigo": ag.codigo},
                    agora=AGORA_REF,
                )
            finally:
                repo_origem.fechar()

            # Reaproveita a mesma conexão simulada entre execuções (sem fechar o SQLite interno)
            conn_destino = _ConexaoPostgresSimulada()
            conn_destino.close = lambda: None  # type: ignore[method-assign]
            url_fake = "postgresql://u:s@ep.neon.tech/neondb?sslmode=require"

            primeira = migrar_sqlite_para_postgres(
                caminho_sqlite,
                url_fake,
                conector_postgres=lambda _u: conn_destino,
            )
            self.assertEqual(primeira["profissionais"], len(self.config.profissionais))
            self.assertEqual(primeira["sessoes"], 1)
            self.assertEqual(primeira["agendamentos"], 1)
            self.assertEqual(primeira["notificacoes_recepcao"], 1)
            self.assertEqual(primeira["handoffs"], 1)
            self.assertEqual(primeira["mensagens_processadas"], 1)
            self.assertEqual(primeira["calendario_eventos"], 1)
            self.assertEqual(primeira["calendario_outbox"], 1)

            # Segunda execução não duplica absolutamente nada
            segunda = migrar_sqlite_para_postgres(
                caminho_sqlite,
                url_fake,
                conector_postgres=lambda _u: conn_destino,
            )
            self.assertTrue(all(qtd == 0 for qtd in segunda.values()), segunda)
            conn_destino._sqlite.close()


@unittest.skipUnless(
    os.environ.get("TEST_DATABASE_URL"),
    "Defina TEST_DATABASE_URL para executar o teste de concorrência real no Postgres.",
)
class TestConcorrenciaPostgresReal(unittest.TestCase):
    """Equivalente ao teste de dupla marcação da Etapa 3 rodando em Postgres real."""

    def test_dupla_marcacao_concorrente_postgres_garante_apenas_uma_reserva(self) -> None:
        url = os.environ["TEST_DATABASE_URL"]
        config = carregar_config_salao(RAIZ / "salao.yaml")
        prof_id = config.profissionais[0].id
        srv_id = config.profissionais[0].servicos[0]
        slot = datetime(2030, 12, 26, 15, 0)

        repo_a = RepositorioSQLite(database_url=url)
        repo_b = RepositorioSQLite(database_url=url)
        barreira = threading.Barrier(2)
        sucessos: list[str] = []
        conflitos: list[Exception] = []
        trava_lista = threading.Lock()

        def tentar(repo: RepositorioSQLite, tel: str) -> None:
            barreira.wait()
            try:
                ag, _ = repo.reservar_com_trava(
                    config=config,
                    telefone=tel,
                    servico_id=srv_id,
                    profissional_id=prof_id,
                    inicio=slot,
                    duracao_minutos=45,
                    agora=datetime(2030, 12, 26, 8, 0),
                    montar_mensagem_notificacao=lambda cod: f"PG concorrente {cod}",
                )
                with trava_lista:
                    sucessos.append(ag.codigo)
            except ConflitoReservaError as exc:
                with trava_lista:
                    conflitos.append(exc)

        try:
            t1 = threading.Thread(target=tentar, args=(repo_a, "5585999990101"))
            t2 = threading.Thread(target=tentar, args=(repo_b, "5585999990102"))
            t1.start()
            t2.start()
            t1.join()
            t2.join()

            self.assertEqual(len(sucessos), 1)
            self.assertEqual(len(conflitos), 1)
        finally:
            for cod in sucessos:
                repo_a.cancelar_agendamento(cod, datetime(2030, 12, 26, 8, 5))
            repo_a.fechar()
            repo_b.fechar()


if __name__ == "__main__":
    unittest.main()
