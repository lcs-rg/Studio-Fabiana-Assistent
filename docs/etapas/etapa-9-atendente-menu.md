# Etapa 9 — Opção numerada de atendente no menu inicial

- **Status:** Concluída e validada com testes automatizados (suíte completa verde).
- **Data:** 22/12/2026
- **Branch / Remoto:** `main`

## O que foi entregue

1. **Opção numerada no menu inicial (`salao_bot/conversa.py`)**
   - `_prompt_servicos()` inclui como última opção numerada `Falar com uma atendente` (`numero = len(servicos) + 1`, `id = "humano"`), mantendo todos os serviços nos números `1..N`.
   - Em `_estado_escolhendo_servico()`, escolher `len(servicos) + 1` executa `_executar_handoff(...)` com `motivo="pediu_atendente_menu"`.
   - Comandos de texto (`humano` / `atendente`) continuam funcionando normalmente em qualquer estado.

2. **Painel do dia (`salao_bot/painel.py`)**
   - Adicionado rótulo legível para `pediu_atendente_menu` em `_MOTIVOS_HANDOFF_LEGIVEIS`.

3. **Testes (`tests/test_conversa.py`)**
   - Menu inicial exibe `Falar com uma atendente` no número `len(servicos) + 1` (`7` no catálogo de 6 serviços) e mantém os serviços em `1..6`.
   - Escolher o número `7` gera handoff registrado no SQLite com `motivo="pediu_atendente_menu"`.
