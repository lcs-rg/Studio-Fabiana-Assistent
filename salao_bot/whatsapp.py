"""Adapter WhatsApp Cloud API (Etapa 4 — FastAPI + mensagens interativas).

Responsabilidades:
- Verificação do webhook (`GET /webhook`) usando `WHATSAPP_VERIFY_TOKEN`.
- Validação obrigatória de assinatura `X-Hub-Signature-256` (`POST /webhook`)
  usando `WHATSAPP_APP_SECRET` e `hmac.compare_digest`.
- Parsing de mensagens de texto e interativas (`button_reply` / `list_reply`)
  mapeadas para o `MotorConversa` determinístico (sem alterar regras de negócio).
- Deduplicação por `message_id` (`wamid`) reaproveitando o SQLite da Etapa 3.
- Montagem e envio de mensagens interativas (botões/listas; na escolha
  horário-ou-profissional, 2 botões) via `ClienteWhatsApp` mockável.
- Notificação à recepcionista via WhatsApp atrás de `NotificadorRecepcao`
  para número lido de variável de ambiente (`RECEPTIONIST_WHATSAPP`).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import httpx
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse

from salao_bot.config import ConfigSalao, carregar_config_salao
from salao_bot.conversa import MotorConversa, OpcaoResposta, RespostaBot, agora_no_fuso_salao
from salao_bot.notificacao import NotificadorLogPainel, NotificadorRecepcao
from salao_bot.repositorio import NotificacaoRegistro, RepositorioSQLite

logger = logging.getLogger("salao_bot.whatsapp")

DEFAULT_WHATSAPP_API_VERSION = "v22.0"

_PLACEHOLDERS_ENV = {
    "",
    "trocar",
    "changeme",
    "seu_token_aqui",
    "eaag_token_temporario_ficticio_trocar",
    "000000000000000",
    "5511999999999",
    "token_painel_ficticio_trocar",
    "verify_token_ficticio_trocar",
    "app_secret_ficticio_trocar",
}

_PADRAO_ID_OPCAO = re.compile(r"^op:(\d+):(.*)$")

# Rótulos curtos (<= 20 caracteres, limite da Meta para reply buttons)
_TITULOS_BOTAO_CURTOS: dict[str, str] = {
    "horario": "Priorizar horário",
    "profissional": "Mesma profissional",
    "confirmar": "Confirmar",
    "voltar": "Outro dia/horário",
    "humano": "Falar com equipe",
    "manter": "Manter horário",
    "confirmar_cancelamento": "Sim, cancelar",
}

_BOTAO_LISTA_POR_ESTADO: dict[str, str] = {
    "escolhendo_servico": "Escolher serviço",
    "escolhendo_profissional": "Escolher prof.",
    "escolhendo_dia": "Escolher dia",
    "escolhendo_horario": "Escolher horário",
    "escolhendo_alternativa": "Ver alternativas",
    "cancelando_escolhendo": "Escolher agenda",
    "remarcando_escolhendo": "Escolher agenda",
}


class ConfigWhatsAppError(RuntimeError):
    """Erro de variável de ambiente ausente ou com valor de exemplo."""


class WhatsAppEnvioError(RuntimeError):
    """Erro ao chamar a WhatsApp Cloud API (sempre com token sanitizado)."""

    def __init__(
        self,
        message: str,
        *,
        http_status: int | None = None,
        api_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.http_status = http_status
        self.api_code = api_code


@dataclass(frozen=True)
class ConfigWebhookWhatsApp:
    """Segredos do webhook lidos de variáveis de ambiente."""

    verify_token: str
    app_secret: str


@dataclass(frozen=True)
class ConfigClienteWhatsApp:
    """Credenciais do cliente Cloud API lidas de variáveis de ambiente."""

    token: str
    phone_number_id: str
    api_version: str = DEFAULT_WHATSAPP_API_VERSION


@dataclass(frozen=True)
class MensagemRecebidaWhatsApp:
    """Evento normalizado de uma mensagem recebida via webhook da Meta."""

    message_id: str
    telefone: str
    tipo: str
    texto: str
    interactive_id: str | None = None
    interactive_title: str | None = None
    nome_contato: str | None = None


def _ler_env_obrigatoria(nome: str, env: dict[str, str] | None = None) -> str:
    fonte = os.environ if env is None else env
    valor = (fonte.get(nome) or "").strip()
    if not valor or valor.lower() in _PLACEHOLDERS_ENV:
        raise ConfigWhatsAppError(
            f"Variável de ambiente {nome} ausente ou com valor de exemplo. "
            f"Defina {nome} no ambiente ou em .env antes de iniciar."
        )
    return valor


def obter_config_webhook_env(env: dict[str, str] | None = None) -> ConfigWebhookWhatsApp:
    """Lê `WHATSAPP_VERIFY_TOKEN` e `WHATSAPP_APP_SECRET` do ambiente."""
    return ConfigWebhookWhatsApp(
        verify_token=_ler_env_obrigatoria("WHATSAPP_VERIFY_TOKEN", env),
        app_secret=_ler_env_obrigatoria("WHATSAPP_APP_SECRET", env),
    )


def obter_config_cliente_whatsapp_env(
    env: dict[str, str] | None = None,
) -> ConfigClienteWhatsApp:
    """Lê `WHATSAPP_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID` e `WHATSAPP_API_VERSION`."""
    fonte = os.environ if env is None else env
    versao = (fonte.get("WHATSAPP_API_VERSION") or DEFAULT_WHATSAPP_API_VERSION).strip()
    return ConfigClienteWhatsApp(
        token=_ler_env_obrigatoria("WHATSAPP_TOKEN", env),
        phone_number_id=_ler_env_obrigatoria("WHATSAPP_PHONE_NUMBER_ID", env),
        api_version=versao or DEFAULT_WHATSAPP_API_VERSION,
    )


def obter_numero_recepcionista_env(env: dict[str, str] | None = None) -> str:
    """Lê `RECEPTIONIST_WHATSAPP` do ambiente (rejeita vazio ou placeholder)."""
    return _ler_env_obrigatoria("RECEPTIONIST_WHATSAPP", env)


def _sanitizar_segredo(texto: str, segredo: str) -> str:
    if not segredo:
        return texto
    return texto.replace(segredo, "[REDACTED]")


def _truncar(texto: str, limite: int) -> str:
    limpo = " ".join(texto.split())
    if len(limpo) <= limite:
        return limpo
    if limite <= 1:
        return limpo[:limite]
    return limpo[: limite - 1].rstrip() + "…"


# --- Verificação de assinatura e parsing do webhook da Meta ---


def calcular_assinatura_meta(raw_body: bytes, app_secret: str) -> str:
    """Calcula o cabeçalho `X-Hub-Signature-256` esperado pela Meta."""
    digest = hmac.new(
        app_secret.encode("utf-8"),
        raw_body,
        hashlib.sha256,
    ).hexdigest()
    return f"sha256={digest}"


def verificar_assinatura_meta(
    raw_body: bytes,
    signature_header: str | None,
    app_secret: str,
) -> bool:
    """Valida `X-Hub-Signature-256` em tempo constante sobre o corpo bruto."""
    if not signature_header or not app_secret:
        return False
    if not signature_header.startswith("sha256="):
        return False
    esperada = calcular_assinatura_meta(raw_body, app_secret)
    return hmac.compare_digest(signature_header.strip(), esperada)


def extrair_mensagens_webhook(payload: dict[str, Any]) -> list[MensagemRecebidaWhatsApp]:
    """Extrai mensagens recebidas do payload oficial da Meta, ignorando `statuses`."""
    if not isinstance(payload, dict):
        return []
    entries = payload.get("entry")
    if not isinstance(entries, list):
        return []

    mensagens: list[MensagemRecebidaWhatsApp] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        changes = entry.get("changes")
        if not isinstance(changes, list):
            continue
        for change in changes:
            if not isinstance(change, dict) or change.get("field") != "messages":
                continue
            value = change.get("value")
            if not isinstance(value, dict):
                continue
            raw_messages = value.get("messages")
            if not isinstance(raw_messages, list):
                # Eventos de status (value.statuses) são ignorados aqui
                continue

            nomes_por_wa_id: dict[str, str] = {}
            raw_contacts = value.get("contacts")
            if isinstance(raw_contacts, list):
                for contato in raw_contacts:
                    if not isinstance(contato, dict):
                        continue
                    wa_id = str(contato.get("wa_id") or "").strip()
                    perfil = contato.get("profile")
                    nome_perfil = (
                        str(perfil.get("name") or "").strip()
                        if isinstance(perfil, dict)
                        else ""
                    )
                    if wa_id and nome_perfil:
                        nomes_por_wa_id[wa_id] = nome_perfil

            for item in raw_messages:
                if not isinstance(item, dict):
                    continue
                msg_id = str(item.get("id") or "").strip()
                telefone = str(item.get("from") or "").strip()
                tipo = str(item.get("type") or "").strip()
                if not msg_id or not telefone:
                    continue
                nome_contato = nomes_por_wa_id.get(telefone)

                if tipo == "text":
                    bloco_texto = item.get("text")
                    corpo = (
                        str(bloco_texto.get("body") or "")
                        if isinstance(bloco_texto, dict)
                        else ""
                    )
                    mensagens.append(
                        MensagemRecebidaWhatsApp(
                            message_id=msg_id,
                            telefone=telefone,
                            tipo="text",
                            texto=corpo.strip(),
                            nome_contato=nome_contato,
                        )
                    )
                elif tipo == "interactive":
                    inter = item.get("interactive")
                    if not isinstance(inter, dict):
                        continue
                    subtipo = str(inter.get("type") or "").strip()
                    bloco = inter.get(subtipo) if subtipo in ("button_reply", "list_reply") else None
                    if not isinstance(bloco, dict):
                        continue
                    reply_id = str(bloco.get("id") or "").strip()
                    reply_title = str(bloco.get("title") or "").strip()
                    mensagens.append(
                        MensagemRecebidaWhatsApp(
                            message_id=msg_id,
                            telefone=telefone,
                            tipo=f"interactive:{subtipo}",
                            texto=reply_title,
                            interactive_id=reply_id or None,
                            interactive_title=reply_title or None,
                            nome_contato=nome_contato,
                        )
                    )
                elif tipo == "button":
                    bloco_btn = item.get("button")
                    if isinstance(bloco_btn, dict):
                        btn_payload = str(bloco_btn.get("payload") or "").strip()
                        btn_text = str(bloco_btn.get("text") or "").strip()
                        mensagens.append(
                            MensagemRecebidaWhatsApp(
                                message_id=msg_id,
                                telefone=telefone,
                                tipo="button",
                                texto=btn_text,
                                interactive_id=btn_payload or None,
                                interactive_title=btn_text or None,
                                nome_contato=nome_contato,
                            )
                        )
                else:
                    # Tipos não suportados (áudio, imagem, sticker) não inventam entrada
                    mensagens.append(
                        MensagemRecebidaWhatsApp(
                            message_id=msg_id,
                            telefone=telefone,
                            tipo=tipo or "desconhecido",
                            texto="",
                            nome_contato=nome_contato,
                        )
                    )
    return mensagens


def mapear_entrada_para_motor(msg: MensagemRecebidaWhatsApp) -> str:
    """Mapeia texto ou resposta interativa (botão/lista) para entrada do `MotorConversa`.

    - IDs gerados por este adapter (`op:<numero>:<id>`) são convertidos para `<numero>`,
      que funciona em todos os estados do `MotorConversa` sem alterar o motor.
    - IDs diretos (ex.: `horario`, `profissional`, `confirmar`, `1`) são repassados
      como recebidos.
    - Mensagens de texto vão diretamente com o corpo textual.
    """
    if msg.interactive_id:
        m = _PADRAO_ID_OPCAO.match(msg.interactive_id)
        if m:
            return m.group(1)
        return msg.interactive_id
    if msg.texto:
        return msg.texto
    return msg.interactive_title or ""


# --- Builder de payloads interativos da WhatsApp Cloud API ---


def _id_interativo_opcao(op: OpcaoResposta) -> str:
    return _truncar(f"op:{op.numero}:{op.id}", 200)


def _titulo_botao(op: OpcaoResposta) -> str:
    if op.id in _TITULOS_BOTAO_CURTOS:
        return _TITULOS_BOTAO_CURTOS[op.id]
    # Para nomes de profissionais genéricos como "Profissional A — cabelo (exemplo)",
    # remove o sufixo após " — " se exceder 20 caracteres, mantendo legibilidade no botão.
    candidato = op.label
    if len(candidato) > 20 and " — " in candidato:
        candidato = candidato.split(" — ", 1)[0].strip()
    return _truncar(candidato, 20)


def montar_payload_texto(destinatario: str, texto: str) -> dict[str, Any]:
    """Monta payload padrão de mensagem de texto livre da WhatsApp Cloud API."""
    return {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": destinatario,
        "type": "text",
        "text": {"body": _truncar(texto, 4096)},
    }


def montar_payload_whatsapp(destinatario: str, resposta: RespostaBot) -> dict[str, Any]:
    """Converte `RespostaBot` em payload WhatsApp (texto, botões ou lista interativa).

    Regras:
    - Sem opções -> mensagem de texto (`type: "text"`).
    - 1 a 3 opções -> `interactive` do tipo `button` (na escolha
      horário-ou-profissional em `conflito_prioridade`, gera exatamente 2 botões).
    - 4+ opções -> `interactive` do tipo `list` (até 10 itens, limite da Meta).
    """
    opcoes = resposta.opcoes
    if not opcoes:
        return montar_payload_texto(destinatario, resposta.texto)

    corpo_interativo = _truncar(resposta.texto, 1024)

    if len(opcoes) <= 3:
        botoes = [
            {
                "type": "reply",
                "reply": {
                    "id": _id_interativo_opcao(op),
                    "title": _titulo_botao(op),
                },
            }
            for op in opcoes
        ]
        return {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": destinatario,
            "type": "interactive",
            "interactive": {
                "type": "button",
                "body": {"text": corpo_interativo},
                "action": {"buttons": botoes},
            },
        }

    # 4+ opções -> lista interativa (Meta aceita até 10 rows por lista)
    rows: list[dict[str, str]] = []
    for op in opcoes[:10]:
        titulo_bruto = op.label.split(" (", 1)[0].strip() if op.descricao else op.label
        row: dict[str, str] = {
            "id": _id_interativo_opcao(op),
            "title": _truncar(titulo_bruto, 24),
        }
        if op.descricao:
            row["description"] = _truncar(op.descricao, 72)
        elif len(op.label) > 24:
            row["description"] = _truncar(op.label, 72)
        rows.append(row)

    texto_botao_lista = _truncar(
        _BOTAO_LISTA_POR_ESTADO.get(resposta.estado, "Escolher opção"),
        20,
    )
    return {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": destinatario,
        "type": "interactive",
        "interactive": {
            "type": "list",
            "body": {"text": corpo_interativo},
            "action": {
                "button": texto_botao_lista,
                "sections": [
                    {
                        "title": "Opções disponíveis",
                        "rows": rows,
                    }
                ],
            },
        },
    }


# --- Cliente WhatsApp Cloud API (mockável nos testes) ---


class ClienteWhatsApp(ABC):
    """Interface do cliente de envio para a WhatsApp Cloud API."""

    @abstractmethod
    def enviar_payload(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Envia um payload JSON para o endpoint `/messages` da Meta."""

    def enviar_texto(self, destinatario: str, texto: str) -> dict[str, Any]:
        """Atalho para enviar mensagem de texto simples."""
        return self.enviar_payload(montar_payload_texto(destinatario, texto))


