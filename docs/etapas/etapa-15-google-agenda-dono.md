# Etapa 15 — Agendamentos no Google Agenda do dono (feed ICS + botão por agendamento)

## Contexto

Para permitir visualizar os agendamentos confirmados do bot diretamente no
Google Agenda pessoal **sem depender ainda do OAuth completo da Etapa 11 nem de
service account**, esta etapa adiciona duas formas complementares e imediatas:

1. **Feed ICS assinável (`GET /agenda.ics?token=<PANEL_TOKEN>`):** qualquer
   aplicativo de calendário (Google Agenda, Apple Calendar, Outlook) pode
   assinar a agenda confirmada dos próximos 90 dias.
2. **Botão "Adicionar ao Google Agenda" por agendamento:** no card **Próximos
   agendamentos** e na **Agenda do dia**, cada marcação confirmada ganha um
   botão que abre o Google Agenda já preenchido para salvar na hora (útil para
   demonstrações ao vivo, já que a assinatura ICS no Google atualiza
   periodicamente).

---

## O que foi entregue

1. **Gerador RFC 5545 e links Google Agenda (`salao_bot/ics_feed.py`):**
   - `gerar_feed_ics`: gera documento iCalendar válido (`VERSION:2.0`,
     `VTIMEZONE` para `America/Fortaleza`, `DTSTART`/`DTEND` com
     `TZID=America/Fortaleza`, `UID` estável `<codigo>@studio-fabiana-rocha`,
     `DTSTAMP` em UTC, `SUMMARY: Serviço — Profissional (Studio Fabiana Rocha)`,
     `DESCRIPTION` com código, cliente mascarada e status, `STATUS:CONFIRMED`).
   - `escapar_texto_ics` e `dobrar_linha_ics`: escapam `\`, `,`, `;` e quebras
     de linha conforme RFC 5545 §3.3.11 e dobram linhas acima de 75 octetos
     UTF-8 com `\r\n `.
   - `gerar_link_google_calendar`: monta URL oficial
     `https://calendar.google.com/calendar/render?action=TEMPLATE` com `text`,
     `dates` (`YYYYMMDDTHHMMSS/YYYYMMDDTHHMMSS`), `ctz=America/Fortaleza` e
     `details` (código + cliente mascarada + status). **Nunca expõe o telefone
     completo.**

2. **Endpoint `GET /agenda.ics` (`salao_bot/painel.py` + `salao_bot/repositorio.py`):**
   - Protegido pelo mesmo `PANEL_TOKEN` via query `?token=` (`401` sem token
     válido).
   - Responde com `Content-Type: text/calendar; charset=utf-8`.
   - Inclui todos os agendamentos **confirmados** a partir do início do dia
     atual (fuso `America/Fortaleza`) até os próximos 90 dias, ordenados por
     início. Agendamentos **cancelados** e **passados** ficam fora do feed.

3. **Painel web (`salao_bot/painel.py`):**
   - Topo do card **Próximos agendamentos**: exibe instrução curta e o link
     `/agenda.ics?token=...` para assinatura no Google Agenda, avisando que a
     atualização da assinatura é periódica.
   - Em cada agendamento confirmado (tanto em **Próximos agendamentos** quanto na
     **Agenda do dia**): botão **"Adicionar ao Google Agenda"** com
     `target="_blank" rel="noopener"`.

4. **Testes (`tests/test_etapa15_google_agenda.py`):**
   - Exigência de `PANEL_TOKEN` no `/agenda.ics` (`401` sem/errado, `200` com
     `text/calendar; charset=utf-8` válido).
   - Inclusão de futuros confirmados e exclusão de passados e cancelados, sem
     vazar telefone completo.
   - Escaping e dobramento de linhas RFC 5545.
   - Presença do bloco de instrução/link ICS e dos botões "Adicionar ao Google
     Agenda" no painel com `dates` e `ctz` corretos e sem telefone completo.

---

## Passo a passo: assinar a agenda no Google Agenda

> **Importante:** o link do feed usa o seu `PANEL_TOKEN`. Trate-o como segredo
> e não compartilhe publicamente.

### Opção A — Assinatura automática (feed ICS)

1. Abra o **Google Agenda** no navegador (desktop): [https://calendar.google.com](https://calendar.google.com).
2. No menu lateral esquerdo, ao lado de **Outras agendas**, clique no botão **`+`**.
3. Escolha **Do URL** (*Adicionar por URL*).
4. Cole a URL completa do seu serviço no Render com o seu `PANEL_TOKEN`:
   ```text
   https://<seu-servico>.onrender.com/agenda.ics?token=<SEU_PANEL_TOKEN>
   ```
5. Clique em **Adicionar agenda**.
6. A agenda **Studio Fabiana Rocha** aparecerá em *Outras agendas* (e também no
   app do Google Agenda no celular, marcando a agenda visível nas configurações
   do app).

> **Observação sobre atualização:** o Google Agenda recarrega feeds ICS
> assinados de forma periódica (pode levar algumas horas entre novas marcações).
> Para mostrar uma marcação recém-criada **na hora**, use a **Opção B** abaixo.

### Opção B — Adicionar na hora (1 clique no painel)

1. Abra o painel do salão (`/painel?token=<SEU_PANEL_TOKEN>`).
2. No card **Próximos agendamentos** ou na **Agenda do dia**, clique em
   **Adicionar ao Google Agenda** no agendamento desejado.
3. O Google Agenda abrirá com título, horário (`America/Fortaleza`), código e
   cliente mascarada já preenchidos — basta clicar em **Salvar**.
