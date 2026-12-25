"""Máquina de estados e fluxo conversacional determinístico (Etapa 2).

Sem LLM e sem dependência da Meta: todas as decisões de disponibilidade,
conflitos, alternativas, cancelamento e remarcação vêm do motor determinístico
(`salao_bot.disponibilidade`) e do `salao.yaml`.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field

from salao_bot.config import (
    DIAS_SEMANA_ORDEM,
    ConfigSalao,
    DiaSemana,
    ProfissionalConfig,
    ServicoConfig,
    dia_semana_de_data,
)
from salao_bot.disponibilidade import (
    AlternativaHorario,
    SlotLivre,
    buscar_alternativas_mesma_profissional,
    buscar_alternativas_mesmo_horario,
    horario_esta_livre,
    listar_horarios_livres,
)
from salao_bot.notificacao import NotificadorLogPainel, NotificadorRecepcao
from salao_bot.rag import IndiceRAGLocal
from salao_bot.repositorio import (
    AgendamentoRegistro,
    ConflitoReservaError,
    HandoffRegistro,
    NotificacaoRegistro,
    RepositorioSQLite,
    SessaoConversa,
)
from salao_bot.ui_tema import mascarar_telefone

logger = logging.getLogger(__name__)

_COMANDOS_ABRIR_MENU = {
    "menu",
    "/menu",
    "agendar",
    "marcar",
    "marcar horario",
    "quero agendar",
    "quero marcar",
    "agendamento",
    "fazer agendamento",
    "ver menu",
    "ver servicos",
    "servicos",
    "opcoes",
}

MENSAGEM_ENCERRAMENTO_INATIVIDADE = (
    "Observamos que não houve mais interação no chat, e por isso vamos finalizar "
    "o atendimento por aqui. Mas fique à vontade para nos procurar caso precise de "
    "qualquer coisa.\n\n"
    "Atendimento finalizado! Digite uma nota de 1 a 5 para avaliar o atendimento, "
    "sendo 5 a melhor pontuação. Contamos com sua opinião!"
)


def _extrair_primeiro_nome(nome_bruto: str | None) -> str | None:
    """Extrai o primeiro nome legível do perfil WhatsApp (ignora números/símbolos)."""
    if not nome_bruto:
        return None
    for parte in nome_bruto.strip().split():
        limpa = re.sub(r"[^A-Za-zÀ-ÖØ-öø-ÿ'-]", "", parte)
        if len(limpa) >= 2:
            return limpa[0].upper() + limpa[1:]
    return None


def _texto_incompreensivel(texto_limpo: str, texto_norm: str) -> bool:
    """Identifica entradas curtas ou sem palavras legíveis (ex.: '???', '123', 'xkcd')."""
    if not texto_norm:
        return True
    palavras_letras = re.findall(r"[a-z]{2,}", texto_norm)
    if not palavras_letras:
        return True
    # Uma única palavra curta sem vogal (ex.: 'kkkk', 'asdf', 'xyz')
    if len(palavras_letras) == 1:
        p = palavras_letras[0]
        if len(p) <= 2:
            return True
        if not any(v in p for v in "aeiou"):
            return True
        if len(set(p)) <= 2 and len(p) >= 3:
            return True
    return False

_NOMES_DIAS: dict[DiaSemana, str] = {
    "seg": "seg",
    "ter": "ter",
    "qua": "qua",
    "qui": "qui",
    "sex": "sex",
    "sab": "sáb",
    "dom": "dom",
}

_NOMES_DIAS_COMPLETOS: dict[DiaSemana, str] = {
    "seg": "segunda-feira",
    "ter": "terça-feira",
    "qua": "quarta-feira",
    "qui": "quinta-feira",
    "sex": "sexta-feira",
    "sab": "sábado",
    "dom": "domingo",
}

_MAX_SLOTS_EXIBIDOS = 12
_MAX_DIAS_EXIBIDOS = 6


class OpcaoResposta(BaseModel):
    """Opção numerada exibida ao cliente (no WhatsApp vira botão ou lista)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    numero: int
    id: str
    label: str
    descricao: str | None = None


