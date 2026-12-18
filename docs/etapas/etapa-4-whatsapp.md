# Etapa 4 — Adapter WhatsApp Cloud API

- **Status:** Concluída e validada com testes automatizados sem rede real (47/47 verdes; 9 novos da Etapa 4) e simulador local intacto.
- **Data:** 18/12/2026
- **Branch / Remoto:** `main`

## O que foi entregue

1. **Adapter WhatsApp Cloud API (`salao_bot/whatsapp.py`, exports em `salao_bot/__init__.py`)**
   - **Webhook `GET /webhook`:** valida `hub.mode == "subscribe"` e `hub.verify_token == WHATSAPP_VERIFY_TOKEN` em tempo constante (`hmac.compare_digest`), retornando `hub.challenge` com HTTP 200 ou rejeitando com HTTP 403.
   - **Webhook `POST /webhook`:** valida obrigatoriamente `X-Hub-Signature-256` sobre o corpo bruto usando `WHATSAPP_APP_SECRET` (`hmac.compare_digest`), rejeitando ausente ou inválida com HTTP 401. Ignora eventos de `statuses` (`sent`/`delivered`/`read`).
   - **Deduplicação por `message_id` (`wamid`):** reaproveita `MotorConversa.processar_mensagem(..., message_id=...)` e a tabela `mensagens_processadas` do SQLite — reentrega do mesmo `wamid` não duplica agendamento, não reenvia mensagem e não duplica notificação à recepcionista.
   - **Parsing e mapeamento determinístico:** extrai texto livre, `interactive.button_reply`, `interactive.list_reply` e `button`, mapeando os IDs interativos (`op:<numero>:<id>` ou ID direto) diretamente para o `MotorConversa` sem alterar nenhuma regra determinística (nenhum LLM decide disponibilidade).
   - **Mensagens interativas (`montar_payload_whatsapp`):**
     - Sem opções → mensagem `text`.
     - 1 a 3 opções → `interactive` do tipo `button` (na escolha horário-ou-profissional em `conflito_prioridade`, exatamente **2 botões**: `"Priorizar horário"` e `"Mesma profissional"`, respeitando o limite de 20 caracteres da Meta).
     - 4+ opções → `interactive` do tipo `list` (até 10 linhas, título ≤ 24 caracteres, descrição ≤ 72 caracteres, botão ≤ 20 caracteres).
   - **Cliente Cloud API mockável (`ClienteWhatsApp` e `ClienteWhatsAppCloudAPI`):** usa `httpx` com suporte a `http_client` injetável (ex.: `httpx.MockTransport`), credenciais apenas por variáveis de ambiente e sanitização de `WHATSAPP_TOKEN` (`[REDACTED]`) em qualquer erro.
   - **Notificação à recepcionista via WhatsApp (`NotificadorWhatsApp` e `NotificadorComposto`):** atrás da interface `NotificadorRecepcao` existente, enviando para o número lido da variável de ambiente `RECEPTIONIST_WHATSAPP`.

2. **Operação, variáveis de ambiente e documentação**
   - Criado `scripts/rodar_webhook.py` para subir o webhook FastAPI (com flag `--com-painel` para expor `/painel` na mesma porta usando `PANEL_TOKEN`). `scripts/simulador.py` e `scripts/rodar_painel.py` permanecem intactos.
   - Atualizado `.env.example` contendo **apenas os nomes das variáveis**, sem valores reais.
   - Atualizado `README.md` com instruções de operação da Etapa 4 e checklist explícito do que falta para produção.

## Testes executados

- **Suíte completa:** `python3 -m unittest discover -s tests -v`
  - **Resultado:** `Ran 47 tests — OK` (38 anteriores + 9 novos em `tests/test_whatsapp.py`, 100% sem rede real):
    - Verificação `GET /webhook` válida (200 + challenge) e inválida (403).
    - Rejeição de `POST /webhook` com `X-Hub-Signature-256` ausente ou inválida (401).
    - Ignorar eventos de `statuses` da Meta.
    - Fluxo interativo completo (`text` → `list_reply` → `button_reply` → conflito com **2 botões** → escolha no botão → confirmação → notificação via `NotificadorWhatsApp` para número de variável de ambiente).
    - Deduplicação por `message_id` em confirmação duplicada (não duplica reserva, resposta nem notificação).
    - Botão com `id` direto sem prefixo virando escolha no `MotorConversa`.
    - Respeito aos limites da Meta para listas com mais de 10 opções.
    - `ClienteWhatsAppCloudAPI` via `httpx.MockTransport` (URL, header Bearer e redação de token em erro HTTP 401).
    - Validação de variáveis de ambiente da Etapa 4 rejeitando ausentes e placeholders.
- **Simulador local:** `python3 scripts/simulador.py --demo` executado sem alterações e funcionando offline.

## Pendências e próximo passo

- **Pendências manuais para canal de teste / produção:**
  - Recuperar a conta Meta e validar `python scripts/send_hello.py` **apenas** para o número verificado do Lucas (nunca cadastrar mãe ou equipe do salão antes da entrega surpresa).
  - Expor `/webhook` em HTTPS (ex.: túnel temporário na demo ou hospedagem definitiva) e configurar Callback URL + `WHATSAPP_VERIFY_TOKEN` + assinatura de `messages` no painel Meta for Developers.
  - Em produção: validar catálogo/regras/expediente reais com a dona (substituindo dados `[GENÉRICO]`/`[HIPÓTESE]`), escolher a rota de número oficial (recomendada: número dedicado novo só do bot — nunca registrar número pessoal), configurar token permanente (System User), aprovar nome de exibição e aprovar template *utility* para notificação à recepcionista fora da janela de 24h.
- **Próxima etapa:** **Etapa 5 — Demo de Natal** (seed demonstrável, `DEMO.md` em 3 cenas com plano B e revisão final honesta do README).