class ClienteWhatsAppCloudAPI(ClienteWhatsApp):
    """Cliente HTTP real para a WhatsApp Cloud API usando `httpx`.

    Aceita `http_client` injetável (ex.: `httpx.Client(transport=httpx.MockTransport(...))`)
    para testes unitários sem rede real. Nunca expõe `WHATSAPP_TOKEN` em logs ou erros.
    """

    def __init__(
        self,
        config: ConfigClienteWhatsApp,
        *,
        timeout: float = 15.0,
        http_client: httpx.Client | None = None,
    ) -> None:
        self._config = config
        self._timeout = timeout
        self._http_client = http_client

    @property
    def url_mensagens(self) -> str:
        return (
            f"https://graph.facebook.com/{self._config.api_version}/"
            f"{self._config.phone_number_id}/messages"
        )

    def enviar_payload(self, payload: dict[str, Any]) -> dict[str, Any]:
        headers = {
            "Authorization": f"Bearer {self._config.token}",
            "Content-Type": "application/json",
        }
        cliente_proprio = self._http_client is None
        client = self._http_client or httpx.Client(timeout=self._timeout)
        try:
            resp = client.post(
                self.url_mensagens,
                headers=headers,
                json=payload,
            )
            if resp.status_code >= 400:
                api_code: int | None = None
                detalhe = resp.text
                try:
                    body_json = resp.json()
                    if isinstance(body_json, dict) and isinstance(body_json.get("error"), dict):
                        err = body_json["error"]
                        api_code = err.get("code")
                        detalhe = str(err.get("message") or detalhe)
                except ValueError:
                    pass
                msg = _sanitizar_segredo(
                    f"Erro da WhatsApp Cloud API HTTP {resp.status_code}"
                    f"{f' (código {api_code})' if api_code is not None else ''}: {detalhe}",
                    self._config.token,
                )
                raise WhatsAppEnvioError(
                    msg,
                    http_status=resp.status_code,
                    api_code=api_code,
                )
            return resp.json() if resp.content else {}
        except httpx.HTTPError as exc:
            raise WhatsAppEnvioError(
                _sanitizar_segredo(
                    f"Falha de rede ao chamar a WhatsApp Cloud API: {exc}",
                    self._config.token,
                )
            ) from None
        finally:
            if cliente_proprio:
                client.close()