class RespostaBot(BaseModel):
    """Resultado determinístico de um turno da conversa."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    texto: str
    opcoes: list[OpcaoResposta] = Field(default_factory=list)
    estado: str
    notificacoes: list[NotificacaoRegistro] = Field(default_factory=list)
    handoff: HandoffRegistro | None = None
    sessao_expirada: bool = False
    duplicada: bool = False


def agora_no_fuso_salao(config: ConfigSalao) -> datetime:
    """Retorna o horário local atual no fuso IANA explícito do `salao.yaml`."""
    tz = ZoneInfo(config.salao.fuso_horario)
    return datetime.now(tz).replace(tzinfo=None)


def _normalizar_naive(dt: datetime) -> datetime:
    return dt.replace(tzinfo=None) if dt.tzinfo is not None else dt


def _normalizar_texto(texto: str) -> str:
    sem_acento = "".join(
        ch
        for ch in unicodedata.normalize("NFKD", texto)
        if not unicodedata.combining(ch)
    )
    return re.sub(r"\s+", " ", sem_acento.strip().lower())


def _formatar_data(d: date) -> str:
    sigla = _NOMES_DIAS[dia_semana_de_data(d)]
    return f"{d.strftime('%d/%m/%Y')} ({sigla})"


def _formatar_data_hora(dt: datetime) -> str:
    return f"{_formatar_data(dt.date())} às {dt.strftime('%H:%M')}"


def _formatar_servico(servico: ServicoConfig) -> str:
    texto = f"{servico.nome} ({servico.duracao_minutos} min)"
    preco_fmt = servico.formatar_preco()
    if preco_fmt:
        texto += f" — {preco_fmt}"
    return texto


def _formatar_opcoes(opcoes: list[OpcaoResposta]) -> str:
    return "\n".join(f"{op.numero}. {op.label}" for op in opcoes)


def _parse_horario(texto: str) -> time | None:
    """Interpreta horários como `10:00`, `9:30`, `14h`, `14h30`, `às 10:00`."""
    norm = _normalizar_texto(texto)
    m = re.fullmatch(r"(?:as\s+)?(\d{1,2})(?::(\d{2})|h(\d{2})?)", norm)
    if not m:
        return None
    hora = int(m.group(1))
    minuto_str = m.group(2) if m.group(2) is not None else (m.group(3) or "00")
    minuto = int(minuto_str)
    if not (0 <= hora <= 23 and 0 <= minuto <= 59):
        return None
    return time(hora, minuto)


def _parse_data_e_hora_opcional(
    texto: str,
    agora: datetime,
) -> tuple[date | None, time | None]:
    """Interpreta datas (`DD/MM`, `DD/MM/YYYY`, `YYYY-MM-DD`, `hoje`, `amanha`) com hora opcional."""
    norm = _normalizar_texto(texto)
    hoje = agora.date()

    # Separa possível horário no fim (ex.: "20/12 10:00", "amanha as 14h30")
    horario: time | None = None
    m_hora = re.search(r"(?:\s+(?:as\s+)?)(\d{1,2}(?::\d{2}|h(?:\d{2})?))$", norm)
    parte_data = norm
    if m_hora:
        horario = _parse_horario(m_hora.group(1))
        if horario is not None:
            parte_data = norm[: m_hora.start()].strip()

    if parte_data == "hoje":
        return hoje, horario
    if parte_data == "amanha":
        return hoje + timedelta(days=1), horario

    m_iso = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", parte_data)
    if m_iso:
        try:
            return date(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))), horario
        except ValueError:
            return None, None

    m_br = re.fullmatch(r"(\d{1,2})/(\d{1,2})(?:/(\d{4}))?", parte_data)
    if m_br:
        dia = int(m_br.group(1))
        mes = int(m_br.group(2))
        ano = int(m_br.group(3)) if m_br.group(3) else hoje.year
        try:
            d = date(ano, mes, dia)
            if m_br.group(3) is None and d < hoje - timedelta(days=1):
                d = date(ano + 1, mes, dia)
            return d, horario
        except ValueError:
            return None, None

    return None, None


def _detectar_fora_do_fluxo(texto_norm: str) -> str | None:
    """Identifica perguntas básicas fora do fluxo que podem ser respondidas via `salao.yaml`."""
    if any(
        termo in texto_norm
        for termo in ("preco", "valor", "quanto custa", "quanto e", "tabela de preco")
    ):
        return "preco"
    if any(
        termo in texto_norm
        for termo in (
            "horario de funcionamento",
            "que horas abre",
            "que horas fecha",
            "expediente",
            "funcionamento",
            "abre domingo",
            "abre sabado",
            "funciona domingo",
            "funciona sabado",
        )
    ):
        return "expediente"
    if any(
        termo in texto_norm
        for termo in (
            "quais servicos",
            "que servicos",
            "servicos voces",
            "quanto tempo dura",
            "duracao",
            "o que voces fazem",
        )
    ):
        return "servicos"
    return None


class MotorConversa:
    """Orquestrador determinístico do fluxo conversacional por telefone."""

    def __init__(
        self,
        config: ConfigSalao,
        repositorio: RepositorioSQLite,
        *,
        expiracao_sessao_minutos: int | None = None,
        notificador: NotificadorRecepcao | None = None,
        sincronizador_calendario: Any | None = None,
        indice_rag: IndiceRAGLocal | None = None,
    ) -> None:
        self._config_base = config
        self.repo = repositorio
        self.repo.semear_profissionais_se_vazio(config)
        self.expiracao_sessao_minutos = (
            expiracao_sessao_minutos
            if expiracao_sessao_minutos is not None
            else config.regras.inatividade_encerramento_minutos
        )
        self.notificador: NotificadorRecepcao = notificador or NotificadorLogPainel()
        self.sincronizador_calendario = sincronizador_calendario
        self.rag: IndiceRAGLocal = (
            indice_rag
            if indice_rag is not None
            else IndiceRAGLocal(nome_salao=config.salao.nome)
        )

    def encerrar_conversas_inativas(
        self,
        *,
        agora: datetime | None = None,
        excluir_telefone: str | None = None,
    ) -> list[tuple[str, str]]:
        """Encerra conversas sem interação além do tempo configurado e pede nota 1-5 uma única vez.

        Não encerra conversas em `aguardando_humano`, conversas ativas dentro do
        prazo de inatividade nem conversas que já receberam pedido de avaliação.
        """
        ref_agora = _normalizar_naive(agora or agora_no_fuso_salao(self.config))
        elegiveis = self.repo.listar_sessoes_para_encerrar(
            agora=ref_agora,
            inatividade_minutos=self.expiracao_sessao_minutos,
            excluir_telefone=excluir_telefone,
        )
        disparos: list[tuple[str, str]] = []
        for sessao in elegiveis:
            dados_avaliacao: dict[str, Any] = {
                "houve_agendamento": bool(sessao.dados.get("houve_agendamento")),
            }
            if "duvida_rag_respondida" in sessao.dados:
                dados_avaliacao["duvida_rag_respondida"] = sessao.dados["duvida_rag_respondida"]
            if sessao.dados.get("nome_cliente"):
                dados_avaliacao["nome_cliente"] = sessao.dados["nome_cliente"]
            sessao.estado = "aguardando_avaliacao"
            sessao.dados = dados_avaliacao
            self.repo.salvar_sessao(sessao, ref_agora)
            disparos.append((sessao.telefone, MENSAGEM_ENCERRAMENTO_INATIVIDADE))
        return disparos

    @property
    def config(self) -> ConfigSalao:
        return self.repo.config_efetiva(self._config_base)

    def _obter_profissional_qualquer(self, profissional_id: str) -> ProfissionalConfig:
        reg = self.repo.obter_profissional(profissional_id)
        if reg is not None:
            return reg.para_config()
        return self._config_base.obter_profissional(profissional_id)

    def processar_mensagem(
        self,
        telefone: str,
        texto: str,
        *,
        agora: datetime | None = None,
        message_id: str | None = None,
        nome_cliente: str | None = None,
    ) -> RespostaBot:
        ref_agora = _normalizar_naive(agora or agora_no_fuso_salao(self.config))

        if message_id is not None:
            ja_processada = self.repo.obter_mensagem_processada(message_id)
            if ja_processada is not None:
                return RespostaBot(
                    texto=ja_processada["texto"],
                    opcoes=[OpcaoResposta.model_validate(op) for op in ja_processada.get("opcoes", [])],
                    estado=ja_processada["estado"],
                    notificacoes=[],
                    handoff=None,
                    sessao_expirada=False,
                    duplicada=True,
                )

        resposta = self._processar_turno(
            telefone=telefone,
            texto=texto,
            ref_agora=ref_agora,
            nome_cliente=nome_cliente,
        )

        if message_id is not None:
            self.repo.registrar_mensagem_processada(
                message_id=message_id,
                telefone=telefone,
                resposta_payload={
                    "texto": resposta.texto,
                    "opcoes": [op.model_dump() for op in resposta.opcoes],
                    "estado": resposta.estado,
                },
                agora=ref_agora,
            )

        for notif in resposta.notificacoes:
            self.notificador.notificar(notif)

        return resposta

    def _processar_turno(
        self,
        *,
        telefone: str,
        texto: str,
        ref_agora: datetime,
        nome_cliente: str | None = None,
    ) -> RespostaBot:
        sessao, expirou = self.repo.carregar_sessao(
            telefone=telefone,
            agora=ref_agora,
            expiracao_minutos=self.expiracao_sessao_minutos,
        )

        primeiro_nome = _extrair_primeiro_nome(nome_cliente)
        if primeiro_nome:
            sessao.dados["nome_cliente"] = primeiro_nome
        elif "nome_cliente" in sessao.dados:
            primeiro_nome = _extrair_primeiro_nome(str(sessao.dados.get("nome_cliente") or ""))

        texto_limpo = texto.strip()
        texto_norm = _normalizar_texto(texto_limpo)

        # Quando a conversa foi transferida para atendimento humano, o bot fica em silêncio:
        # mensagens seguintes não reiniciam o menu nem duplicam o handoff; só volta se digitar 'menu'.
        if sessao.estado == "aguardando_humano":
            if texto_norm in {"menu", "/menu"}:
                sessao.estado = "inicio"
                sessao.dados = {}
                return self._iniciar_agendamento(
                    sessao=sessao,
                    agora=ref_agora,
                    prefixo=(
                        f"Você voltou para a assistente virtual do {self.config.salao.nome}."
                    ),
                )
            return self._salvar_e_responder(
                sessao,
                ref_agora,
                texto="",
                opcoes=[],
            )

        # Comandos globais acessíveis de qualquer estado
        if texto_norm in {
            "humano",
            "/humano",
            "atendente",
            "dona",
            "falar com humano",
            "falar com pessoa",
            "falar com uma pessoa",
            "falar com atendente",
            "falar com uma atendente",
            "quero falar com humano",
        }:
            return self._executar_handoff(
                sessao=sessao,
                motivo="solicitacao_cliente",
                ultima_mensagem=texto_limpo,
                agora=ref_agora,
                sessao_expirada=expirou,
            )

        if texto_norm in {"cancelar", "/cancelar", "desmarcar", "quero cancelar"}:
            return self._iniciar_cancelamento(
                sessao=sessao,
                agora=ref_agora,
                sessao_expirada=expirou,
            )

        if texto_norm in {"remarcar", "/remarcar", "reagendar", "quero remarcar"}:
            return self._iniciar_remarcacao(
                sessao=sessao,
                agora=ref_agora,
                sessao_expirada=expirou,
            )

        if texto_norm in {"menu", "/menu", "inicio", "recomecar", "voltar ao inicio"}:
            dados_preservados: dict[str, Any] = {}
            if primeiro_nome:
                dados_preservados["nome_cliente"] = primeiro_nome
            if "duvida_rag_respondida" in sessao.dados:
                dados_preservados["duvida_rag_respondida"] = sessao.dados["duvida_rag_respondida"]
            sessao.estado = "inicio"
            sessao.dados = dados_preservados
            return self._iniciar_agendamento(
                sessao=sessao,
                agora=ref_agora,
                prefixo=None if texto_norm in {"menu", "/menu"} else "Tudo bem, vamos voltar ao início.",
                sessao_expirada=expirou,
            )

        # Se ficou inativa por tempo demais, envia saudação curta e volta para aguardando_intencao
        if expirou:
            return self._saudacao_curta(
                sessao=sessao,
                agora=ref_agora,
                nome_cliente=primeiro_nome,
                prefixo="Faz um tempinho que paramos por aqui.",
                sessao_expirada=True,
            )

        handlers = {
            "inicio": self._estado_inicio,
            "aguardando_intencao": self._estado_aguardando_intencao,
            "aguardando_avaliacao": self._estado_aguardando_avaliacao,
            "escolhendo_servico": self._estado_escolhendo_servico,
            "escolhendo_profissional": self._estado_escolhendo_profissional,
            "escolhendo_dia": self._estado_escolhendo_dia,
            "escolhendo_horario": self._estado_escolhendo_horario,
            "conflito_prioridade": self._estado_conflito_prioridade,
            "escolhendo_alternativa": self._estado_escolhendo_alternativa,
            "confirmando": self._estado_confirmando,
            "cancelando_escolhendo": self._estado_cancelando_escolhendo,
            "cancelando_confirmando": self._estado_cancelando_confirmando,
            "cancelando_fora_prazo": self._estado_cancelando_fora_prazo,
            "remarcando_escolhendo": self._estado_remarcando_escolhendo,
        }
        handler = handlers.get(sessao.estado, self._estado_inicio)
        return handler(sessao, texto_limpo, texto_norm, ref_agora)

    # --- Helpers de estado e resposta ---

    def _salvar_e_responder(
        self,
        sessao: SessaoConversa,
        agora: datetime,
        *,
        texto: str,
        opcoes: list[OpcaoResposta] | None = None,
        notificacoes: list[NotificacaoRegistro] | None = None,
        handoff: HandoffRegistro | None = None,
        sessao_expirada: bool = False,
    ) -> RespostaBot:
        self.repo.salvar_sessao(sessao, agora)
        return RespostaBot(
            texto=texto,
            opcoes=opcoes or [],
            estado=sessao.estado,
            notificacoes=notificacoes or [],
            handoff=handoff,
            sessao_expirada=sessao_expirada,
        )

    def _resetar_contadores_erro(self, sessao: SessaoConversa) -> None:
        sessao.dados["erros_consecutivos"] = 0
        sessao.dados["fora_do_fluxo_count"] = 0

    def _expectativa_atendimento_humano(self, agora: datetime) -> str:
        """Calcula expectativa honesta de resposta a partir do expediente do `salao.yaml`."""
        dia_hoje = dia_semana_de_data(agora.date())
        intervalo_hoje = self.config.expediente[dia_hoje]
        if intervalo_hoje is not None and intervalo_hoje.inicio <= agora.time() < intervalo_hoje.fim:
            return "Em horário comercial, respondemos o quanto antes."

        if intervalo_hoje is not None and agora.time() < intervalo_hoje.inicio:
            hora_abertura = intervalo_hoje.inicio.strftime("%H:%M")
            return (
                f"No momento estamos fora do expediente. "
                f"Retornaremos hoje a partir das {hora_abertura}."
            )

        for delta in range(1, 8):
            prox_data = agora.date() + timedelta(days=delta)
            prox_sigla = dia_semana_de_data(prox_data)
            prox_intervalo = self.config.expediente[prox_sigla]
            if prox_intervalo is not None:
                hora_abertura = prox_intervalo.inicio.strftime("%H:%M")
                dia_nome = _NOMES_DIAS_COMPLETOS[prox_sigla]
                if delta == 1:
                    return (
                        f"No momento estamos fora do expediente. "
                        f"Retornaremos amanhã ({dia_nome}), a partir das {hora_abertura}."
                    )
                return (
                    f"No momento estamos fora do expediente. "
                    f"Retornaremos {dia_nome} ({prox_data.strftime('%d/%m')}), "
                    f"a partir das {hora_abertura}."
                )

        return "Retornaremos assim que o studio estiver aberto."

    def _executar_handoff(
        self,
        *,
        sessao: SessaoConversa,
        motivo: str,
        ultima_mensagem: str,
        agora: datetime,
        mensagem_customizada: str | None = None,
        sessao_expirada: bool = False,
    ) -> RespostaBot:
        contexto = {
            "estado_anterior": sessao.estado,
            "ultima_mensagem": ultima_mensagem,
            "dados_sessao": {
                k: v
                for k, v in sessao.dados.items()
                if k in {"servico_id", "profissional_id", "data_alvo", "horario_desejado", "remarcando_codigo"}
            },
        }
        handoff = self.repo.registrar_handoff(
            telefone=sessao.telefone,
            motivo=motivo,
            contexto=contexto,
            agora=agora,
        )
        sessao.estado = "aguardando_humano"
        sessao.dados = {}

        expectativa = self._expectativa_atendimento_humano(agora)
        transferencia = (
            f"Uma atendente do {self.config.salao.nome} vai responder você por aqui, nesta conversa. "
            f"{expectativa}\n"
            "Se quiser voltar para a assistente virtual depois, é só digitar 'menu'."
        )
        if mensagem_customizada:
            texto = f"{mensagem_customizada}\n\n{transferencia}"
        else:
            texto = f"Certo! Já chamei nossa equipe.\n{transferencia}"

        return self._salvar_e_responder(
            sessao,
            agora,
            texto=texto,
            handoff=handoff,
            sessao_expirada=sessao_expirada,
        )

    def _responder_fora_do_fluxo_ou_erro(
        self,
        sessao: SessaoConversa,
        texto_limpo: str,
        texto_norm: str,
        agora: datetime,
        *,
        prompt_atual: str,
        opcoes_atuais: list[OpcaoResposta],
    ) -> RespostaBot:
        tipo_fora = _detectar_fora_do_fluxo(texto_norm)
        if tipo_fora is not None:
            count = int(sessao.dados.get("fora_do_fluxo_count", 0)) + 1
            sessao.dados["fora_do_fluxo_count"] = count
            if count >= 2:
                return self._executar_handoff(
                    sessao=sessao,
                    motivo="insistencia_fora_do_fluxo",
                    ultima_mensagem=texto_limpo,
                    agora=agora,
                    mensagem_customizada=(
                        "Para te ajudar melhor com essa dúvida, vou passar seu atendimento para a equipe."
                    ),
                )

            info = self._montar_resposta_basica(tipo_fora)
            corpo = f"{info}\n\nContinuando seu agendamento:\n{prompt_atual}"
            return self._salvar_e_responder(
                sessao,
                agora,
                texto=corpo,
                opcoes=opcoes_atuais,
            )

        erros = int(sessao.dados.get("erros_consecutivos", 0)) + 1
        sessao.dados["erros_consecutivos"] = erros
        if erros >= 2:
            return self._executar_handoff(
                sessao=sessao,
                motivo="nao_entendeu_2x",
                ultima_mensagem=texto_limpo,
                agora=agora,
                mensagem_customizada=(
                    "Desculpe, ainda não consegui entender sua escolha. "
                    "Para não te atrasar, vou chamar alguém da equipe para continuar com você."
                ),
            )

        corpo = (
            "Desculpe, não entendi essa opção. "
            "Escolha um dos números abaixo — ou, se preferir falar com uma atendente, digite 'atendente':\n\n"
            f"{prompt_atual}"
        )
        return self._salvar_e_responder(
            sessao,
            agora,
            texto=corpo,
            opcoes=opcoes_atuais,
        )

    def _montar_resposta_basica(self, tipo: str) -> str:
        if tipo == "expediente":
            linhas = [f"Nosso horário de funcionamento no {self.config.salao.nome}:"]
            for dia in DIAS_SEMANA_ORDEM:
                intervalo = self.config.expediente[dia]
                rotulo = _NOMES_DIAS_COMPLETOS[dia].capitalize()
                if intervalo is None:
                    linhas.append(f"- {rotulo}: fechado")
                else:
                    linhas.append(
                        f"- {rotulo}: {intervalo.inicio.strftime('%H:%M')} às {intervalo.fim.strftime('%H:%M')}"
                    )
            return "\n".join(linhas)

        if tipo == "servicos":
            linhas = ["Estes são os serviços disponíveis para agendamento por aqui:"]
            for srv in self.config.servicos:
                linhas.append(f"- {_formatar_servico(srv)}")
            return "\n".join(linhas)

        # tipo == "preco"
        com_preco = [s for s in self.config.servicos if s.formatar_preco()]
        if com_preco:
            linhas = [f"Valores oficiais do menu no {self.config.salao.nome}:"]
            for srv in com_preco:
                linhas.append(f"- {srv.nome}: {srv.formatar_preco()}")
            linhas.append("Promoções valem de segunda a quinta-feira.")
            return "\n".join(linhas)
        return (
            "Os valores ainda não ficam disponíveis por aqui. "
            "Se quiser confirmar com a equipe, digite 'atendente' para falar com uma pessoa."
        )

    # --- Prompts reutilizáveis ---

    def _opcoes_servicos(self) -> list[OpcaoResposta]:
        opcoes: list[OpcaoResposta] = []
        for idx, srv in enumerate(self.config.servicos, start=1):
            preco_fmt = srv.formatar_preco()
            desc = (
                f"{srv.duracao_minutos} min — {preco_fmt}"
                if preco_fmt
                else f"{srv.duracao_minutos} min"
            )
            opcoes.append(
                OpcaoResposta(
                    numero=idx,
                    id=srv.id,
                    label=_formatar_servico(srv),
                    descricao=desc,
                )
            )
        return opcoes

    def _prompt_servicos(self) -> tuple[str, list[OpcaoResposta]]:
        opcoes = self._opcoes_servicos()
        opcoes_com_atendente = [
            *opcoes,
            OpcaoResposta(
                numero=len(opcoes) + 1,
                id="humano",
                label="Falar com uma atendente",
            ),
        ]
        texto = (
            "Qual serviço você gostaria de agendar?\n"
            f"{_formatar_opcoes(opcoes_com_atendente)}\n\n"
            "Digite o número da opção. Se precisar, você também pode digitar 'cancelar' ou 'remarcar'."
        )
        return texto, opcoes_com_atendente

    def _opcoes_profissionais(self, servico_id: str) -> list[OpcaoResposta]:
        profs = self.config.profissionais_do_servico(servico_id)
        return [
            OpcaoResposta(numero=idx, id=p.id, label=p.nome)
            for idx, p in enumerate(profs, start=1)
        ]

    def _prompt_profissionais(self, servico: ServicoConfig) -> tuple[str, list[OpcaoResposta]]:
        opcoes = self._opcoes_profissionais(servico.id)
        texto = (
            f"Ótima escolha: {_formatar_servico(servico)}.\n"
            "Com qual profissional você prefere agendar?\n"
            f"{_formatar_opcoes(opcoes)}"
        )
        return texto, opcoes

    def _opcoes_dias_abertos(self, agora: datetime) -> list[OpcaoResposta]:
        hoje = agora.date()
        limite = hoje + timedelta(days=self.config.regras.janela_maxima_dias)
        opcoes: list[OpcaoResposta] = []
        cursor = hoje
        while cursor <= limite and len(opcoes) < _MAX_DIAS_EXIBIDOS:
            if self.config.expediente[dia_semana_de_data(cursor)] is not None:
                opcoes.append(
                    OpcaoResposta(
                        numero=len(opcoes) + 1,
                        id=cursor.isoformat(),
                        label=_formatar_data(cursor),
                    )
                )
            cursor += timedelta(days=1)
        return opcoes

    def _prompt_dias(
        self,
        servico: ServicoConfig,
        prof: ProfissionalConfig,
        agora: datetime,
    ) -> tuple[str, list[OpcaoResposta]]:
        opcoes = self._opcoes_dias_abertos(agora)
        texto = (
            f"{servico.nome} com {prof.nome}.\n"
            "Qual dia fica melhor para você?\n"
            f"{_formatar_opcoes(opcoes)}\n\n"
            "Digite o número do dia, uma data (ex.: 26/12) ou data e horário (ex.: 26/12 10:00)."
        )
        return texto, opcoes

    def _prompt_horarios(
        self,
        servico: ServicoConfig,
        prof: ProfissionalConfig,
        data_alvo: date,
        slots: list[SlotLivre],
    ) -> tuple[str, list[OpcaoResposta]]:
        exibidos = slots[:_MAX_SLOTS_EXIBIDOS]
        opcoes = [
            OpcaoResposta(
                numero=idx,
                id=slot.inicio.isoformat(),
                label=slot.inicio.strftime("%H:%M"),
            )
            for idx, slot in enumerate(exibidos, start=1)
        ]
        extra = ""
        if len(slots) > _MAX_SLOTS_EXIBIDOS:
            extra = f"\n(Mostrando os primeiros {_MAX_SLOTS_EXIBIDOS} horários livres.)"
        texto = (
            f"Horários livres com {prof.nome} em {_formatar_data(data_alvo)} "
            f"para {servico.nome} ({servico.duracao_minutos} min):\n"
            f"{_formatar_opcoes(opcoes)}{extra}\n\n"
            "Digite o número da opção ou o horário que você prefere (ex.: 14:00)."
        )
        return texto, opcoes

    def _prompt_conflito_prioridade(
        self,
        prof: ProfissionalConfig,
        data_alvo: date,
        horario: time,
    ) -> tuple[str, list[OpcaoResposta]]:
        opcoes = [
            OpcaoResposta(
                numero=1,
                id="horario",
                label="HORÁRIO (ver outras profissionais livres nesse horário)",
            ),
            OpcaoResposta(
                numero=2,
                id="profissional",
                label=f"PROFISSIONAL (ver próximos horários livres com {prof.nome})",
            ),
        ]
        dt = datetime.combine(data_alvo, horario)
        texto = (
            f"Esse horário ({_formatar_data_hora(dt)}) já está ocupado na agenda de {prof.nome}.\n"
            "Como você prefere seguir?\n"
            f"{_formatar_opcoes(opcoes)}"
        )
        return texto, opcoes

    def _prompt_alternativas(
        self,
        alternativas: list[AlternativaHorario],
        cabecalho: str,
    ) -> tuple[str, list[OpcaoResposta]]:
        opcoes = [
            OpcaoResposta(
                numero=idx,
                id=f"{alt.profissional_id}|{alt.inicio.isoformat()}",
                label=f"{_formatar_data_hora(alt.inicio)} — {alt.profissional_nome}",
            )
            for idx, alt in enumerate(alternativas, start=1)
        ]
        texto = (
            f"{cabecalho}\n"
            f"{_formatar_opcoes(opcoes)}\n\n"
            "Digite o número da opção que preferir (ou 'menu' para começar de novo)."
        )
        return texto, opcoes

    def _prompt_confirmacao(
        self,
        servico: ServicoConfig,
        prof: ProfissionalConfig,
        inicio: datetime,
        remarcando_codigo: str | None = None,
    ) -> tuple[str, list[OpcaoResposta]]:
        opcoes = [
            OpcaoResposta(numero=1, id="confirmar", label="Confirmar agendamento"),
            OpcaoResposta(numero=2, id="voltar", label="Escolher outro dia/horário"),
        ]
        nota_remarcacao = (
            f"\n(Vai substituir o agendamento {remarcando_codigo} — ele só muda depois que você confirmar.)"
            if remarcando_codigo
            else ""
        )
        texto = (
            "Confira os dados do seu agendamento:\n"
            f"- Serviço: {_formatar_servico(servico)}\n"
            f"- Profissional: {prof.nome}\n"
            f"- Data e horário: {_formatar_data_hora(inicio)}"
            f"{nota_remarcacao}\n\n"
            "Posso confirmar?\n"
            f"{_formatar_opcoes(opcoes)}"
        )
        return texto, opcoes

    # --- Handlers dos estados ---

    def _saudacao_curta(
        self,
        *,
        sessao: SessaoConversa,
        agora: datetime,
        nome_cliente: str | None = None,
        prefixo: str | None = None,
        sessao_expirada: bool = False,
    ) -> RespostaBot:
        primeiro_nome = _extrair_primeiro_nome(nome_cliente or sessao.dados.get("nome_cliente"))
        sessao.estado = "aguardando_intencao"
        sessao.dados = {"erros_intencao": 0}
        if primeiro_nome:
            sessao.dados["nome_cliente"] = primeiro_nome
            abertura = f"Olá, {primeiro_nome}!"
        else:
            abertura = "Olá!"

        saudacao = (
            f"{abertura} Seja bem-vindo(a) ao {self.config.salao.nome}. "
            "Sou a assistente virtual do studio. Como posso te ajudar hoje? "
            "Pode me fazer uma pergunta ou digitar 'menu' para agendar."
        )
        texto = f"{prefixo} {saudacao}" if prefixo else saudacao
        return self._salvar_e_responder(
            sessao,
            agora,
            texto=texto,
            opcoes=[],
            sessao_expirada=sessao_expirada,
        )

    def _iniciar_agendamento(
        self,
        *,
        sessao: SessaoConversa,
        agora: datetime,
        prefixo: str | None = None,
        sessao_expirada: bool = False,
    ) -> RespostaBot:
        nome_guardado = sessao.dados.get("nome_cliente")
        rag_guardado = sessao.dados.get("duvida_rag_respondida")
        sessao.estado = "escolhendo_servico"
        sessao.dados = {"erros_consecutivos": 0, "fora_do_fluxo_count": 0}
        if nome_guardado:
            sessao.dados["nome_cliente"] = nome_guardado
        if rag_guardado is not None:
            sessao.dados["duvida_rag_respondida"] = rag_guardado
        prompt, opcoes = self._prompt_servicos()
        partes = [p for p in (prefixo, prompt) if p]
        return self._salvar_e_responder(
            sessao,
            agora,
            texto="\n\n".join(partes),
            opcoes=opcoes,
            sessao_expirada=sessao_expirada,
        )

    def _estado_inicio(
        self,
        sessao: SessaoConversa,
        texto_limpo: str,
        texto_norm: str,
        agora: datetime,
    ) -> RespostaBot:
        # Primeira mensagem de conversa nova: apenas saudação curta com primeiro nome (sem opções).
        return self._saudacao_curta(
            sessao=sessao,
            agora=agora,
            nome_cliente=sessao.dados.get("nome_cliente"),
        )

    def _estado_aguardando_avaliacao(
        self,
        sessao: SessaoConversa,
        texto_limpo: str,
        texto_norm: str,
        agora: datetime,
    ) -> RespostaBot:
        if texto_norm in {"1", "2", "3", "4", "5"}:
            nota = int(texto_norm)
            tel_mascarado = mascarar_telefone(sessao.telefone)
            self.repo.registrar_avaliacao(
                telefone_mascarado=tel_mascarado,
                nota=nota,
                houve_agendamento=bool(sessao.dados.get("houve_agendamento")),
                duvida_rag_respondida=sessao.dados.get("duvida_rag_respondida"),
                agora=agora,
            )
            nome_guardado = sessao.dados.get("nome_cliente")
            sessao.estado = "inicio"
            sessao.dados = {"nome_cliente": nome_guardado} if nome_guardado else {}
            return self._salvar_e_responder(
                sessao,
                agora,
                texto=(
                    f"Muito obrigado(a) pela sua avaliação! Sua opinião ajuda a melhorar "
                    f"cada vez mais o atendimento do {self.config.salao.nome}."
                ),
                opcoes=[],
            )

        # Nota fora de 1-5 ou outra mensagem: não registra avaliação e inicia conversa nova
        return self._saudacao_curta(
            sessao=sessao,
            agora=agora,
            nome_cliente=sessao.dados.get("nome_cliente"),
        )

    def _estado_aguardando_intencao(
        self,
        sessao: SessaoConversa,
        texto_limpo: str,
        texto_norm: str,
        agora: datetime,
    ) -> RespostaBot:
        if texto_norm in _COMANDOS_ABRIR_MENU:
            return self._iniciar_agendamento(sessao=sessao, agora=agora)

        if _texto_incompreensivel(texto_limpo, texto_norm):
            erros = int(sessao.dados.get("erros_intencao", 0)) + 1
            if erros >= 2:
                return self._iniciar_agendamento(
                    sessao=sessao,
                    agora=agora,
                    prefixo="Vou te mostrar o menu para facilitar:",
                )
            sessao.dados["erros_intencao"] = erros
            return self._salvar_e_responder(
                sessao,
                agora,
                texto=(
                    "Não entendi bem o que você precisa. "
                    "Pode me fazer uma pergunta sobre o studio, digitar 'menu' para agendar "
                    "ou 'atendente' para falar com a equipe."
                ),
                opcoes=[],
            )

        sessao.dados["erros_intencao"] = 0
        resp_rag = self.rag.responder(texto_limpo)
        sessao.dados["duvida_rag_respondida"] = resp_rag.respondida
        tel_mascarado = mascarar_telefone(sessao.telefone)
        self.repo.registrar_duvida_rag(
            telefone_mascarado=tel_mascarado,
            pergunta=texto_limpo,
            respondida=resp_rag.respondida,
            fontes=list(resp_rag.fontes),
            agora=agora,
        )
        logger.info(
            "Dúvida RAG [%s] respondida=%s fontes=%s",
            tel_mascarado,
            resp_rag.respondida,
            ",".join(resp_rag.fontes) or "nenhuma",
        )
        return self._salvar_e_responder(
            sessao,
            agora,
            texto=resp_rag.texto,
            opcoes=[],
        )

    def _estado_escolhendo_servico(
        self,
        sessao: SessaoConversa,
        texto_limpo: str,
        texto_norm: str,
        agora: datetime,
    ) -> RespostaBot:
        opcoes = self._opcoes_servicos()
        servico_escolhido: ServicoConfig | None = None

        if texto_norm.isdigit():
            idx = int(texto_norm)
            if idx == len(self.config.servicos) + 1:
                return self._executar_handoff(
                    sessao=sessao,
                    motivo="pediu_atendente_menu",
                    ultima_mensagem=texto_limpo,
                    agora=agora,
                )
            if 1 <= idx <= len(self.config.servicos):
                servico_escolhido = self.config.servicos[idx - 1]
        else:
            for srv in self.config.servicos:
                if texto_norm in {_normalizar_texto(srv.nome), _normalizar_texto(srv.id)}:
                    servico_escolhido = srv
                    break

        if servico_escolhido is None:
            prompt, _ = self._prompt_servicos()
            return self._responder_fora_do_fluxo_ou_erro(
                sessao,
                texto_limpo,
                texto_norm,
                agora,
                prompt_atual=prompt,
                opcoes_atuais=opcoes,
            )

        self._resetar_contadores_erro(sessao)
        sessao.dados["servico_id"] = servico_escolhido.id

        # Regra do catálogo: serviço com requer_avaliacao=True faz handoff sem confirmar sozinho
        if servico_escolhido.requer_avaliacao:
            return self._executar_handoff(
                sessao=sessao,
                motivo="servico_requer_avaliacao",
                ultima_mensagem=texto_limpo,
                agora=agora,
                mensagem_customizada=(
                    f"O serviço {servico_escolhido.nome} precisa de uma avaliação rápida antes de confirmarmos o horário."
                ),
            )

        sessao.estado = "escolhendo_profissional"
        prompt, opcoes_prof = self._prompt_profissionais(servico_escolhido)
        return self._salvar_e_responder(sessao, agora, texto=prompt, opcoes=opcoes_prof)

    def _estado_escolhendo_profissional(
        self,
        sessao: SessaoConversa,
        texto_limpo: str,
        texto_norm: str,
        agora: datetime,
    ) -> RespostaBot:
        servico = self.config.obter_servico(sessao.dados["servico_id"])
        profs = self.config.profissionais_do_servico(servico.id)
        prof_escolhida: ProfissionalConfig | None = None

        if texto_norm.isdigit():
            idx = int(texto_norm)
            if 1 <= idx <= len(profs):
                prof_escolhida = profs[idx - 1]
        else:
            for prof in profs:
                if texto_norm in {_normalizar_texto(prof.nome), _normalizar_texto(prof.id)}:
                    prof_escolhida = prof
                    break

        if prof_escolhida is None:
            prompt, opcoes = self._prompt_profissionais(servico)
            return self._responder_fora_do_fluxo_ou_erro(
                sessao,
                texto_limpo,
                texto_norm,
                agora,
                prompt_atual=prompt,
                opcoes_atuais=opcoes,
            )

        self._resetar_contadores_erro(sessao)
        sessao.dados["profissional_id"] = prof_escolhida.id
        sessao.estado = "escolhendo_dia"
        prompt, opcoes_dias = self._prompt_dias(servico, prof_escolhida, agora)
        sessao.dados["opcoes_dias"] = [op.id for op in opcoes_dias]
        return self._salvar_e_responder(sessao, agora, texto=prompt, opcoes=opcoes_dias)

    def _estado_escolhendo_dia(
        self,
        sessao: SessaoConversa,
        texto_limpo: str,
        texto_norm: str,
        agora: datetime,
    ) -> RespostaBot:
        servico = self.config.obter_servico(sessao.dados["servico_id"])
        prof = self.config.obter_profissional(sessao.dados["profissional_id"])
        opcoes_dias_ids: list[str] = sessao.dados.get("opcoes_dias") or [
            op.id for op in self._opcoes_dias_abertos(agora)
        ]

        data_alvo: date | None = None
        horario_explicito: time | None = None

        if texto_norm.isdigit():
            idx = int(texto_norm)
            if 1 <= idx <= len(opcoes_dias_ids):
                data_alvo = date.fromisoformat(opcoes_dias_ids[idx - 1])
        else:
            data_alvo, horario_explicito = _parse_data_e_hora_opcional(texto_limpo, agora)

        if data_alvo is None:
            prompt, opcoes = self._prompt_dias(servico, prof, agora)
            sessao.dados["opcoes_dias"] = [op.id for op in opcoes]
            return self._responder_fora_do_fluxo_ou_erro(
                sessao,
                texto_limpo,
                texto_norm,
                agora,
                prompt_atual=prompt,
                opcoes_atuais=opcoes,
            )

        self._resetar_contadores_erro(sessao)
        hoje = agora.date()
        limite_max = hoje + timedelta(days=self.config.regras.janela_maxima_dias)
        if data_alvo < hoje or data_alvo > limite_max:
            prompt, opcoes = self._prompt_dias(servico, prof, agora)
            sessao.dados["opcoes_dias"] = [op.id for op in opcoes]
            return self._salvar_e_responder(
                sessao,
                agora,
                texto=(
                    f"A data {_formatar_data(data_alvo)} está fora da janela permitida "
                    f"(até {self.config.regras.janela_maxima_dias} dias a partir de hoje).\n\n"
                    f"{prompt}"
                ),
                opcoes=opcoes,
            )

        if self.config.expediente[dia_semana_de_data(data_alvo)] is None:
            prompt, opcoes = self._prompt_dias(servico, prof, agora)
            sessao.dados["opcoes_dias"] = [op.id for op in opcoes]
            return self._salvar_e_responder(
                sessao,
                agora,
                texto=(
                    f"Em {_formatar_data(data_alvo)} o salão está fechado.\n\n"
                    f"{prompt}"
                ),
                opcoes=opcoes,
            )

        sessao.dados["data_alvo"] = data_alvo.isoformat()

        if horario_explicito is not None:
            return self._avaliar_horario_escolhido(
                sessao=sessao,
                servico=servico,
                prof=prof,
                data_alvo=data_alvo,
                horario=horario_explicito,
                agora=agora,
            )

        agendamentos = self.repo.listar_agendamentos_existentes(
            excluir_codigo=sessao.dados.get("remarcando_codigo")
        )
        slots = listar_horarios_livres(
            config=self.config,
            servico_id=servico.id,
            data_alvo=data_alvo,
            agendamentos=agendamentos,
            agora=agora,
            profissional_id=prof.id,
        )

        if not slots:
            alternativas_prof = buscar_alternativas_mesma_profissional(
                config=self.config,
                servico_id=servico.id,
                profissional_id=prof.id,
                data_referencia=data_alvo,
                agendamentos=agendamentos,
                agora=agora,
                limite=5,
            )
            if alternativas_prof:
                sessao.estado = "escolhendo_alternativa"
                sessao.dados["alternativas"] = [
                    {
                        "profissional_id": alt.profissional_id,
                        "inicio": alt.inicio.isoformat(),
                    }
                    for alt in alternativas_prof
                ]
                prompt, opcoes = self._prompt_alternativas(
                    alternativas_prof,
                    cabecalho=(
                        f"{prof.nome} não tem horários livres em {_formatar_data(data_alvo)}.\n"
                        "Próximos horários livres com ela:"
                    ),
                )
                return self._salvar_e_responder(sessao, agora, texto=prompt, opcoes=opcoes)

            prompt, opcoes = self._prompt_dias(servico, prof, agora)
            sessao.dados["opcoes_dias"] = [op.id for op in opcoes]
            return self._salvar_e_responder(
                sessao,
                agora,
                texto=(
                    f"{prof.nome} não tem horários livres em {_formatar_data(data_alvo)}.\n\n"
                    f"{prompt}"
                ),
                opcoes=opcoes,
            )

        sessao.estado = "escolhendo_horario"
        prompt, opcoes_horarios = self._prompt_horarios(servico, prof, data_alvo, slots)
        sessao.dados["opcoes_horarios"] = [op.id for op in opcoes_horarios]
        return self._salvar_e_responder(sessao, agora, texto=prompt, opcoes=opcoes_horarios)

    def _estado_escolhendo_horario(
        self,
        sessao: SessaoConversa,
        texto_limpo: str,
        texto_norm: str,
        agora: datetime,
    ) -> RespostaBot:
        servico = self.config.obter_servico(sessao.dados["servico_id"])
        prof = self.config.obter_profissional(sessao.dados["profissional_id"])
        data_alvo = date.fromisoformat(sessao.dados["data_alvo"])
        opcoes_horarios_ids: list[str] = sessao.dados.get("opcoes_horarios", [])

        horario_escolhido: time | None = None
        if texto_norm.isdigit():
            idx = int(texto_norm)
            if 1 <= idx <= len(opcoes_horarios_ids):
                dt = datetime.fromisoformat(opcoes_horarios_ids[idx - 1])
                horario_escolhido = dt.time()
        else:
            horario_escolhido = _parse_horario(texto_limpo)

        if horario_escolhido is None:
            agendamentos = self.repo.listar_agendamentos_existentes(
                excluir_codigo=sessao.dados.get("remarcando_codigo")
            )
            slots = listar_horarios_livres(
                config=self.config,
                servico_id=servico.id,
                data_alvo=data_alvo,
                agendamentos=agendamentos,
                agora=agora,
                profissional_id=prof.id,
            )
            prompt, opcoes = self._prompt_horarios(servico, prof, data_alvo, slots)
            sessao.dados["opcoes_horarios"] = [op.id for op in opcoes]
            return self._responder_fora_do_fluxo_ou_erro(
                sessao,
                texto_limpo,
                texto_norm,
                agora,
                prompt_atual=prompt,
                opcoes_atuais=opcoes,
            )

        self._resetar_contadores_erro(sessao)
        return self._avaliar_horario_escolhido(
            sessao=sessao,
            servico=servico,
            prof=prof,
            data_alvo=data_alvo,
            horario=horario_escolhido,
            agora=agora,
        )

    def _avaliar_horario_escolhido(
        self,
        *,
        sessao: SessaoConversa,
        servico: ServicoConfig,
        prof: ProfissionalConfig,
        data_alvo: date,
        horario: time,
        agora: datetime,
    ) -> RespostaBot:
        inicio = datetime.combine(data_alvo, horario)
        agendamentos = self.repo.listar_agendamentos_existentes(
            excluir_codigo=sessao.dados.get("remarcando_codigo")
        )
        livre = horario_esta_livre(
            config=self.config,
            servico_id=servico.id,
            profissional_id=prof.id,
            inicio=inicio,
            agendamentos=agendamentos,
            agora=agora,
        )

        if livre:
            sessao.estado = "confirmando"
            sessao.dados["inicio_escolhido"] = inicio.isoformat()
            prompt, opcoes = self._prompt_confirmacao(
                servico,
                prof,
                inicio,
                remarcando_codigo=sessao.dados.get("remarcando_codigo"),
            )
            return self._salvar_e_responder(sessao, agora, texto=prompt, opcoes=opcoes)

        # Conflito: perguntar explicitamente se prioriza HORÁRIO ou PROFISSIONAL
        sessao.estado = "conflito_prioridade"
        sessao.dados["data_alvo"] = data_alvo.isoformat()
        sessao.dados["horario_desejado"] = horario.strftime("%H:%M")
        prompt, opcoes = self._prompt_conflito_prioridade(prof, data_alvo, horario)
        return self._salvar_e_responder(sessao, agora, texto=prompt, opcoes=opcoes)

    def _estado_conflito_prioridade(
        self,
        sessao: SessaoConversa,
        texto_limpo: str,
        texto_norm: str,
        agora: datetime,
    ) -> RespostaBot:
        servico = self.config.obter_servico(sessao.dados["servico_id"])
        prof = self.config.obter_profissional(sessao.dados["profissional_id"])
        data_alvo = date.fromisoformat(sessao.dados["data_alvo"])
        horario = time.fromisoformat(sessao.dados["horario_desejado"])

        prioridade: str | None = None
        if texto_norm in {"1", "horario", "hora", "mesmo horario"}:
            prioridade = "horario"
        elif texto_norm in {"2", "profissional", "mesma profissional"}:
            prioridade = "profissional"

        if prioridade is None:
            prompt, opcoes = self._prompt_conflito_prioridade(prof, data_alvo, horario)
            return self._responder_fora_do_fluxo_ou_erro(
                sessao,
                texto_limpo,
                texto_norm,
                agora,
                prompt_atual=prompt,
                opcoes_atuais=opcoes,
            )

        self._resetar_contadores_erro(sessao)
        agendamentos = self.repo.listar_agendamentos_existentes(
            excluir_codigo=sessao.dados.get("remarcando_codigo")
        )

        if prioridade == "horario":
            alternativas = buscar_alternativas_mesmo_horario(
                config=self.config,
                servico_id=servico.id,
                data_alvo=data_alvo,
                horario=horario,
                agendamentos=agendamentos,
                agora=agora,
                profissional_excluida_id=prof.id,
            )
            if alternativas:
                sessao.estado = "escolhendo_alternativa"
                sessao.dados["alternativas"] = [
                    {
                        "profissional_id": alt.profissional_id,
                        "inicio": alt.inicio.isoformat(),
                    }
                    for alt in alternativas
                ]
                prompt, opcoes = self._prompt_alternativas(
                    alternativas,
                    cabecalho=(
                        f"Outras profissionais livres em {_formatar_data_hora(datetime.combine(data_alvo, horario))} "
                        f"para {servico.nome}:"
                    ),
                )
                return self._salvar_e_responder(sessao, agora, texto=prompt, opcoes=opcoes)

            # Sem outra profissional livre nesse horário — oferece próximos horários reais da original
            alternativas_prof = buscar_alternativas_mesma_profissional(
                config=self.config,
                servico_id=servico.id,
                profissional_id=prof.id,
                data_referencia=data_alvo,
                horario_referencia=horario,
                agendamentos=agendamentos,
                agora=agora,
                limite=5,
            )
            if alternativas_prof:
                sessao.estado = "escolhendo_alternativa"
                sessao.dados["alternativas"] = [
                    {
                        "profissional_id": alt.profissional_id,
                        "inicio": alt.inicio.isoformat(),
                    }
                    for alt in alternativas_prof
                ]
                prompt, opcoes = self._prompt_alternativas(
                    alternativas_prof,
                    cabecalho=(
                        f"Não há outra profissional livre em {_formatar_data_hora(datetime.combine(data_alvo, horario))}.\n"
                        f"Estes são os próximos horários livres com {prof.nome}:"
                    ),
                )
                return self._salvar_e_responder(sessao, agora, texto=prompt, opcoes=opcoes)

            sessao.estado = "escolhendo_dia"
            prompt, opcoes = self._prompt_dias(servico, prof, agora)
            sessao.dados["opcoes_dias"] = [op.id for op in opcoes]
            return self._salvar_e_responder(
                sessao,
                agora,
                texto=(
                    f"Não encontrei nenhuma profissional livre em {_formatar_data_hora(datetime.combine(data_alvo, horario))}.\n\n"
                    f"{prompt}"
                ),
                opcoes=opcoes,
            )

        # prioridade == "profissional"
        alternativas_prof = buscar_alternativas_mesma_profissional(
            config=self.config,
            servico_id=servico.id,
            profissional_id=prof.id,
            data_referencia=data_alvo,
            horario_referencia=horario,
            agendamentos=agendamentos,
            agora=agora,
            limite=5,
        )
        if alternativas_prof:
            sessao.estado = "escolhendo_alternativa"
            sessao.dados["alternativas"] = [
                {
                    "profissional_id": alt.profissional_id,
                    "inicio": alt.inicio.isoformat(),
                }
                for alt in alternativas_prof
            ]
            prompt, opcoes = self._prompt_alternativas(
                alternativas_prof,
                cabecalho=f"Próximos horários livres com {prof.nome} para {servico.nome}:",
            )
            return self._salvar_e_responder(sessao, agora, texto=prompt, opcoes=opcoes)

        sessao.estado = "escolhendo_dia"
        prompt, opcoes = self._prompt_dias(servico, prof, agora)
        sessao.dados["opcoes_dias"] = [op.id for op in opcoes]
        return self._salvar_e_responder(
            sessao,
            agora,
            texto=(
                f"Não encontrei próximos horários livres com {prof.nome} nos próximos dias.\n\n"
                f"{prompt}"
            ),
            opcoes=opcoes,
        )

    def _estado_escolhendo_alternativa(
        self,
        sessao: SessaoConversa,
        texto_limpo: str,
        texto_norm: str,
        agora: datetime,
    ) -> RespostaBot:
        alternativas_raw: list[dict[str, str]] = sessao.dados.get("alternativas", [])
        servico = self.config.obter_servico(sessao.dados["servico_id"])

        escolhida: dict[str, str] | None = None
        if texto_norm.isdigit():
            idx = int(texto_norm)
            if 1 <= idx <= len(alternativas_raw):
                escolhida = alternativas_raw[idx - 1]

        if escolhida is None:
            alternativas_obj = [
                AlternativaHorario(
                    profissional_id=item["profissional_id"],
                    profissional_nome=self.config.obter_profissional(item["profissional_id"]).nome,
                    servico_id=servico.id,
                    inicio=datetime.fromisoformat(item["inicio"]),
                    fim=datetime.fromisoformat(item["inicio"]) + timedelta(minutes=servico.duracao_minutos),
                )
                for item in alternativas_raw
            ]
            prompt, opcoes = self._prompt_alternativas(
                alternativas_obj,
                cabecalho="Alternativas disponíveis:",
            )
            return self._responder_fora_do_fluxo_ou_erro(
                sessao,
                texto_limpo,
                texto_norm,
                agora,
                prompt_atual=prompt,
                opcoes_atuais=opcoes,
            )

        self._resetar_contadores_erro(sessao)
        prof = self.config.obter_profissional(escolhida["profissional_id"])
        inicio = datetime.fromisoformat(escolhida["inicio"])
        sessao.dados["profissional_id"] = prof.id
        sessao.dados["data_alvo"] = inicio.date().isoformat()
        sessao.dados["inicio_escolhido"] = inicio.isoformat()
        sessao.estado = "confirmando"

        prompt, opcoes = self._prompt_confirmacao(
            servico,
            prof,
            inicio,
            remarcando_codigo=sessao.dados.get("remarcando_codigo"),
        )
        return self._salvar_e_responder(sessao, agora, texto=prompt, opcoes=opcoes)

    def _estado_confirmando(
        self,
        sessao: SessaoConversa,
        texto_limpo: str,
        texto_norm: str,
        agora: datetime,
    ) -> RespostaBot:
        servico = self.config.obter_servico(sessao.dados["servico_id"])
        prof = self.config.obter_profissional(sessao.dados["profissional_id"])
        inicio = datetime.fromisoformat(sessao.dados["inicio_escolhido"])
        remarcando_codigo: str | None = sessao.dados.get("remarcando_codigo")

        if texto_norm in {"2", "voltar", "nao", "outro", "outro horario"}:
            self._resetar_contadores_erro(sessao)
            sessao.estado = "escolhendo_dia"
            prompt, opcoes = self._prompt_dias(servico, prof, agora)
            sessao.dados["opcoes_dias"] = [op.id for op in opcoes]
            return self._salvar_e_responder(sessao, agora, texto=prompt, opcoes=opcoes)

        if texto_norm not in {"1", "sim", "confirmar", "confirmo", "ok"}:
            prompt, opcoes = self._prompt_confirmacao(
                servico,
                prof,
                inicio,
                remarcando_codigo=remarcando_codigo,
            )
            return self._responder_fora_do_fluxo_ou_erro(
                sessao,
                texto_limpo,
                texto_norm,
                agora,
                prompt_atual=prompt,
                opcoes_atuais=opcoes,
            )

        def montar_msg(codigo: str) -> str:
            prefixo = (
                f"[REMARCAÇÃO] Código {codigo} (substitui {remarcando_codigo})"
                if remarcando_codigo
                else f"[NOVO AGENDAMENTO] Código {codigo}"
            )
            return (
                f"{prefixo} | Cliente: {sessao.telefone} | "
                f"{servico.nome} ({servico.duracao_minutos} min) | "
                f"{prof.nome} | {_formatar_data_hora(inicio)}"
            )

        # Reserva transacional com trava: revalida slot dentro de BEGIN IMMEDIATE antes de gravar
        try:
            agendamento, notificacao = self.repo.reservar_com_trava(
                config=self.config,
                telefone=sessao.telefone,
                servico_id=servico.id,
                profissional_id=prof.id,
                inicio=inicio,
                duracao_minutos=servico.duracao_minutos,
                agora=agora,
                montar_mensagem_notificacao=montar_msg,
                codigo_antigo=remarcando_codigo,
            )
        except ConflitoReservaError:
            sessao.estado = "conflito_prioridade"
            sessao.dados["data_alvo"] = inicio.date().isoformat()
            sessao.dados["horario_desejado"] = inicio.strftime("%H:%M")
            prompt, opcoes = self._prompt_conflito_prioridade(prof, inicio.date(), inicio.time())
            aviso_remarcacao = (
                f"Seu agendamento original ({remarcando_codigo}) continua mantido sem alteração.\n"
                if remarcando_codigo
                else ""
            )
            return self._salvar_e_responder(
                sessao,
                agora,
                texto=f"{aviso_remarcacao}Esse horário acabou de ficar indisponível.\n\n{prompt}",
                opcoes=opcoes,
            )

        if self.sincronizador_calendario is not None:
            self.sincronizador_calendario.ao_confirmar(
                agendamento,
                codigo_substituido=remarcando_codigo,
                agora=agora,
            )

        titulo = (
            f"✨ Remarcação confirmada! (Substituiu o código {remarcando_codigo})"
            if remarcando_codigo
            else "✨ Agendamento confirmado!"
        )

        nome_guardado = sessao.dados.get("nome_cliente")
        rag_guardado = sessao.dados.get("duvida_rag_respondida")
        sessao.estado = "inicio"
        sessao.dados = {
            "houve_agendamento": True,
            "conversa_ativa_para_encerrar": True,
        }
        if nome_guardado:
            sessao.dados["nome_cliente"] = nome_guardado
        if rag_guardado is not None:
            sessao.dados["duvida_rag_respondida"] = rag_guardado
        preco_fmt = servico.formatar_preco()
        linha_valor = f"- Valor: {preco_fmt}\n" if preco_fmt else ""
        texto = (
            f"{titulo}\n"
            f"- Código: {agendamento.codigo}\n"
            f"- Serviço: {_formatar_servico(servico)}\n"
            f"{linha_valor}"
            f"- Profissional: {prof.nome}\n"
            f"- Data e horário: {_formatar_data_hora(agendamento.inicio)}\n\n"
            f"A recepção do {self.config.salao.nome} já foi avisada. "
            "Se precisar alterar depois, é só digitar 'cancelar' ou 'remarcar' por aqui."
        )
        return self._salvar_e_responder(
            sessao,
            agora,
            texto=texto,
            notificacoes=[notificacao],
        )

    # --- Fluxo de cancelamento ---

    def _opcoes_agendamentos_cliente(
        self,
        agendamentos: list[AgendamentoRegistro],
    ) -> list[OpcaoResposta]:
        opcoes: list[OpcaoResposta] = []
        for idx, ag in enumerate(agendamentos, start=1):
            srv = self.config.obter_servico(ag.servico_id)
            prof = self.config.obter_profissional(ag.profissional_id)
            opcoes.append(
                OpcaoResposta(
                    numero=idx,
                    id=ag.codigo,
                    label=f"[{ag.codigo}] {srv.nome} com {prof.nome} — {_formatar_data_hora(ag.inicio)}",
                )
            )
        return opcoes

    def _iniciar_cancelamento(
        self,
        *,
        sessao: SessaoConversa,
        agora: datetime,
        sessao_expirada: bool = False,
    ) -> RespostaBot:
        ativos = self.repo.listar_agendamentos_cliente(
            sessao.telefone,
            apenas_confirmados=True,
            a_partir_de=agora,
        )
        if not ativos:
            sessao.estado = "inicio"
            sessao.dados = {}
            return self._salvar_e_responder(
                sessao,
                agora,
                texto=(
                    "Você não possui agendamentos futuros ativos para cancelar. "
                    "Envie qualquer mensagem para fazer um novo agendamento."
                ),
                sessao_expirada=sessao_expirada,
            )

        opcoes = self._opcoes_agendamentos_cliente(ativos)
        sessao.estado = "cancelando_escolhendo"
        sessao.dados = {
            "codigos_cancelamento": [ag.codigo for ag in ativos],
            "erros_consecutivos": 0,
            "fora_do_fluxo_count": 0,
        }
        texto = (
            "Qual agendamento você deseja cancelar?\n"
            f"{_formatar_opcoes(opcoes)}\n\n"
            "Digite o número ou o código do agendamento (ou 'menu' para voltar)."
        )
        return self._salvar_e_responder(
            sessao,
            agora,
            texto=texto,
            opcoes=opcoes,
            sessao_expirada=sessao_expirada,
        )

    def _estado_cancelando_escolhendo(
        self,
        sessao: SessaoConversa,
        texto_limpo: str,
        texto_norm: str,
        agora: datetime,
    ) -> RespostaBot:
        codigos: list[str] = sessao.dados.get("codigos_cancelamento", [])
        codigo_escolhido: str | None = None

        if texto_norm.isdigit():
            idx = int(texto_norm)
            if 1 <= idx <= len(codigos):
                codigo_escolhido = codigos[idx - 1]
        else:
            for cod in codigos:
                if texto_norm == cod.lower():
                    codigo_escolhido = cod
                    break

        if codigo_escolhido is None:
            ativos = self.repo.listar_agendamentos_cliente(
                sessao.telefone,
                apenas_confirmados=True,
                a_partir_de=agora,
            )
            opcoes = self._opcoes_agendamentos_cliente(ativos)
            prompt = f"Qual agendamento você deseja cancelar?\n{_formatar_opcoes(opcoes)}"
            return self._responder_fora_do_fluxo_ou_erro(
                sessao,
                texto_limpo,
                texto_norm,
                agora,
                prompt_atual=prompt,
                opcoes_atuais=opcoes,
            )

        ag = self.repo.obter_agendamento_por_codigo(codigo_escolhido)
        if ag is None or ag.status != "confirmado":
            sessao.estado = "inicio"
            sessao.dados = {}
            return self._salvar_e_responder(
                sessao,
                agora,
                texto="Esse agendamento não está mais ativo.",
            )

        self._resetar_contadores_erro(sessao)
        limite_horas = self.config.regras.cancelamento_limite_horas
        if ag.inicio - agora < timedelta(hours=limite_horas):
            sessao.estado = "cancelando_fora_prazo"
            sessao.dados["codigo_cancelamento"] = ag.codigo
            opcoes = [
                OpcaoResposta(numero=1, id="humano", label="Falar com uma pessoa do salão"),
                OpcaoResposta(numero=2, id="manter", label="Manter o agendamento e voltar ao menu"),
            ]
            texto = (
                f"O agendamento {ag.codigo} ({_formatar_data_hora(ag.inicio)}) está a menos de "
                f"{limite_horas}h do horário marcado.\n"
                f"Pela regra do salão, cancelamentos automáticos são permitidos até {limite_horas}h antes.\n"
                "Posso te encaminhar para falar com uma pessoa da equipe?\n"
                f"{_formatar_opcoes(opcoes)}"
            )
            return self._salvar_e_responder(sessao, agora, texto=texto, opcoes=opcoes)

        sessao.estado = "cancelando_confirmando"
        sessao.dados["codigo_cancelamento"] = ag.codigo
        srv = self.config.obter_servico(ag.servico_id)
        prof = self.config.obter_profissional(ag.profissional_id)
        opcoes = [
            OpcaoResposta(numero=1, id="confirmar_cancelamento", label="Sim, cancelar agendamento"),
            OpcaoResposta(numero=2, id="manter", label="Não, manter agendamento"),
        ]
        texto = (
            f"Confirma o cancelamento do agendamento {ag.codigo}?\n"
            f"- Serviço: {srv.nome}\n"
            f"- Profissional: {prof.nome}\n"
            f"- Data/Horário: {_formatar_data_hora(ag.inicio)}\n\n"
            f"{_formatar_opcoes(opcoes)}"
        )
        return self._salvar_e_responder(sessao, agora, texto=texto, opcoes=opcoes)

    def _estado_cancelando_confirmando(
        self,
        sessao: SessaoConversa,
        texto_limpo: str,
        texto_norm: str,
        agora: datetime,
    ) -> RespostaBot:
        codigo = sessao.dados["codigo_cancelamento"]
        if texto_norm in {"1", "sim", "confirmar", "confirmo"}:
            cancelado = self.repo.cancelar_agendamento(codigo, agora)
            sessao.estado = "inicio"
            sessao.dados = {}
            if cancelado is None:
                return self._salvar_e_responder(
                    sessao,
                    agora,
                    texto="Esse agendamento já havia sido cancelado.",
                )
            if self.sincronizador_calendario is not None:
                self.sincronizador_calendario.ao_cancelar(cancelado, agora=agora)
            return self._salvar_e_responder(
                sessao,
                agora,
                texto=(
                    f"Agendamento {cancelado.codigo} cancelado com sucesso e horário liberado na agenda.\n"
                    "Quando quiser marcar um novo horário, é só mandar uma mensagem."
                ),
            )

        if texto_norm in {"2", "nao", "manter", "voltar"}:
            sessao.estado = "inicio"
            sessao.dados = {}
            return self._salvar_e_responder(
                sessao,
                agora,
                texto=f"Tudo certo! Seu agendamento {codigo} continua confirmado.",
            )

        opcoes = [
            OpcaoResposta(numero=1, id="confirmar_cancelamento", label="Sim, cancelar agendamento"),
            OpcaoResposta(numero=2, id="manter", label="Não, manter agendamento"),
        ]
        return self._responder_fora_do_fluxo_ou_erro(
            sessao,
            texto_limpo,
            texto_norm,
            agora,
            prompt_atual=f"Confirma o cancelamento do agendamento {codigo}?\n{_formatar_opcoes(opcoes)}",
            opcoes_atuais=opcoes,
        )

    def _estado_cancelando_fora_prazo(
        self,
        sessao: SessaoConversa,
        texto_limpo: str,
        texto_norm: str,
        agora: datetime,
    ) -> RespostaBot:
        codigo = sessao.dados.get("codigo_cancelamento", "")
        if texto_norm in {"1", "sim", "humano", "pessoa"}:
            return self._executar_handoff(
                sessao=sessao,
                motivo="cancelamento_fora_do_prazo",
                ultima_mensagem=texto_limpo,
                agora=agora,
                mensagem_customizada=(
                    f"Passei seu pedido de cancelamento do agendamento {codigo} para a nossa equipe."
                ),
            )

        if texto_norm in {"2", "nao", "manter", "voltar"}:
            sessao.estado = "inicio"
            sessao.dados = {}
            return self._salvar_e_responder(
                sessao,
                agora,
                texto=f"Tudo bem! Seu agendamento {codigo} continua mantido.",
            )

        opcoes = [
            OpcaoResposta(numero=1, id="humano", label="Falar com uma pessoa do salão"),
            OpcaoResposta(numero=2, id="manter", label="Manter o agendamento e voltar ao menu"),
        ]
        return self._responder_fora_do_fluxo_ou_erro(
            sessao,
            texto_limpo,
            texto_norm,
            agora,
            prompt_atual=f"Escolha uma opção:\n{_formatar_opcoes(opcoes)}",
            opcoes_atuais=opcoes,
        )

    # --- Fluxo de remarcação segura ---

    def _iniciar_remarcacao(
        self,
        *,
        sessao: SessaoConversa,
        agora: datetime,
        sessao_expirada: bool = False,
    ) -> RespostaBot:
        ativos = self.repo.listar_agendamentos_cliente(
            sessao.telefone,
            apenas_confirmados=True,
            a_partir_de=agora,
        )
        if not ativos:
            sessao.estado = "inicio"
            sessao.dados = {}
            return self._salvar_e_responder(
                sessao,
                agora,
                texto=(
                    "Você não possui agendamentos futuros ativos para remarcar. "
                    "Envie qualquer mensagem para fazer um novo agendamento."
                ),
                sessao_expirada=sessao_expirada,
            )

        opcoes = self._opcoes_agendamentos_cliente(ativos)
        sessao.estado = "remarcando_escolhendo"
        sessao.dados = {
            "codigos_remarcacao": [ag.codigo for ag in ativos],
            "erros_consecutivos": 0,
            "fora_do_fluxo_count": 0,
        }
        texto = (
            "Qual agendamento você deseja remarcar? "
            "(Seu horário atual só será substituído depois que o novo for confirmado.)\n"
            f"{_formatar_opcoes(opcoes)}\n\n"
            "Digite o número ou o código do agendamento."
        )
        return self._salvar_e_responder(
            sessao,
            agora,
            texto=texto,
            opcoes=opcoes,
            sessao_expirada=sessao_expirada,
        )

    def _estado_remarcando_escolhendo(
        self,
        sessao: SessaoConversa,
        texto_limpo: str,
        texto_norm: str,
        agora: datetime,
    ) -> RespostaBot:
        codigos: list[str] = sessao.dados.get("codigos_remarcacao", [])
        codigo_escolhido: str | None = None

        if texto_norm.isdigit():
            idx = int(texto_norm)
            if 1 <= idx <= len(codigos):
                codigo_escolhido = codigos[idx - 1]
        else:
            for cod in codigos:
                if texto_norm == cod.lower():
                    codigo_escolhido = cod
                    break

        if codigo_escolhido is None:
            ativos = self.repo.listar_agendamentos_cliente(
                sessao.telefone,
                apenas_confirmados=True,
                a_partir_de=agora,
            )
            opcoes = self._opcoes_agendamentos_cliente(ativos)
            prompt = f"Qual agendamento você deseja remarcar?\n{_formatar_opcoes(opcoes)}"
            return self._responder_fora_do_fluxo_ou_erro(
                sessao,
                texto_limpo,
                texto_norm,
                agora,
                prompt_atual=prompt,
                opcoes_atuais=opcoes,
            )

        ag = self.repo.obter_agendamento_por_codigo(codigo_escolhido)
        if ag is None or ag.status != "confirmado":
            sessao.estado = "inicio"
            sessao.dados = {}
            return self._salvar_e_responder(
                sessao,
                agora,
                texto="Esse agendamento não está mais ativo.",
            )

        self._resetar_contadores_erro(sessao)
        servico = self.config.obter_servico(ag.servico_id)
        prof = self.config.obter_profissional(ag.profissional_id)
        sessao.dados = {
            "remarcando_codigo": ag.codigo,
            "servico_id": servico.id,
            "profissional_id": prof.id,
            "erros_consecutivos": 0,
            "fora_do_fluxo_count": 0,
        }
        sessao.estado = "escolhendo_dia"
        prompt, opcoes_dias = self._prompt_dias(servico, prof, agora)
        sessao.dados["opcoes_dias"] = [op.id for op in opcoes_dias]
        return self._salvar_e_responder(
            sessao,
            agora,
            texto=(
                f"Vamos remarcar o agendamento {ag.codigo} "
                f"({servico.nome} com {prof.nome}).\n"
                "Se você desistir no meio, seu horário original continua garantido.\n\n"
                f"{prompt}"
            ),
            opcoes=opcoes_dias,
        )
