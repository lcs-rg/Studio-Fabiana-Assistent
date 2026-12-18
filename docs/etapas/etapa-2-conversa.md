# Etapa 2 — Fluxo conversacional determinístico e simulador local

- **Status:** Concluída e validada com testes automatizados (33/33 verdes) e conversa simulada completa.
- **Data:** 18/12/2026
- **Branch / Remoto:** `main` (`https://github.com/lcs-rg/Studio-Fabiana-Assistent.git`)
- **Contexto:** 100% determinística, offline, sem Meta e sem LLM, respeitando o fuso horário IANA explícito em `salao.yaml` (`America/Sao_Paulo`).

## O que foi entregue

1. **Persistência SQLite (`salao_bot/repositorio.py`)**
   - `RepositorioSQLite` com tabelas `sessoes`, `agendamentos`, `notificacoes_recepcao` (`UNIQUE(agendamento_id)`) e `handoffs`.
   - Sessões por telefone com expiração configurável (padrão 30 min) reiniciando limpas quando expiradas.
   - Criação atômica de agendamento confirmado com código curto único + exatamente 1 notificação à recepcionista.
   - Cancelamento que libera imediatamente o slot na agenda e remarcação atômica que só cancela o agendamento original quando o novo é gravado.

2. **Máquina de estados e fluxo conversacional (`salao_bot/conversa.py`)**
   - `MotorConversa`, `OpcaoResposta`, `RespostaBot` e `agora_no_fuso_salao(config)` (usando `ZoneInfo(config.salao.fuso_horario)`).
   - Fluxo determinístico com opções numeradas: `serviço → profissional → dia → horário → confirmação`, consultando exclusivamente o motor de disponibilidade (`salao_bot/disponibilidade.py`) e nunca exibindo preço quando `preco: null`.
   - Conflito de horário pergunta explicitamente se a cliente prioriza **HORÁRIO** (outras profissionais livres) ou **PROFISSIONAL** (próximos horários livres dela), oferecendo apenas alternativas reais do motor.
   - Comandos globais acessíveis de qualquer estado: `cancelar`, `remarcar`, `humano` e `menu`.
   - Cancelamento respeitando `cancelamento_limite_horas` (3h no `salao.yaml`): dentro do prazo cancela e libera o slot; fora do prazo recusa com educação e oferece handoff.
   - Fora do fluxo responde apenas o básico da configuração (expediente, serviços/durações) e retorna ao fluxo; insistência (2x fora do fluxo), não-entendimento 2x, comando `humano` ou serviço com `requer_avaliacao: true` registram pedido de handoff pendente.

3. **Simulador local em terminal (`scripts/simulador.py`)**
   - Modo interativo (`python scripts/simulador.py`) com comandos auxiliares (`/agenda`, `/notificacoes`, `/handoffs`, `/sair`) e persistência local em `simulador_local.db` (ignorado no `.gitignore`).
   - Modo demonstrativo (`python scripts/simulador.py --demo`) executando uma conversa simulada completa (agendamento direto + conflito resolvido priorizando horário) com exibição das notificações à recepcionista.

4. **Exportações e documentação**
   - Atualizados `salao_bot/__init__.py` e `README.md` com instruções de uso do simulador local.

## Testes executados

- **Suíte completa:** `python3 -m unittest discover -s tests -v`
  - **Resultado:** `Ran 33 tests in 0.357s — OK` (5 testes Etapa 0 + 16 testes Etapa 1 + 12 testes Etapa 2 em `tests/test_conversa.py`).
  - Cobertura da Etapa 2: caminho feliz com notificação exatamente 1x e sem preço; conflito priorizando horário; conflito priorizando profissional (pulando almoço e respeitando respiro); cancelamento dentro e fora das 3h; remarcação segura (abortada no meio, conflito antes de confirmar e concluída); fora do fluxo + handoff por insistência; handoff por não-entendimento 2x; handoff direto por comando `humano`; serviço com `requer_avaliacao=True`; sessão expirada recomeçando limpa; fuso horário IANA.
- **Conversa simulada completa:** `python3 scripts/simulador.py --demo`
  - **Resultado:** 2 agendamentos confirmados (Cliente 1 com Profissional A em 19/12 às 10:00; Cliente 2 em conflito priorizando horário e agendada com Profissional C em 19/12 às 10:00), 2 notificações registradas para a recepcionista e 0 handoffs pendentes.

## Pendências e próximo passo

- **Pendência manual paralela (Etapa 0):** recuperar acesso à conta Meta e validar o envio real do `hello_world` (`python scripts/send_hello.py`) apenas para o número verificado do Lucas (nunca cadastrar a mãe ou equipe do salão antes da entrega surpresa).
- **Observação sobre `AGENTS.md`:** o arquivo `AGENTS.md` não existe no repositório (apenas `README.md`, `docs/SPEC.md` e `docs/prompts-antigravity.md`); mantido como pendência opcional caso o Lucas deseje criá-lo depois.
- **Próxima etapa:** **Etapa 3 — Trava, idempotência e painel** (ver `docs/SPEC.md`, seção 6): reserva transacional com teste de concorrência, deduplicação por `message_id`, interface `NotificadorRecepcao` e painel web do dia (FastAPI + HTML simples legível no celular).
