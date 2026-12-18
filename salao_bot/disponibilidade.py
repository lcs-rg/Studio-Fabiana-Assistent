"""Motor de disponibilidade determinístico do salão (Etapa 1).

Funções puras: recebem `ConfigSalao`, agendamentos existentes e `agora`
(timestamp de referência) e devolvem somente horários livres reais.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, datetime, time, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from salao_bot.config import ConfigSalao, ProfissionalConfig, dia_semana_de_data


class AgendamentoExistente(BaseModel):
    """Representa um agendamento já existente na agenda de uma profissional."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    profissional_id: str = Field(min_length=1)
    inicio: datetime
    duracao_minutos: int = Field(gt=0, le=600)
    status: Literal["confirmado", "cancelado"] = "confirmado"

    @property
    def fim(self) -> datetime:
        return self.inicio + timedelta(minutes=self.duracao_minutos)


class SlotLivre(BaseModel):
    """Horário livre real calculado pelo motor de disponibilidade."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    profissional_id: str
    profissional_nome: str
    servico_id: str
    inicio: datetime
    fim: datetime


AlternativaHorario = SlotLivre


def _normalizar_naive(dt: datetime) -> datetime:
    """Normaliza datetimes para comparação consistente no horário local do salão."""
    return dt.replace(tzinfo=None) if dt.tzinfo is not None else dt


def _dentro_da_janela(config: ConfigSalao, data_alvo: date, agora: datetime) -> bool:
    hoje = agora.date()
    limite_max = hoje + timedelta(days=config.regras.janela_maxima_dias)
    return hoje <= data_alvo <= limite_max


def _slot_valido_para_profissional(
    config: ConfigSalao,
    prof: ProfissionalConfig,
    duracao_minutos: int,
    cand_inicio: datetime,
    agendamentos_prof_dia: list[AgendamentoExistente],
    agora: datetime,
) -> bool:
    """Valida um único horário candidato contra todas as regras do salão."""
    data_alvo = cand_inicio.date()
    if not _dentro_da_janela(config, data_alvo, agora):
        return False

    dia = dia_semana_de_data(data_alvo)
    expediente = config.expediente[dia]
    if expediente is None or dia in prof.folgas:
        return False

    antecedencia = timedelta(minutes=config.regras.antecedencia_minima_minutos)
    if cand_inicio < agora + antecedencia:
        return False

    exp_inicio = datetime.combine(data_alvo, expediente.inicio)
    exp_fim = datetime.combine(data_alvo, expediente.fim)
    cand_fim = cand_inicio + timedelta(minutes=duracao_minutos)

    if cand_inicio < exp_inicio or cand_fim > exp_fim:
        return False

    almoco_inicio = datetime.combine(data_alvo, prof.almoco.inicio)
    almoco_fim = datetime.combine(data_alvo, prof.almoco.fim)
    if cand_inicio < almoco_fim and cand_fim > almoco_inicio:
        return False

    respiro = timedelta(minutes=config.regras.respiro_minutos)
    for ag in agendamentos_prof_dia:
        ag_inicio = _normalizar_naive(ag.inicio)
        ag_fim = _normalizar_naive(ag.fim)
        if cand_inicio < ag_fim + respiro and cand_fim + respiro > ag_inicio:
            return False

    return True


def _filtrar_agendamentos_dia(
    agendamentos: Iterable[AgendamentoExistente],
    profissional_id: str,
    data_alvo: date,
) -> list[AgendamentoExistente]:
    return [
        ag
        for ag in agendamentos
        if ag.status == "confirmado"
        and ag.profissional_id == profissional_id
        and _normalizar_naive(ag.inicio).date() == data_alvo
    ]


def horario_esta_livre(
    config: ConfigSalao,
    servico_id: str,
    profissional_id: str,
    inicio: datetime,
    agendamentos: Iterable[AgendamentoExistente] = (),
    agora: datetime | None = None,
) -> bool:
    """Verifica se um horário exato está livre para determinada profissional e serviço."""
    servico = config.obter_servico(servico_id)
    prof = config.obter_profissional(profissional_id)
    if servico_id not in prof.servicos:
        return False

    ref_agora = _normalizar_naive(agora or datetime.now())
    cand_inicio = _normalizar_naive(inicio)
    ags_dia = _filtrar_agendamentos_dia(agendamentos, prof.id, cand_inicio.date())

    return _slot_valido_para_profissional(
        config=config,
        prof=prof,
        duracao_minutos=servico.duracao_minutos,
        cand_inicio=cand_inicio,
        agendamentos_prof_dia=ags_dia,
        agora=ref_agora,
    )


def listar_horarios_livres(
    config: ConfigSalao,
    servico_id: str,
    data_alvo: date,
    agendamentos: Iterable[AgendamentoExistente] = (),
    agora: datetime | None = None,
    profissional_id: str | None = None,
) -> list[SlotLivre]:
    """Devolve todos os horários livres reais para um serviço em uma data."""
    servico = config.obter_servico(servico_id)
    ref_agora = _normalizar_naive(agora or datetime.now())

    if not _dentro_da_janela(config, data_alvo, ref_agora):
        return []

    dia = dia_semana_de_data(data_alvo)
    expediente = config.expediente[dia]
    if expediente is None:
        return []

    if profissional_id is not None:
        prof = config.obter_profissional(profissional_id)
        if servico_id not in prof.servicos:
            return []
        profissionais = [prof]
    else:
        profissionais = config.profissionais_do_servico(servico_id)

    lista_agendamentos = list(agendamentos)
    passo = timedelta(minutes=config.regras.passo_grade_minutos)
    duracao = timedelta(minutes=servico.duracao_minutos)
    exp_inicio = datetime.combine(data_alvo, expediente.inicio)
    exp_fim = datetime.combine(data_alvo, expediente.fim)

    livres: list[SlotLivre] = []
    for prof in profissionais:
        if dia in prof.folgas:
            continue

        ags_dia = _filtrar_agendamentos_dia(lista_agendamentos, prof.id, data_alvo)
        cursor = exp_inicio
        while cursor + duracao <= exp_fim:
            if _slot_valido_para_profissional(
                config=config,
                prof=prof,
                duracao_minutos=servico.duracao_minutos,
                cand_inicio=cursor,
                agendamentos_prof_dia=ags_dia,
                agora=ref_agora,
            ):
                livres.append(
                    SlotLivre(
                        profissional_id=prof.id,
                        profissional_nome=prof.nome,
                        servico_id=servico.id,
                        inicio=cursor,
                        fim=cursor + duracao,
                    )
                )
            cursor += passo

    livres.sort(key=lambda s: (s.inicio, s.profissional_id))
    return livres


def buscar_alternativas_mesmo_horario(
    config: ConfigSalao,
    servico_id: str,
    data_alvo: date,
    horario: time,
    agendamentos: Iterable[AgendamentoExistente] = (),
    agora: datetime | None = None,
    profissional_excluida_id: str | None = None,
) -> list[AlternativaHorario]:
    """Alternativa (a): mesmo dia e horário, outras profissionais livres que fazem o serviço."""
    servico = config.obter_servico(servico_id)
    ref_agora = _normalizar_naive(agora or datetime.now())
    inicio_desejado = datetime.combine(data_alvo, horario)
    duracao = timedelta(minutes=servico.duracao_minutos)
    lista_agendamentos = list(agendamentos)

    alternativas: list[AlternativaHorario] = []
    for prof in config.profissionais_do_servico(servico_id):
        if profissional_excluida_id is not None and prof.id == profissional_excluida_id:
            continue
        if horario_esta_livre(
            config=config,
            servico_id=servico_id,
            profissional_id=prof.id,
            inicio=inicio_desejado,
            agendamentos=lista_agendamentos,
            agora=ref_agora,
        ):
            alternativas.append(
                AlternativaHorario(
                    profissional_id=prof.id,
                    profissional_nome=prof.nome,
                    servico_id=servico.id,
                    inicio=inicio_desejado,
                    fim=inicio_desejado + duracao,
                )
            )

    alternativas.sort(key=lambda s: s.profissional_id)
    return alternativas


def buscar_alternativas_mesma_profissional(
    config: ConfigSalao,
    servico_id: str,
    profissional_id: str,
    data_referencia: date,
    horario_referencia: time | None = None,
    agendamentos: Iterable[AgendamentoExistente] = (),
    agora: datetime | None = None,
    limite: int = 5,
    dias_busca: int = 14,
) -> list[AlternativaHorario]:
    """Alternativa (b): mesma profissional, próximos horários livres reais."""
    if limite <= 0:
        return []

    config.obter_servico(servico_id)
    prof = config.obter_profissional(profissional_id)
    if servico_id not in prof.servicos:
        return []

    ref_agora = _normalizar_naive(agora or datetime.now())
    lista_agendamentos = list(agendamentos)
    limite_janela = ref_agora.date() + timedelta(days=config.regras.janela_maxima_dias)
    data_inicio = max(data_referencia, ref_agora.date())
    data_fim = min(data_inicio + timedelta(days=max(dias_busca, 0)), limite_janela)

    alternativas: list[AlternativaHorario] = []
    dia_atual = data_inicio
    while dia_atual <= data_fim and len(alternativas) < limite:
        slots_dia = listar_horarios_livres(
            config=config,
            servico_id=servico_id,
            data_alvo=dia_atual,
            agendamentos=lista_agendamentos,
            agora=ref_agora,
            profissional_id=profissional_id,
        )
        for slot in slots_dia:
            if (
                horario_referencia is not None
                and dia_atual == data_referencia
                and slot.inicio.time() <= horario_referencia
            ):
                continue
            alternativas.append(slot)
            if len(alternativas) >= limite:
                break
        dia_atual += timedelta(days=1)

    return alternativas
