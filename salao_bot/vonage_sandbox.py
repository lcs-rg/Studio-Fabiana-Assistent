"""Adapter Vonage Messages Sandbox (Etapa 8 — apenas para demo/teste).

AVISO: O Vonage Messages Sandbox NÃO é produção (limite de 1 msg/s e 100
mensagens/mês, número compartilhado da Vonage). Para produção real, usar
`CANAL_WHATSAPP=meta` com número oficial.

Responsabilidades:
- Rota `POST /webhook/vonage`: recebe JSON inbound da Vonage (`from`, `to`,
  `channel`, `message_type`, `text`, `message_uuid`), ignora canais/tipos
  diferentes de WhatsApp texto, reaproveita a deduplicação por `message_id`
  do `MotorConversa` e responde via `https://messages-sandbox.nexmo.com/v1/messages`
  com Basic Auth (`VONAGE_API_KEY` / `VONAGE_API_SECRET`).
- Rota `POST /webhook/vonage/status`: apenas registra em log e responde 200.
- `NotificadorVonageSandbox`: envia notificação à recepção pelo mesmo canal
  quando `RECEPTIONIST_WHATSAPP` estiver configurado, sem bloquear nem falhar
  a resposta ao cliente.
"""

from __future__ import annotations

import logging
import os
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from salao_bot.conversa import MotorConversa
from salao_bot.notificacao import NotificadorRecepcao
from salao_bot.repositorio import NotificacaoRegistro

logger = logging.getLogger("salao_bot.vonage_sandbox")

VONAGE_SANDBOX_URL = "https://messages-sandbox.nexmo.com/v1/messages"
DEFAULT_VONAGE_SANDBOX_NUMBER = "14157386102"

_PLACEHOLDERS_VONAGE = {
    "",
    "trocar",
    "changeme",
    "sua_api_key_aqui",
    "seu_api_secret_aqui",
    "vonage_api_key_ficticio_trocar",
    "vonage_api_secret_ficticio_trocar",
}


class ConfigVonageError(RuntimeError):
    """Erro de variável de ambiente da Vonage ausente ou com valor de exemplo."""


class VonageEnvioError(RuntimeError):
    """Erro ao chamar a API do Vonage Sandbox (sempre com segredos sanitizados)."""

    def __init__(self, message: str, *, http_status: int | None = None) -> None:
        super().__init__(message)
        self.http_status = http_status


@dataclass(frozen=True)
class ConfigVonageSandbox:
    """Credenciais e número remetente do Vonage Messages Sandbox."""

    api_key: str
    api_secret: str
    sandbox_number: str = DEFAULT_VONAGE_SANDBOX_NUMBER


def _ler_env_vonage(nome: str, env: dict[str, str] | None = None) -> str:
    fonte = os.environ if env is None else env
    valor = (fonte.get(nome) or "").strip()
    if not valor or valor.lower() in _PLACEHOLDERS_VONAGE:
        raise ConfigVonageError(
            f"Variável de ambiente {nome} ausente ou com valor de exemplo. "
            f"Defina {nome} antes de iniciar em modo vonage_sandbox."
        )
    return valor


def obter_config_vonage_env(
    env: dict[str, str] | None = None,
) -> ConfigVonageSandbox:
    """Lê `VONAGE_API_KEY`, `VONAGE_API_SECRET` e `VONAGE_SANDBOX_NUMBER`."""
    fonte = os.environ if env is None else env
    numero = (fonte.get("VONAGE_SANDBOX_NUMBER") or DEFAULT_VONAGE_SANDBOX_NUMBER).strip()
    return ConfigVonageSandbox(
        api_key=_ler_env_vonage("VONAGE_API_KEY", fonte),
        api_secret=_ler_env_vonage("VONAGE_API_SECRET", fonte),
        sandbox_number=numero or DEFAULT_VONAGE_SANDBOX_NUMBER,
    )


def _sanitizar_segredos(texto: str, *segredos: str) -> str:
    resultado = texto
    for segredo in segredos:
        if segredo:
            resultado = resultado.replace(segredo, "[REDACTED]")
    return resultado


class ClienteVonageSandbox(ABC):
    """Interface mockável para envio de mensagens no Vonage Messages Sandbox."""

    @abstractmethod
    def enviar_texto(self, destinatario: str, texto: str) -> dict[str, Any]:
        """Envia mensagem de texto WhatsApp via Vonage Messages Sandbox."""


