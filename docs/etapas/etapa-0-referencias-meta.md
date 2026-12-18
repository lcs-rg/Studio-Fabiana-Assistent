# Etapa 0 (complemento) — Referências oficiais da Meta (WhatsApp Cloud API)

- **Status:** Documentação de referência adicionada ao repositório.
- **Data:** 17/12/2026
- **Branch / Remoto:** `main` (`https://github.com/lcs-rg/Studio-Fabiana-Assistent.git`)

## O que foi feito

1. Analisadas as duas referências oficiais da Meta indicadas pelo Lucas:
   - Guia **WhatsApp Cloud API — Get Started** (`get-started.md`).
   - Repositório de exemplo **Jasper's Market** (`fbsamples/whatsapp-business-jaspers-market`), incluindo `README.md`, `app.js` e estrutura de `services/`.
2. Criado `docs/referencias-meta-whatsapp.md` consolidando:
   - Fluxo oficial de criação do app, número de teste, janela de 24h e geração de token permanente via System User.
   - Payload real de webhook (`POST /webhook`) e exemplo de mensagem livre (`v23.0`).
   - Mapeamento da arquitetura do Jasper's Market para a nossa stack (Python + FastAPI + SQLite) e padrões a reaproveitar na Etapa 4 (handshake `GET /webhook`, validação estrita de `X-Hub-Signature-256` com `hmac.compare_digest`, separação de `messages` vs `statuses` e deduplicação por `wamid`).
3. Adicionado link para `docs/referencias-meta-whatsapp.md` na seção **Documentação** do `README.md`.

## Testes

- Alteração exclusivamente de documentação (sem mudança em código executável).

## Próximo passo

- Concluir o teste manual do `hello_world` (`python scripts/send_hello.py`) no painel da Meta e seguir para a **Etapa 1 — Domínio** (ver `docs/SPEC.md`).
