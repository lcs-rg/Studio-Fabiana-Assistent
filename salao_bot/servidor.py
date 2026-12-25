"""Servidor HTTP único pronto para deploy (Etapa 6).

Monta em um único processo FastAPI:
- Webhook WhatsApp Cloud API (`GET /webhook`, `POST /webhook`)
- Painel do dia protegido por `PANEL_TOKEN` (`/`, `/painel`, `/painel/cancelar/{codigo}`,
  `/painel/handoff/{handoff_id}/resolver`)
- Healthcheck (`GET /healthz` e `GET /health`)

Todos compartilham o mesmo `ConfigSalao` e o mesmo `RepositorioSQLite`
(configurável por `DATABASE_PATH`). Segredos são lidos exclusivamente de
variáveis de ambiente.
"""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path
from typing import Callable

from fastapi import FastAPI

from salao_bot.calendario import (
    SincronizadorCalendario,
    criar_sincronizador_calendario_env,
)
from salao_bot.config import ConfigSalao, carregar_config_salao
from salao_bot.conversa import MotorConversa
from salao_bot.notificacao import NotificadorLogPainel, NotificadorRecepcao
from salao_bot.painel import criar_app_painel
from salao_bot.repositorio import RepositorioSQLite, criar_repositorio
from salao_bot.vonage_sandbox import (
    ClienteVonageSandbox,
    ClienteVonageSandboxHTTP,
    NotificadorVonageSandbox,
    obter_config_vonage_env,
    registrar_rotas_vonage_sandbox,
)
from salao_bot.whatsapp import (
    ClienteWhatsApp,
    ClienteWhatsAppCloudAPI,
    NotificadorComposto,
    NotificadorWhatsApp,
    obter_config_cliente_whatsapp_env,
    obter_config_webhook_env,
    registrar_rotas_webhook,
)

_PLACEHOLDERS_RECEPCAO = {
    "",
    "5511999999999",
    "trocar",
    "changeme",
}


def _resolver_numero_recepcionista_opcional(
    env: dict[str, str] | None = None,
) -> str | None:
    """Lê `RECEPTIONIST_WHATSAPP` (ou alias `RECEPTIONIST_PHONE`) se configurado."""
    fonte = os.environ if env is None else env
    for chave in ("RECEPTIONIST_WHATSAPP", "RECEPTIONIST_PHONE"):
        valor = (fonte.get(chave) or "").strip()
        if valor and valor.lower() not in _PLACEHOLDERS_RECEPCAO:
            return valor
    return None


