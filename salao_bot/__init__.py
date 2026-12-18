"""Domínio determinístico do bot de agendamento do salão."""

from salao_bot.config import (
    ConfigSalao,
    DiaSemana,
    IntervaloHorario,
    ProfissionalConfig,
    RegrasConfig,
    SalaoInfo,
    ServicoConfig,
    carregar_config_salao,
)
from salao_bot.disponibilidade import (
    AgendamentoExistente,
    AlternativaHorario,
    SlotLivre,
    buscar_alternativas_mesma_profissional,
    buscar_alternativas_mesmo_horario,
    listar_horarios_livres,
)

__all__ = [
    "AgendamentoExistente",
    "AlternativaHorario",
    "ConfigSalao",
    "DiaSemana",
    "IntervaloHorario",
    "ProfissionalConfig",
    "RegrasConfig",
    "SalaoInfo",
    "ServicoConfig",
    "SlotLivre",
    "buscar_alternativas_mesma_profissional",
    "buscar_alternativas_mesmo_horario",
    "carregar_config_salao",
    "listar_horarios_livres",
]
