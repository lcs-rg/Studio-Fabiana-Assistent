"""Teste de viabilidade do canal WhatsApp Cloud API (Etapa 0).

Envia o template padrão `hello_world` para um destinatário verificado usando
exclusivamente variáveis de ambiente:
- WHATSAPP_TOKEN
- WHATSAPP_PHONE_NUMBER_ID
- TEST_RECIPIENT

Opcional:
- WHATSAPP_API_VERSION (padrão: v22.0)

Nunca recebe nem imprime o token.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

REQUIRED_VARS = (
    "WHATSAPP_TOKEN",
    "WHATSAPP_PHONE_NUMBER_ID",
    "TEST_RECIPIENT",
)

PLACEHOLDER_VALUES = {
    "EAAG_TOKEN_TEMPORARIO_FICTICIO_TROCAR",
    "000000000000000",
    "5511999999999",
}

DEFAULT_API_VERSION = "v22.0"


class ConfigError(Exception):
    """Erro de configuração de variáveis de ambiente."""


class WhatsAppAPIError(Exception):
    """Erro retornado pela WhatsApp Cloud API ou falha de rede."""

    def __init__(
        self,
        message: str,
        *,
        http_status: int | None = None,
        api_code: int | None = None,
        api_subcode: int | None = None,
    ) -> None:
        super().__init__(message)
        self.http_status = http_status
        self.api_code = api_code
        self.api_subcode = api_subcode


def load_dotenv_if_present(dotenv_path: Path | None = None) -> None:
    """Carrega pares CHAVE=VALOR de um `.env` local sem sobrescrever o ambiente."""
    path = dotenv_path or (Path(__file__).resolve().parent.parent / ".env")
    if not path.is_file():
        return

    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if key and key not in os.environ:
            os.environ[key] = value


def load_config(env: dict[str, str] | None = None) -> dict[str, str]:
    """Lê e valida as variáveis de ambiente obrigatórias."""
    source = os.environ if env is None else env
    missing: list[str] = []
    placeholders: list[str] = []
    config: dict[str, str] = {}

    for var in REQUIRED_VARS:
        value = (source.get(var) or "").strip()
        if not value:
            missing.append(var)
        elif value in PLACEHOLDER_VALUES:
            placeholders.append(var)
        else:
            config[var] = value

    if missing:
        raise ConfigError(
            "Variáveis de ambiente obrigatórias ausentes: "
            + ", ".join(missing)
            + ". Defina-as no ambiente ou em um arquivo .env na raiz do projeto (veja .env.example)."
        )

    if placeholders:
        raise ConfigError(
            "Substitua os valores fictícios de exemplo nas variáveis: "
            + ", ".join(placeholders)
            + "."
        )

    config["WHATSAPP_API_VERSION"] = (
        source.get("WHATSAPP_API_VERSION") or DEFAULT_API_VERSION
    ).strip() or DEFAULT_API_VERSION
    return config


def build_hello_payload(recipient: str) -> dict[str, object]:
    """Monta o payload do template `hello_world` da WhatsApp Cloud API."""
    return {
        "messaging_product": "whatsapp",
        "to": recipient,
        "type": "template",
        "template": {
            "name": "hello_world",
            "language": {"code": "en_US"},
        },
    }


def _sanitize(text: str, token: str) -> str:
    """Garante que o token nunca apareça em mensagens de erro ou logs."""
    if not token:
        return text
    return text.replace(token, "[REDACTED]")


def send_hello_world(
    config: dict[str, str],
    *,
    timeout: int = 15,
    opener=urllib.request.urlopen,
) -> dict[str, object]:
    """Envia o template `hello_world` pela WhatsApp Cloud API da Meta."""
    token = config["WHATSAPP_TOKEN"]
    phone_number_id = config["WHATSAPP_PHONE_NUMBER_ID"]
    recipient = config["TEST_RECIPIENT"]
    api_version = config.get("WHATSAPP_API_VERSION", DEFAULT_API_VERSION)

    url = f"https://graph.facebook.com/{api_version}/{phone_number_id}/messages"
    payload = build_hello_payload(recipient)
    body = json.dumps(payload).encode("utf-8")

    request = urllib.request.Request(
        url,
        data=body,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
        method="POST",
    )

    try:
        with opener(request, timeout=timeout) as response:
            raw_body = response.read().decode("utf-8", errors="replace")
            return json.loads(raw_body) if raw_body else {}
    except urllib.error.HTTPError as exc:
        raw_error = exc.read().decode("utf-8", errors="replace")
        api_code = None
        api_subcode = None
        api_message = raw_error or exc.reason

        try:
            parsed = json.loads(raw_error)
            err = parsed.get("error", {}) if isinstance(parsed, dict) else {}
            if isinstance(err, dict) and err:
                api_code = err.get("code")
                api_subcode = err.get("error_subcode")
                err_type = err.get("type")
                err_msg = err.get("message") or raw_error
                parts = []
                if api_code is not None:
                    parts.append(f"código {api_code}")
                if api_subcode is not None:
                    parts.append(f"subcódigo {api_subcode}")
                if err_type:
                    parts.append(str(err_type))
                prefix = f" ({', '.join(parts)})" if parts else ""
                api_message = f"Erro da API Meta HTTP {exc.code}{prefix}: {err_msg}"
            else:
                api_message = f"Erro HTTP {exc.code}: {raw_error or exc.reason}"
        except json.JSONDecodeError:
            api_message = f"Erro HTTP {exc.code}: {raw_error or exc.reason}"

        raise WhatsAppAPIError(
            _sanitize(str(api_message), token),
            http_status=exc.code,
            api_code=api_code,
            api_subcode=api_subcode,
        ) from None
    except urllib.error.URLError as exc:
        raise WhatsAppAPIError(
            _sanitize(f"Falha de rede ao chamar a API da Meta: {exc.reason}", token)
        ) from None


def main() -> int:
    load_dotenv_if_present()
    try:
        config = load_config()
    except ConfigError as exc:
        print(f"Erro de configuração: {exc}", file=sys.stderr)
        return 1

    try:
        result = send_hello_world(config)
    except WhatsAppAPIError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    messages = result.get("messages") if isinstance(result, dict) else None
    message_id = (
        messages[0].get("id")
        if isinstance(messages, list) and messages and isinstance(messages[0], dict)
        else "desconhecido"
    )
    print("Template hello_world enviado com sucesso!")
    print(f"Destinatário: {config['TEST_RECIPIENT']}")
    print(f"Message ID: {message_id}")
    print(
        "Próximo passo: confirme a chegada no WhatsApp e responda à mensagem "
        "para validar a abertura da janela de 24h."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
