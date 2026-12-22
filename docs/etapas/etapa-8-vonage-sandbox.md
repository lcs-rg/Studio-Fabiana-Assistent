# Etapa 8 — Adapter Vonage Messages Sandbox (apenas demo/teste)

- **Status:** Concluída e validada com testes automatizados sem rede real (suíte completa verde, 0 chamadas reais à Vonage).
- **Data:** 22/12/2026
- **Branch / Remoto:** `main`

> **AVISO IMPORTANTE:** O **Vonage Messages Sandbox NÃO é produção**. Ele usa
> número compartilhado da Vonage (`14157386102` por padrão) e possui limite de
> **1 mensagem por segundo** e **100 mensagens por mês**. Para produção real,
> use `CANAL_WHATSAPP=meta` com número oficial dedicado.

## O que foi entregue

1. **Adapter Vonage Messages Sandbox (`salao_bot/vonage_sandbox.py`)**
   - `POST /webhook/vonage`: recebe JSON inbound da Vonage (`from`, `to`, `channel`, `message_type`, `text`, `message_uuid`), ignora canais/tipos que não sejam `channel="whatsapp"` e `message_type="text"`, reaproveita a deduplicação por `message_id` (`message_uuid`) no SQLite e chama `MotorConversa.processar_mensagem(...)` sem alterar nenhuma regra determinística.
   - Envio via `POST https://messages-sandbox.nexmo.com/v1/messages` com Basic Auth (`VONAGE_API_KEY` / `VONAGE_API_SECRET`), payload `{from, to, channel: "whatsapp", message_type: "text", text}` e cliente HTTP mockável (`ClienteVonageSandbox` / `ClienteVonageSandboxHTTP`).
   - `POST /webhook/vonage/status`: apenas registra o status em log (sem segredos) e responde `200`.
   - `NotificadorVonageSandbox`: envia notificação à recepção pelo mesmo canal quando `RECEPTIONIST_WHATSAPP` estiver configurado, com `ignorar_erro_envio=True` para nunca bloquear ou atrasar a resposta ao cliente.

2. **Seleção de canal no servidor único (`salao_bot/servidor.py`)**
   - Quando `CANAL_WHATSAPP=vonage_sandbox`, o servidor sobe com `/webhook/vonage`, `/webhook/vonage/status`, `/painel` e `/healthz` **sem exigir os segredos da Meta**.
   - Quando `CANAL_WHATSAPP=meta` (padrão), nada muda.

3. **Variáveis de ambiente (`.env.example`, sem valores reais)**
   - `CANAL_WHATSAPP=vonage_sandbox`
   - `VONAGE_API_KEY`
   - `VONAGE_API_SECRET`
   - `VONAGE_SANDBOX_NUMBER` (opcional, padrão `14157386102`)

4. **Testes (`tests/test_vonage_sandbox.py`)**
   - Subida do servidor em `CANAL_WHATSAPP=vonage_sandbox` sem segredos da Meta.
   - Ignorar canais/tipos diferentes de WhatsApp texto.
   - Fluxo completo + idempotência por `message_uuid` + notificação à recepção.
   - Falha no notificador não bloqueia a resposta ao cliente.
   - `POST /webhook/vonage/status` retornando `200`.
   - `ClienteVonageSandboxHTTP` com `httpx.MockTransport` (Basic Auth e sanitização de segredos).
   - Validação de variáveis de ambiente rejeitando ausentes e placeholders.
