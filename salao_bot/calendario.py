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
    profissional_id: str | None = None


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


class ClienteGoogleCalendarBearer(ClienteGoogleCalendar):
    """Cliente HTTP da Google Calendar API v3 usando um `access_token` OAuth da funcionária."""

    def __init__(
        self,
        access_token: str,
        *,
        timeout: float = 15.0,
        http_client: httpx.Client | None = None,
    ) -> None:
        self._access_token = access_token
        self._timeout = timeout
        self._http_client = http_client

    def _requisitar(
        self,
        metodo: str,
        caminho: str,
        *,
        corpo: dict[str, Any] | None = None,
        ignorar_404_410: bool = False,
    ) -> dict[str, Any]:
        proprio = self._http_client is None
        client = self._http_client or httpx.Client(timeout=self._timeout)
        try:
            resp = client.request(
                metodo,
                f"{GOOGLE_CALENDAR_API_BASE}{caminho}",
                headers={
                    "Authorization": f"Bearer {self._access_token}",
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
                        self._access_token,
                    ),
                    http_status=resp.status_code,
                )
            return resp.json() if resp.content else {}
        except httpx.HTTPError as exc:
            raise GoogleCalendarError(
                _sanitizar_segredos(
                    f"Falha de rede na Google Calendar API: {exc}",
                    self._access_token,
                )
            ) from None
        finally:
            if proprio:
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
        self._requisitar("DELETE", f"/calendars/{cal_enc}/events/{ev_enc}", ignorar_404_410=True)


