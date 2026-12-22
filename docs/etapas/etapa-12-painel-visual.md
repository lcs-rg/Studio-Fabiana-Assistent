# Etapa 12 — Reformulação visual do painel web (Team Dashboard light/dark)

- **Status:** Concluída e validada com testes automatizados (suíte completa verde, zero frameworks/CDN externos).
- **Data:** 22/12/2026
- **Branch / Remoto:** `main`

## O que foi entregue

1. **Sistema visual unificado (`salao_bot/ui_tema.py`)**
   - **Rail lateral estreita só de ícones** (`Agenda`, `Equipe`, alternância de tema e `Login/Sair`) em telas largas, com destaque azul `#4468FB`; no celular (`<= 860px`) transforma-se em barra superior compacta.
   - **Tema claro e escuro:**
     - Claro: fundo `#F5F7FA`, cards brancos arredondados (`border-radius: 20px`), texto `#111418`, meta `#667085`.
     - Escuro: fundo `#0E1015`, cards carvão `#171A21`, mesmo azul de destaque `#4468FB`.
     - Alternância persistida em `localStorage` (`studio_panel_theme`) e detecção automática de `prefers-color-scheme` na primeira visita.
   - **Acessibilidade e ergonomia:** tipografia sans limpa, eyebrows em caixa-alta espaçada (`HOJE`, `EQUIPE`, `PRECISA DE ATENÇÃO`, `AVISOS`), pílulas de status/duração, foco visível (`:focus-visible`), alvos de toque `>= 44px` e respeito a `prefers-reduced-motion`.

2. **Agenda do dia, handoffs e equipe (`salao_bot/painel.py`, `salao_bot/painel_google.py`)**
   - Alternância segmentada **Ontem / Hoje / Amanhã** (com botão ativo em azul sólido `#4468FB`) + setas de navegação para qualquer data.
   - **Stats do dia** no topo: marcações confirmadas, atendimento humano pendente e avisos à recepção.
   - Por profissional: **avatar de iniciais** com cor pastel determinística derivada do `prof_id` (`roxo`, `verde`, `amarelo`, `rosa`, `azul`), meta de serviços/folga/almoço, **anel circular SVG de ocupação do dia** (`minutos ocupados / expediente útil`) e timeline com horário em destaque, serviço, cliente mascarada (`•••• XXXX`), código e botão cancelar.
   - **Handoffs** como card de notificações com **badge numérico** e ponto de não resolvido (`dot-unread`).
   - Mesmo sistema visual aplicado às páginas de **login**, **equipe/profissionais** e **convite**, sem alterar rotas, formulários nem autenticação.

3. **Testes (`tests/test_etapa12_visual.py`)**
   - Presença dos elementos-chave (rail, alternância de tema + `localStorage` + `prefers-color-scheme` + `prefers-reduced-motion`, segmentado Ontem/Hoje/Amanhã, card de handoffs com badge e ponto, avatar determinístico por profissional, anel SVG de ocupação e cliente mascarada) + consistência visual em `/login`.
