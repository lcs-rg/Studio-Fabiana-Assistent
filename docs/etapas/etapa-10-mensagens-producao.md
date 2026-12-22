# Etapa 10 — Mensagens com cara de produção e handoff humano bem desenhado

- **Status:** Concluída e validada com testes automatizados (suíte completa verde).
- **Data:** 22/12/2026
- **Branch / Remoto:** `main`

## O que foi entregue

1. **Identidade do salão (`salao.yaml`)**
   - `salao.nome` atualizado para **`Studio Fabiana Rocha`**, mantendo todos os selos `[GENÉRICO]`/`[HIPÓTESE]`, sem preços (`preco: null`) e sem inventar endereço ou política nova.

2. **Copy de produção (`salao_bot/conversa.py`)**
   - Saudação acolhedora e transparente apresentando a assistente virtual do **Studio Fabiana Rocha** (com 1 emoji `💇‍♀️` apenas na saudação e `✨` na confirmação final).
   - Revisão de copy de todo o fluxo (serviço, profissional, dia, horário, conflito, alternativas, confirmação, cancelamento, remarcação, fora do fluxo e erros) em tom natural de salão, frases curtas, `"você"` e sem jargão técnico (ex.: inatividade agora diz *"Faz um tempinho que paramos por aqui. Vamos recomeçar?"*).
   - Confirmação final exibe resumo completo, código curto e instrução clara de cancelar/remarcar digitando `'cancelar'` ou `'remarcar'`.
   - Erro 1x pede desculpa, repete as opções e lembra da opção `'atendente'`; erro 2x transfere para humano.

3. **Handoff humano no padrão de produção (`salao_bot/conversa.py`, `salao_bot/repositorio.py`, `salao_bot/whatsapp.py`, `salao_bot/vonage_sandbox.py`)**
   - Mensagem única informando que uma atendente do **Studio Fabiana Rocha** responderá **nesta conversa**, com expectativa honesta calculada deterministicamente a partir do expediente em `salao.yaml`:
     - Dentro do expediente: *"Em horário comercial, respondemos o quanto antes."*
     - Fora do expediente: calcula o próximo horário de abertura (hoje, amanhã ou próximo dia aberto, pulando domingo fechado).
   - Após o handoff, a sessão entra em estado **`aguardando_humano`** (não expira por inatividade) e o bot fica **em silêncio**: mensagens seguintes não reiniciam o menu, não enviam resposta vazia nos adapters WhatsApp/Vonage e não duplicam handoff.
   - Somente ao digitar **`menu`** o bot retoma o fluxo avisando que a cliente voltou para a assistente virtual.
   - O handoff continua registrado no SQLite com contexto completo (`motivo`, `estado_anterior`, `ultima_mensagem` e `dados_sessao`) visível no painel do dia.

4. **Testes (`tests/test_conversa.py`)**
   - Saudação contém `Studio Fabiana Rocha`.
   - Handoff dentro do expediente, antes de abrir e sábado à noite (pulando domingo para segunda-feira às 09:00).
   - Silêncio após handoff sem duplicar registro + retomada ao digitar `menu`.
   - Confirmação traz código curto, resumo e instruções de `cancelar`/`remarcar`.
