"""Script CLI para subir o webhook WhatsApp Cloud API (Etapa 4).

Lê segredos exclusivamente de variáveis de ambiente (ou `.env` local fora do Git):
- WHATSAPP_TOKEN
- WHATSAPP_PHONE_NUMBER_ID
- WHATSAPP_VERIFY_TOKEN
- WHATSAPP_APP_SECRET
- WHATSAPP_API_VERSION (opcional, padrão: v22.0)
- RECEPTIONIST_WHATSAPP (opcional; quando definido, notifica a recepcionista via WhatsApp)
- PANEL_TOKEN (opcional; quando definido, expõe também o painel `/painel` na mesma porta)

Nunca imprime tokens nem segredos.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import uvicorn

RAIZ_PROJETO = Path(__file__).resolve().parent.parent
if str(RAIZ_PROJETO) not in sys.path:
    sys.path.insert(0, str(RAIZ_PROJETO))

from salao_bot.config import carregar_config_salao
from salao_bot.conversa import MotorConversa
from salao_bot.notificacao import NotificadorLogPainel, NotificadorRecepcao
from salao_bot.painel import criar_app_painel, obter_token_painel_env
from salao_bot.repositorio import RepositorioSQLite
from salao_bot.whatsapp import (
    ClienteWhatsAppCloudAPI,
    NotificadorComposto,
    NotificadorWhatsApp,
    criar_app_whatsapp,
    obter_config_cliente_whatsapp_env,
    obter_config_webhook_env,
    registrar_rotas_webhook,
)


def _carregar_dotenv_se_existir(caminho: Path) -> None:
    if not caminho.is_file():
        return
    for linha in caminho.read_text(encoding="utf-8").splitlines():
        linha = linha.strip()
        if not linha or linha.startswith("#") or "=" not in linha:
            continue
        chave, valor = linha.split("=", 1)
        chave = chave.strip()
        valor = valor.strip().strip('"').strip("'")
        if chave and chave not in os.environ:
            os.environ[chave] = valor


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Inicia o servidor HTTP do webhook WhatsApp Cloud API (FastAPI)."
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=RAIZ_PROJETO / "salao.yaml",
        help="Caminho para o arquivo salao.yaml.",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=RAIZ_PROJETO / "simulador_local.db",
        help="Caminho do banco SQLite.",
    )
    parser.add_argument("--host", default="127.0.0.1", help="Host de escuta.")
    parser.add_argument("--port", type=int, default=8000, help="Porta HTTP.")
    parser.add_argument(
        "--com-painel",
        action="store_true",
        help="Monta também o painel do dia em /painel (exige PANEL_TOKEN no ambiente).",
    )
    args = parser.parse_args()

    _carregar_dotenv_se_existir(RAIZ_PROJETO / ".env")

    # Valida segredos obrigatórios antes de subir o servidor (sem imprimir valores)
    cfg_webhook = obter_config_webhook_env()
    cfg_cliente = obter_config_cliente_whatsapp_env()

    config = carregar_config_salao(args.config)
    repo = RepositorioSQLite(args.db)
    cliente = ClienteWhatsAppCloudAPI(cfg_cliente)

    numero_recep = (os.environ.get("RECEPTIONIST_WHATSAPP") or "").strip()
    if numero_recep:
        notificador: NotificadorRecepcao = NotificadorComposto(
            NotificadorLogPainel(),
            NotificadorWhatsApp(cliente, numero_recep, ignorar_erro_envio=True),
        )
    else:
        notificador = NotificadorLogPainel()

    if args.com_painel:
        obter_token_painel_env()
        app = criar_app_painel(config=config, repo=repo)
        motor = MotorConversa(config, repo, notificador=notificador)
        registrar_rotas_webhook(
            app,
            motor=motor,
            cliente_whatsapp=cliente,
            verify_token=cfg_webhook.verify_token,
            app_secret=cfg_webhook.app_secret,
        )
        print(f"Webhook WhatsApp em http://{args.host}:{args.port}/webhook")
        print(f"Painel do dia em http://{args.host}:{args.port}/painel?token=<PANEL_TOKEN>")
    else:
        app = criar_app_whatsapp(
            config=config,
            repo=repo,
            cliente_whatsapp=cliente,
            notificador=notificador,
            verify_token=cfg_webhook.verify_token,
            app_secret=cfg_webhook.app_secret,
        )
        print(f"Webhook WhatsApp iniciando em http://{args.host}:{args.port}/webhook")

    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
