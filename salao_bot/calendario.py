"""Espelho somente leitura no Google Calendar com fila/outbox SQLite (Etapa 7).

Princípio fundamental:
- O SQLite continua a ÚNICA fonte da verdade e quem decide disponibilidade.
- O Google Calendar é apenas vitrine (somente leitura para humanos):
  - agendamento confirmado -> cria evento no calendário da profissional;
  - cancelamento -> remove evento;
  - remarcação -> atualiza evento (ou move de calendário se trocar profissional).
- Toda sincronização passa por uma fila/outbox no SQLite (`calendario_outbox`):
  se a API do Google falhar, a confirmação/cancelamento/remarcação NÃO é bloqueada
  e o item permanece pendente na outbox para retry posterior (`processar_outbox`).
- Sem credencial configurada (`GOOGLE_SERVICE_ACCOUNT_JSON` /
  `GOOGLE_APPLICATION_CREDENTIALS`), o espelho fica desligado e o bot funciona igual.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from pydantic import BaseModel, ConfigDict

from salao_bot.config import ConfigSalao
from salao_bot.repositorio import AgendamentoRegistro, OutboxCalendarioItem, RepositorioSQLite

logger = logging.getLogger("salao_bot.calendario")

GOOGLE_CALENDAR_SCOPE = "https://www.googleapis.com/auth/calendar.events"
DEFAULT_GOOGLE_TOKEN_URI = "https://oauth2.googleapis.com/token"
GOOGLE_CALENDAR_API_BASE = "https://www.googleapis.com/calendar/v3"


class GoogleCalendarError(RuntimeError):
    """Erro ao autenticar ou chamar a Google Calendar API (com segredos sanitizados)."""

    def __init__(self, message: str, *, http_status: int | None = None) -> None:
        super().__init__(message)
        self.http_status = http_status


@dataclass(frozen=True)
class CredencialServiceAccount:
    """Dados mínimos de uma Service Account do Google carregados do ambiente."""

    client_email: str
    private_key: str
    token_uri: str = DEFAULT_GOOGLE_TOKEN_URI


class EventoAgenda(BaseModel):
    """Representação interna de um evento a espelhar no calendário."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    agendamento_codigo: str
    calendar_id: str
    titulo: str
    descricao: str
    inicio: datetime
    fim: datetime
    fuso_horario: str
    codigo_substituido: str | None = None


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _sanitizar_segredos(texto: str, *segredos: str | None) -> str:
    resultado = texto
    for segredo in segredos:
        if segredo:
            resultado = resultado.replace(segredo, "[REDACTED]")
    return resultado