# --- Notificador à recepcionista via WhatsApp (atrás de NotificadorRecepcao) ---


class NotificadorWhatsApp(NotificadorRecepcao):
    """Notifica a recepcionista do caixa via WhatsApp usando número de env var.

    Observação de produção: fora da janela de 24h da recepcionista, a Meta exige
    template *utility* aprovado (documentado no README).
    """

    def __init__(
        self,
        cliente: ClienteWhatsApp,
        numero_recepcionista: str | None = None,
        *,
        ignorar_erro_envio: bool = False,
    ) -> None:
        self.cliente = cliente
        self.numero_recepcionista = (
            numero_recepcionista.strip()
            if numero_recepcionista is not None
            else obter_numero_recepcionista_env()
        )
        if not self.numero_recepcionista or self.numero_recepcionista.lower() in _PLACEHOLDERS_ENV:
            raise ConfigWhatsAppError(
                "Número da recepcionista inválido ou de exemplo em RECEPTIONIST_WHATSAPP."
            )
        self.ignorar_erro_envio = ignorar_erro_envio

    def notificar(self, notificacao: NotificacaoRegistro) -> None:
        try:
            self.cliente.enviar_texto(self.numero_recepcionista, notificacao.mensagem)
            logger.info(
                "Notificação WhatsApp enviada à recepção [%s].",
                notificacao.codigo,
            )
        except Exception as exc:
            logger.error(
                "Falha ao enviar notificação WhatsApp [%s]: %s",
                notificacao.codigo,
                exc,
            )
            if not self.ignorar_erro_envio:
                raise


