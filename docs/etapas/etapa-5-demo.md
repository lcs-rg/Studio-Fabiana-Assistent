# Etapa 5 — Demo de Natal

- **Status:** Concluída e validada com testes automatizados (suíte completa verde, 0 chamadas à Meta).
- **Data:** 18/12/2026
- **Branch / Remoto:** `main`

## O que foi entregue

1. **Seed de dia demonstrável com conflito proposital (`scripts/seed_demo.py`)**
   - Função `popular_dia_demo(...)` e CLI `python3 scripts/seed_demo.py --db demo_natal.db --data 2026-12-26 --limpar`.
   - Popula o sábado pós-Natal (`2026-12-26`, dia forte com as 3 profissionais ativas) com dados fictícios rotulados:
     - **Conflito proposital (Cena 2):** `Profissional A — cabelo (exemplo)` ocupada às `10:00` (`Corte feminino`, 60 min), deixando `Profissional C` livre às `10:00` (e ocupada às `14:30`).
     - **Espaço livre para Cena 1:** `Profissional B — unhas (exemplo)` ocupada às `09:30` (`Manicure`) e livre às `14:00`.
     - **Handoff pendente em destaque** para exibição no painel na Cena 3.

2. **Correção do defeito em `scripts/simulador.py --demo`**
   - Corrigido o comportamento anterior que abria `:memory:` e ignorava `--db`.
   - `executar_demo_simulada(...)` agora persiste no banco informado em `--db` (além de aceitar `--data` e `--limpar`), permitindo abrir o painel apontando para o mesmo arquivo SQLite e ver os agendamentos e notificações gerados pela demo.

3. **Roteiro em 3 cenas com Plano B (`DEMO.md`)**
   - **Cena 1:** agendamento direto (`Manicure` com `Profissional B` em `26/12 14:00`).
   - **Cena 2:** conflito (`Corte feminino` com `Profissional A` em `26/12 10:00`) → pergunta horário-ou-profissional → escolha `HORÁRIO` → agendamento com `Profissional C` às `10:00`.
   - **Cena 3:** painel do dia (`/painel?token=...&data=2026-12-26`) mostrando agenda por profissional, avisos à recepção, handoff em destaque e cancelamento pelo salão.
   - **Plano B:** demo automática offline em 1 comando (`scripts/simulador.py --demo --db demo_natal.db --limpar` + painel local) e checklist de vídeo pré-gravado.

4. **README honesto (`README.md`)**
   - Explicita o que é recorte de MVP, o que é `[GENÉRICO]`/`[HIPÓTESE]`, sem preços, e o que falta validar com a dona antes de produção, além de linkar `DEMO.md` e os comandos da Etapa 5.

5. **Testes da Etapa 5 (`tests/test_demo.py`)**
   - Testa `popular_dia_demo` (gravação no SQLite em disco, conflito proposital em `prof_a` 10:00 com `prof_c` livre às 10:00, handoff pendente e renderização no painel HTTP).
   - Testa `scripts/simulador.py --demo --db <arquivo>` confirmando que os agendamentos e notificações são persistidos no `--db` e exibidos pelo painel.

## Pendências manuais (pós-MVP / pós-Natal)

- Validar `python scripts/send_hello.py` apenas para o número verificado do Lucas quando a conta Meta for recuperada (nunca cadastrar mãe ou equipe do salão antes da entrega surpresa).
- Depois do Natal: levantamento real com a dona (catálogo, durações por estilo, preços se aplicável, profissionais, folgas, almoço, expediente, regras e rota do número oficial — recomendada: número dedicado novo só do bot).