def carregar_credencial_google_env(
    env: dict[str, str] | None = None,
) -> CredencialServiceAccount | None:
    """Lê credencial Service Account de `GOOGLE_SERVICE_ACCOUNT_JSON` ou `GOOGLE_APPLICATION_CREDENTIALS`.

    Retorna `None` quando nenhuma das variáveis está definida (espelho desligado).
    """
    fonte = os.environ if env is None else env
    raw_json = (fonte.get("GOOGLE_SERVICE_ACCOUNT_JSON") or "").strip()
    caminho_cred = (fonte.get("GOOGLE_APPLICATION_CREDENTIALS") or "").strip()

    if not raw_json and not caminho_cred:
        return None

    try:
        if raw_json:
            dados = json.loads(raw_json)
        else:
            arquivo = Path(caminho_cred)
            if not arquivo.is_file():
                raise GoogleCalendarError(
                    "Arquivo indicado em GOOGLE_APPLICATION_CREDENTIALS não encontrado."
                )
            dados = json.loads(arquivo.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise GoogleCalendarError(
            "Credencial Google Service Account não é um JSON válido."
        ) from exc

    if not isinstance(dados, dict):
        raise GoogleCalendarError("Credencial Google Service Account deve ser um objeto JSON.")

    client_email = str(dados.get("client_email") or "").strip()
    private_key = str(dados.get("private_key") or "").strip()
    token_uri = str(dados.get("token_uri") or DEFAULT_GOOGLE_TOKEN_URI).strip()
    if not client_email or not private_key:
        raise GoogleCalendarError(
            "Credencial Google Service Account incompleta (exige client_email e private_key)."
        )

    return CredencialServiceAccount(
        client_email=client_email,
        private_key=private_key,
        token_uri=token_uri or DEFAULT_GOOGLE_TOKEN_URI,
    )


# --- Interfaces desacopladas (EspelhoAgenda + ClienteGoogleCalendar) ---


class EspelhoAgenda(ABC):
    """Contrato para espelhamento de agendamentos em agenda externa (somente leitura)."""

    @abstractmethod
    def criar_evento(self, evento: EventoAgenda) -> str:
        """Cria um evento no calendário externo e retorna seu ID."""

    @abstractmethod
    def atualizar_evento(self, calendar_id: str, event_id: str, evento: EventoAgenda) -> str:
        """Atualiza um evento existente e retorna seu ID."""

    @abstractmethod
    def remover_evento(self, calendar_id: str, event_id: str) -> None:
        """Remove (ou marca cancelado) um evento existente."""


class ClienteGoogleCalendar(ABC):
    """Cliente mockável da Google Calendar API v3."""

    @abstractmethod
    def inserir_evento(self, calendar_id: str, corpo: dict[str, Any]) -> str:
        """Executa `POST /calendars/{calendarId}/events` e retorna o `id` do evento."""

    @abstractmethod
    def atualizar_evento(self, calendar_id: str, event_id: str, corpo: dict[str, Any]) -> str:
        """Executa `PUT /calendars/{calendarId}/events/{eventId}` e retorna o `id`."""

    @abstractmethod
    def deletar_evento(self, calendar_id: str, event_id: str) -> None:
        """Executa `DELETE /calendars/{calendarId}/events/{eventId}`."""


class ClienteGoogleCalendarAPI(ClienteGoogleCalendar):
    """Implementação real da Google Calendar API v3 usando Service Account (JWT RS256).

    Aceita `http_client` injetável (`httpx.MockTransport`) para testes sem rede real.
    """

    def __init__(
        self,
        credencial: CredencialServiceAccount,
        *,
        timeout: float = 15.0,
        http_client: httpx.Client | None = None,
    ) -> None:
        self._credencial = credencial
        self._timeout = timeout
        self._http_client = http_client
        self._access_token: str | None = None
        self._token_expira_em: float = 0.0

    def _montar_jwt_assertion(self, agora_epoch: int) -> str:
        header = {"alg": "RS256", "typ": "JWT"}
        claims = {
            "iss": self._credencial.client_email,
            "scope": GOOGLE_CALENDAR_SCOPE,
            "aud": self._credencial.token_uri,
            "iat": agora_epoch,
            "exp": agora_epoch + 3600,
        }
        signing_input = (
            f"{_b64url(json.dumps(header, separators=(',', ':')).encode('utf-8'))}."
            f"{_b64url(json.dumps(claims, separators=(',', ':')).encode('utf-8'))}"
        )
        try:
            chave = serialization.load_pem_private_key(
                self._credencial.private_key.encode("utf-8"),
                password=None,
            )
            assinatura = chave.sign(
                signing_input.encode("ascii"),
                padding.PKCS1v15(),
                hashes.SHA256(),
            )
        except Exception as exc:
            raise GoogleCalendarError(
                _sanitizar_segredos(
                    f"Falha ao assinar JWT da Service Account: {exc}",
                    self._credencial.private_key,
                )
            ) from None
        return f"{signing_input}.{_b64url(assinatura)}"

    def _obter_access_token(self, client: httpx.Client) -> str:
        agora = time.time()
        if self._access_token and agora < self._token_expira_em - 60:
            return self._access_token

        assertion = self._montar_jwt_assertion(int(agora))
        try:
            resp = client.post(
                self._credencial.token_uri,
                data={
                    "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                    "assertion": assertion,
                },
            )
        except httpx.HTTPError as exc:
            raise GoogleCalendarError(
                _sanitizar_segredos(
                    f"Falha de rede ao obter token OAuth2 do Google: {exc}",
                    self._credencial.private_key,
                )
            ) from None

        if resp.status_code >= 400:
            raise GoogleCalendarError(
                _sanitizar_segredos(
                    f"Erro OAuth2 Google HTTP {resp.status_code}: {resp.text}",
                    self._credencial.private_key,
                ),
                http_status=resp.status_code,
            )

        body = resp.json()
        token = str(body.get("access_token") or "").strip()
        if not token:
            raise GoogleCalendarError("Resposta OAuth2 do Google sem access_token.")
        expires_in = int(body.get("expires_in") or 3600)
        self._access_token = token
        self._token_expira_em = agora + expires_in
        return token

    def _requisitar(
        self,
        metodo: str,
        caminho: str,
        *,
        corpo: dict[str, Any] | None = None,
        ignorar_404_410: bool = False,
    ) -> dict[str, Any]:
        cliente_proprio = self._http_client is None
        client = self._http_client or httpx.Client(timeout=self._timeout)
        token: str | None = None
        try:
            token = self._obter_access_token(client)
            url = f"{GOOGLE_CALENDAR_API_BASE}{caminho}"
            resp = client.request(
                metodo,
                url,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                },
                json=corpo,
            )
            if ignorar_404_410 and resp.status_code in (404, 410):
                return {}
            if resp.status_code >= 400:
                raise GoogleCalendarError(
                    _sanitizar_segredos(
                        f"Erro Google Calendar API HTTP {resp.status_code}: {resp.text}",
                        token,
                        self._credencial.private_key,
                    ),
                    http_status=resp.status_code,
                )
            return resp.json() if resp.content else {}
        except httpx.HTTPError as exc:
            raise GoogleCalendarError(
                _sanitizar_segredos(
                    f"Falha de rede na Google Calendar API: {exc}",
                    token,
                    self._credencial.private_key,
                )
            ) from None
        finally:
            if cliente_proprio:
                client.close()

    def inserir_evento(self, calendar_id: str, corpo: dict[str, Any]) -> str:
        cal_enc = quote(calendar_id, safe="")
        data = self._requisitar("POST", f"/calendars/{cal_enc}/events", corpo=corpo)
        event_id = str(data.get("id") or "").strip()
        if not event_id:
            raise GoogleCalendarError("Google Calendar API não retornou id do evento criado.")
        return event_id

    def atualizar_evento(self, calendar_id: str, event_id: str, corpo: dict[str, Any]) -> str:
        cal_enc = quote(calendar_id, safe="")
        ev_enc = quote(event_id, safe="")
        data = self._requisitar("PUT", f"/calendars/{cal_enc}/events/{ev_enc}", corpo=corpo)
        return str(data.get("id") or event_id)

    def deletar_evento(self, calendar_id: str, event_id: str) -> None:
        cal_enc = quote(calendar_id, safe="")
        ev_enc = quote(event_id, safe="")
        self._requisitar(
            "DELETE",
            f"/calendars/{cal_enc}/events/{ev_enc}",
            ignorar_404_410=True,
        )