class ClienteVonageSandboxHTTP(ClienteVonageSandbox):
    """Cliente HTTP real para `https://messages-sandbox.nexmo.com/v1/messages`."""

    def __init__(
        self,
        config: ConfigVonageSandbox,
        *,
        timeout: float = 10.0,
        http_client: httpx.Client | None = None,
    ) -> None:
        self._config = config
        self._timeout = timeout
        self._http_client = http_client

    def montar_payload_texto(self, destinatario: str, texto: str) -> dict[str, str]:
        return {
            "from": self._config.sandbox_number,
            "to": destinatario,
            "channel": "whatsapp",
            "message_type": "text",
            "text": texto,
        }

    def enviar_texto(self, destinatario: str, texto: str) -> dict[str, Any]:
        payload = self.montar_payload_texto(destinatario, texto)
        cliente_proprio = self._http_client is None
        client = self._http_client or httpx.Client(timeout=self._timeout)
        try:
            resp = client.post(
                VONAGE_SANDBOX_URL,
                auth=(self._config.api_key, self._config.api_secret),
                headers={"Content-Type": "application/json", "Accept": "application/json"},
                json=payload,
            )
            if resp.status_code >= 400:
                msg = _sanitizar_segredos(
                    f"Erro da Vonage Sandbox API HTTP {resp.status_code}: {resp.text}",
                    self._config.api_key,
                    self._config.api_secret,
                )
                raise VonageEnvioError(msg, http_status=resp.status_code)
            return resp.json() if resp.content else {}
        except httpx.HTTPError as exc:
            raise VonageEnvioError(
                _sanitizar_segredos(
                    f"Falha de rede ao chamar a Vonage Sandbox API: {exc}",
                    self._config.api_key,
                    self._config.api_secret,
                )
            ) from None
        finally:
            if cliente_proprio:
                client.close()


class NotificadorVonageSandbox(NotificadorRecepcao):
    """Notifica a recepção via Vonage Sandbox sem bloquear nem atrasar o cliente."""

    def __init__(
        self,
        cliente: ClienteVonageSandbox,
        numero_recepcionista: str,
        *,
        ignorar_erro_envio: bool = True,
    ) -> None:
        self.cliente = cliente
        self.numero_recepcionista = numero_recepcionista.strip()
        self.ignorar_erro_envio = ignorar_erro_envio

    def notificar(self, notificacao: NotificacaoRegistro) -> None:
        try:
            self.cliente.enviar_texto(self.numero_recepcionista, notificacao.mensagem)
            logger.info(
                "Notificação Vonage Sandbox enviada à recepção [%s].",
                notificacao.codigo,
            )
        except Exception as exc:
            logger.error(
                "Falha ao enviar notificação Vonage Sandbox [%s]: %s",
                notificacao.codigo,
                exc,
            )
            if not self.ignorar_erro_envio:
                raise


def registrar_rotas_vonage_sandbox(
    app: FastAPI,
    *,
    motor: MotorConversa,
    cliente_vonage: ClienteVonageSandbox,
    relogio: Callable[[], datetime] | None = None,
) -> None:
    """Registra `POST /webhook/vonage` e `POST /webhook/vonage/status`."""

    @app.post("/webhook/vonage")
    async def receber_webhook_vonage(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Payload JSON inválido.") from exc

        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="Payload JSON inválido.")

        canal = str(payload.get("channel") or "").strip().lower()
        tipo = str(payload.get("message_type") or "").strip().lower()
        if canal != "whatsapp" or tipo != "text":
            return JSONResponse(
                status_code=200,
                content={
                    "status": "ignored",
                    "motivo": "canal_ou_tipo_nao_suportado",
                },
            )

        remetente = str(payload.get("from") or "").strip()
        texto = str(payload.get("text") or "").strip()
        message_uuid = str(payload.get("message_uuid") or "").strip()
        bloco_perfil = payload.get("profile")
        nome_perfil = (
            str(bloco_perfil.get("name") or "").strip()
            if isinstance(bloco_perfil, dict)
            else ""
        ) or str(payload.get("from_name") or "").strip() or None

        if not remetente or not message_uuid:
            return JSONResponse(
                status_code=200,
                content={"status": "ignored", "motivo": "campos_obrigatorios_ausentes"},
            )

        agora_atual = relogio() if relogio is not None else None
        resposta = motor.processar_mensagem(
            remetente,
            texto,
            agora=agora_atual,
            message_id=message_uuid,
            nome_cliente=nome_perfil,
        )
        if resposta.duplicada:
            return JSONResponse(
                status_code=200,
                content={"status": "ok", "processadas": 0, "duplicadas": 1},
            )

        if resposta.texto.strip():
            cliente_vonage.enviar_texto(remetente, resposta.texto)

        # Varredura oportunista de conversas inativas (Etapa 18) sem bloquear o webhook atual
        for tel_inativo, msg_enc in motor.encerrar_conversas_inativas(
            agora=agora_atual,
            excluir_telefone=remetente,
        ):
            try:
                cliente_vonage.enviar_texto(tel_inativo, msg_enc)
            except Exception as exc:
                logger.warning("Falha ao enviar encerramento por inatividade (Vonage): %s", exc)

        return JSONResponse(
            status_code=200,
            content={"status": "ok", "processadas": 1, "duplicadas": 0},
        )

    @app.post("/webhook/vonage/status")
    async def receber_status_vonage(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
        except Exception:
            payload = {}
        if isinstance(payload, dict):
            logger.info(
                "Status Vonage Sandbox: message_uuid=%s status=%s",
                payload.get("message_uuid"),
                payload.get("status"),
            )
        return JSONResponse(status_code=200, content={"status": "ok"})