class EspelhoGoogleCalendarPorProfissional(EspelhoAgenda):
    """Espelho por funcionária usando o `refresh_token` criptografado dela (Etapa 11).

    - Sem conexão ativa para a profissional: no-op silencioso (não bloqueia agendamento).
    - Em falha de renovação/revogação (400/401/403): marca a profissional como
      `conexao_quebrada=True` no banco para a gerência gerar novo convite.
    """

    def __init__(
        self,
        repositorio: RepositorioSQLite,
        cliente_oauth: Any,
        criptografia: Any,
        *,
        fabrica_cliente_eventos: Any | None = None,
    ) -> None:
        self.repo = repositorio
        self.cliente_oauth = cliente_oauth
        self.criptografia = criptografia
        self._fabrica_cliente = fabrica_cliente_eventos or (
            lambda access_token: ClienteGoogleCalendarBearer(access_token)
        )
        self._cache_tokens: dict[str, tuple[str, float]] = {}

    def _localizar_profissional_por_calendar(
        self,
        calendar_id: str,
        profissional_id: str | None = None,
    ):
        if profissional_id:
            prof = self.repo.obter_profissional(profissional_id)
            if prof is not None:
                return prof
        for p in self.repo.listar_profissionais(apenas_ativas=False):
            if p.google_calendar_id == calendar_id:
                return p
        return None

    def _obter_cliente_para_profissional(
        self,
        calendar_id: str,
        profissional_id: str | None = None,
    ) -> tuple[str, ClienteGoogleCalendar] | None:
        from salao_bot.google_oauth import ErroCriptografiaToken, ErroGoogleOAuth

        prof = self._localizar_profissional_por_calendar(calendar_id, profissional_id)
        if prof is None or not prof.ativa or not prof.refresh_token_enc or not prof.google_calendar_id:
            return None

        agora_epoch = time.time()
        cached = self._cache_tokens.get(prof.id)
        if cached and agora_epoch < cached[1] - 60:
            return prof.id, self._fabrica_cliente(cached[0])

        try:
            refresh_token = self.criptografia.descriptografar(prof.refresh_token_enc)
            access_token, expires_in = self.cliente_oauth.renovar_access_token(
                refresh_token=refresh_token
            )
        except (ErroGoogleOAuth, ErroCriptografiaToken) as exc:
            self._cache_tokens.pop(prof.id, None)
            self.repo.marcar_conexao_google_quebrada(prof.id, datetime.now())
            raise GoogleCalendarError(f"Conexão Google da profissional '{prof.id}' falhou: {exc}") from None

        self._cache_tokens[prof.id] = (access_token, agora_epoch + expires_in)
        return prof.id, self._fabrica_cliente(access_token)

    def _tratar_erro_chamada(self, prof_id: str, exc: GoogleCalendarError) -> None:
        if exc.http_status in (401, 403):
            self._cache_tokens.pop(prof_id, None)
            self.repo.marcar_conexao_google_quebrada(prof_id, datetime.now())

    def criar_evento(self, evento: EventoAgenda) -> str:
        alvo = self._obter_cliente_para_profissional(evento.calendar_id, evento.profissional_id)
        if alvo is None:
            return ""
        prof_id, cliente = alvo
        try:
            return cliente.inserir_evento(evento.calendar_id, montar_corpo_evento_google(evento))
        except GoogleCalendarError as exc:
            self._tratar_erro_chamada(prof_id, exc)
            raise

    def atualizar_evento(self, calendar_id: str, event_id: str, evento: EventoAgenda) -> str:
        alvo = self._obter_cliente_para_profissional(calendar_id, evento.profissional_id)
        if alvo is None:
            return event_id
        prof_id, cliente = alvo
        try:
            return cliente.atualizar_evento(calendar_id, event_id, montar_corpo_evento_google(evento))
        except GoogleCalendarError as exc:
            self._tratar_erro_chamada(prof_id, exc)
            raise

    def remover_evento(self, calendar_id: str, event_id: str) -> None:
        alvo = self._obter_cliente_para_profissional(calendar_id)
        if alvo is None:
            return
        prof_id, cliente = alvo
        try:
            cliente.deletar_evento(calendar_id, event_id)
        except GoogleCalendarError as exc:
            self._tratar_erro_chamada(prof_id, exc)
            raise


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

    def _obter_prof_dados(self, profissional_id: str) -> tuple[str, str | None, bool]:
        """Retorna `(nome, google_calendar_id, conectada_por_oauth)` lendo do banco ou YAML."""
        reg = self.repo.obter_profissional(profissional_id)
        if reg is not None:
            cal_id = reg.google_calendar_id
            if not cal_id:
                try:
                    cal_id = self.config.obter_profissional(profissional_id).google_calendar_id
                except KeyError:
                    cal_id = None
            return reg.nome, cal_id, bool(reg.refresh_token_enc)
        prof = self.config.obter_profissional(profissional_id)
        return prof.nome, prof.google_calendar_id, False

    def _montar_evento(
        self,
        ag: AgendamentoRegistro,
        *,
        codigo_substituido: str | None = None,
    ) -> EventoAgenda | None:
        from salao_bot.ui_tema import mascarar_telefone

        prof_nome, cal_bruto, tem_oauth = self._obter_prof_dados(ag.profissional_id)
        calendar_id = (cal_bruto or "").strip()
        if not calendar_id:
            if isinstance(self.espelho, EspelhoWebhookAppsScript):
                calendar_id = "primary"
            else:
                return None
        if isinstance(self.espelho, EspelhoGoogleCalendarPorProfissional) and not tem_oauth:
            return None
        srv = self.config.obter_servico(ag.servico_id)
        fim = ag.inicio + timedelta(minutes=ag.duracao_minutos)
        titulo = f"{srv.nome} — [{ag.codigo}]"
        descricao = (
            f"Espelho automático (somente leitura) — fonte da verdade: painel do salão.\n"
            f"Código: {ag.codigo}\n"
            f"Serviço: {srv.nome} ({ag.duracao_minutos} min)\n"
            f"Profissional: {prof_nome}\n"
            f"Cliente: {mascarar_telefone(ag.telefone)}"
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
            profissional_id=ag.profissional_id,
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
        _, cal_bruto, _ = self._obter_prof_dados(agendamento.profissional_id)
        tem_cal = bool((cal_bruto or "").strip())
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
                if novo_id:
                    self.repo.salvar_evento_calendario(
                        agendamento_codigo=evento.agendamento_codigo,
                        calendar_id=cal_id,
                        google_event_id=novo_id,
                        agora=ref_agora,
                    )
            else:
                ev_id = self.espelho.criar_evento(evento)
                if ev_id:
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
                if ev_id:
                    self.repo.salvar_evento_calendario(
                        agendamento_codigo=evento.agendamento_codigo,
                        calendar_id=evento.calendar_id,
                        google_event_id=ev_id,
                        agora=ref_agora,
                    )
            else:
                ev_id = self.espelho.criar_evento(evento)
                if ev_id:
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


_PLACEHOLDERS_WEBHOOK_CALENDARIO = {
    "",
    "trocar",
    "changeme",
    "seu_segredo_aqui",
    "https://script.google.com/macros/s/SEU_ID/exec",
}


def _formatar_iso_com_fuso(dt: datetime, fuso_horario: str) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=ZoneInfo(fuso_horario))
    return dt.isoformat()