class NotificadorComposto(NotificadorRecepcao):
    """Combina múltiplos notificadores (ex.: log/painel + WhatsApp)."""

    def __init__(self, *notificadores: NotificadorRecepcao) -> None:
        self.notificadores = list(notificadores)

    def notificar(self, notificacao: NotificacaoRegistro) -> None:
        for notificador in self.notificadores:
            notificador.notificar(notificacao)


# --- Rotas e aplicação FastAPI do webhook WhatsApp ---


def registrar_rotas_webhook(
    app: FastAPI,
    *,
    motor: MotorConversa,
    cliente_whatsapp: ClienteWhatsApp,
    verify_token: str,
    app_secret: str,
    relogio: Callable[[], datetime] | None = None,
) -> None:
    """Registra `GET /webhook` e `POST /webhook` em uma aplicação FastAPI."""

    @app.get("/webhook")
    def verificar_webhook(
        hub_mode: str | None = Query(default=None, alias="hub.mode"),
        hub_verify_token: str | None = Query(default=None, alias="hub.verify_token"),
        hub_challenge: str | None = Query(default=None, alias="hub.challenge"),
    ) -> PlainTextResponse:
        if (
            hub_mode == "subscribe"
            and hub_verify_token is not None
            and hub_challenge is not None
            and hmac.compare_digest(hub_verify_token, verify_token)
        ):
            return PlainTextResponse(content=hub_challenge, status_code=200)
        raise HTTPException(
            status_code=403,
            detail="Verificação do webhook falhou.",
        )

    @app.post("/webhook")
    async def receber_webhook(request: Request) -> JSONResponse:
        raw_body = await request.body()
        assinatura = request.headers.get("X-Hub-Signature-256")
        if not verificar_assinatura_meta(raw_body, assinatura, app_secret):
            raise HTTPException(
                status_code=401,
                detail="Assinatura X-Hub-Signature-256 ausente ou inválida.",
            )

        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise HTTPException(status_code=400, detail="Payload JSON inválido.") from exc

        mensagens = extrair_mensagens_webhook(payload)
        processadas = 0
        duplicadas = 0

        for msg in mensagens:
            agora_atual = relogio() if relogio is not None else None
            if msg.tipo not in (
                "text",
                "interactive:button_reply",
                "interactive:list_reply",
                "button",
            ):
                # Tipo não suportado (áudio/imagem/etc.): responde sem inventar nada
                # mas ainda deduplica pelo message_id via motor se desejar ou envia orientação.
                ja_proc = motor.repo.obter_mensagem_processada(msg.message_id)
                if ja_proc is not None:
                    duplicadas += 1
                    continue
                aviso = (
                    "Por enquanto entendo apenas mensagens de texto ou os botões/listas da conversa. "
                    "Envie uma mensagem de texto para agendar ou digite 'humano' para falar com a equipe."
                )
                cliente_whatsapp.enviar_texto(msg.telefone, aviso)
                motor.repo.registrar_mensagem_processada(
                    message_id=msg.message_id,
                    telefone=msg.telefone,
                    resposta_payload={"texto": aviso, "opcoes": [], "estado": "inicio"},
                    agora=agora_atual or agora_no_fuso_salao(motor.config),
                )
                processadas += 1
                continue

            entrada = mapear_entrada_para_motor(msg)
            resposta = motor.processar_mensagem(
                msg.telefone,
                entrada,
                agora=agora_atual,
                message_id=msg.message_id,
                nome_cliente=msg.nome_contato,
            )
            if resposta.duplicada:
                duplicadas += 1
                continue

            if not resposta.texto.strip():
                processadas += 1
                continue

            payload_saida = montar_payload_whatsapp(msg.telefone, resposta)
            cliente_whatsapp.enviar_payload(payload_saida)
            processadas += 1

        # Varredura oportunista de conversas inativas (Etapa 18) sem bloquear o webhook atual
        agora_varredura = relogio() if relogio is not None else None
        for tel_inativo, msg_enc in motor.encerrar_conversas_inativas(agora=agora_varredura):
            try:
                cliente_whatsapp.enviar_texto(tel_inativo, msg_enc)
            except Exception as exc:
                logger.warning("Falha ao enviar encerramento por inatividade (Meta): %s", exc)

        return JSONResponse(
            status_code=200,
            content={
                "status": "ok",
                "processadas": processadas,
                "duplicadas": duplicadas,
            },
        )