def montar_corpo_evento_google(evento: EventoAgenda) -> dict[str, Any]:
    """Converte `EventoAgenda` no payload JSON da Google Calendar API v3."""
    tz = ZoneInfo(evento.fuso_horario)
    inicio_tz = evento.inicio.replace(tzinfo=tz)
    fim_tz = evento.fim.replace(tzinfo=tz)
    return {
        "summary": evento.titulo,
        "description": evento.descricao,
        "start": {
            "dateTime": inicio_tz.isoformat(),
            "timeZone": evento.fuso_horario,
        },
        "end": {
            "dateTime": fim_tz.isoformat(),
            "timeZone": evento.fuso_horario,
        },
        "extendedProperties": {
            "private": {
                "agendamento_codigo": evento.agendamento_codigo,
                "origem": "salao_bot_espelho_somente_leitura",
            }
        },
    }


class EspelhoGoogleCalendar(EspelhoAgenda):
    """Espelho de agenda apoiado em `ClienteGoogleCalendar` (real ou fake)."""

    def __init__(self, cliente: ClienteGoogleCalendar) -> None:
        self.cliente = cliente

    def criar_evento(self, evento: EventoAgenda) -> str:
        corpo = montar_corpo_evento_google(evento)
        return self.cliente.inserir_evento(evento.calendar_id, corpo)

    def atualizar_evento(self, calendar_id: str, event_id: str, evento: EventoAgenda) -> str:
        corpo = montar_corpo_evento_google(evento)
        return self.cliente.atualizar_evento(calendar_id, event_id, corpo)

    def remover_evento(self, calendar_id: str, event_id: str) -> None:
        self.cliente.deletar_evento(calendar_id, event_id)


# --- Orquestrador com fila/outbox SQLite (nunca bloqueia o agendamento) ---


