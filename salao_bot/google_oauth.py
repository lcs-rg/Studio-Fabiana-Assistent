"""Autenticação Google OAuth 2.0/OIDC, convites e criptografia de tokens (Etapa 11).

Responsabilidades:
- Criptografia simétrica (Fernet) de `refresh_token` via `TOKEN_ENCRYPTION_KEY`.
- Cookies de sessão de gerentes assinados (HMAC-SHA256) via `SESSION_SECRET`.
- State anti-CSRF assinado para fluxos OAuth (gerente e convite da funcionária).
- Lista de e-mails de gerentes (`MANAGER_EMAILS`, case-insensitive).
- Cliente Google OAuth 2.0 / UserInfo / criação de calendário secundário mockável
  (`ClienteGoogleOAuth` / `ClienteGoogleOAuthHTTP`), sem rede real nos testes e
  sem nunca logar tokens ou códigos.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

import httpx
from cryptography.fernet import Fernet, InvalidToken

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
GOOGLE_CALENDARS_URL = "https://www.googleapis.com/calendar/v3/calendars"

ESCOPOS_GERENTE = ("openid", "email", "profile")
ESCOPOS_CONVITE_FUNCIONARIA = (
    "https://www.googleapis.com/auth/calendar.app.created",
    "openid",
    "email",
)

COOKIE_SESSAO_GERENTE = "salao_manager_session"
COOKIE_OAUTH_STATE = "salao_oauth_state"

_PLACEHOLDERS = {
    "",
    "trocar",
    "changeme",
    "seu_segredo_aqui",
    "ficticio",
}


class ErroConfigGoogleOAuth(RuntimeError):
    """Variável de ambiente obrigatória de OAuth/criptografia ausente ou inválida."""


class ErroCriptografiaToken(RuntimeError):
    """Erro ao criptografar/descriptografar token (ex.: TOKEN_ENCRYPTION_KEY ausente)."""


class ErroGoogleOAuth(RuntimeError):
    """Erro retornado pelos endpoints OAuth/Calendar do Google (sempre sanitizado)."""

    def __init__(self, message: str, *, http_status: int | None = None, error_code: str | None = None) -> None:
        super().__init__(message)
        self.http_status = http_status
        self.error_code = error_code


@dataclass(frozen=True)
class ConfigGoogleOAuth:
    client_id: str
    client_secret: str
    public_base_url: str | None = None


@dataclass(frozen=True)
class TokensGoogleOAuth:
    access_token: str
    refresh_token: str | None = None
    expires_in: int = 3600


@dataclass(frozen=True)
class PerfilGoogle:
    email: str
    nome: str = ""
    email_verificado: bool = True


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    padding_len = (-len(data)) % 4
    return base64.urlsafe_b64decode(data + ("=" * padding_len))


def _sanitizar(texto: str, *segredos: str | None) -> str:
    out = texto
    for s in segredos:
        if s:
            out = out.replace(s, "[REDACTED]")
    return out


# --- Leitura de variáveis de ambiente ---


def obter_config_google_oauth_env(
    env: dict[str, str] | None = None,
) -> ConfigGoogleOAuth | None:
    """Retorna config OAuth se `GOOGLE_CLIENT_ID` e `GOOGLE_CLIENT_SECRET` estiverem definidos."""
    fonte = os.environ if env is None else env
    cid = (fonte.get("GOOGLE_CLIENT_ID") or "").strip()
    csec = (fonte.get("GOOGLE_CLIENT_SECRET") or "").strip()
    if not cid or not csec:
        return None
    if cid.lower() in _PLACEHOLDERS or csec.lower() in _PLACEHOLDERS:
        return None
    base_url = (fonte.get("PUBLIC_BASE_URL") or "").strip().rstrip("/") or None
    return ConfigGoogleOAuth(client_id=cid, client_secret=csec, public_base_url=base_url)


def obter_manager_emails_env(env: dict[str, str] | None = None) -> set[str]:
    """Lê `MANAGER_EMAILS` (separado por vírgula) normalizando em minúsculas."""
    fonte = os.environ if env is None else env
    bruto = (fonte.get("MANAGER_EMAILS") or "").strip()
    if not bruto:
        return set()
    return {item.strip().lower() for item in bruto.split(",") if item.strip()}


def obter_session_secret_env(env: dict[str, str] | None = None) -> str | None:
    fonte = os.environ if env is None else env
    val = (fonte.get("SESSION_SECRET") or "").strip()
    if not val or val.lower() in _PLACEHOLDERS:
        return None
    return val


# --- Criptografia de refresh_token (TOKEN_ENCRYPTION_KEY) ---


class CriptografiaTokens:
    """Criptografa e descriptografa `refresh_token` com Fernet (`TOKEN_ENCRYPTION_KEY`)."""

    def __init__(self, chave: str) -> None:
        chave_limpa = (chave or "").strip()
        if not chave_limpa or chave_limpa.lower() in _PLACEHOLDERS:
            raise ErroCriptografiaToken(
                "Variável TOKEN_ENCRYPTION_KEY ausente. Configure uma chave Fernet válida para conectar o Google Agenda."
            )
        try:
            self._fernet = Fernet(chave_limpa.encode("utf-8"))
        except Exception as exc:
            raise ErroCriptografiaToken(
                "Variável TOKEN_ENCRYPTION_KEY inválida (use uma chave Fernet gerada por Fernet.generate_key())."
            ) from exc

    def criptografar(self, texto: str) -> str:
        return self._fernet.encrypt(texto.encode("utf-8")).decode("ascii")

    def descriptografar(self, token_enc: str) -> str:
        try:
            return self._fernet.decrypt(token_enc.encode("ascii")).decode("utf-8")
        except InvalidToken as exc:
            raise ErroCriptografiaToken(
                "Não foi possível descriptografar o token armazenado (chave inválida ou token corrompido)."
            ) from exc


def obter_criptografia_tokens_env(
    env: dict[str, str] | None = None,
) -> CriptografiaTokens | None:
    fonte = os.environ if env is None else env
    chave = (fonte.get("TOKEN_ENCRYPTION_KEY") or "").strip()
    if not chave:
        return None
    return CriptografiaTokens(chave)


# --- Sessão em cookie assinado e state anti-CSRF ---


class GerenciadorSessaoCookie:
    """Assina e verifica cookies de sessão e state OAuth com HMAC-SHA256."""

    def __init__(self, secret: str) -> None:
        if not secret or secret.strip().lower() in _PLACEHOLDERS:
            raise ErroConfigGoogleOAuth(
                "Variável SESSION_SECRET ausente ou inválida."
            )
        self._secret = secret.encode("utf-8")

    def assinar_payload(self, dados: dict[str, Any], *, ttl_segundos: int) -> str:
        corpo = dict(dados)
        corpo["exp"] = int(time.time()) + ttl_segundos
        raw = json.dumps(corpo, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        b64 = _b64url_encode(raw)
        sig = _b64url_encode(hmac.new(self._secret, b64.encode("ascii"), hashlib.sha256).digest())
        return f"{b64}.{sig}"

    def verificar_payload(self, token: str | None) -> dict[str, Any] | None:
        if not token or "." not in token:
            return None
        partes = token.split(".", 1)
        if len(partes) != 2:
            return None
        b64, sig_recebida = partes
        sig_esperada = _b64url_encode(
            hmac.new(self._secret, b64.encode("ascii"), hashlib.sha256).digest()
        )
        if not hmac.compare_digest(sig_recebida, sig_esperada):
            return None
        try:
            dados = json.loads(_b64url_decode(b64).decode("utf-8"))
        except Exception:
            return None
        if not isinstance(dados, dict):
            return None
        exp = dados.get("exp")
        if not isinstance(exp, int) or int(time.time()) > exp:
            return None
        return dados

    def criar_cookie_gerente(self, *, email: str, nome: str = "", ttl_segundos: int = 8 * 3600) -> str:
        return self.assinar_payload(
            {"tipo": "gerente", "email": email.strip().lower(), "nome": nome.strip()},
            ttl_segundos=ttl_segundos,
        )

    def ler_cookie_gerente(self, cookie_val: str | None) -> dict[str, Any] | None:
        dados = self.verificar_payload(cookie_val)
        if dados is None or dados.get("tipo") != "gerente":
            return None
        return dados

    def criar_state_oauth(
        self,
        *,
        fluxo: str,
        convite_hash: str | None = None,
        ttl_segundos: int = 600,
    ) -> str:
        payload: dict[str, Any] = {
            "tipo": "oauth_state",
            "fluxo": fluxo,
            "nonce": secrets.token_urlsafe(16),
        }
        if convite_hash:
            payload["convite_hash"] = convite_hash
        return self.assinar_payload(payload, ttl_segundos=ttl_segundos)

    def validar_state_oauth(
        self,
        *,
        state_query: str | None,
        state_cookie: str | None,
        fluxo_esperado: str,
    ) -> dict[str, Any] | None:
        if not state_query or not state_cookie:
            return None
        if not hmac.compare_digest(state_query, state_cookie):
            return None
        dados = self.verificar_payload(state_query)
        if dados is None or dados.get("tipo") != "oauth_state":
            return None
        if dados.get("fluxo") != fluxo_esperado:
            return None
        return dados


# --- Convite único (token aleatório guardado só como hash SHA-256) ---


def hash_token_convite(token_puro: str) -> str:
    return hashlib.sha256(token_puro.strip().encode("utf-8")).hexdigest()


def gerar_token_convite() -> tuple[str, str]:
    """Retorna `(token_puro_para_url, token_hash_para_banco)`."""
    token_puro = secrets.token_urlsafe(32)
    return token_puro, hash_token_convite(token_puro)


# --- Cliente Google OAuth 2.0 + Calendar (mockável nos testes) ---


class ClienteGoogleOAuth(ABC):
    """Interface mockável para OAuth 2.0 do Google e criação de calendário secundário."""

    @abstractmethod
    def montar_url_autorizacao(
        self,
        *,
        redirect_uri: str,
        escopos: tuple[str, ...],
        state: str,
        access_type: str | None = None,
        prompt: str | None = None,
    ) -> str:
        """Monta a URL de redirecionamento para o consentimento Google."""

    @abstractmethod
    def trocar_code_por_tokens(self, *, code: str, redirect_uri: str) -> TokensGoogleOAuth:
        """Troca `code` por `access_token` e (quando offline) `refresh_token`."""

    @abstractmethod
    def obter_userinfo(self, *, access_token: str) -> PerfilGoogle:
        """Consulta e-mail e nome do usuário autenticado via OIDC UserInfo."""

    @abstractmethod
    def criar_calendario_secundario(
        self,
        *,
        access_token: str,
        resumo: str,
        fuso_horario: str,
    ) -> str:
        """Cria calendário secundário na conta da funcionária e retorna `calendar_id`."""

    @abstractmethod
    def renovar_access_token(self, *, refresh_token: str) -> tuple[str, int]:
        """Renova `access_token` a partir do `refresh_token` armazenado."""


class ClienteGoogleOAuthHTTP(ClienteGoogleOAuth):
    """Implementação HTTP real usando `httpx` (aceita `http_client` injetável para testes)."""

    def __init__(
        self,
        config: ConfigGoogleOAuth,
        *,
        timeout: float = 15.0,
        http_client: httpx.Client | None = None,
    ) -> None:
        self._config = config
        self._timeout = timeout
        self._http_client = http_client

    def montar_url_autorizacao(
        self,
        *,
        redirect_uri: str,
        escopos: tuple[str, ...],
        state: str,
        access_type: str | None = None,
        prompt: str | None = None,
    ) -> str:
        params: dict[str, str] = {
            "client_id": self._config.client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": " ".join(escopos),
            "state": state,
        }
        if access_type:
            params["access_type"] = access_type
        if prompt:
            params["prompt"] = prompt
        return f"{GOOGLE_AUTH_URL}?{urlencode(params)}"

    def _executar(self, fn):
        proprio = self._http_client is None
        client = self._http_client or httpx.Client(timeout=self._timeout)
        try:
            return fn(client)
        finally:
            if proprio:
                client.close()

    def trocar_code_por_tokens(self, *, code: str, redirect_uri: str) -> TokensGoogleOAuth:
        def _call(client: httpx.Client) -> TokensGoogleOAuth:
            try:
                resp = client.post(
                    GOOGLE_TOKEN_URL,
                    data={
                        "code": code,
                        "client_id": self._config.client_id,
                        "client_secret": self._config.client_secret,
                        "redirect_uri": redirect_uri,
                        "grant_type": "authorization_code",
                    },
                )
            except httpx.HTTPError as exc:
                raise ErroGoogleOAuth(
                    _sanitizar(f"Falha de rede no OAuth Google: {exc}", self._config.client_secret, code)
                ) from None

            if resp.status_code >= 400:
                err_code = None
                try:
                    err_code = resp.json().get("error")
                except Exception:
                    pass
                raise ErroGoogleOAuth(
                    _sanitizar(
                        f"Erro OAuth Google HTTP {resp.status_code}: {resp.text}",
                        self._config.client_secret,
                        code,
                    ),
                    http_status=resp.status_code,
                    error_code=err_code,
                )

            data = resp.json()
            access_token = str(data.get("access_token") or "").strip()
            if not access_token:
                raise ErroGoogleOAuth("Resposta OAuth Google sem access_token.")
            refresh_token = str(data.get("refresh_token") or "").strip() or None
            expires_in = int(data.get("expires_in") or 3600)
            return TokensGoogleOAuth(
                access_token=access_token,
                refresh_token=refresh_token,
                expires_in=expires_in,
            )

        return self._executar(_call)

    def obter_userinfo(self, *, access_token: str) -> PerfilGoogle:
        def _call(client: httpx.Client) -> PerfilGoogle:
            try:
                resp = client.get(
                    GOOGLE_USERINFO_URL,
                    headers={"Authorization": f"Bearer {access_token}"},
                )
            except httpx.HTTPError as exc:
                raise ErroGoogleOAuth(
                    _sanitizar(f"Falha de rede ao consultar perfil Google: {exc}", access_token)
                ) from None

            if resp.status_code >= 400:
                raise ErroGoogleOAuth(
                    _sanitizar(f"Erro UserInfo Google HTTP {resp.status_code}: {resp.text}", access_token),
                    http_status=resp.status_code,
                )
            data = resp.json()
            email = str(data.get("email") or "").strip().lower()
            if not email:
                raise ErroGoogleOAuth("Perfil Google não retornou e-mail.")
            return PerfilGoogle(
                email=email,
                nome=str(data.get("name") or "").strip(),
                email_verificado=bool(data.get("email_verified", True)),
            )

        return self._executar(_call)

    def criar_calendario_secundario(
        self,
        *,
        access_token: str,
        resumo: str,
        fuso_horario: str,
    ) -> str:
        def _call(client: httpx.Client) -> str:
            try:
                resp = client.post(
                    GOOGLE_CALENDARS_URL,
                    headers={
                        "Authorization": f"Bearer {access_token}",
                        "Content-Type": "application/json",
                    },
                    json={"summary": resumo, "timeZone": fuso_horario},
                )
            except httpx.HTTPError as exc:
                raise ErroGoogleOAuth(
                    _sanitizar(f"Falha de rede ao criar calendário Google: {exc}", access_token)
                ) from None

            if resp.status_code >= 400:
                raise ErroGoogleOAuth(
                    _sanitizar(f"Erro ao criar calendário Google HTTP {resp.status_code}: {resp.text}", access_token),
                    http_status=resp.status_code,
                )
            data = resp.json()
            cal_id = str(data.get("id") or "").strip()
            if not cal_id:
                raise ErroGoogleOAuth("Google Calendar não retornou o ID do calendário criado.")
            return cal_id

        return self._executar(_call)

    def renovar_access_token(self, *, refresh_token: str) -> tuple[str, int]:
        def _call(client: httpx.Client) -> tuple[str, int]:
            try:
                resp = client.post(
                    GOOGLE_TOKEN_URL,
                    data={
                        "client_id": self._config.client_id,
                        "client_secret": self._config.client_secret,
                        "refresh_token": refresh_token,
                        "grant_type": "refresh_token",
                    },
                )
            except httpx.HTTPError as exc:
                raise ErroGoogleOAuth(
                    _sanitizar(
                        f"Falha de rede ao renovar token Google: {exc}",
                        self._config.client_secret,
                        refresh_token,
                    )
                ) from None

            if resp.status_code >= 400:
                err_code = None
                try:
                    err_code = resp.json().get("error")
                except Exception:
                    pass
                raise ErroGoogleOAuth(
                    _sanitizar(
                        f"Erro ao renovar token Google HTTP {resp.status_code}: {resp.text}",
                        self._config.client_secret,
                        refresh_token,
                    ),
                    http_status=resp.status_code,
                    error_code=err_code,
                )

            data = resp.json()
            access_token = str(data.get("access_token") or "").strip()
            if not access_token:
                raise ErroGoogleOAuth("Resposta de renovação Google sem access_token.")
            return access_token, int(data.get("expires_in") or 3600)

        return self._executar(_call)
