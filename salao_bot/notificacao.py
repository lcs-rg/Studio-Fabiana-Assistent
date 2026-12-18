"""Interface de notificação à recepcionista do caixa (Etapa 3).

Mantém o envio desacoplado do fluxo conversacional: no MVP usa log/painel
(`NotificadorLogPainel`); na Etapa 4 basta plugar a implementação WhatsApp
sem alterar a máquina de estados.
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod

from salao_bot.repositorio import NotificacaoRegistro

logger = logging.getLogger("salao_bot.notificacao")


class NotificadorRecepcao(ABC):
    """Contrato para notificar a recepcionista do caixa a cada agendamento."""

    @abstractmethod
    def notificar(self, notificacao: NotificacaoRegistro) -> None:
        """Dispara ou registra a notificação para a recepcionista."""


class NotificadorLogPainel(NotificadorRecepcao):
    """Implementação do MVP: registra em log estruturado (painel lê do SQLite)."""

    def __init__(self) -> None:
        self.enviadas: list[NotificacaoRegistro] = []

    def notificar(self, notificacao: NotificacaoRegistro) -> None:
        self.enviadas.append(notificacao)
        logger.info("Notificação à recepção [%s]: %s", notificacao.codigo, notificacao.mensagem)
