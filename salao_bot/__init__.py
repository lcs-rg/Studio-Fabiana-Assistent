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
from salao_bot.conversa import (
    MotorConversa,
    OpcaoResposta,
    RespostaBot,
    agora_no_fuso_salao,
)
from salao_bot.disponibilidade import (
    AgendamentoExistente,
    AlternativaHorario,
    SlotLivre,
    buscar_alternativas_mesma_profissional,
    buscar_alternativas_mesmo_horario,
    horario_esta_livre,
    listar_horarios_livres,
)
from salao_bot.repositorio import (
    AgendamentoRegistro,
    HandoffRegistro,
    NotificacaoRegistro,
    RepositorioSQLite,
    SessaoConversa,
)

__all__ = [
    "AgendamentoExistente",
    "AgendamentoRegistro",
    "AlternativaHorario",
    "ConfigSalao",
    "DiaSemana",
    "HandoffRegistro",
    "IntervaloHorario",
    "MotorConversa",
    "NotificacaoRegistro",
    "OpcaoResposta",
    "ProfissionalConfig",
    "RegrasConfig",
    "RepositorioSQLite",
    "RespostaBot",
    "SalaoInfo",
    "ServicoConfig",
    "SessaoConversa",
    "SlotLivre",
    "agora_no_fuso_salao",
    "buscar_alternativas_mesma_profissional",
    "buscar_alternativas_mesmo_horario",
    "carregar_config_salao",
    "horario_esta_livre",
    "listar_horarios_livres",
]