class SincronizadorCalendario:
    """Sincroniza agendamentos do SQLite com `EspelhoAgenda` via outbox persistente.

    - Se `espelho` for `None` (ex.: sem credencial configurada), opera em modo
      desligado (no-op) e o bot funciona exatamente igual.
    - Falhas da API externa são capturadas e mantidas pendentes na outbox SQLite
      para retry posterior via `processar_outbox()`, nunca bloqueando o fluxo do bot.
    """

    def __init__(
        self,
        config: ConfigSalao,
        repositorio: RepositorioSQLite,
        espelho: EspelhoAgenda | None = None,
    ) -> None:
        self.config = config
        self.repo = repositorio
        self.espelho = espelho

    @property
    def ativo(self) -> bool:
        return self.espelho is not None

    def _agora_salao(self) -> datetime:
        tz = ZoneInfo(self.config.salao.fuso_horario)
        return datetime.now(tz).replace(tzinfo=None)

    def _montar_evento(
        self,
        ag: AgendamentoRegistro,
        *,
        codigo_substituido: str | None = None,
    ) -> EventoAgenda | None:
        prof = self.config.obter_profissional(ag.profissional_id)
        calendar_id = (prof.google_calendar_id or "").strip()
        if not calendar_id:
            return None
        srv = self.config.obter_servico(ag.servico_id)
        fim = ag.inicio + timedelta(minutes=ag.duracao_minutos)
        titulo = f"{srv.nome} — [{ag.codigo}]"
        descricao = (
            f"Espelho automático (somente leitura) — fonte da verdade: painel do salão.\n"
            f"Código: {ag.codigo}\n"
            f"Serviço: {srv.nome} ({ag.duracao_minutos} min)\n"
            f"Profissional: {prof.nome}\n"
            f"Cliente: {ag.telefone}"
        )
        return EventoAgenda(
            agendamento_codigo=ag.codigo,
            calendar_id=calendar_id,
            titulo=titulo,
            descricao=descricao,
            inicio=ag.inicio,
            fim=fim,
            fuso_horario=self.config.salao.fuso_horario,
            codigo_substituido=codigo_substituido,
        )

    def ao_confirmar(
        self,
        agendamento: AgendamentoRegistro,
        *,
        codigo_substituido: str | None = None,
        agora: datetime | None = None,
    ) -> None:
        """Enfileira criação ou atualização (remarcação) e tenta sincronizar sem bloquear."""
        if not self.ativo:
            return
        ref_agora = agora or self._agora_salao()
        evento = self._montar_evento(agendamento, codigo_substituido=codigo_substituido)

        if codigo_substituido:
            if evento is None:
                # Nova profissional não tem calendário configurado: se havia evento antigo, remove
                if self.repo.obter_evento_calendario(codigo_substituido) is not None:
                    self.repo.enfileirar_outbox_calendario(
                        operacao="remover",
                        agendamento_codigo=codigo_substituido,
                        payload={"agendamento_codigo": codigo_substituido},
                        agora=ref_agora,
                    )
                    self.processar_outbox(agora=ref_agora)
                return
            self.repo.enfileirar_outbox_calendario(
                operacao="atualizar",
                agendamento_codigo=agendamento.codigo,
                payload=evento.model_dump(mode="json"),
                agora=ref_agora,
            )
            self.processar_outbox(agora=ref_agora)
            return

        if evento is None:
            return
        self.repo.enfileirar_outbox_calendario(
            operacao="criar",
            agendamento_codigo=agendamento.codigo,
            payload=evento.model_dump(mode="json"),
            agora=ref_agora,
        )
        self.processar_outbox(agora=ref_agora)

    def ao_cancelar(
        self,
        agendamento: AgendamentoRegistro,
        *,
        agora: datetime | None = None,
    ) -> None:
        """Enfileira remoção do evento cancelado e tenta sincronizar sem bloquear."""
        if not self.ativo:
            return
        ref_agora = agora or self._agora_salao()
        prof = self.config.obter_profissional(agendamento.profissional_id)
        tem_cal = bool((prof.google_calendar_id or "").strip())
        tem_mapeado = self.repo.obter_evento_calendario(agendamento.codigo) is not None
        if not tem_cal and not tem_mapeado:
            return
        self.repo.enfileirar_outbox_calendario(
            operacao="remover",
            agendamento_codigo=agendamento.codigo,
            payload={"agendamento_codigo": agendamento.codigo},
            agora=ref_agora,
        )
        self.processar_outbox(agora=ref_agora)

    def _processar_item(self, item: OutboxCalendarioItem, ref_agora: datetime) -> None:
        assert self.espelho is not None
        if item.operacao == "criar":
            evento = EventoAgenda.model_validate(item.payload)
            existente = self.repo.obter_evento_calendario(evento.agendamento_codigo)
            if existente is not None:
                cal_id, ev_id = existente
                novo_id = self.espelho.atualizar_evento(cal_id, ev_id, evento)
                self.repo.salvar_evento_calendario(
                    agendamento_codigo=evento.agendamento_codigo,
                    calendar_id=cal_id,
                    google_event_id=novo_id,
                    agora=ref_agora,
                )
            else:
                ev_id = self.espelho.criar_evento(evento)
                self.repo.salvar_evento_calendario(
                    agendamento_codigo=evento.agendamento_codigo,
                    calendar_id=evento.calendar_id,
                    google_event_id=ev_id,
                    agora=ref_agora,
                )
            return

        if item.operacao == "atualizar":
            evento = EventoAgenda.model_validate(item.payload)
            chave_anterior = evento.codigo_substituido or evento.agendamento_codigo
            mapeado = self.repo.obter_evento_calendario(chave_anterior)
            if mapeado is None and chave_anterior != evento.agendamento_codigo:
                mapeado = self.repo.obter_evento_calendario(evento.agendamento_codigo)

            if mapeado is not None:
                cal_antigo, ev_antigo = mapeado
                if cal_antigo == evento.calendar_id:
                    ev_id = self.espelho.atualizar_evento(cal_antigo, ev_antigo, evento)
                else:
                    self.espelho.remover_evento(cal_antigo, ev_antigo)
                    ev_id = self.espelho.criar_evento(evento)
                if chave_anterior != evento.agendamento_codigo:
                    self.repo.remover_evento_calendario(chave_anterior)
                self.repo.salvar_evento_calendario(
                    agendamento_codigo=evento.agendamento_codigo,
                    calendar_id=evento.calendar_id,
                    google_event_id=ev_id,
                    agora=ref_agora,
                )
            else:
                ev_id = self.espelho.criar_evento(evento)
                self.repo.salvar_evento_calendario(
                    agendamento_codigo=evento.agendamento_codigo,
                    calendar_id=evento.calendar_id,
                    google_event_id=ev_id,
                    agora=ref_agora,
                )
            return

        if item.operacao == "remover":
            codigo = str(item.payload.get("agendamento_codigo") or item.agendamento_codigo)
            mapeado = self.repo.obter_evento_calendario(codigo)
            if mapeado is not None:
                cal_id, ev_id = mapeado
                self.espelho.remover_evento(cal_id, ev_id)
                self.repo.remover_evento_calendario(codigo)
            return

    def processar_outbox(self, *, agora: datetime | None = None) -> tuple[int, int]:
        """Processa itens pendentes da outbox em ordem FIFO.

        Retorna `(enviados, falhas)` e nunca levanta exceção para o chamador.
        """
        if not self.ativo:
            return (0, 0)
        ref_agora = agora or self._agora_salao()
        enviados = 0
        falhas = 0
        for item in self.repo.listar_outbox_calendario(apenas_pendentes=True):
            try:
                self._processar_item(item, ref_agora)
                self.repo.marcar_outbox_enviado(item.id, ref_agora)
                enviados += 1
            except Exception as exc:
                falhas += 1
                erro_msg = str(exc) or exc.__class__.__name__
                logger.warning(
                    "Falha ao sincronizar item #%s (%s/%s) no espelho de agenda: %s",
                    item.id,
                    item.operacao,
                    item.agendamento_codigo,
                    erro_msg,
                )
                self.repo.registrar_falha_outbox(item.id, erro_msg, ref_agora)
        return (enviados, falhas)


def criar_sincronizador_calendario_env(
    config: ConfigSalao,
    repositorio: RepositorioSQLite,
    *,
    env: dict[str, str] | None = None,
) -> SincronizadorCalendario:
    """Cria `SincronizadorCalendario` a partir do ambiente.

    Se nenhuma credencial Google estiver configurada, retorna sincronizador com
    espelho desligado (`espelho=None`), mantendo o bot funcionando normalmente.
    """
    cred = carregar_credencial_google_env(env)
    if cred is None:
        return SincronizadorCalendario(config, repositorio, espelho=None)
    cliente = ClienteGoogleCalendarAPI(cred)
    return SincronizadorCalendario(config, repositorio, espelho=EspelhoGoogleCalendar(cliente))
