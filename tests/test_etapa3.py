"""Testes automatizados da Etapa 3: trava de reserva, idempotência, fuso e painel."""

from __future__ import annotations

import os
import tempfile
import threading
import unittest
from datetime import datetime
from pathlib import Path

from fastapi.testclient import TestClient

from salao_bot.config import SalaoInfo, carregar_config_salao
from salao_bot.conversa import MotorConversa, RespostaBot, agora_no_fuso_salao
from salao_bot.disponibilidade import horario_esta_livre
from salao_bot.notificacao import NotificadorLogPainel, NotificadorRecepcao
from salao_bot.painel import criar_app_painel, obter_token_painel_env
from salao_bot.repositorio import NotificacaoRegistro, RepositorioSQLite

RAIZ = Path(__file__).resolve().parent.parent
SALAO_YAML = RAIZ / "salao.yaml"

# Sexta 18/12/2026 às 08:00 — sábado 19/12/2026 tem todas as 3 profissionais ativas
AGORA_REF = datetime(2026, 12, 18, 8, 0)


class _NotificadorEspiao(NotificadorRecepcao):
    def __init__(self) -> None:
        self.recebidas: list[NotificacaoRegistro] = []

    def notificar(self, notificacao: NotificacaoRegistro) -> None:
        self.recebidas.append(notificacao)


class Etapa3TravaIdempotenciaPainelTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = carregar_config_salao(SALAO_YAML)

    def test_fuso_padrao_america_fortaleza_em_yaml_config_e_relogio(self) -> None:
        self.assertEqual(self.config.salao.fuso_horario, "America/Fortaleza")
        self.assertEqual(SalaoInfo(nome="Teste").fuso_horario, "America/Fortaleza")
        agora_salao = agora_no_fuso_salao(self.config)
        self.assertIsNone(agora_salao.tzinfo)

    def test_concorrencia_duas_confirmacoes_simultaneas_uma_vence_outra_recebe_alternativas(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "concorrencia.db"
            repo_a = RepositorioSQLite(db_path)
            repo_b = RepositorioSQLite(db_path)
            notificador = NotificadorLogPainel()
            motor_a = MotorConversa(self.config, repo_a, notificador=notificador)
            motor_b = MotorConversa(self.config, repo_b, notificador=notificador)

            try:
                # Ambas as clientes chegam ao estado `confirmando` no mesmo slot (19/12 10:00, prof_a)
                for motor, tel in ((motor_a, "5585900000001"), (motor_b, "5585900000002")):
                    motor.processar_mensagem(tel, "menu", agora=AGORA_REF)
                    motor.processar_mensagem(tel, "1", agora=AGORA_REF)  # Corte feminino
                    motor.processar_mensagem(tel, "1", agora=AGORA_REF)  # Profissional A
                    r_conf = motor.processar_mensagem(tel, "19/12 10:00", agora=AGORA_REF)
                    self.assertEqual(r_conf.estado, "confirmando")

                barreira = threading.Barrier(2)
                resultados: dict[str, RespostaBot] = {}
                erros: list[Exception] = []

                def confirmar_concorrente(motor: MotorConversa, tel: str) -> None:
                    try:
                        barreira.wait(timeout=5)
                        resultados[tel] = motor.processar_mensagem(tel, "1", agora=AGORA_REF)
                    except Exception as exc:  # pragma: no cover - falha explícita no assert
                        erros.append(exc)

                t1 = threading.Thread(target=confirmar_concorrente, args=(motor_a, "5585900000001"))
                t2 = threading.Thread(target=confirmar_concorrente, args=(motor_b, "5585900000002"))
                t1.start()
                t2.start()
                t1.join(timeout=10)
                t2.join(timeout=10)

                self.assertEqual(erros, [])
                self.assertEqual(len(resultados), 2)

                vencedoras = [tel for tel, r in resultados.items() if r.estado == "inicio"]
                perdedoras = [tel for tel, r in resultados.items() if r.estado == "conflito_prioridade"]

                self.assertEqual(len(vencedoras), 1)
                self.assertEqual(len(perdedoras), 1)

                # Somente 1 agendamento e 1 notificação no banco
                self.assertEqual(len(repo_a.listar_agendamentos(apenas_confirmados=True)), 1)
                self.assertEqual(len(repo_a.listar_notificacoes()), 1)
                self.assertEqual(len(notificador.enviadas), 1)

                # A perdedora recebe alternativas reais ao escolher priorizar HORÁRIO (1)
                tel_perdedora = perdedoras[0]
                motor_perdedora = motor_a if tel_perdedora == "5585900000001" else motor_b
                r_alt = motor_perdedora.processar_mensagem(tel_perdedora, "1", agora=AGORA_REF)
                self.assertEqual(r_alt.estado, "escolhendo_alternativa")
                self.assertEqual(len(r_alt.opcoes), 1)
                self.assertIn("prof_c|2026-12-19T10:00:00", r_alt.opcoes[0].id)
            finally:
                repo_a.fechar()
                repo_b.fechar()

    def test_idempotencia_mesmo_message_id_nao_duplica_agendamento_nem_notificacao(self) -> None:
        repo = RepositorioSQLite(":memory:")
        espiao = _NotificadorEspiao()
        motor = MotorConversa(self.config, repo, notificador=espiao)
        try:
            motor.processar_mensagem("5585900000010", "menu", agora=AGORA_REF, message_id="msg-1")
            motor.processar_mensagem("5585900000010", "1", agora=AGORA_REF, message_id="msg-2")
            motor.processar_mensagem("5585900000010", "1", agora=AGORA_REF, message_id="msg-3")
            motor.processar_mensagem("5585900000010", "19/12 10:00", agora=AGORA_REF, message_id="msg-4")

            # Primeira entrega da confirmação
            r_primeira = motor.processar_mensagem(
                "5585900000010",
                "1",
                agora=AGORA_REF,
                message_id="msg-confirm-001",
            )
            self.assertFalse(r_primeira.duplicada)
            self.assertEqual(r_primeira.estado, "inicio")
            self.assertEqual(len(r_primeira.notificacoes), 1)

            # Reentrega duplicada com o mesmo message_id
            r_segunda = motor.processar_mensagem(
                "5585900000010",
                "1",
                agora=AGORA_REF,
                message_id="msg-confirm-001",
            )
            self.assertTrue(r_segunda.duplicada)
            self.assertEqual(r_segunda.estado, "inicio")
            self.assertEqual(r_segunda.texto, r_primeira.texto)
            self.assertEqual(len(r_segunda.notificacoes), 0)

            # Nenhum agendamento ou notificação duplicados
            self.assertEqual(len(repo.listar_agendamentos(apenas_confirmados=True)), 1)
            self.assertEqual(len(repo.listar_notificacoes()), 1)
            self.assertEqual(len(espiao.recebidas), 1)
        finally:
            repo.fechar()

    def test_painel_exige_token_exibe_agenda_handoffs_e_cancela_liberando_slot(self) -> None:
        repo = RepositorioSQLite(":memory:")
        motor = MotorConversa(self.config, repo)
        try:
            # Popula 1 agendamento confirmado e 1 handoff pendente
            motor.processar_mensagem("5585900000021", "menu", agora=AGORA_REF)
            motor.processar_mensagem("5585900000021", "1", agora=AGORA_REF)
            motor.processar_mensagem("5585900000021", "1", agora=AGORA_REF)
            motor.processar_mensagem("5585900000021", "19/12 10:00", agora=AGORA_REF)
            motor.processar_mensagem("5585900000021", "1", agora=AGORA_REF)

            motor.processar_mensagem("5585900000022", "humano", agora=AGORA_REF)

            ag = repo.listar_agendamentos(apenas_confirmados=True)[0]
            handoff = repo.listar_handoffs(apenas_pendentes=True)[0]
            slot_dt = datetime(2026, 12, 19, 10, 0)

            self.assertFalse(
                horario_esta_livre(
                    self.config,
                    "corte_feminino",
                    "prof_a",
                    slot_dt,
                    agendamentos=repo.listar_agendamentos_existentes(),
                    agora=AGORA_REF,
                )
            )

            token_teste = "token-teste-etapa3-valido"
            app = criar_app_painel(config=self.config, repositorio=repo, panel_token=token_teste)
            client = TestClient(app)

            # Sem token ou token inválido -> 401
            self.assertEqual(client.get("/painel").status_code, 401)
            self.assertEqual(client.get("/painel?token=errado").status_code, 401)

            # Com token válido -> 200 exibindo profissional, código, cliente, fuso e handoff
            resp = client.get(f"/painel?token={token_teste}&data=2026-12-19")
            self.assertEqual(resp.status_code, 200)
            self.assertIn("America/Fortaleza", resp.text)
            self.assertIn("Profissional A", resp.text)
            self.assertIn(ag.codigo, resp.text)
            self.assertIn("5585900000021", resp.text)
            self.assertIn("Aguardando atendimento humano (1)", resp.text)
            self.assertIn("5585900000022", resp.text)

            # Cancelamento pelo salão -> 303, registra origem="salao" e libera slot
            resp_cancel = client.post(
                f"/painel/cancelar/{ag.codigo}?token={token_teste}&data=2026-12-19",
                follow_redirects=False,
            )
            self.assertEqual(resp_cancel.status_code, 303)

            ag_apos = repo.obter_agendamento_por_codigo(ag.codigo)
            self.assertIsNotNone(ag_apos)
            self.assertEqual(ag_apos.status, "cancelado")
            self.assertEqual(ag_apos.cancelado_por, "salao")

            self.assertTrue(
                horario_esta_livre(
                    self.config,
                    "corte_feminino",
                    "prof_a",
                    slot_dt,
                    agendamentos=repo.listar_agendamentos_existentes(),
                    agora=AGORA_REF,
                )
            )

            # Resolver handoff pelo painel -> 303 e remove da lista de pendentes
            resp_h = client.post(
                f"/painel/handoff/{handoff.id}/resolver?token={token_teste}&data=2026-12-19",
                follow_redirects=False,
            )
            self.assertEqual(resp_h.status_code, 303)
            self.assertEqual(len(repo.listar_handoffs(apenas_pendentes=True)), 0)
        finally:
            repo.fechar()

    def test_obter_token_painel_env_rejeita_ausente_e_placeholder(self) -> None:
        anterior = os.environ.get("PANEL_TOKEN")
        try:
            os.environ.pop("PANEL_TOKEN", None)
            with self.assertRaises(RuntimeError):
                obter_token_painel_env()

            os.environ["PANEL_TOKEN"] = "TOKEN_PAINEL_FICTICIO_TROCAR"
            with self.assertRaises(RuntimeError):
                obter_token_painel_env()

            os.environ["PANEL_TOKEN"] = "meu-token-real-local"
            self.assertEqual(obter_token_painel_env(), "meu-token-real-local")
        finally:
            if anterior is None:
                os.environ.pop("PANEL_TOKEN", None)
            else:
                os.environ["PANEL_TOKEN"] = anterior


if __name__ == "__main__":
    unittest.main()
