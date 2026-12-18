# Referências oficiais da Meta — WhatsApp Cloud API

Documento de apoio técnico baseado nas duas referências oficiais da Meta usadas
como base para as Etapas 0 e 4 do projeto (nosso bot continua em **Python +
FastAPI + SQLite**, conforme `docs/SPEC.md`).

---

## 1. Guia oficial: WhatsApp Cloud API — Get Started

- **Fonte:** <https://developers.facebook.com/documentation/business-messaging/whatsapp/get-started.md>
- **Versão da Graph API citada no guia:** `v23.0` (o nosso `scripts/send_hello.py`
  aceita `WHATSAPP_API_VERSION` via `.env`, padrão `v22.0` e compatível com `v23.0`).

### Resumo do fluxo oficial no painel Meta for Developers

1. **Criar app:** no Meta App Dashboard, selecionar o caso de uso
   **Connect with customers through WhatsApp** e vincular/criar um portfólio
   empresarial.
2. **Conectar Messaging Account (WABA):** em **API Setup**, conectar uma
   WhatsApp Business Account e anotar o **Phone Number ID** e o **Messaging
   Account ID (WABA ID)**.
3. **Primeiro envio (`hello_world`):** gerar token temporário, escolher o número
   de teste em *From*, adicionar destinatário verificado em *To* e enviar.
4. **Janela de atendimento de 24h (*Customer Service Window*):** ao responder à
   mensagem de teste no WhatsApp, abre-se a janela de 24h, permitindo enviar
   mensagens livres (*non-template*): texto, botões e listas interativas.
5. **Token permanente (System User):** o token temporário expira rápido (~24h).
   Para desenvolvimento contínuo/produção:
   - *Business Settings → System users → Add+*
   - *Assign Assets*: atribuir o App (**Manage app**) e a WhatsApp Account
     (**Manage WhatsApp Business accounts**)
   - *Generate token* com permissões: `business_management`,
     `whatsapp_business_messaging` e `whatsapp_business_management`.

### Estrutura real do payload de webhook (`POST /webhook`)

Usada na **Etapa 4** para extrair `phone_number_id`, remetente (`from`),
`message_id` (`wamid...`) e conteúdo:

```json
{
  "object": "whatsapp_business_account",
  "entry": [
    {
      "id": "<WABA_ID>",
      "changes": [
        {
          "field": "messages",
          "value": {
            "messaging_product": "whatsapp",
            "metadata": {
              "display_phone_number": "15551797781",
              "phone_number_id": "<PHONE_NUMBER_ID>"
            },
            "contacts": [
              { "profile": { "name": "Nome" }, "wa_id": "5511999999999" }
            ],
            "messages": [
              {
                "from": "5511999999999",
                "id": "wamid.HBgL...",
                "timestamp": "1758254144",
                "type": "text",
                "text": { "body": "Oi!" }
              }
            ]
          }
        }
      ]
    }
  ]
}
```

### Envio de mensagem livre (dentro da janela de 24h)

```http
POST https://graph.facebook.com/v23.0/<PHONE_NUMBER_ID>/messages
Authorization: Bearer <WHATSAPP_TOKEN>
Content-Type: application/json

{
  "messaging_product": "whatsapp",
  "recipient_type": "individual",
  "to": "<TELEFONE_DESTINO>",
  "type": "text",
  "text": { "body": "Olá!" }
}
```

---

## 2. Repositório de exemplo oficial: Jasper's Market

- **Fonte:** <https://github.com/fbsamples/whatsapp-business-jaspers-market>
- **Stack do exemplo:** Node.js (18.19+) + Express + Redis + ngrok.
- **Propósito:** aplicação de demonstração oficial da Meta que combina webhook,
  mensagens interativas (reply buttons), templates, mídia e status de entrega.

### Arquitetura do repositório de exemplo

| Arquivo / Pasta | Papel no Jasper's Market | Equivalente no nosso projeto (Python/FastAPI) |
|---|---|---|
| `app.js` | Rotas `GET /webhook` (handshake), `POST /webhook` (roteamento de `messages` e `statuses`) e verificação `X-Hub-Signature-256` | Adapter WhatsApp FastAPI (Etapa 4) |
| `services/config.js` | Validação de `.env` na inicialização (bloqueia variáveis ausentes ou com valor de exemplo) | Já adotado em `scripts/send_hello.py` (Etapa 0) e mantido na Etapa 4 |
| `services/graph-api.js` | Cliente HTTP para `graph.facebook.com` | Cliente WhatsApp Cloud API (Etapa 4) |
| `services/message-payloads.js` | Montagem dos payloads JSON de texto/botões/templates | Builder de mensagens interativas (botões/listas) (Etapa 4) |
| `services/conversation.js` | Roteamento de conversa e tratamento de `handleMessage` / `handleStatus` | Máquina de estados determinística (Etapa 2) + adapter (Etapa 4) |
| `services/redis.js` | Estado de sessão em Redis | Persistência em SQLite (Etapas 2 e 3) |
| `template.sh` | Script para criar templates na WABA via API | Referência futura para templates *utility* em produção |

### Padrões importantes para reaproveitar na Etapa 4

1. **Handshake de verificação (`GET /webhook`):**
   - Validar `hub.mode == "subscribe"` e `hub.verify_token == WHATSAPP_VERIFY_TOKEN`.
   - Se válido, responder `200` com `hub.challenge` em texto puro; senão, `403`.
2. **Assinatura HMAC-SHA256 (`X-Hub-Signature-256`):**
   - Calcular `HMAC-SHA256(WHATSAPP_APP_SECRET, raw_request_body)` em hex e
     comparar com o valor após `sha256=`.
   - **Melhoria de segurança em relação ao sample:** no `app.js` do Jasper's
     Market, a ausência do header só gera `console.warn`. No nosso webhook da
     Etapa 4, **assinatura ausente ou inválida deve ser rejeitada** (`401`/`403`)
     usando `hmac.compare_digest`.
3. **Separação de `messages` vs `statuses`:**
   - Eventos de status (`sent`, `delivered`, `read`) chegam no mesmo endpoint
     `POST /webhook` em `value.statuses`. Ignorá-los (ou apenas logar) para não
     disparar o fluxo conversacional.
4. **Retries e idempotência por `wamid`:**
   - O próprio README do Jasper's Market destaca que o WhatsApp pode reenviar o
     mesmo webhook; por isso, deduplicar sempre por `messages[].id` (`wamid`) no
     SQLite (Etapas 3 e 4).
5. **O que NÃO copiar do sample para o nosso MVP:**
   - Não precisamos de Node.js, Redis, upload de mídia (`MEDIA_ID` que expira em
     30 dias) nem carrosséis de imagem. O MVP do salão usa Python + FastAPI +
     SQLite, botões/listas interativas e texto limpo.
