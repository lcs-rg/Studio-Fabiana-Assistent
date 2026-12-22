"""Testes automatizados da Etapa 2 (máquina de estados, SQLite e simulador)."""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta
from pathlib import Path

from salao_bot.config import ConfigSalao, carregar_config_salao
from salao_bot.conversa import MotorConversa, agora_no_fuso_salao
from salao_bot.disponibilidade import horario_esta_livre
from salao_bot.repositorio import RepositorioSQLite

RAIZ = Path(__file__).resolve().parent.parent
SALAO_YAML = RAIZ / "salao.yaml"

# Sexta-feira 18/12/2026 às 08:00 — sábado 19/12/2026 tem todas as 3 profissionais ativas
AGORA_REF = datetime(2026, 12, 18, 8, 0)


class FluxoConversaTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = carregar_config_salao(SALAO_YAML)
        self.repo = RepositorioSQLite(":memory:")
        self.motor = MotorConversa(
            config=self.config,
            repositorio=self.repo,
            expiracao_sessao_minutos=30,
        )

    def tearDown(self) -> None:
        self.repo.fechar()

    def _agendar_direto(
        self,
        telefone: str,
        *,
        servico_opcao: str = "1",
        prof_opcao: str = "1",
        data_hora: str = "19/12 10:00",
        agora: datetime = AGORA_REF,
    ):
        self.motor.processar_mensagem(telefone, "oi", agora=agora)
        self.motor.processar_mensagem(telefone, servico_opcao, agora=agora)
        self.motor.processar_mensagem(telefone, prof_opcao, agora=agora)
        self.motor.processar_mensagem(telefone, data_hora, agora=agora)
        return self.motor.processar_mensagem(telefone, "1", agora=agora)

    def test_caminho_feliz_confirma_e_notifica_recepcao_exatamente_uma_vez(self) -> None:
        r1 = self.motor.processar_mensagem("5511900000001", "oi", agora=AGORA_REF)
        self.assertEqual(r1.estado, "escolhendo_servico")
        self.assertEqual(len(r1.opcoes), 7)
        self.assertNotIn("R$", r1.texto)  # preco: null -> bot não fala de preço

        r2 = self.motor.processar_mensagem("5511900000001", "1", agora=AGORA_REF)
        self.assertEqual(r2.estado, "escolhendo_profissional")
        self.assertEqual(len(r2.opcoes), 2)  # prof_a e prof_c fazem corte_feminino

        r3 = self.motor.processar_mensagem("5511900000001", "1", agora=AGORA_REF)
        self.assertEqual(r3.estado, "escolhendo_dia")

        r4 = self.motor.processar_mensagem("5511900000001", "19/12", agora=AGORA_REF)
        self.assertEqual(r4.estado, "escolhendo_horario")
        self.assertGreater(len(r4.opcoes), 0)

        r5 = self.motor.processar_mensagem("5511900000001", "10:00", agora=AGORA_REF)
        self.assertEqual(r5.estado, "confirmando")
        self.assertEqual(len(r5.notificacoes), 0)

        r6 = self.motor.processar_mensagem("5511900000001", "1", agora=AGORA_REF)
        self.assertEqual(r6.estado, "inicio")
        self.assertIn("Agendamento confirmado!", r6.texto)
        self.assertIn("Código:", r6.texto)
        self.assertEqual(len(r6.notificacoes), 1)
        self.assertEqual(len(self.repo.listar_notificacoes()), 1)

        ags = self.repo.listar_agendamentos(apenas_confirmados=True)
        self.assertEqual(len(ags), 1)
        self.assertEqual(ags[0].profissional_id, "prof_a")
        self.assertEqual(ags[0].servico_id, "corte_feminino")
        self.assertEqual(ags[0].inicio, datetime(2026, 12, 19, 10, 0))
        self.assertEqual(r6.notificacoes[0].codigo, ags[0].codigo)

    def test_conflito_resolvido_priorizando_horario(self) -> None:
        # Cliente 1 ocupa prof_a às 10:00 no sábado 19/12
        self._agendar_direto("5511900000001", data_hora="19/12 10:00")

        # Cliente 2 pede corte_feminino com prof_a às 10:00 -> conflito
        self.motor.processar_mensagem("5511900000002", "oi", agora=AGORA_REF)
        self.motor.processar_mensagem("5511900000002", "1", agora=AGORA_REF)  # corte_feminino
        self.motor.processar_mensagem("5511900000002", "1", agora=AGORA_REF)  # prof_a
        r_conflito = self.motor.processar_mensagem("5511900000002", "19/12 10:00", agora=AGORA_REF)
        self.assertEqual(r_conflito.estado, "conflito_prioridade")
        self.assertIn("HORÁRIO", r_conflito.texto)
        self.assertIn("PROFISSIONAL", r_conflito.texto)

        # Escolhe 1 = HORÁRIO -> deve oferecer somente prof_c às 10:00
        r_alt = self.motor.processar_mensagem("5511900000002", "1", agora=AGORA_REF)
        self.assertEqual(r_alt.estado, "escolhendo_alternativa")
        self.assertEqual(len(r_alt.opcoes), 1)
        self.assertIn("prof_c|", r_alt.opcoes[0].id)

        r_conf_prompt = self.motor.processar_mensagem("5511900000002", "1", agora=AGORA_REF)
        self.assertEqual(r_conf_prompt.estado, "confirmando")

        r_ok = self.motor.processar_mensagem("5511900000002", "1", agora=AGORA_REF)
        self.assertEqual(r_ok.estado, "inicio")
        self.assertEqual(len(r_ok.notificacoes), 1)
        self.assertEqual(len(self.repo.listar_notificacoes()), 2)

        ags = self.repo.listar_agendamentos_cliente("5511900000002")
        self.assertEqual(len(ags), 1)
        self.assertEqual(ags[0].profissional_id, "prof_c")
        self.assertEqual(ags[0].inicio, datetime(2026, 12, 19, 10, 0))

    def test_conflito_resolvido_priorizando_profissional(self) -> None:
        # Cliente 1 ocupa prof_a às 10:00 (60 min + 10 min respiro -> até 11:10; almoço 12:00-13:00)
        self._agendar_direto("5511900000001", data_hora="19/12 10:00")

        self.motor.processar_mensagem("5511900000002", "oi", agora=AGORA_REF)
        self.motor.processar_mensagem("5511900000002", "1", agora=AGORA_REF)  # corte_feminino
        self.motor.processar_mensagem("5511900000002", "1", agora=AGORA_REF)  # prof_a
        r_conflito = self.motor.processar_mensagem("5511900000002", "19/12 10:00", agora=AGORA_REF)
        self.assertEqual(r_conflito.estado, "conflito_prioridade")

        # Escolhe 2 = PROFISSIONAL -> próximos horários livres reais de prof_a
        # Como 11:15 + 60min = 12:15 (invade almoço 12:00-13:00), o primeiro horário real é 13:00!
        r_alt = self.motor.processar_mensagem("5511900000002", "2", agora=AGORA_REF)
        self.assertEqual(r_alt.estado, "escolhendo_alternativa")
        self.assertGreater(len(r_alt.opcoes), 0)
        self.assertEqual(r_alt.opcoes[0].id, "prof_a|2026-12-19T13:00:00")

        self.motor.processar_mensagem("5511900000002", "1", agora=AGORA_REF)
        r_ok = self.motor.processar_mensagem("5511900000002", "1", agora=AGORA_REF)
        self.assertEqual(r_ok.estado, "inicio")
        ags = self.repo.listar_agendamentos_cliente("5511900000002")
        self.assertEqual(ags[0].profissional_id, "prof_a")
        self.assertEqual(ags[0].inicio, datetime(2026, 12, 19, 13, 0))

    def test_cancelamento_dentro_do_prazo_libera_slot(self) -> None:
        self._agendar_direto("5511900000001", data_hora="19/12 10:00")
        slot_dt = datetime(2026, 12, 19, 10, 0)

        self.assertFalse(
            horario_esta_livre(
                self.config,
                "corte_feminino",
                "prof_a",
                slot_dt,
                agendamentos=self.repo.listar_agendamentos_existentes(),
                agora=AGORA_REF,
            )
        )

        # Cancela 4h antes (19/12 às 06:00) -> permitido (>= 3h)
        agora_cancela = datetime(2026, 12, 19, 6, 0)
        r1 = self.motor.processar_mensagem("5511900000001", "cancelar", agora=agora_cancela)
        self.assertEqual(r1.estado, "cancelando_escolhendo")
        r2 = self.motor.processar_mensagem("5511900000001", "1", agora=agora_cancela)
        self.assertEqual(r2.estado, "cancelando_confirmando")
        r3 = self.motor.processar_mensagem("5511900000001", "1", agora=agora_cancela)
        self.assertEqual(r3.estado, "inicio")
        self.assertIn("cancelado com sucesso", r3.texto)
        self.assertEqual(len(r3.notificacoes), 0)

        # Slot voltou a ficar livre
        self.assertTrue(
            horario_esta_livre(
                self.config,
                "corte_feminino",
                "prof_a",
                slot_dt,
                agendamentos=self.repo.listar_agendamentos_existentes(),
                agora=agora_cancela,
            )
        )

    def test_cancelamento_fora_do_prazo_recusa_e_oferece_humano(self) -> None:
        self._agendar_direto("5511900000001", data_hora="19/12 10:00")

        # Tenta cancelar 2h antes (19/12 às 08:00) -> fora do prazo de 3h
        agora_tarde = datetime(2026, 12, 19, 8, 0)
        r1 = self.motor.processar_mensagem("5511900000001", "cancelar", agora=agora_tarde)
        self.assertEqual(r1.estado, "cancelando_escolhendo")
        r2 = self.motor.processar_mensagem("5511900000001", "1", agora=agora_tarde)
        self.assertEqual(r2.estado, "cancelando_fora_prazo")
        self.assertIn("3h", r2.texto)

        # Agendamento continua ativo
        ags = self.repo.listar_agendamentos_cliente("5511900000001")
        self.assertEqual(len(ags), 1)
        self.assertEqual(ags[0].status, "confirmado")

        # Aceita falar com humano -> registra handoff
        r3 = self.motor.processar_mensagem("5511900000001", "1", agora=agora_tarde)
        self.assertIsNotNone(r3.handoff)
        self.assertEqual(r3.handoff.motivo, "cancelamento_fora_do_prazo")
        self.assertEqual(len(self.repo.listar_handoffs(apenas_pendentes=True)), 1)

    def test_remarcacao_segura_concluida_e_abortada_no_meio(self) -> None:
        self._agendar_direto("5511900000001", data_hora="19/12 10:00")
        original = self.repo.listar_agendamentos_cliente("5511900000001")[0]

        # 1) Inicia remarcação e abandona no meio ("menu") -> original NÃO é perdido
        r1 = self.motor.processar_mensagem("5511900000001", "remarcar", agora=AGORA_REF)
        self.assertEqual(r1.estado, "remarcando_escolhendo")
        r2 = self.motor.processar_mensagem("5511900000001", "1", agora=AGORA_REF)
        self.assertEqual(r2.estado, "escolhendo_dia")
        self.motor.processar_mensagem("5511900000001", "menu", agora=AGORA_REF)

        ainda_ativo = self.repo.obter_agendamento_por_codigo(original.codigo)
        self.assertIsNotNone(ainda_ativo)
        self.assertEqual(ainda_ativo.status, "confirmado")

        # 2) Se outro cliente ocupar o novo horário antes da confirmação final, original continua intacto
        self.motor.processar_mensagem("5511900000001", "remarcar", agora=AGORA_REF)
        self.motor.processar_mensagem("5511900000001", "1", agora=AGORA_REF)
        r_conf = self.motor.processar_mensagem("5511900000001", "19/12 14:00", agora=AGORA_REF)
        self.assertEqual(r_conf.estado, "confirmando")

        # Cliente 2 pega 19/12 14:00 antes da cliente 1 confirmar
        self._agendar_direto("5511900000002", data_hora="19/12 14:00")

        r_falha = self.motor.processar_mensagem("5511900000001", "1", agora=AGORA_REF)
        self.assertEqual(r_falha.estado, "conflito_prioridade")
        self.assertIn("continua mantido", r_falha.texto)
        self.assertEqual(
            self.repo.obter_agendamento_por_codigo(original.codigo).status,
            "confirmado",
        )

        # 3) Agora escolhe 2 (PROFISSIONAL), pega próximo horário livre (15:15) e confirma
        r_alt = self.motor.processar_mensagem("5511900000001", "2", agora=AGORA_REF)
        self.assertEqual(r_alt.estado, "escolhendo_alternativa")
        self.motor.processar_mensagem("5511900000001", "1", agora=AGORA_REF)
        r_ok = self.motor.processar_mensagem("5511900000001", "1", agora=AGORA_REF)
        self.assertEqual(r_ok.estado, "inicio")
        self.assertIn("Remarcação confirmada!", r_ok.texto)
        self.assertEqual(len(r_ok.notificacoes), 1)
        self.assertEqual(r_ok.notificacoes[0].tipo, "remarcacao")

        # Original foi cancelado e existe exatamente 1 ativo novo para cliente 1
        self.assertEqual(
            self.repo.obter_agendamento_por_codigo(original.codigo).status,
            "cancelado",
        )
        ativos_c1 = self.repo.listar_agendamentos_cliente("5511900000001")
        self.assertEqual(len(ativos_c1), 1)
        self.assertNotEqual(ativos_c1[0].codigo, original.codigo)

    def test_fora_do_fluxo_responde_basico_e_handoff_por_insistencia(self) -> None:
        self.motor.processar_mensagem("5511900000003", "oi", agora=AGORA_REF)

        # 1ª fora do fluxo: expediente -> responde só da config e mantém fluxo
        r1 = self.motor.processar_mensagem(
            "5511900000003",
            "qual o horário de funcionamento?",
            agora=AGORA_REF,
        )
        self.assertEqual(r1.estado, "escolhendo_servico")
        self.assertIn("09:00 às 19:00", r1.texto)
        self.assertIn("fechado", r1.texto)
        self.assertIsNone(r1.handoff)

        # 2ª fora do fluxo (insistência): pergunta preço -> faz handoff e não inventa preço
        r2 = self.motor.processar_mensagem(
            "5511900000003",
            "mas quanto custa o corte?",
            agora=AGORA_REF,
        )
        self.assertEqual(r2.estado, "inicio")
        self.assertIsNotNone(r2.handoff)
        self.assertEqual(r2.handoff.motivo, "insistencia_fora_do_fluxo")
        self.assertNotIn("R$", r2.texto)

    def test_handoff_por_nao_entendimento_duas_vezes(self) -> None:
        self.motor.processar_mensagem("5511900000004", "oi", agora=AGORA_REF)

        r1 = self.motor.processar_mensagem("5511900000004", "blablabla", agora=AGORA_REF)
        self.assertEqual(r1.estado, "escolhendo_servico")
        self.assertIsNone(r1.handoff)

        r2 = self.motor.processar_mensagem("5511900000004", "xyz123", agora=AGORA_REF)
        self.assertEqual(r2.estado, "inicio")
        self.assertIsNotNone(r2.handoff)
        self.assertEqual(r2.handoff.motivo, "nao_entendeu_2x")
        self.assertEqual(len(self.repo.listar_handoffs(apenas_pendentes=True)), 1)

    def test_handoff_imediato_por_comando_humano_de_qualquer_estado(self) -> None:
        self.motor.processar_mensagem("5511900000005", "oi", agora=AGORA_REF)
        self.motor.processar_mensagem("5511900000005", "1", agora=AGORA_REF)  # escolhendo_profissional
        r = self.motor.processar_mensagem("5511900000005", "humano", agora=AGORA_REF)
        self.assertEqual(r.estado, "inicio")
        self.assertIsNotNone(r.handoff)
        self.assertEqual(r.handoff.motivo, "solicitacao_cliente")
        self.assertEqual(r.handoff.contexto["estado_anterior"], "escolhendo_profissional")

    def test_servico_com_requer_avaliacao_faz_handoff_sem_confirmar(self) -> None:
        dados = self.config.model_dump()
        for srv in dados["servicos"]:
            if srv["id"] == "coloracao":
                srv["requer_avaliacao"] = True
        config_eval = ConfigSalao.model_validate(dados)
        motor_eval = MotorConversa(config=config_eval, repositorio=self.repo)

        motor_eval.processar_mensagem("5511900000006", "oi", agora=AGORA_REF)
        r = motor_eval.processar_mensagem("5511900000006", "3", agora=AGORA_REF)  # Coloração
        self.assertEqual(r.estado, "inicio")
        self.assertIsNotNone(r.handoff)
        self.assertEqual(r.handoff.motivo, "servico_requer_avaliacao")
        self.assertEqual(len(self.repo.listar_agendamentos()), 0)

    def test_sessao_expirada_recomeca_limpa(self) -> None:
        self.motor.processar_mensagem("5511900000007", "oi", agora=AGORA_REF)
        r_prof = self.motor.processar_mensagem("5511900000007", "1", agora=AGORA_REF)
        self.assertEqual(r_prof.estado, "escolhendo_profissional")

        # 31 minutos depois (> 30 min de expiração)
        depois = AGORA_REF + timedelta(minutes=31)
        r_exp = self.motor.processar_mensagem("5511900000007", "1", agora=depois)
        self.assertTrue(r_exp.sessao_expirada)
        self.assertEqual(r_exp.estado, "escolhendo_servico")
        self.assertIn("expirou", r_exp.texto)

    def test_fuso_horario_iana_usado_no_relogio_padrao(self) -> None:
        agora_salao = agora_no_fuso_salao(self.config)
        self.assertIsNone(agora_salao.tzinfo)
        self.assertEqual(self.config.salao.fuso_horario, "America/Fortaleza")

    def test_menu_inicial_exibe_opcao_atendente_e_servicos_em_1_a_n(self) -> None:
        r = self.motor.processar_mensagem("5511900000008", "oi", agora=AGORA_REF)
        n_servicos = len(self.config.servicos)
        self.assertEqual(len(r.opcoes), n_servicos + 1)
        for idx, srv in enumerate(self.config.servicos, start=1):
            self.assertEqual(r.opcoes[idx - 1].numero, idx)
            self.assertEqual(r.opcoes[idx - 1].id, srv.id)
        ultima = r.opcoes[-1]
        self.assertEqual(ultima.numero, n_servicos + 1)
        self.assertEqual(ultima.id, "humano")
        self.assertEqual(ultima.label, "Falar com uma atendente")
        self.assertIn(f"{n_servicos + 1}. Falar com uma atendente", r.texto)

    def test_escolher_opcao_numerada_atendente_gera_handoff(self) -> None:
        r_menu = self.motor.processar_mensagem("5511900000009", "oi", agora=AGORA_REF)
        numero_atendente = str(len(self.config.servicos) + 1)
        self.assertEqual(r_menu.estado, "escolhendo_servico")

        r_handoff = self.motor.processar_mensagem(
            "5511900000009",
            numero_atendente,
            agora=AGORA_REF,
        )
        self.assertEqual(r_handoff.estado, "inicio")
        self.assertIsNotNone(r_handoff.handoff)
        self.assertEqual(r_handoff.handoff.motivo, "pediu_atendente_menu")
        handoffs = self.repo.listar_handoffs(apenas_pendentes=True)
        self.assertEqual(len(handoffs), 1)
        self.assertEqual(handoffs[0].motivo, "pediu_atendente_menu")


if __name__ == "__main__":
    unittest.main()