def criar_app_whatsapp(
    *,
    config: ConfigSalao | None = None,
    caminho_config: str | Path = "salao.yaml",
    repo: RepositorioSQLite | None = None,
    caminho_banco: str | Path = "simulador_local.db",
    cliente_whatsapp: ClienteWhatsApp | None = None,
    notificador: NotificadorRecepcao | None = None,
    verify_token: str | None = None,
    app_secret: str | None = None,
    relogio: Callable[[], datetime] | None = None,
) -> FastAPI:
    """Cria a aplicação FastAPI do adapter WhatsApp Cloud API."""
    cfg = config or carregar_config_salao(caminho_config)
    repositorio = repo or RepositorioSQLite(caminho_banco)

    if verify_token is None or app_secret is None:
        cfg_webhook = obter_config_webhook_env()
        verify_token = verify_token or cfg_webhook.verify_token
        app_secret = app_secret or cfg_webhook.app_secret

    cliente = cliente_whatsapp or ClienteWhatsAppCloudAPI(
        obter_config_cliente_whatsapp_env()
    )

    if notificador is None:
        numero_recep = (os.environ.get("RECEPTIONIST_WHATSAPP") or "").strip()
        if numero_recep and numero_recep.lower() not in _PLACEHOLDERS_ENV:
            notificador_final: NotificadorRecepcao = NotificadorComposto(
                NotificadorLogPainel(),
                NotificadorWhatsApp(
                    cliente,
                    numero_recep,
                    ignorar_erro_envio=True,
                ),
            )
        else:
            notificador_final = NotificadorLogPainel()
    else:
        notificador_final = notificador

    motor = MotorConversa(cfg, repositorio, notificador=notificador_final)

    app = FastAPI(title="Webhook WhatsApp — Salão (MVP)", docs_url=None, redoc_url=None)
    app.state.config = cfg
    app.state.repo = repositorio
    app.state.motor = motor
    app.state.cliente_whatsapp = cliente

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "fuso_horario": cfg.salao.fuso_horario}

    registrar_rotas_webhook(
        app,
        motor=motor,
        cliente_whatsapp=cliente,
        verify_token=verify_token,
        app_secret=app_secret,
        relogio=relogio,
    )

    return app
