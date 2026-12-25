"""Testes do domínio determinístico e motor de disponibilidade (Etapa 1)."""

from __future__ import annotations

import copy
import unittest
from datetime import date, datetime, time, timedelta
from pathlib import Path

import yaml
from pydantic import ValidationError

from salao_bot.config import ConfigSalao, carregar_config_salao
from salao_bot.disponibilidade import (
    AgendamentoExistente,
    buscar_alternativas_mesma_profissional,
    buscar_alternativas_mesmo_horario,
    horario_esta_livre,
    listar_horarios_livres,
)

RAIZ = Path(__file__).resolve().parent.parent
SALAO_YAML = RAIZ / "salao.yaml"

# Datas fixas de referência (dezembro/2026):
# 2026-12-18 = sexta, 2026-12-19 = sábado, 2026-12-20 = domingo,
# 2026-12-21 = segunda, 2026-12-22 = terça, 2026-12-23 = quarta.
AGORA_PADRAO = datetime(2026, 12, 18, 7, 0)
SEXTA = date(2026, 12, 18)
SABADO = date(2026, 12, 19)
DOMINGO = date(2026, 12, 20)
SEGUNDA = date(2026, 12, 21)
TERCA = date(2026, 12, 22)
QUARTA = date(2026, 12, 23)


class ConfigSalaoTests(unittest.TestCase):
    def test_carrega_salao_yaml_mvp_valido(self) -> None:
        config = carregar_config_salao(SALAO_YAML)
        self.assertEqual(len(config.servicos), 9)
        self.assertEqual(len(config.profissionais), 3)
        self.assertTrue(all(s.preco is not None and s.preco > 0 for s in config.servicos))
        self.assertIsNone(config.expediente["dom"])
        self.assertIsNotNone(config.expediente["sab"])

    def test_rejeita_profissional_com_servico_inexistente(self) -> None:
        raw = yaml.safe_load(SALAO_YAML.read_text(encoding="utf-8"))
        raw["profissionais"][0]["servicos"].append("servico_fantasma")
        with self.assertRaises(ValidationError) as ctx:
            ConfigSalao.model_validate(raw)
        self.assertIn("servico_fantasma", str(ctx.exception))

    def test_rejeita_almoco_fora_do_expediente(self) -> None:
        raw = yaml.safe_load(SALAO_YAML.read_text(encoding="utf-8"))
        raw["profissionais"][0]["almoco"] = {"inicio": "08:00", "fim": "09:00"}
        with self.assertRaises(ValidationError) as ctx:
            ConfigSalao.model_validate(raw)
        self.assertIn("fora do expediente", str(ctx.exception))

    def test_rejeita_intervalo_invertido(self) -> None:
        raw = yaml.safe_load(SALAO_YAML.read_text(encoding="utf-8"))
        raw["profissionais"][0]["almoco"] = {"inicio": "13:00", "fim": "12:00"}
        with self.assertRaises(ValidationError):
            ConfigSalao.model_validate(raw)

    def test_rejeita_servico_duplicado(self) -> None:
        raw = yaml.safe_load(SALAO_YAML.read_text(encoding="utf-8"))
        raw["servicos"].append(copy.deepcopy(raw["servicos"][0]))
        with self.assertRaises(ValidationError) as ctx:
            ConfigSalao.model_validate(raw)
        self.assertIn("duplicado", str(ctx.exception))


class MotorDisponibilidadeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = carregar_config_salao(SALAO_YAML)

    def test_slot_ocupado_oculto_e_respiro_respeitado(self) -> None:
        agendamentos = [
            AgendamentoExistente(
                profissional_id="prof_a",
                inicio=datetime.combine(SEXTA, time(10, 0)),
                duracao_minutos=60,
            )
        ]
        slots = listar_horarios_livres(
            self.config,
            servico_id="corte_feminino",
            data_alvo=SEXTA,
            agendamentos=agendamentos,
            agora=AGORA_PADRAO,
            profissional_id="prof_a",
        )
        horarios = {s.inicio.time() for s in slots}

        # Ocupado: 10:00–11:00 com respiro de 10 min antes e depois
        self.assertNotIn(time(10, 0), horarios)
        self.assertNotIn(time(9, 15), horarios)   # terminaria 10:15 (invade)
        self.assertNotIn(time(9, 0), horarios)    # 09:00–10:00 deixa 0 min de respiro
        self.assertNotIn(time(11, 0), horarios)   # 0 min após 11:00 (< 10 min respiro)

        # 11:15 tem 15 min de folga após 11:00, mas corte (60 min) invadiria almoço às 12:00
        self.assertNotIn(time(11, 15), horarios)
        # Após o almoço (12:00–13:00), 13:00 volta a ficar livre
        self.assertIn(time(13, 0), horarios)

    def test_agendamento_cancelado_nao_bloqueia_slot(self) -> None:
        agendamentos = [
            AgendamentoExistente(
                profissional_id="prof_a",
                inicio=datetime.combine(SEXTA, time(10, 0)),
                duracao_minutos=60,
                status="cancelado",
            )
        ]
        self.assertTrue(
            horario_esta_livre(
                self.config,
                servico_id="corte_feminino",
                profissional_id="prof_a",
                inicio=datetime.combine(SEXTA, time(10, 0)),
                agendamentos=agendamentos,
                agora=AGORA_PADRAO,
            )
        )

    def test_servico_longo_nao_cabe_em_buraco_curto(self) -> None:
        # prof_a ocupada 13:00–14:00 e 15:45–19:00 -> buraco entre 14:00 e 15:45 (105 min bruto;
        # descontando 10 min de respiro de cada lado = 85 min úteis).
        # Coloração (120 min) NÃO cabe; Escova (45 min) às 14:15 cabe (14:15–15:00).
        agendamentos = [
            AgendamentoExistente(
                profissional_id="prof_a",
                inicio=datetime.combine(SEXTA, time(9, 0)),
                duracao_minutos=180,  # 09:00–12:00 (manhã inteira ocupada)
            ),
            AgendamentoExistente(
                profissional_id="prof_a",
                inicio=datetime.combine(SEXTA, time(13, 0)),
                duracao_minutos=60,   # 13:00–14:00
            ),
            AgendamentoExistente(
                profissional_id="prof_a",
                inicio=datetime.combine(SEXTA, time(15, 45)),
                duracao_minutos=195,  # 15:45–19:00
            ),
        ]

        slots_coloracao = listar_horarios_livres(
            self.config,
            servico_id="coloracao",
            data_alvo=SEXTA,
            agendamentos=agendamentos,
            agora=AGORA_PADRAO,
            profissional_id="prof_a",
        )
        self.assertEqual(slots_coloracao, [])

        slots_escova = listar_horarios_livres(
            self.config,
            servico_id="escova",
            data_alvo=SEXTA,
            agendamentos=agendamentos,
            agora=AGORA_PADRAO,
            profissional_id="prof_a",
        )
        horarios_escova = {s.inicio.time() for s in slots_escova}
        self.assertIn(time(14, 15), horarios_escova)
        self.assertIn(time(14, 45), horarios_escova)  # 14:45–15:30 + 10 min = 15:40 <= 15:45
        self.assertNotIn(time(15, 0), horarios_escova)  # 15:00–15:45 sem respiro antes de 15:45

    def test_folga_domingo_e_dia_da_semana_bloqueiam(self) -> None:
        # Domingo: salão fechado para todas
        self.assertEqual(
            listar_horarios_livres(
                self.config,
                servico_id="corte_feminino",
                data_alvo=DOMINGO,
                agora=AGORA_PADRAO,
            ),
            [],
        )

        # Segunda: prof_a está de folga, mas prof_c trabalha
        self.assertEqual(
            listar_horarios_livres(
                self.config,
                servico_id="corte_feminino",
                data_alvo=SEGUNDA,
                agora=AGORA_PADRAO,
                profissional_id="prof_a",
            ),
            [],
        )
        slots_segunda = listar_horarios_livres(
            self.config,
            servico_id="corte_feminino",
            data_alvo=SEGUNDA,
            agora=AGORA_PADRAO,
        )
        self.assertTrue(len(slots_segunda) > 0)
        self.assertEqual({s.profissional_id for s in slots_segunda}, {"prof_c"})

    def test_sabado_funciona_para_todas_profissionais(self) -> None:
        slots_cabelo = listar_horarios_livres(
            self.config,
            servico_id="corte_feminino",
            data_alvo=SABADO,
            agora=AGORA_PADRAO,
        )
        self.assertEqual({s.profissional_id for s in slots_cabelo}, {"prof_a", "prof_c"})

        slots_unha = listar_horarios_livres(
            self.config,
            servico_id="manicure",
            data_alvo=SABADO,
            agora=AGORA_PADRAO,
        )
        self.assertEqual({s.profissional_id for s in slots_unha}, {"prof_b"})

    def test_almoco_bloqueia_sobreposicao_e_libera_bordas(self) -> None:
        # prof_a almoça 12:00–13:00; corte dura 60 min
        slots = listar_horarios_livres(
            self.config,
            servico_id="corte_feminino",
            data_alvo=SEXTA,
            agora=AGORA_PADRAO,
            profissional_id="prof_a",
        )
        horarios = {s.inicio.time() for s in slots}
        self.assertIn(time(11, 0), horarios)     # 11:00–12:00 encosta sem invadir
        self.assertNotIn(time(11, 15), horarios) # 11:15–12:15 invade almoço
        self.assertNotIn(time(12, 0), horarios)  # durante almoço
        self.assertNotIn(time(12, 45), horarios) # durante almoço
        self.assertIn(time(13, 0), horarios)     # 13:00–14:00 logo após almoço

    def test_antecedencia_minima_e_janela_maxima_respeitadas(self) -> None:
        # Agora = sexta 10:00; antecedência mínima = 120 min -> primeiro slot >= 12:00
        agora_10h = datetime.combine(SEXTA, time(10, 0))
        slots_hoje = listar_horarios_livres(
            self.config,
            servico_id="corte_feminino",
            data_alvo=SEXTA,
            agora=agora_10h,
            profissional_id="prof_a",
        )
        self.assertTrue(all(s.inicio >= datetime.combine(SEXTA, time(12, 0)) for s in slots_hoje))
        # Como 12:00–13:00 é almoço da prof_a, o primeiro livre é 13:00
        self.assertEqual(slots_hoje[0].inicio, datetime.combine(SEXTA, time(13, 0)))

        # Janela máxima = 30 dias
        data_no_limite = SEXTA + timedelta(days=30)
        if data_no_limite.weekday() == 6:  # domingo
            data_no_limite -= timedelta(days=1)
        self.assertTrue(
            len(
                listar_horarios_livres(
                    self.config,
                    servico_id="escova",
                    data_alvo=data_no_limite,
                    agora=agora_10h,
                )
            )
            > 0
        )

        data_alem_do_limite = SEXTA + timedelta(days=31)
        self.assertEqual(
            listar_horarios_livres(
                self.config,
                servico_id="escova",
                data_alvo=data_alem_do_limite,
                agora=agora_10h,
            ),
            [],
        )

        # Data no passado
        self.assertEqual(
            listar_horarios_livres(
                self.config,
                servico_id="escova",
                data_alvo=SEXTA - timedelta(days=1),
                agora=agora_10h,
            ),
            [],
        )

    def test_agendas_independentes_entre_profissionais(self) -> None:
        agendamentos = [
            AgendamentoExistente(
                profissional_id="prof_b",
                inicio=datetime.combine(SEXTA, time(14, 0)),
                duracao_minutos=45,
            )
        ]
        self.assertTrue(
            horario_esta_livre(
                self.config,
                servico_id="corte_feminino",
                profissional_id="prof_a",
                inicio=datetime.combine(SEXTA, time(14, 0)),
                agendamentos=agendamentos,
                agora=AGORA_PADRAO,
            )
        )

    def test_alternativa_a_mesmo_horario_outras_profissionais_so_opcoes_reais(self) -> None:
        # Sexta 10:00: prof_a ocupada, prof_c livre -> retorna só prof_c
        agendamentos = [
            AgendamentoExistente(
                profissional_id="prof_a",
                inicio=datetime.combine(SEXTA, time(10, 0)),
                duracao_minutos=60,
            )
        ]
        alts = buscar_alternativas_mesmo_horario(
            self.config,
            servico_id="corte_feminino",
            data_alvo=SEXTA,
            horario=time(10, 0),
            agendamentos=agendamentos,
            agora=AGORA_PADRAO,
            profissional_excluida_id="prof_a",
        )
        self.assertEqual([a.profissional_id for a in alts], ["prof_c"])

        # Quarta 10:00: prof_c está de folga -> se excluir prof_a, não inventa alternativa
        alts_quarta = buscar_alternativas_mesmo_horario(
            self.config,
            servico_id="corte_feminino",
            data_alvo=QUARTA,
            horario=time(10, 0),
            agendamentos=[],
            agora=AGORA_PADRAO,
            profissional_excluida_id="prof_a",
        )
        self.assertEqual(alts_quarta, [])

        # Sexta 13:00: prof_c está em almoço (13:00–14:00) -> não pode ser oferecida
        alts_almoco = buscar_alternativas_mesmo_horario(
            self.config,
            servico_id="corte_feminino",
            data_alvo=SEXTA,
            horario=time(13, 0),
            agendamentos=[],
            agora=AGORA_PADRAO,
            profissional_excluida_id="prof_a",
        )
        self.assertEqual(alts_almoco, [])

    def test_alternativa_b_mesma_profissional_proximos_horarios_reais(self) -> None:
        # Sexta 10:00 ocupado na prof_a; cliente queria 10:00 com prof_a
        # Próximos horários livres da prof_a devem pular 10:00–11:10 (ocupado+respiro)
        # e 12:00–13:00 (almoço), começando em 13:00
        agendamentos = [
            AgendamentoExistente(
                profissional_id="prof_a",
                inicio=datetime.combine(SEXTA, time(10, 0)),
                duracao_minutos=60,
            )
        ]
        alts = buscar_alternativas_mesma_profissional(
            self.config,
            servico_id="corte_feminino",
            profissional_id="prof_a",
            data_referencia=SEXTA,
            horario_referencia=time(10, 0),
            agendamentos=agendamentos,
            agora=AGORA_PADRAO,
            limite=3,
        )
        self.assertEqual(len(alts), 3)
        self.assertTrue(all(a.profissional_id == "prof_a" for a in alts))
        self.assertEqual(
            [a.inicio for a in alts],
            [
                datetime.combine(SEXTA, time(13, 0)),
                datetime.combine(SEXTA, time(13, 15)),
                datetime.combine(SEXTA, time(13, 30)),
            ],
        )

    def test_alternativa_b_pula_domingo_e_folga_para_proximo_dia_util(self) -> None:
        # Sábado 18:30 (já não cabe corte de 60 min):
        # Domingo = fechado; Segunda = folga da prof_a -> próximo horário real é Terça 09:00
        alts = buscar_alternativas_mesma_profissional(
            self.config,
            servico_id="corte_feminino",
            profissional_id="prof_a",
            data_referencia=SABADO,
            horario_referencia=time(18, 30),
            agendamentos=[],
            agora=AGORA_PADRAO,
            limite=2,
        )
        self.assertEqual(len(alts), 2)
        self.assertEqual(alts[0].inicio, datetime.combine(TERCA, time(9, 0)))
        self.assertEqual(alts[1].inicio, datetime.combine(TERCA, time(9, 15)))


if __name__ == "__main__":
    unittest.main()
