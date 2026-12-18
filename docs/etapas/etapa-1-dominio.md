# Etapa 1 — Domínio determinístico, configuração e motor de disponibilidade

- **Status:** Concluída e validada com testes automatizados (21/21 verdes).
- **Data:** 17/12/2026
- **Branch / Remoto:** `main` (`https://github.com/lcs-rg/Studio-Fabiana-Assistent.git`)
- **Contexto:** Executada enquanto a conta Meta antiga do Lucas aguarda recuperação para concluir o disparo real do `hello_world` da Etapa 0.

## O que foi entregue

1. **Configuração única (`salao.yaml`)**
   - Catálogo `[GENÉRICO]` do MVP com **6 serviços** (`corte_feminino`, `escova`, `coloracao`, `manicure`, `pedicure`, `design_sobrancelha`), todos com `preco: null` e `requer_avaliacao: false`.
   - **3 profissionais rotuladas como exemplo** (`prof_a`, `prof_b`, `prof_c`), cada uma com seus serviços, 2 folgas/semana (domingo + 1 dia útil), sábado ativo e 1h de almoço.
   - Regras `[HIPÓTESE]` configuráveis: respiro 10 min, antecedência mínima 120 min (2h), janela máxima 30 dias, limite de cancelamento 3h, passo de grade 15 min e expediente seg–sáb 09:00–19:00 (domingo fechado).

2. **Modelos Pydantic e validação (`salao_bot/config.py`)**
   - `ConfigSalao`, `SalaoInfo`, `RegrasConfig`, `ServicoConfig`, `ProfissionalConfig`, `IntervaloHorario` e `carregar_config_salao()`.
   - Validação cruzada com erros claros: rejeita serviço inexistente em profissional, almoço fora do expediente de dia trabalhado, intervalos invertidos (`fim <= inicio`), dias faltantes no expediente e IDs duplicados.

3. **Motor de disponibilidade puro (`salao_bot/disponibilidade.py`)**
   - `listar_horarios_livres(...)` e `horario_esta_livre(...)`: consideram expediente, folgas, almoço, duração do serviço, respiro antes/depois de agendamentos confirmados, antecedência mínima e janela máxima (ignorando cancelados e respeitando agendas independentes por profissional).
   - `buscar_alternativas_mesmo_horario(...)` — alternativa (a): outras profissionais livres no mesmo horário.
   - `buscar_alternativas_mesma_profissional(...)` — alternativa (b): próximos horários livres reais da mesma profissional, pulando ocupações, almoço, folgas e domingo.

4. **Dependências e documentação**
   - Criado `requirements.txt` (`pydantic>=2.0,<3.0`, `PyYAML>=6.0,<7.0`).
   - Atualizado `README.md` com instruções de edição do `salao.yaml` e execução dos testes.

## Testes executados

Comando: `python -m unittest discover -s tests -v`

- **Resultado:** `Ran 21 tests in 0.066s — OK` (5 testes da Etapa 0 + 16 testes da Etapa 1).
- Cobertura da Etapa 1 (`tests/test_dominio.py`):
  - Carregamento válido do `salao.yaml` e rejeição de configurações inconsistentes (serviço inexistente, almoço fora do expediente, intervalo invertido, ID duplicado).
  - Slot ocupado oculto + respiro respeitado + cancelado não bloqueia.
  - Serviço longo (120 min) não cabe em buraco curto onde serviço curto (45 min) cabe.
  - Folga de domingo e de dia da semana bloqueiam; sábado funciona para todas.
  - Almoço bloqueia sobreposições e libera bordas exatas.
  - Antecedência mínima, janela máxima e datas passadas respeitadas.
  - Agendas independentes entre profissionais.
  - Alternativas (a) e (b) só devolvem opções reais (inclusive pulando domingo e folga).

## Pendências e próximo passo

- **Pendência paralela (Etapa 0):** disparar `python scripts/send_hello.py` assim que a conta Meta for recuperada.
- **Próxima etapa:** **Etapa 2 — Conversa + simulador local** (ver `docs/SPEC.md`, seção 6): máquina de estados por telefone persistida em SQLite, fluxo completo (serviço → profissional → dia/horário, conflito horário-ou-profissional, confirmação com código + notificação à recepcionista, cancelar/remarcar com regra de 3h, handoff) e simulador em terminal sem depender da Meta.
