# Roteiro da Demo de Natal — Bot de Agendamento do Salão

> **Recorte honesto:** esta demonstração apresenta um **MVP funcional de
> recorte** — 3 profissionais de exemplo (`[GENÉRICO]`), 6 serviços genéricos
> sem preços (`preco: null`), regras operacionais `[HIPÓTESE]` configuráveis em
> [`salao.yaml`](salao.yaml) e fuso horário `America/Fortaleza`. **Ainda não é
> produção**: o catálogo real, as profissionais reais e a escolha do número
> oficial do WhatsApp serão validados com a dona depois do Natal.

---

## Preparação (antes de começar — ~1 minuto)

1. Garanta o ambiente instalado:

```bash
pip install -r requirements.txt
```

2. Gere o banco SQLite demonstrável (`demo_natal.db`, ignorado pelo Git) para o
   **sábado 26/12/2026** (dia forte, todas as 3 profissionais ativas), já com
   um **conflito proposital** (`Profissional A` ocupada às `10:00` e
   `Profissional C` livre às `10:00`) e 1 pedido de handoff pendente:

```bash
python3 scripts/seed_demo.py --db demo_natal.db --data 2026-12-26 --limpar
```

3. Em um terminal separado, suba o **Painel do Dia** lendo o mesmo
   `demo_natal.db` (defina um `PANEL_TOKEN` qualquer no ambiente — nunca em
   código):

```bash
PANEL_TOKEN=demo_natal_seguro python3 scripts/rodar_painel.py --db demo_natal.db --host 127.0.0.1 --port 8000
```

4. Deixe o painel aberto no navegador (ou no celular na mesma rede):

```text
http://127.0.0.1:8000/painel?token=demo_natal_seguro&data=2026-12-26
```

*(Opcional — se o canal de teste da Meta estiver ativo no número verificado do
Lucas, suba webhook + painel juntos na mesma porta com:
`python3 scripts/rodar_webhook.py --db demo_natal.db --host 127.0.0.1 --port 8000 --com-painel`
e exponha via túnel HTTPS. **Nunca** cadastre a mãe nem ninguém do salão como
destinatário verificado antes da entrega.)*

---

## Cena 1 — Agendamento direto (sem conflito)

**Objetivo:** mostrar a cliente escolhendo serviço → profissional → horário e o
bot confirmando sozinho com código curto + notificação à recepcionista.

Abra um segundo terminal com o simulador apontando para o **mesmo banco**
`demo_natal.db`:

```bash
python3 scripts/simulador.py --db demo_natal.db --telefone 5585900000201
```

Digite em sequência:
1. `oi` → bot exibe os 6 serviços genéricos (sem preço).
2. `4` → **Manicure (45 min)**.
3. `1` → **Profissional B — unhas (exemplo)**.
4. `26/12 14:00` → horário livre (Profissional B está ocupada só às 09:30).
5. `1` → **Confirmar agendamento**.

**O que destacar na tela:**
- Resumo com código curto gerado automaticamente.
- Bloco `[NOTIFICAÇÃO → RECEPCIONISTA DO CAIXA]` disparado exatamente 1 vez.
- Digite `/sair` para encerrar a Cliente 1.

---

## Cena 2 — Conflito → Horário ou Profissional → Agendamento

**Objetivo:** mostrar o coração do motor determinístico: a `Profissional A` já
está ocupada às `10:00` (seed proposital), o bot **não** inventa horário e
pergunta se a cliente prioriza **HORÁRIO** ou **PROFISSIONAL**.

No terminal, inicie a conversa como uma segunda cliente no mesmo banco
`demo_natal.db`:

```bash
python3 scripts/simulador.py --db demo_natal.db --telefone 5585900000202
```

Digite em sequência:
1. `oi` → lista de serviços.
2. `1` → **Corte feminino (60 min)**.
3. `1` → **Profissional A — cabelo (exemplo)**.
4. `26/12 10:00` → **conflito detectado!** O bot pergunta se ela prioriza:
   - `1` — **HORÁRIO** (no WhatsApp, botão `Priorizar horário`)
   - `2` — **PROFISSIONAL** (no WhatsApp, botão `Mesma profissional`)
5. `1` → cliente prioriza **HORÁRIO** → o motor devolve **apenas a opção real**:
   `26/12/2026 (sáb) às 10:00 — Profissional C — cabelo e sobrancelha (exemplo)`.
6. `1` → escolhe a `Profissional C` às `10:00`.
7. `1` → **Confirmar agendamento**.

*(Dica extra se quiser mostrar o outro lado do conflito: se na etapa 5 escolher
`2 — PROFISSIONAL`, o motor oferece os próximos horários reais livres da
`Profissional A`, pulando o almoço das 12:00–13:00 e respeitando o respiro de
10 minutos.)*

Digite `/sair` para encerrar o simulador.

---

## Cena 3 — Painel do dia + Notificação + Cancelamento pelo salão

**Objetivo:** mostrar como a dona e a recepcionista acompanham o dia no celular,
sem precisar garimpar conversas no WhatsApp.

Recarregue no navegador/celular a URL do painel:

```text
http://127.0.0.1:8000/painel?token=demo_natal_seguro&data=2026-12-26
```

**O que mostrar no painel:**
1. **Agenda agrupada por profissional** (Profissional A, B e C), já exibindo:
   - Os agendamentos iniciais do seed;
   - O agendamento da **Cena 1** (`Manicure` com Profissional B às 14:00);
   - O agendamento da **Cena 2** (`Corte feminino` com Profissional C às 10:00,
     resolvido após o conflito).
2. **Últimos avisos à recepção** listando cada agendamento confirmado com código
   e detalhes (exatamente 1 aviso por reserva).
3. **Pedidos de atendimento humano (handoff) em destaque** no topo, com o botão
   para marcar como atendido.
4. **Ação ao vivo (opcional):** clique em **Cancelar pelo salão** em um dos
   agendamentos fictícios → o banner confirma o cancelamento e o horário volta a
   ficar livre imediatamente na agenda.

---

## Plano B (se internet, WhatsApp ou tempo falharem na hora)

### Plano B1 — Demo automática offline em 1 comando + Painel local

Não depende de internet, nem da Meta, nem de digitação ao vivo. Roda as Cenas 1
e 2 automaticamente e grava direto no SQLite `demo_natal.db` que o painel lê:

```bash
python3 scripts/simulador.py --demo --db demo_natal.db --data 2026-12-26 --limpar
```

Em seguida, suba e abra o painel apontando para o mesmo arquivo:

```bash
PANEL_TOKEN=demo_natal_seguro python3 scripts/rodar_painel.py --db demo_natal.db --host 127.0.0.1 --port 8000
```

Abra `http://127.0.0.1:8000/painel?token=demo_natal_seguro&data=2026-12-26` —
os dois agendamentos criados pela demo (Profissional A às 10:00 e Profissional C
às 10:00 após conflito resolvido) e as 2 notificações estarão visíveis na tela.

### Plano B2 — Vídeo pré-gravado (garantia total offline)

Antes de apresentar no Natal, grave um vídeo curto (~90 segundos) na tela do
computador/celular cobrindo:
1. Terminal executando `seed_demo.py` + Cena 1 (agendamento direto) + Cena 2
   (conflito → escolha horário-ou-profissional → confirmação);
2. Navegador/celular recarregando `/painel?token=...&data=2026-12-26` mostrando
   os agendamentos agrupados por profissional, os avisos à recepção e o card de
   handoff em destaque.

Mantenha o vídeo salvo offline no celular como fallback imediato caso não seja
possível abrir o notebook ou não haja internet no momento da entrega.
