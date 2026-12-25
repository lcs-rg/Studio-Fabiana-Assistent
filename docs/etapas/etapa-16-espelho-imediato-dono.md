# Etapa 16 — Espelho imediato no Google Agenda do dono (Service Account)

## Contexto

Enquanto o feed ICS da Etapa 15 (`/agenda.ics`) depende da janela periódica de
atualização do Google Agenda, para demonstrações ao vivo o agendamento precisa
aparecer no Google Agenda **logo após a confirmação no WhatsApp**.

Esta etapa reaproveita o espelho imediato via **Service Account** da Etapa 7
(mantendo intactos o feed ICS e os botões da Etapa 15), apontando
provisoriamente as três profissionais placeholder para o calendário pessoal do
dono (`lucasrochag9@gmail.com`) até a troca pelos calendários reais das
funcionárias.

---

## O que foi entregue

1. **`salao.yaml`:**
   - Definido `google_calendar_id: "lucasrochag9@gmail.com"` nas três
     profissionais placeholder (`prof_a`, `prof_b`, `prof_c`), com comentário
     explícito de que é o calendário do dono para demonstração e será trocado
     pelos calendários reais das funcionárias.

2. **`salao_bot/calendario.py`:**
   - `SincronizadorCalendario.ao_confirmar` enfileira o item na outbox e chama
     `processar_outbox()` **imediatamente**, criando o evento no Google Agenda
     logo após a confirmação (sem bloquear o agendamento caso a API falhe).
   - Fallback em `_obter_prof_dados`: se o banco Postgres/SQLite já foi semeado
     anteriormente com `google_calendar_id = NULL`, usa o `google_calendar_id`
     do `salao.yaml`, garantindo funcionamento imediato mesmo em bancos já
     populados.
   - Descrição do evento agora mascara o telefone da cliente com
     `mascarar_telefone(ag.telefone)` (nunca expõe o número completo).
   - Sem `GOOGLE_SERVICE_ACCOUNT_JSON` (e sem OAuth), `criar_sincronizador_calendario_env`
     retorna `ativo=False` e o bot segue funcionando normalmente.

3. **Testes (`tests/test_etapa16_espelho_dono.py`):**
   - Valida `google_calendar_id == "lucasrochag9@gmail.com"` nas 3
     profissionais placeholder do `salao.yaml`.
   - Valida que confirmar pelo `MotorConversa` cria evento imediatamente no
     `calendar_id` do dono com cliente mascarada e outbox drenada.
   - Valida o fallback em banco já semeado com `google_calendar_id = None`.
   - Valida que sem `GOOGLE_SERVICE_ACCOUNT_JSON` o bot continua confirmando
     normalmente.

---

## Passo a passo: ativar o espelho imediato no Google Agenda

> **Segurança:** a chave JSON da Service Account é um segredo. Cole-a **apenas**
> diretamente no painel do Render (**Environment**), painel a painel. **Nunca**
> cole o JSON em chat, prompt, código, `.env.example` ou commit.

### 1. Criar projeto e ativar a Google Calendar API no Google Cloud

1. Acesse [https://console.cloud.google.com](https://console.cloud.google.com) com sua conta Google.
2. Crie um projeto novo (ex.: `studio-fabiana-agenda`) ou selecione um existente.
3. No menu lateral: **APIs e Serviços → Biblioteca** (*APIs & Services → Library*).
4. Busque por **Google Calendar API**, clique nela e clique em **Ativar** (*Enable*).

### 2. Criar a Service Account e baixar a chave JSON

1. No menu lateral: **IAM e administrador → Contas de serviço** (*IAM & Admin → Service Accounts*).
2. Clique em **+ Criar conta de serviço** (*Create Service Account*):
   - **Nome:** ex. `salao-bot-calendario`
   - Clique em **Criar e continuar** → **Concluir** (não precisa atribuir papel IAM no projeto).
3. Na lista de contas de serviço, copie o **e-mail da conta de serviço**
   (formato `salao-bot-calendario@<projeto>.iam.gserviceaccount.com`).
4. Clique na conta de serviço criada → aba **Chaves** (*Keys*) → **Adicionar chave → Criar nova chave** → escolha **JSON** → **Criar**.
5. Um arquivo `.json` será baixado no seu computador. Guarde-o com segurança e
   **nunca** o envie para o Git.

### 3. Compartilhar o calendário pessoal com a Service Account

1. Abra o **Google Agenda** ([https://calendar.google.com](https://calendar.google.com)) logado na conta `lucasrochag9@gmail.com`.
2. Na barra lateral esquerda, em **Minhas agendas**, passe o mouse sobre a sua
   agenda principal → clique nos **três pontinhos (`⋮`)** → **Configurações e compartilhamento**.
3. Role até **Compartilhar com pessoas ou grupos específicos** → clique em **+ Adicionar pessoas e grupos**.
4. Cole o **e-mail da Service Account** copiado no passo 2.
5. Em **Permissões**, selecione **Fazer alterações nos eventos** (*Make changes to events*).
6. Clique em **Enviar**.

### 4. Colar o JSON no Render como `GOOGLE_SERVICE_ACCOUNT_JSON`

1. Abra o arquivo `.json` baixado no passo 2 em um editor de texto local e
   copie **todo o conteúdo** (do `{` inicial até o `}` final).
2. No painel do **Render**, abra o serviço `studio-fabiana-assistent`.
3. Vá em **Environment → Environment Variables → Add Environment Variable**:
   - **Key:** `GOOGLE_SERVICE_ACCOUNT_JSON`
   - **Value:** cole o conteúdo inteiro do arquivo `.json`.
4. Clique em **Save Changes** — o Render fará o redeploy automaticamente.

### 5. Testar

Faça um agendamento pelo WhatsApp do bot. Assim que o bot responder
*"Agendamento confirmado!"*, o evento aparecerá **imediatamente** no seu Google
Agenda (`lucasrochag9@gmail.com`) com serviço, código, profissional e cliente
mascarada. Cancelamentos e remarcações também são refletidos imediatamente.