class EspelhoWebhookAppsScript(EspelhoAgenda):
    """Espelho imediato via webhook HTTP para Google Apps Script (Etapa 17).

    Envia POST JSON para `CALENDAR_WEBHOOK_URL` com header `X-Webhook-Secret`
    (e campo `secret` no corpo JSON para compatibilidade com Apps Script, que
    não expõe headers customizados em `doPost(e)`).
    Nunca vaza o segredo em mensagens de erro ou logs.
    """

    def __init__(
        self,
        webhook_url: str,
        webhook_secret: str,
        *,
        timeout: float = 8.0,
        http_client: httpx.Client | None = None,
    ) -> None:
        url = webhook_url.strip()
        secret = webhook_secret.strip()
        if not url.lower().startswith(("http://", "https://")):
            raise ValueError("CALENDAR_WEBHOOK_URL deve começar com http:// ou https://.")
        if not secret:
            raise ValueError("CALENDAR_WEBHOOK_SECRET não pode ser vazio.")
        self._webhook_url = url
        self._webhook_secret = secret
        self._timeout = timeout
        self._http_client = http_client

    def _sanitizar(self, texto: str) -> str:
        limpo = texto.replace(self._webhook_secret, "[REDACTED]")
        if "?" in self._webhook_url:
            base = self._webhook_url.split("?", 1)[0]
            limpo = limpo.replace(self._webhook_url, f"{base}?[REDACTED]")
        return limpo

    def _enviar(self, payload: dict[str, Any]) -> dict[str, Any]:
        headers = {
            "Content-Type": "application/json",
            "X-Webhook-Secret": self._webhook_secret,
        }
        corpo = {**payload, "secret": self._webhook_secret}
        try:
            if self._http_client is not None:
                resp = self._http_client.post(
                    self._webhook_url,
                    json=corpo,
                    headers=headers,
                    timeout=self._timeout,
                )
            else:
                with httpx.Client(timeout=self._timeout, follow_redirects=True) as client:
                    resp = client.post(
                        self._webhook_url,
                        json=corpo,
                        headers=headers,
                    )
        except httpx.HTTPError as exc:
            raise GoogleCalendarError(
                f"Falha de rede ao chamar webhook Apps Script: {self._sanitizar(str(exc))}"
            ) from None

        if resp.status_code >= 400:
            detalhe = self._sanitizar(resp.text[:200])
            raise GoogleCalendarError(
                f"Webhook Apps Script retornou HTTP {resp.status_code}: {detalhe}",
                http_status=resp.status_code,
            )

        try:
            dados = resp.json()
        except ValueError:
            return {"ok": True}

        if isinstance(dados, dict) and dados.get("ok") is False:
            erro = self._sanitizar(str(dados.get("erro") or dados.get("error") or "erro desconhecido"))
            raise GoogleCalendarError(f"Webhook Apps Script recusou operação: {erro}")

        return dados if isinstance(dados, dict) else {"ok": True}

    def criar_evento(self, evento: EventoAgenda) -> str:
        resp = self._enviar(
            {
                "acao": "criar",
                "codigo": evento.agendamento_codigo,
                "titulo": evento.titulo,
                "descricao": evento.descricao,
                "inicio_iso": _formatar_iso_com_fuso(evento.inicio, evento.fuso_horario),
                "fim_iso": _formatar_iso_com_fuso(evento.fim, evento.fuso_horario),
                "fuso_horario": evento.fuso_horario,
                "calendar_id": evento.calendar_id,
            }
        )
        return str(resp.get("event_id") or evento.agendamento_codigo)

    def atualizar_evento(self, calendar_id: str, event_id: str, evento: EventoAgenda) -> str:
        codigo_alvo = evento.codigo_substituido or evento.agendamento_codigo
        resp = self._enviar(
            {
                "acao": "atualizar",
                "codigo": codigo_alvo,
                "novo_codigo": evento.agendamento_codigo,
                "titulo": evento.titulo,
                "descricao": evento.descricao,
                "inicio_iso": _formatar_iso_com_fuso(evento.inicio, evento.fuso_horario),
                "fim_iso": _formatar_iso_com_fuso(evento.fim, evento.fuso_horario),
                "fuso_horario": evento.fuso_horario,
                "calendar_id": calendar_id,
            }
        )
        return str(resp.get("event_id") or evento.agendamento_codigo)

    def remover_evento(self, calendar_id: str, event_id: str) -> None:
        self._enviar(
            {
                "acao": "remover",
                "codigo": event_id,
                "titulo": "",
                "descricao": "",
                "inicio_iso": "",
                "fim_iso": "",
                "fuso_horario": "America/Fortaleza",
                "calendar_id": calendar_id,
            }
        )


