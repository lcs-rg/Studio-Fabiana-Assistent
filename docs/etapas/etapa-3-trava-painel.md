# Etapa 3 — Trava de reserva, idempotência, notificador e painel do dia

- **Status:** Concluída e validada com testes automatizados (38/38 verdes) e teste visual no navegador interno (agenda por profissional, handoff em destaque e cancelamento pelo salão liberando slot).
- **Data:** 18/12/2026
- **Branch / Remoto:** `main` (commit local pronto; push bloqueado com HTTP 403 neste chat fora de projeto com repo anexado — backup exportável gerado fora do repositório).

## O que foi entregue

1. **Correções de alinhamento com a SPEC**
   - Fuso horário padrão alterado para **`America/Fortaleza`** em `salao.yaml`, `salao_bot/config.py`, `README.md` e validado em teste automatizado.
   - Criado `AGENTS.md` curto na raiz apontando para `docs/SPEC.md` e repetindo as restrições inegociáveis.
   - Removido `docs/prompts-antigravity.md` (redundante).

2. **Trava transacional de reserva e idempotência (`salao_bot/repositorio.py`, `salao_bot/conversa.py`)**
   - `RepositorioSQLite` com `BEGIN IMMEDIATE`, `WAL` (em banco em arquivo), `busy_timeout`, `RLock` e método `reservar_com_trava(...)` que revalida o slot dentro da trava de escrita antes de gravar (lançando `ConflitoReservaError` em conflito simultâneo, sem perder o agendamento original em remarcações).
   - Tabela `mensagens_processadas` e deduplicação por `message_id` em `MotorConversa.processar_mensagem(..., message_id=...)`: reentrega do mesmo `message_id` retorna `duplicada=True` sem duplicar agendamento nem notificação.
   - Coluna `cancelado_por` (`cliente`, `salao`, `remarcacao`) com migração automática compatível com bancos da Etapa 2.

3. **Interface `NotificadorRecepcao` (`salao_bot/notificacao.py`)**
   - Contrato abstrato `NotificadorRecepcao` + implementação do MVP `NotificadorLogPainel`, desacoplando a notificação em log/painel da futura implementação WhatsApp (Etapa 4).

4. **Painel web do dia (`salao_bot/painel.py`, `scripts/rodar_painel.py`)**
   - Aplicação FastAPI de página única em HTML/CSS simples, mobile-friendly (texto grande, poucos botões, sem jargão, dados fictícios rotulados).
   - Protegido por token no link via variável de ambiente `PANEL_TOKEN` (`hmac.compare_digest`, rejeita ausente/inválido com HTTP 401 e rejeita placeholders). Atualizado `.env.example` com `PANEL_TOKEN` fictício.
   - Funcionalidades: navegação dia anterior / hoje / próximo dia, agenda agrupada por profissional (horário, serviço, cliente, código, almoço/folga), botão **Cancelar pelo salão** (libera o slot imediatamente), pedidos de **handoff pendentes em destaque** com botão para marcar como atendido e lista de últimos avisos à recepção.

## Testes executados

- **Suíte completa:** `python3 -m unittest discover -s tests -v`
  - **Resultado:** `Ran 38 tests in 0.681s — OK` (5 Etapa 0 + 16 Etapa 1 + 12 Etapa 2 + 5 Etapa 3 em `tests/test_etapa3.py`).
  - Inclui teste de concorrência real com 2 threads + `threading.Barrier` em SQLite em disco (`1` vence, `1` recebe alternativas reais), teste de idempotência por `message_id`, teste de fuso `America/Fortaleza`, validação de `PANEL_TOKEN` e testes HTTP do painel.
- **Teste no navegador interno:** servidor local em `http://127.0.0.1:8765/painel?token=<disposable>&data=2026-12-19` aberto no navegador embutido, verificando `Fuso: America/Fortaleza`, agenda agrupada por profissional, handoff em destaque (`5585900000103`), avisos à recepção e clique real em **Cancelar pelo salão** no código `ANP7BQ` (contagem caiu de 2 para 1, banner de confirmação exibido e `horario_esta_livre` confirmado como `True` no SQLite).

## Pendências e próximo passo

- **Push bloqueado (403):** os commits locais das Etapas 2 e 3 (`origin/main..HEAD`) aguardam push manual a partir de ambiente com permissão ou aplicação do backup exportável gerado.
- **Pendência manual paralela (Etapa 0):** validar `hello_world` (`python scripts/send_hello.py`) apenas para o número verificado do Lucas quando a conta Meta for recuperada (nunca adicionar mãe ou equipe do salão antes da entrega surpresa).
- **Próxima etapa:** **Etapa 4 — Adapter WhatsApp Cloud API** (ver `docs/SPEC.md`, seção 6).
