# Etapa 13 — Banco persistente: Postgres externo (Neon) via `DATABASE_URL`

## Contexto

No plano gratuito do Render (sem disco persistente), todo deploy ou reinício do
contêiner zera o sistema de arquivos local (`/data/salao_bot.db`). Com isso,
agendamentos, profissionais cadastradas no painel e tokens OAuth do Google
Agenda sumiam a cada reinício.

A partir desta etapa, o banco passa a viver fora do contêiner, em um **Postgres
gerenciado (Neon free)**, configurado via variável de ambiente `DATABASE_URL`.
O SQLite (`DATABASE_PATH`) continua disponível apenas para desenvolvimento local
e suíte de testes automatizados.

---

## O que foi entregue

1. **Camada dual SQLite / Postgres em `salao_bot/repositorio.py`:**
   - Função fábrica `criar_repositorio()`: se `DATABASE_URL` estiver definida
     (`postgres://` ou `postgresql://`), abre conexão Postgres via `psycopg` 3
     (`psycopg[binary]` em `requirements.txt`); caso contrário, usa SQLite em
     `DATABASE_PATH` (padrão `simulador_local.db`).
   - Mesma API pública para todas as tabelas (`sessoes`, `agendamentos`,
     `notificacoes_recepcao`, `handoffs`, `mensagens_processadas`,
     `calendario_eventos`, `calendario_outbox`, `profissionais`), abstraindo
     placeholders (`?` vs `%s`), DDL (`INTEGER PRIMARY KEY AUTOINCREMENT` vs
     `SERIAL PRIMARY KEY`) e retorno de IDs (`lastrowid` vs `RETURNING id`) sem
     duplicar regras de negócio.
   - Datas/horas continuam persistidas no mesmo formato ISO compatível com o
     fuso `America/Fortaleza` configurado em `salao.yaml`; contextos e listas
     seguem serializados em JSON.
   - **Falha alta e clara (sem fallback silencioso):** se `DATABASE_URL` estiver
     definida mas for inválida ou falhar ao conectar/inicializar, o servidor
     registra erro no log (com a URL sanitizada, sem expor usuário/senha) e
     aborta a subida com `ErroConexaoBanco`. **Nunca** cai silenciosamente para
     SQLite efêmero.

2. **Garantias transacionais preservadas no Postgres:**
   - **Trava contra dupla marcação (`pg_advisory_xact_lock`):** nas operações
     `reservar_com_trava`, `criar_agendamento_com_notificacao` e
     `remarcar_agendamento`, o Postgres abre `BEGIN;` e executa
     `SELECT pg_advisory_xact_lock(hashtext('reserva:<profissional_id>'))`.
     - **Por que advisory lock e não `SELECT ... FOR UPDATE`?**
       `SELECT ... FOR UPDATE` bloqueia apenas linhas já existentes. Quando duas
       clientes disputam simultaneamente um horário **ainda vazio**, ambas
       fariam `SELECT` retornando zero linhas e poderiam inserir duas reservas
       no mesmo slot (phantom insert). O `pg_advisory_xact_lock` por
       `profissional_id` serializa todas as reservas concorrentes daquela
       profissional dentro da transação (liberado automaticamente no `COMMIT`
       ou `ROLLBACK`), sem risco de deadlock e sem bloquear outras profissionais.
   - **Idempotência por `message_id` / `message_uuid`:** `PRIMARY KEY` em
     `mensagens_processadas` com `INSERT ... ON CONFLICT (message_id) DO NOTHING`.
   - **Notificação única por agendamento:** `agendamento_id INTEGER UNIQUE NOT NULL`
     em `notificacoes_recepcao`.
   - **Remarcação atômica:** cancelamento do código antigo e inserção do novo
     ocorrem na mesma transação sob o mesmo advisory lock.

3. **Migração e semente inicial:**
   - Na subida com Postgres vazio, o schema é criado automaticamente e o painel
     semeia as profissionais de `salao.yaml` uma única vez (igual à Etapa 11).
   - Script idempotente [`scripts/migrar_sqlite_para_postgres.py`](../../scripts/migrar_sqlite_para_postgres.py)
     para copiar um SQLite existente para `DATABASE_URL` sem duplicar linhas.