def obter_config_webhook_calendario_env(
    env: dict[str, str] | None = None,
) -> tuple[str, str] | None:
    """Lê `(CALENDAR_WEBHOOK_URL, CALENDAR_WEBHOOK_SECRET)` do ambiente se ambos válidos."""
    fonte = os.environ if env is None else env
    url = (fonte.get("CALENDAR_WEBHOOK_URL") or "").strip()
    secret = (fonte.get("CALENDAR_WEBHOOK_SECRET") or "").strip()
    if (
        not url
        or not secret
        or url.lower() in _PLACEHOLDERS_WEBHOOK_CALENDARIO
        or secret.lower() in _PLACEHOLDERS_WEBHOOK_CALENDARIO
    ):
        return None
    return url, secret


def criar_sincronizador_calendario_env(
    config: ConfigSalao,
    repositorio: RepositorioSQLite,
    *,
    env: dict[str, str] | None = None,
    http_client_webhook: httpx.Client | None = None,
) -> SincronizadorCalendario:
    """Cria `SincronizadorCalendario` a partir do ambiente.

    Prioridade:
    1. Webhook Apps Script (Etapa 17): quando `CALENDAR_WEBHOOK_URL` e
       `CALENDAR_WEBHOOK_SECRET` estão configurados.
    2. OAuth por funcionária (Etapa 11): quando `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`
       e `TOKEN_ENCRYPTION_KEY` estão configurados.
    3. Service Account (Etapa 7/16): quando `GOOGLE_SERVICE_ACCOUNT_JSON` ou
       `GOOGLE_APPLICATION_CREDENTIALS` está configurado.
    4. Espelho desligado (`espelho=None`), mantendo o bot funcionando normalmente.
    """
    cfg_webhook = obter_config_webhook_calendario_env(env)
    if cfg_webhook is not None:
        url_wh, secret_wh = cfg_webhook
        espelho_wh = EspelhoWebhookAppsScript(
            url_wh,
            secret_wh,
            http_client=http_client_webhook,
        )
        return SincronizadorCalendario(config, repositorio, espelho=espelho_wh)

    from salao_bot.google_oauth import (
        ClienteGoogleOAuthHTTP,
        obter_config_google_oauth_env,
        obter_criptografia_tokens_env,
    )

    cfg_oauth = obter_config_google_oauth_env(env)
    cripto = obter_criptografia_tokens_env(env)
    if cfg_oauth is not None and cripto is not None:
        espelho_oauth = EspelhoGoogleCalendarPorProfissional(
            repositorio,
            ClienteGoogleOAuthHTTP(cfg_oauth),
            cripto,
        )
        return SincronizadorCalendario(config, repositorio, espelho=espelho_oauth)

    cred = carregar_credencial_google_env(env)
    if cred is None:
        return SincronizadorCalendario(config, repositorio, espelho=None)
    cliente = ClienteGoogleCalendarAPI(cred)
    return SincronizadorCalendario(config, repositorio, espelho=EspelhoGoogleCalendar(cliente))
