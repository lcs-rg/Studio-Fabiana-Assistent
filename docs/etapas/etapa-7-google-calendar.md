# Etapa 7 — Espelho no Google Calendar (somente leitura para humanos)

- **Status:** Concluída e validada com testes automatizados sem rede real (suíte completa verde, 0 chamadas reais ao Google).
- **Data:** 18/12/2026
- **Branch / Remoto:** `main`

## Princípio de arquitetura

- **O SQLite continua sendo a ÚNICA fonte da verdade** e quem decide
  disponibilidade, conflito e confirmação.
- O Google Calendar funciona apenas como **vitrine somente leitura** para a
  dona e as profissionais acompanharem os horários no celular:
  - **Confirmar agendamento** → cria evento no calendário da profissional;
  - **Cancelar (pela cliente ou pelo painel)** → remove o evento do calendário;
  - **Remarcar** → atualiza o evento (ou remove do calendário antigo e cria no
    novo se houver troca de profissional).
- **Resiliência via fila/outbox no SQLite (`calendario_outbox`):** se a Google
  Calendar API estiver fora do ar ou retornar erro, a confirmação/cancelamento/
  remarcação **nunca é bloqueada**; o item permanece pendente na outbox para
  retry posterior via `SincronizadorCalendario.processar_outbox()`.
- **Espelho opcional:** sem credencial configurada no ambiente (ou profissional
  sem `google_calendar_id`), o espelho fica desligado e o bot funciona
  exatamente igual.

## O que foi entregue

- [`salao_bot/calendario.py`](../../salao_bot/calendario.py):
  - Interface `EspelhoAgenda` (`criar_evento`, `atualizar_evento`, `remover_evento`).
  - Cliente mockável `ClienteGoogleCalendar` e implementação real
    `ClienteGoogleCalendarAPI` (autenticação Service Account JWT RS256 + REST
    API v3 via `httpx`, sem vazar `private_key` nem `access_token`).
  - `EspelhoGoogleCalendar` + `SincronizadorCalendario` com outbox SQLite.
  - `carregar_credencial_google_env()` e `criar_sincronizador_calendario_env()`.
- [`salao_bot/config.py`](../../salao_bot/config.py) e [`salao.yaml`](../../salao.yaml):
  - Campo opcional `google_calendar_id` por profissional (padrão `null`).
- [`salao_bot/repositorio.py`](../../salao_bot/repositorio.py):
  - Tabelas `calendario_eventos` e `calendario_outbox` + modelo
    `OutboxCalendarioItem` e métodos transacionais de enfileiramento, envio e
    registro de falha.
- Integração não bloqueante em `salao_bot/conversa.py`, `salao_bot/painel.py`,
  `salao_bot/servidor.py` e `salao_bot/__init__.py`.
- Registro da Etapa 7 (e Etapa 6) em [`docs/SPEC.md`](../SPEC.md).
- Testes automatizados sem rede real em `tests/test_calendario.py`.

---

## Como configurar no Google Cloud e no `salao.yaml` (sem nenhum valor real aqui)

### 1. Criar a Service Account no Google Cloud

1. Acesse [console.cloud.google.com](https://console.cloud.google.com/) e crie
   (ou selecione) um projeto.
2. Em **APIs e Serviços → Biblioteca**, ative a **Google Calendar API**.
3. Em **IAM e Administrador → Contas de serviço**, clique em **Criar conta de
   serviço** (ex.: `salao-bot-calendario`) e conclua sem conceder papéis amplos
   no projeto.
4. Abra a conta de serviço criada → aba **Chaves** → **Adicionar chave → Criar
   nova chave → JSON**. Salve o arquivo fora do repositório Git (nunca commite).
5. Anote o endereço `client_email` da conta de serviço (formato
   `nome@seu-projeto.iam.gserviceaccount.com`).

### 2. Criar e compartilhar os calendários das profissionais

1. No **Google Calendar** da conta administradora do salão, crie um calendário
   secundário por profissional (ex.: *Agenda — Profissional A*).
2. Em **Configurações e compartilhamento** de cada calendário:
   - Na seção **Compartilhar com pessoas ou grupos específicos**, adicione o
     `client_email` da Service Account com permissão **Fazer alterações nos
     eventos** (*Make changes to events*).
   - Para que a profissional ou a dona apenas visualizem no celular (vitrine),
     compartilhe com elas em modo **Ver todos os detalhes dos eventos**
     (*somente leitura*).
3. Na seção **Integrar agenda**, copie o **ID da agenda** (formato
   `...@group.calendar.google.com`).

### 3. Preencher `salao.yaml` e variáveis de ambiente

No [`salao.yaml`](../../salao.yaml), informe o ID apenas nas profissionais que
devem ter espelho ativo (deixe `null` para desativar individualmente):

```yaml
profissionais:
  - id: prof_a
    nome: "Profissional A — cabelo (exemplo)"
    # ...
    google_calendar_id: "<ID_DO_CALENDARIO_DA_PROFISSIONAL_A>"
```

Defina **uma** das duas variáveis de ambiente (nunca em código, prompt ou commit):

- **`GOOGLE_SERVICE_ACCOUNT_JSON`**: conteúdo JSON completo da chave da Service
  Account (ideal para plataformas PaaS como Fly.io, Render e Railway).
- **`GOOGLE_APPLICATION_CREDENTIALS`**: caminho absoluto para o arquivo `.json`
  da Service Account montado no servidor/container (ex.: `/secrets/google-sa.json`).

Se nenhuma das duas variáveis estiver definida, o espelho permanece desligado e
o bot funciona normalmente usando apenas o SQLite e o painel do dia.
