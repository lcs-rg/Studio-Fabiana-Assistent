# Etapa 14 — Painel mostra agendamentos reais futuros + catálogo provisório do Instagram

## Contexto

Com o banco Postgres no Neon já conectado ao servidor no Render e marcações reais
chegando pelo WhatsApp, o painel web precisava exibir imediatamente os próximos
agendamentos confirmados **independentemente da data selecionada no topo**, para
que ninguém precise adivinhar o dia para ver uma reserva recém-criada.

Em paralelo, o Lucas autorizou atualizar o `salao.yaml` com o catálogo e o
expediente provisórios extraídos do Instagram `@studiofabianarocha` (rotulados
como `[INSTAGRAM]` / `[GENÉRICO]`, sem preços — todos `preco: null` — até o
levantamento real com a dona).

---

## O que foi entregue

1. **Repositório (`salao_bot/repositorio.py`):**
   - Novo método `listar_proximos_agendamentos(a_partir_de: datetime, limite: int = 20)`:
     retorna agendamentos com `status = 'confirmado'` e `inicio >= a_partir_de`,
     ordenados por `inicio ASC, id ASC`, usando a camada dual (`_exec`) compatível
     com SQLite e Postgres.

2. **Painel web (`salao_bot/painel.py`):**
   - Novo card **"Próximos agendamentos"** (`data-card-proximos="true"`), visível
     em qualquer data selecionada no painel, consultando os próximos confirmados
     a partir do início do dia atual no fuso do salão (`America/Fortaleza`).
   - Cada item exibe data (`dd/mm`), hora (`HH:MM`), serviço, profissional,
     cliente mascarada, código e botão **"Abrir dia"** apontando para
     `/painel?data=YYYY-MM-DD` (preservando `token` quando presente).
   - Quando não há marcações futuras, exibe a mensagem clara
     `"Nenhum agendamento futuro confirmado no momento."`.
   - Mantidos intactos a agenda do dia, handoffs, avisos, cancelamento,
     autenticação (Google OAuth / `PANEL_TOKEN`) e o visual da Etapa 12.

3. **Catálogo provisório (`salao.yaml`) e saudação (`salao_bot/conversa.py`):**
   - **Expediente (`[INSTAGRAM]` provisório):** seg–sáb `09:00–18:00`, domingo
     fechado (`null`).
   - **9 serviços** (9 + opção `10. Falar com uma atendente` = 10, limite de lista
     do WhatsApp), mantendo os IDs anteriores para compatibilidade com agendamentos
     já gravados no banco:
     - `corte_feminino` — Corte feminino (`60 min`)
     - `escova` — Escova (`45 min`)
     - `coloracao` — Coloração (`120 min`)
     - `iluminado_mechas` — Iluminado / mechas (`240 min`) `[INSTAGRAM]`
     - `alisamento_sealing` — Alisamento / sealing (`180 min`) `[INSTAGRAM]`
     - `terapia_capilar` — Terapia capilar (`90 min`) `[INSTAGRAM]`
     - `manicure` — Manicure (`45 min`)
     - `pedicure` — Pedicure (`45 min`)
     - `design_sobrancelha` — Design de sobrancelha (`30 min`)
   - Todos com `preco: null` e `requer_avaliacao: false` nesta fase provisória;
     durações `[GENÉRICO]` editáveis sem alterar código.
   - **Profissionais placeholder:** `prof_a` (cabelo: `corte_feminino`, `escova`,
     `coloracao`, `iluminado_mechas`, `alisamento_sealing`, `terapia_capilar`),
     `prof_b` (unhas: `manicure`, `pedicure`) e `prof_c` (`corte_feminino`,
     `escova`, `coloracao`, `terapia_capilar`, `design_sobrancelha`) — todos os
     9 serviços cobertos por pelo menos uma profissional.
   - **Saudação inicial:** mais acolhedora no tom da marca (*"Permita-se viver esse
     momento com a gente!"*), mantendo transparência explícita de assistente
     virtual do Studio Fabiana Rocha.

4. **Testes:**
   - Nova suíte [`tests/test_etapa14.py`](../../tests/test_etapa14.py) cobrindo:
     `listar_proximos_agendamentos`, card "Próximos agendamentos" exibindo marcação
     futura mesmo em outra data (com link preservando token) e estado vazio,
     validação completa dos 9 serviços/preços `null`/profissionais/expediente até
     `18:00`, e menu numerado com atendente na opção `10` + saudação acolhedora.
   - Atualização de expectativas de contagem de serviços/expediente em
     `tests/test_conversa.py`, `tests/test_dominio.py`, `tests/test_etapa11.py` e
     `tests/test_whatsapp.py`.

---

## Nota para bancos já semeados (Neon/Postgres)

Em bancos onde a tabela `profissionais` já foi semeada antes desta etapa, as
profissionais existentes mantêm os serviços antigos até serem editadas pela seção
**Equipe / Profissionais** do painel (ou atualizadas no banco), preservando a
regra da Etapa 11 de que o banco manda após a primeira semente.
