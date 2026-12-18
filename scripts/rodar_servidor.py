"""Entrypoint do servidor HTTP único pronto para deploy (Etapa 6).

Sobe um único processo FastAPI servindo:
- `GET /healthz` (healthcheck)
- `GET /webhook` e `POST /webhook` (WhatsApp Cloud API)
- `/painel` (painel do dia protegido por `PANEL_TOKEN`)

Configuração exclusiva por variáveis de ambiente (ou `.env` local fora do Git):
- HOST (padrão: 0.0.0.0)
- PORT (padrão: 8000)
- DATABASE_PATH (padrão: simulador_local.db; no Docker: /data/salao_bot.db)
- SALAO_CONFIG_PATH (padrão: salao.yaml)
- PANEL_TOKEN
- WHATSAPP_VERIFY_TOKEN
- WHATSAPP_APP_SECRET
- WHATSAPP_TOKEN
- WHATSAPP_PHONE_NUMBER_ID
- WHATSAPP_API_VERSION (opcional, padrão: v22.0)
- RECEPTIONIST_WHATSAPP ou RECEPTIONIST_PHONE (opcional)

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

from salao_bot.servidor import criar_app_servidor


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
    _carregar_dotenv_se_existir(RAIZ_PROJETO / ".env")

    host_padrao = (os.environ.get("HOST") or "0.0.0.0").strip() or "0.0.0.0"
    porta_padrao = int((os.environ.get("PORT") or "8000").strip() or "8000")
    db_padrao = (
        os.environ.get("DATABASE_PATH") or str(RAIZ_PROJETO / "simulador_local.db")
    ).strip()
    config_padrao = (
        os.environ.get("SALAO_CONFIG_PATH") or str(RAIZ_PROJETO / "salao.yaml")
    ).strip()

    parser = argparse.ArgumentParser(
        description="Inicia o servidor único FastAPI (webhook WhatsApp + painel + /healthz)."
    )
    parser.add_argument("--host", default=host_padrao, help="Host de escuta (padrão: HOST ou 0.0.0.0).")
    parser.add_argument("--port", type=int, default=porta_padrao, help="Porta HTTP (padrão: PORT ou 8000).")
    parser.add_argument("--db", default=db_padrao, help="Caminho do banco SQLite (padrão: DATABASE_PATH).")
    parser.add_argument("--config", type=Path, default=Path(config_padrao), help="Caminho do salao.yaml.")
    args = parser.parse_args()

    app = criar_app_servidor(
        caminho_config=args.config,
        caminho_banco=args.db,
    )
    print(f"Servidor único iniciando em http://{args.host}:{args.port}")
    print("Endpoints: /healthz | /webhook | /painel?token=<PANEL_TOKEN>")
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