def criar_app_servidor(
    *,
    config: ConfigSalao | None = None,
    caminho_config: str | Path = "salao.yaml",
    repositorio: RepositorioSQLite | None = None,
    caminho_banco: str | Path | None = None,
    database_url: str | None = None,
    panel_token: str | None = None,
    canal_whatsapp: str | None = None,
    cliente_whatsapp: ClienteWhatsApp | None = None,
    cliente_vonage: ClienteVonageSandbox | None = None,
    notificador: NotificadorRecepcao | None = None,
    sincronizador_calendario: SincronizadorCalendario | None = None,
    verify_token: str | None = None,
    app_secret: str | None = None,
    relogio: Callable[[], datetime] | None = None,
) -> FastAPI:
    """Cria o app FastAPI único com painel do dia, webhook WhatsApp e `/healthz`."""
    cfg = config or carregar_config_salao(caminho_config)
    canal = (
        canal_whatsapp
        if canal_whatsapp is not None
        else (os.environ.get("CANAL_WHATSAPP") or "meta")
    ).strip().lower()
    if canal not in {"meta", "vonage_sandbox"}:
        raise ValueError(
            f"CANAL_WHATSAPP inválido: '{canal}'. Use 'meta' ou 'vonage_sandbox'."
        )

    if repositorio is not None:
        repo = repositorio
    else:
        repo = criar_repositorio(
            database_url=database_url,
            caminho_banco=caminho_banco,
        )

    sincronizador = (
        sincronizador_calendario
        if sincronizador_calendario is not None
        else criar_sincronizador_calendario_env(cfg, repo)
    )

    app = criar_app_painel(
        config=cfg,
        repositorio=repo,
        panel_token=panel_token,
        sincronizador_calendario=sincronizador,
    )
    app.title = "Bot de Agendamento do Salão — Servidor (MVP)"

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {
            "status": "ok",
            "fuso_horario": cfg.salao.fuso_horario,
            "banco": repo.tipo_banco,
        }

    if canal == "vonage_sandbox":
        cli_vonage = cliente_vonage or ClienteVonageSandboxHTTP(
            obter_config_vonage_env()
        )
        if notificador is None:
            numero_recep = _resolver_numero_recepcionista_opcional()
            if numero_recep:
                notificador_final: NotificadorRecepcao = NotificadorComposto(
                    NotificadorLogPainel(),
                    NotificadorVonageSandbox(
                        cli_vonage,
                        numero_recep,
                        ignorar_erro_envio=True,
                    ),
                )
            else:
                notificador_final = NotificadorLogPainel()
        else:
            notificador_final = notificador

        motor = MotorConversa(
            cfg,
            repo,
            notificador=notificador_final,
            sincronizador_calendario=sincronizador,
        )
        app.state.motor = motor
        app.state.cliente_vonage = cli_vonage
        app.state.sincronizador_calendario = sincronizador
        app.state.canal_whatsapp = canal

        registrar_rotas_vonage_sandbox(
            app,
            motor=motor,
            cliente_vonage=cli_vonage,
            relogio=relogio,
        )
        _registrar_rota_encerrar_inativas(
            app,
            motor=motor,
            enviar_texto=cli_vonage.enviar_texto,
            panel_token=panel_token,
            relogio=relogio,
        )
        return app

    # Modo padrão: Meta WhatsApp Cloud API (`CANAL_WHATSAPP=meta`)
    if verify_token is None or app_secret is None:
        cfg_webhook = obter_config_webhook_env()
        verify_token = verify_token or cfg_webhook.verify_token
        app_secret = app_secret or cfg_webhook.app_secret

    cliente = cliente_whatsapp or ClienteWhatsAppCloudAPI(
        obter_config_cliente_whatsapp_env()
    )

    if notificador is None:
        numero_recep = _resolver_numero_recepcionista_opcional()
        if numero_recep:
            notificador_final = NotificadorComposto(
                NotificadorLogPainel(),
                NotificadorWhatsApp(cliente, numero_recep, ignorar_erro_envio=True),
            )
        else:
            notificador_final = NotificadorLogPainel()
    else:
        notificador_final = notificador

    motor = MotorConversa(
        cfg,
        repo,
        notificador=notificador_final,
        sincronizador_calendario=sincronizador,
    )
    app.state.motor = motor
    app.state.cliente_whatsapp = cliente
    app.state.sincronizador_calendario = sincronizador
    app.state.canal_whatsapp = canal

    registrar_rotas_webhook(
        app,
        motor=motor,
        cliente_whatsapp=cliente,
        verify_token=verify_token,
        app_secret=app_secret,
        relogio=relogio,
    )
    _registrar_rota_encerrar_inativas(
        app,
        motor=motor,
        enviar_texto=cliente.enviar_texto,
        panel_token=panel_token,
        relogio=relogio,
    )

    return app


def _registrar_rota_encerrar_inativas(
    app: FastAPI,
    *,
    motor: MotorConversa,
    enviar_texto: Callable[[str, str], object],
    panel_token: str | None,
    relogio: Callable[[], datetime] | None,
) -> None:
    """Rota interna `POST /interno/encerrar-inativas` (protegida por PANEL_TOKEN) para cron opcional."""
    import hmac
    from fastapi import HTTPException, Query

    token_esperado = (
        panel_token
        if panel_token is not None
        else (os.environ.get("PANEL_TOKEN") or "").strip()
    )

    @app.post("/interno/encerrar-inativas")
    def encerrar_inativas_interno(token: str | None = Query(default=None)) -> dict[str, int]:
        if not token_esperado or not token or not hmac.compare_digest(token, token_esperado):
            raise HTTPException(status_code=401, detail="Acesso não autorizado.")
        agora_atual = relogio() if relogio is not None else None
        disparos = motor.encerrar_conversas_inativas(agora=agora_atual)
        enviadas = 0
        for tel, msg in disparos:
            try:
                enviar_texto(tel, msg)
                enviadas += 1
            except Exception:
                pass
        return {"encerradas": len(disparos), "enviadas": enviadas}