4. **Healthcheck (`GET /healthz`):**
   - Passa a retornar `"banco": "postgres"` ou `"banco": "sqlite"` junto com
     `"status": "ok"` e `"fuso_horario": "America/Fortaleza"`, sem expor URL ou
     credenciais.

5. **Configuração de deploy:**
   - `render.yaml` atualizado com `DATABASE_URL` (`sync: false`).
   - `.env.example` atualizado com `DATABASE_URL=` vazia (nenhum segredo real).

---

## Passo a passo: configurar Neon (free) + Render

> **Aviso:** se você **não** definir `DATABASE_URL` no Render, o aplicativo
> continuará usando o comportamento antigo (SQLite em `/data/salao_bot.db`, que
> é **efêmero** no plano gratuito do Render e zera a cada deploy/restart).

### 1. Criar conta e projeto no Neon

1. Acesse [https://neon.tech](https://neon.tech) e crie uma conta gratuita (ou entre com GitHub/Google).
2. Clique em **New Project**:
   - **Project name:** por exemplo `studio-fabiana-assistent`
   - **Postgres version:** padrão (16 ou 17)
   - **Region:** escolha a mais próxima do seu serviço no Render (ex.: `US East (Ohio)` / `US East (N. Virginia)`).
3. Na tela inicial do projeto (**Connection Details**), selecione o branch `main`, banco padrão (`neondb`) e copie a **Connection string** (com **Pooled** ou direta; garanta que termine com `sslmode=require`):
   ```text
   postgresql://<usuario>:<senha>@<host-neon>/<banco>?sslmode=require
   ```
   *(Nunca cole a string real em código, commits, logs ou chats.)*

### 2. Configurar `DATABASE_URL` no Render

1. No painel do Render, abra o serviço `studio-fabiana-assistent`.
2. Vá em **Environment** → **Environment Variables**.
3. Adicione (ou preencha) a variável:
   - **Key:** `DATABASE_URL`
   - **Value:** cole a connection string copiada do Neon (com `sslmode=require`).
4. Salve as alterações (**Save Changes**) — o Render disparará um **redeploy**
   automático (ou clique em **Manual Deploy → Deploy latest commit**).

### 3. Conferir no `/healthz`

Após o deploy ficar `Live`, acesse:

```text
https://<seu-servico>.onrender.com/healthz
```

Resposta esperada:

```json
{
  "status": "ok",
  "fuso_horario": "America/Fortaleza",
  "banco": "postgres"
}
```

Se aparecer `"banco": "sqlite"`, a variável `DATABASE_URL` ainda não está ativa
no serviço do Render. Se a `DATABASE_URL` estiver incorreta ou o Neon recusar a
conexão, o deploy falhará com erro explícito nos logs do Render (com a URL
mascarada, sem senha) em vez de subir com banco efêmero.

### 4. (Opcional) Migrar dados de um SQLite local para o Neon

Se você já tinha dados em um arquivo SQLite local e quer enviá-los ao Neon:

```bash
DATABASE_URL="postgresql://<usuario>:<senha>@<host-neon>/<banco>?sslmode=require" \
  python3 scripts/migrar_sqlite_para_postgres.py --sqlite simulador_local.db
```

O script é idempotente: se precisar rodar novamente, registros já migrados não
serão duplicados.

---

## Como testar localmente

### Suíte padrão (SQLite — sem rede)

```bash
python3 -m unittest discover -s tests -v
```

### Teste de concorrência real no Postgres (opcional)

Aponte `TEST_DATABASE_URL` para um banco Postgres de teste (ex.: um branch de
teste no Neon ou Postgres local):

```bash
TEST_DATABASE_URL="postgresql://<usuario>:<senha>@<host>/<banco_teste>?sslmode=require" \
  python3 -m unittest tests.test_etapa13_postgres -v
```

Sem `TEST_DATABASE_URL`, o teste de integração real é pulado de forma limpa
(`skipped`), mantendo a suíte 100% offline e rápida.
