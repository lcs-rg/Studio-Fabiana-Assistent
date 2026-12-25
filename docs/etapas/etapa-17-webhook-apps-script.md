# Etapa 17 — Espelho imediato via webhook Google Apps Script (sem chave JSON)

## Contexto

Quando o operador está no celular e não consegue transferir ou colar o arquivo
JSON da Service Account para o Render, o **Google Apps Script** oferece uma
rota imediata, 100% pelo navegador: um pequeno script na própria conta Google
do dono recebe um `POST` JSON do bot e cria, atualiza ou remove o evento no
Google Agenda padrão dele **logo após a confirmação no WhatsApp**.

As rotas anteriores — **Etapa 15** (feed ICS `/agenda.ics` + botão "Adicionar ao
Google Agenda") e **Etapa 16** (Service Account) — permanecem intactas.

---

## O que foi entregue

1. **`salao_bot/calendario.py`:**
   - Nova classe `EspelhoWebhookAppsScript(EspelhoAgenda)`:
     - Envia `POST` JSON para `CALENDAR_WEBHOOK_URL` com header
       `X-Webhook-Secret: <CALENDAR_WEBHOOK_SECRET>` (e também envia `secret`
       no corpo JSON para compatibilidade com o `doPost(e)` do Google Apps
       Script, que não expõe headers HTTP customizados).
     - Payload: `{acao: "criar" | "atualizar" | "remover", codigo, titulo, descricao, inicio_iso, fim_iso, fuso_horario, calendar_id}` (mais `novo_codigo` em remarcações).
     - `httpx.Client` injetável/mockável, `follow_redirects=True` (obrigatório
       para o redirect `302` do Apps Script), timeout curto (`8s`), sanitização
       total do segredo em erros e logs (`[REDACTED]`), e resiliência via outbox
       existente (falha do webhook nunca bloqueia a confirmação no bot).
   - `criar_sincronizador_calendario_env`:
     - Se `CALENDAR_WEBHOOK_URL` e `CALENDAR_WEBHOOK_SECRET` estiverem
       definidas (e não forem placeholders), usa `EspelhoWebhookAppsScript` com
       **prioridade** sobre OAuth (Etapa 11) e Service Account (Etapa 7/16).
     - Sem essas duas variáveis, o comportamento anterior permanece inalterado.

2. **`docs/apps-script-calendario.gs`:**
   - Código completo em português, pronto para copiar e colar em
     [https://script.google.com](https://script.google.com):
     - Valida `WEBHOOK_SECRET` lido de `PropertiesService.getScriptProperties()`.
     - Usa `CalendarApp.getDefaultCalendar()`.
     - `criar`: `createEvent(titulo, inicio, fim, {description: ...})` garantindo
       o código na descrição.
     - `remover`: busca eventos numa janela ampla (-60 dias a +180 dias) cuja
       descrição/título contenha o código e deleta.
     - `atualizar`: remove o evento antigo pelo código e cria o novo.
     - Responde JSON `{ok: true, ...}`.

3. **`.env.example`:**
   - Adicionadas `CALENDAR_WEBHOOK_URL=` e `CALENDAR_WEBHOOK_SECRET=` sem
     valores reais.

4. **Testes (`tests/test_etapa17_webhook_apps_script.py`):**
   - 4 testes com `httpx.MockTransport` cobrindo payload e header em
     `criar`/`atualizar`/`remover`, sanitização do segredo em erros HTTP/rede,
     seleção por variáveis de ambiente (com prioridade) e confirmação não
     bloqueada + item pendente na outbox quando o webhook falha.

---

## Passo a passo: ativar pelo celular (ou desktop) em 5 minutos

> **Segurança:** nunca cole o `WEBHOOK_SECRET` nem a URL final em chats,
> código ou commits. Configure apenas nos painéis do Google Apps Script e do
> Render.

### 1. Criar o projeto no Google Apps Script

1. Acesse [https://script.google.com](https://script.google.com) logado na sua
   conta Google (a mesma do Google Agenda onde quer ver os agendamentos).
2. Clique em **Novo projeto** (*New project*).
3. Dê um nome ao projeto (ex.: `Studio Fabiana — Webhook Agenda`).
4. Apague o conteúdo inicial de `Código.gs` e cole **todo o conteúdo** de
   [`docs/apps-script-calendario.gs`](../apps-script-calendario.gs).
5. Clique no ícone de **Salvar** (disquete).

### 2. Definir a propriedade `WEBHOOK_SECRET`

1. No menu lateral esquerdo do Apps Script, clique em **Configurações do
   projeto** (ícone de engrenagem).
2. Role até **Propriedades do script** (*Script Properties*) e clique em
   **Adicionar propriedade do script**.
3. Preencha:
   - **Propriedade:** `WEBHOOK_SECRET`
   - **Valor:** crie uma senha/segredo forte (ex.: 24+ letras e números, sem
     espaços). Guarde esse mesmo valor para o passo 4.
4. Clique em **Salvar propriedades do script**.

### 3. Implantar como App da Web

1. No canto superior direito, clique em **Implantar → Nova implantação**
   (*Deploy → New deployment*).
2. Clique na engrenagem ao lado de *Selecionar tipo* e escolha **App da Web**
   (*Web app*).
3. Configure:
   - **Descrição:** `Webhook Agenda v1`
   - **Executar como:** **Eu** (*Me — sua conta Google*)
   - **Quem pode acessar:** **Qualquer pessoa** (*Anyone*)
4. Clique em **Implantar** (*Deploy*).
5. Quando o Google pedir autorização:
   - Clique em **Autorizar acesso** → escolha sua conta Google.
   - Se aparecer *"O Google não verificou este app"*, clique em **Avançado** →
     **Acessar \<nome do projeto\> (não seguro)** → **Permitir** (é um script
     seu rodando na sua própria conta).
6. Copie a **URL do app da Web** gerada (termina com `/exec`).

### 4. Configurar as duas variáveis no Render

1. Abra o painel do **Render** → serviço `studio-fabiana-assistent` →
   **Environment**.
2. Adicione duas variáveis de ambiente:
   - `CALENDAR_WEBHOOK_URL` = cole a URL `/exec` copiada no passo 3.
   - `CALENDAR_WEBHOOK_SECRET` = cole exatamente o mesmo segredo salvo em
     `WEBHOOK_SECRET` no passo 2.
3. Clique em **Save Changes** (o Render fará redeploy automaticamente).

### 5. Testar

Faça um agendamento pelo WhatsApp do bot. Assim que o bot confirmar, o evento
aparece **imediatamente** no seu Google Agenda padrão — e cancelamentos ou
remarcações também atualizam na hora.
