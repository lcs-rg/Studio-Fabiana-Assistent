"""Testes unitários do script da Etapa 0 (scripts/send_hello.py)."""

from __future__ import annotations

import io
import json
import unittest
import urllib.error

from scripts import send_hello


class _FakeResponse:
    def __init__(self, payload: dict[str, object]) -> None:
        self._data = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._data

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *args: object) -> None:
        return None


class SendHelloTests(unittest.TestCase):
    def test_missing_env_vars_reports_exact_names(self) -> None:
        with self.assertRaises(send_hello.ConfigError) as ctx:
            send_hello.load_config({"WHATSAPP_TOKEN": "tok-real"})
        msg = str(ctx.exception)
        self.assertIn("WHATSAPP_PHONE_NUMBER_ID", msg)
        self.assertIn("TEST_RECIPIENT", msg)
        self.assertNotIn("WHATSAPP_TOKEN", msg)

    def test_placeholder_values_are_rejected(self) -> None:
        with self.assertRaises(send_hello.ConfigError) as ctx:
            send_hello.load_config(
                {
                    "WHATSAPP_TOKEN": "EAAG_TOKEN_TEMPORARIO_FICTICIO_TROCAR",
                    "WHATSAPP_PHONE_NUMBER_ID": "123456",
                    "TEST_RECIPIENT": "5511988887777",
                }
            )
        self.assertIn("WHATSAPP_TOKEN", str(ctx.exception))

    def test_build_hello_payload(self) -> None:
        payload = send_hello.build_hello_payload("5511988887777")
        self.assertEqual(
            payload,
            {
                "messaging_product": "whatsapp",
                "to": "5511988887777",
                "type": "template",
                "template": {
                    "name": "hello_world",
                    "language": {"code": "en_US"},
                },
            },
        )

    def test_send_hello_world_success(self) -> None:
        captured: dict[str, object] = {}

        def fake_opener(req, timeout=15):
            captured["url"] = req.full_url
            captured["auth"] = req.get_header("Authorization")
            captured["body"] = json.loads(req.data.decode("utf-8"))
            return _FakeResponse({"messages": [{"id": "wamid.TEST123"}]})

        config = {
            "WHATSAPP_TOKEN": "secret-token-xyz",
            "WHATSAPP_PHONE_NUMBER_ID": "999888777",
            "TEST_RECIPIENT": "5511988887777",
            "WHATSAPP_API_VERSION": "v22.0",
        }
        result = send_hello.send_hello_world(config, opener=fake_opener)
        self.assertEqual(result["messages"][0]["id"], "wamid.TEST123")
        self.assertEqual(
            captured["url"],
            "https://graph.facebook.com/v22.0/999888777/messages",
        )
        self.assertEqual(captured["auth"], "Bearer secret-token-xyz")

    def test_http_error_shows_api_code_and_redacts_token(self) -> None:
        secret = "SUPER_SECRET_TOKEN_123"
        error_payload = {
            "error": {
                "message": f"Invalid OAuth access token {secret}",
                "type": "OAuthException",
                "code": 190,
                "error_subcode": 463,
            }
        }

        def failing_opener(req, timeout=15):
            raise urllib.error.HTTPError(
                req.full_url,
                401,
                "Unauthorized",
                hdrs={},
                fp=io.BytesIO(json.dumps(error_payload).encode("utf-8")),
            )

        config = {
            "WHATSAPP_TOKEN": secret,
            "WHATSAPP_PHONE_NUMBER_ID": "999888777",
            "TEST_RECIPIENT": "5511988887777",
            "WHATSAPP_API_VERSION": "v22.0",
        }
        with self.assertRaises(send_hello.WhatsAppAPIError) as ctx:
            send_hello.send_hello_world(config, opener=failing_opener)

        msg = str(ctx.exception)
        self.assertIn("401", msg)
        self.assertIn("190", msg)
        self.assertIn("463", msg)
        self.assertNotIn(secret, msg)
        self.assertIn("[REDACTED]", msg)


if __name__ == "__main__":
    unittest.main()
