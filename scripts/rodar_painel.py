"""Script CLI para subir o painel do dia localmente (Etapa 3).

Exige a variável de ambiente `PANEL_TOKEN` (nunca embutida no código).

Exemplo de uso:
    PANEL_TOKEN=seu_token_local python scripts/rodar_painel.py --db painel_local.db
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

from salao_bot.painel import criar_app_painel, obter_token_painel_env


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
    parser = argparse.ArgumentParser(description="Inicia o painel web do dia (FastAPI).")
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
    args = parser.parse_args()

    _carregar_dotenv_se_existir(RAIZ_PROJETO / ".env")
    # Valida PANEL_TOKEN antes de subir o servidor (sem imprimir o valor)
    obter_token_painel_env()

    app = criar_app_painel(
        caminho_config=args.config,
        caminho_banco=args.db,
    )
    print(f"Painel do dia iniciando em http://{args.host}:{args.port}/painel?token=<PANEL_TOKEN>")
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
