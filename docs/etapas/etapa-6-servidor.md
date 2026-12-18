# Etapa 6 — Servidor único pronto para deploy

- **Status:** Concluída e validada com testes automatizados (suíte completa verde, 0 chamadas reais à Meta).
- **Data:** 18/12/2026
- **Branch / Remoto:** `main`

## O que foi entregue

1. **Servidor HTTP único (`salao_bot/servidor.py` + `scripts/rodar_servidor.py`)**
   - Um único processo FastAPI servindo simultaneamente:
     - `GET /healthz` (healthcheck retornando `{"status": "ok", "fuso_horario": "America/Fortaleza"}`)
     - `GET /webhook` e `POST /webhook` (WhatsApp Cloud API com verificação + assinatura `X-Hub-Signature-256` + deduplicação)
     - `/`, `/painel`, `/painel/cancelar/{codigo}` e `/painel/handoff/{handoff_id}/resolver` (protegidos por `PANEL_TOKEN`)
   - Webhook e painel compartilham o mesmo `ConfigSalao` (`salao.yaml`) e o mesmo banco SQLite (`DATABASE_PATH`).
   - `scripts/rodar_servidor.py` lê `HOST` (padrão `0.0.0.0`), `PORT` (padrão `8000`) e `DATABASE_PATH` de variáveis de ambiente, sem nunca imprimir segredos.

2. **Container pronto para deploy (`Dockerfile` + `.dockerignore`)**
   - Imagem enxuta `python:3.12-slim` sem cache do `pip`.
   - Execução como usuário não-root (`appuser`).
   - Volume persistente em `/data` (`DATABASE_PATH=/data/salao_bot.db`).
   - `.dockerignore` exclui `.env`, bancos locais (`*.db`), `.git`, `tests/` e `docs/`.

3. **Testes novos (`tests/test_servidor.py`)**
   - `GET /healthz` responde `200` com fuso `America/Fortaleza`.
   - `GET /painel` sem token ou com token inválido retorna `401`; com `PANEL_TOKEN` válido retorna `200`.
   - `GET /webhook` de verificação responde `200` + `hub.challenge` (e `403` se inválido) no app montado.
   - Integração webhook + painel compartilhando o mesmo SQLite (sem rede real).
   - Verificação estrutural do `Dockerfile` e `.dockerignore`.

---

## Variáveis de ambiente (nenhum valor real aqui)

| Variável | Obrigatória | Descrição |
|---|---|---|
| `WHATSAPP_VERIFY_TOKEN` | Sim | Token de verificação do handshake `GET /webhook` no painel da Meta. |
| `WHATSAPP_APP_SECRET` | Sim | App Secret do aplicativo Meta para validar `X-Hub-Signature-256`. |
| `WHATSAPP_TOKEN` | Sim | Token de acesso da WhatsApp Cloud API (temporário no teste; System User em produção). |
| `WHATSAPP_PHONE_NUMBER_ID` | Sim | ID do número na WhatsApp Cloud API (número de teste no MVP; número dedicado em produção). |
| `PANEL_TOKEN` | Sim | Token secreto exigido na URL do painel (`/painel?token=...`). |
| `DATABASE_PATH` | Não | Caminho do arquivo SQLite (padrão local: `simulador_local.db`; padrão no Docker: `/data/salao_bot.db`). |
| `RECEPTIONIST_WHATSAPP` (ou alias `RECEPTIONIST_PHONE`) | Não | Número de WhatsApp para notificação da recepção. No desenvolvimento, usar **apenas** destinatário verificado do Lucas (nunca cadastrar mãe ou equipe do salão antes da entrega surpresa). |
| `WHATSAPP_API_VERSION` | Não | Versão da Graph API da Meta (padrão: `v22.0`). |
| `HOST` | Não | Host de escuta HTTP (padrão: `0.0.0.0`). |
| `PORT` | Não | Porta HTTP (padrão: `8000`; respeita automaticamente a variável `PORT` da hospedagem). |

---

## Passo a passo de deploy em hospedagem HTTPS gratuita/barata

> **Atenção:** o SQLite precisa de **disco/volume persistente montado em `/data`**
> e **1 única réplica** (evitar múltiplas instâncias concorrendo pelo mesmo arquivo).

### Opção A — Fly.io (barato/baixo custo, volume nativo em `/data`, HTTPS automático)

1. Instale o CLI `flyctl` e faça login (`fly auth login`).
2. Na raiz do repositório, crie o app sem subir ainda:
   ```bash
   fly launch --no-deploy --dockerfile Dockerfile --internal-port 8000
   ```
3. Crie um volume persistente pequeno (1 GB) para o SQLite e monte em `/data` no `fly.toml`:
   ```bash
   fly volumes create salao_data --size 1 --region gru
   ```
   No `fly.toml`, garanta:
   ```toml
   [mounts]
     source = "salao_data"
     destination = "/data"

   [[http_service.checks]]
     path = "/healthz"
     interval = "30s"
     timeout = "5s"
   ```
4. Cadastre os segredos (substituindo pelos valores reais apenas no seu terminal, nunca em código/Git):
   ```bash
   fly secrets set \
     WHATSAPP_VERIFY_TOKEN="..." \
     WHATSAPP_APP_SECRET="..." \
     WHATSAPP_TOKEN="..." \
     WHATSAPP_PHONE_NUMBER_ID="..." \
     PANEL_TOKEN="..." \
     DATABASE_PATH="/data/salao_bot.db"
   ```
   *(Opcional: adicione `RECEPTIONIST_WHATSAPP="..."` somente com número verificado do Lucas na fase de teste.)*
5. Faça o deploy com 1 máquina (`--ha=false`):
   ```bash
   fly deploy --ha=false
   ```
6. Valide o healthcheck e o painel:
   - `https://<seu-app>.fly.dev/healthz` → `{"status":"ok","fuso_horario":"America/Fortaleza"}`
   - `https://<seu-app>.fly.dev/painel?token=<PANEL_TOKEN>` → painel do dia no celular.

### Opção B — Render ou Railway (deploy direto do GitHub com Dockerfile + HTTPS)

1. Conecte o repositório GitHub e escolha **Docker** (usa o `Dockerfile` da raiz).
2. Configure **Health Check Path** como `/healthz`.
3. Anexe um **Persistent Disk / Volume** montado em `/data` e mantenha **1 instância**.
4. Cadastre as mesmas variáveis de ambiente da tabela acima nas configurações do serviço (lembrando que `PORT` é injetada pela plataforma e respeitada por `scripts/rodar_servidor.py`).
5. Após o deploy ficar verde:
   - Configure no painel **Meta for Developers → WhatsApp → Configuration**:
     - **Callback URL:** `https://<seu-dominio>/webhook`
     - **Verify token:** mesmo valor de `WHATSAPP_VERIFY_TOKEN`
     - Assine o campo **`messages`**.

### Teste local com Docker (opcional)

```bash
docker build -t salao-bot .
docker run --rm -p 8000:8000 \
  --env-file .env \
  -v "$(pwd)/dados_local:/data" \
  salao-bot
```
