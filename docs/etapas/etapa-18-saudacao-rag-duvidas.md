# Etapa 18 — Saudação curta com nome + tirar dúvidas via RAG sobre documentos

## Contexto

Para deixar a primeira interação mais natural (sem despejar a lista de serviços
logo de cara) e dar utilidade real de IA ao atendimento sem perder o
determinismo da agenda, esta etapa separa **saudação / tira-dúvidas (RAG sobre
documentos)** do **fluxo de agendamento determinístico**.

---

## Desenho e o que foi entregue

### 1. Saudação curta com primeiro nome e estado `aguardando_intencao`

- **Primeira mensagem de conversa nova (ou após sessão expirada):** envia uma
  única mensagem curta, **sem opções**, chamando a pessoa pelo primeiro nome do
  perfil WhatsApp quando disponível:
  - Com nome: *"Olá, Lucas! Seja bem-vindo(a) ao Studio Fabiana Rocha. Sou a
    assistente virtual do studio. Como posso te ajudar hoje? Pode me fazer uma
    pergunta ou digitar 'menu' para agendar."*
  - Sem nome: *"Olá! Seja bem-vindo(a) ao Studio Fabiana Rocha. Sou a
    assistente virtual do studio. Como posso te ajudar hoje? Pode me fazer uma
    pergunta ou digitar 'menu' para agendar."*
- **Extração de nome nos webhooks:**
  - Meta Cloud API (`salao_bot/whatsapp.py`): extrai `contacts[].profile.name`
    casado por `wa_id` e passa `nome_cliente` ao `MotorConversa`.
  - Vonage Sandbox (`salao_bot/vonage_sandbox.py`): extrai `profile.name` (ou
    `from_name`) e passa `nome_cliente` ao `MotorConversa`.
- **Estado `aguardando_intencao` (`salao_bot/conversa.py`):**
  - `menu`, `agendar`, `marcar`, `servicos` etc. → abre o menu determinístico
    atual (9 serviços + `10. Falar com uma atendente`).
  - `atendente` / `humano` → handoff humano atual.
  - `cancelar` / `remarcar` → fluxos determinísticos atuais.
  - Pergunta em texto livre → consulta o RAG local e, ao final, oferece digitar
    `menu` para agendar ou `atendente` para falar com a equipe.
  - Texto incompreensível (`???`, `12345`, ruído) → repete a orientação curta
    uma vez; na segunda seguida, mostra o menu de serviços.
  - `menu` continua funcionando de qualquer estado (inclusive retomando de
    `aguardando_humano`).

### 2. RAG local sobre documentos (`salao_bot/rag.py` + `docs/conhecimento/*.md`)

- **Base de conhecimento em Markdown (`docs/conhecimento/`):**
  - `servicos.md` — catálogo provisório `[INSTAGRAM]`/`[PROVISÓRIO]` com
    durações `[GENÉRICO]` editáveis.
  - `horarios-e-endereco.md` — expediente provisório `09:00–18:00` seg–sáb,
    domingo fechado; endereço em atualização a confirmar via atendente.
  - `agendamento-e-cancelamento.md` — regras provisórias de agendamento,
    antecedência (2h / 30 dias), cancelamento (3h) e remarcação.
  - `pagamento.md` — valores sempre confirmados pela equipe (nunca inventa
    preço) e formas de pagamento provisórias a confirmar.
- **Recuperação local sem custo e sem chave (`IndiceRAGLocal`):**
  - Índice BM25 em Python puro sobre as seções (`## `) dos `.md`, com
    normalização de acentos, remoção de stopwords PT-BR, radicalização leve e
    sinônimos de domínio.
  - Limiar mínimo de relevância (`limiar_minimo = 0.85`): abaixo dele, admite
    honestamente que não encontrou a informação e oferece `atendente` e `menu`.
  - Resposta extrativa curta e acolhedora usando **apenas** os trechos
    recuperados.
- **Ponto de extensão futuro para LLM:**
  - `IndiceRAGLocal` aceita `gerador_llm(pergunta, trechos) -> str` opcional
    (para plugar futuramente um provedor via variável de ambiente), sem exigir
    chave nem chamar API externa hoje.

### 3. Limites e guardrails inegociáveis

- O RAG **nunca** decide disponibilidade, conflito ou confirmação de reserva
  (esses continuam 100% no motor determinístico).
- Perguntas sobre **disponibilidade específica** (*"tem vaga amanhã às 14h?"*)
  acionam guardrail e orientam digitar `menu` para consultar a agenda em tempo
  real.
- Perguntas sobre **preço** nunca inventam valor e direcionam para `atendente`.
- Perguntas fora da base caem em **"não sei"** com oferta de `atendente` e
  `menu`.

### 4. Curadoria no painel e logs (`duvidas_rag`)

- Nova tabela `duvidas_rag` em `salao_bot/repositorio.py` (compatível com
  SQLite e Postgres) registrando apenas `telefone_mascarado`, `pergunta`,
  `respondida` (`True`/`False`), `fontes` e `criado_em` — **nunca** expõe o
  telefone completo.
- Novo card **"Dúvidas recebidas"** (`data-card-duvidas-rag="true"`) no painel
  web (`salao_bot/painel.py`) mostrando quais dúvidas foram respondidas e quais
  caíram em *Não soube*, para guiar a atualização dos documentos.

---

## Como atualizar os documentos de conhecimento

1. Edite os arquivos Markdown em `docs/conhecimento/` (ou adicione novos `.md`
   na mesma pasta, organizando cada tópico em seções `## Título da seção`).
2. Mantenha o texto curto, objetivo e sem preços inventados até confirmação com
   a dona.
3. Faça commit e push na `main` (o índice BM25 é recarregado automaticamente na
   subida do servidor).
4. Acompanhe o card **Dúvidas recebidas** no painel para identificar perguntas
   que caíram em *Não soube* e transformá-las em novas seções nos `.md`.

---

## Encerramento por inatividade e avaliação (1 a 5)

- **Tempo configurável em `salao.yaml`:** `regras.inatividade_encerramento_minutos`
  (padrão: `30` minutos).
- **Regras de disparo (`MotorConversa.encerrar_conversas_inativas`):**
  - Envia uma única mensagem de encerramento convidando a cliente a digitar uma
    nota de **1 a 5** e move a sessão para `aguardando_avaliacao`.
  - **Nunca** encerra conversas em `aguardando_humano` (handoff), conversas
    ativas dentro do tempo configurado nem sessões que já receberam o pedido de
    avaliação (não repete se a pessoa não responder).
  - Resposta de `1` a `5`: agradece curto e grava na tabela `avaliacoes`
    (`telefone_mascarado`, `nota`, `houve_agendamento`, `duvida_rag_respondida`,
    `criado_em`), visível no painel no card **Avaliações do atendimento** com
    média e últimas notas.
  - Nota fora de 1–5 ou qualquer outra mensagem: não registra avaliação e inicia
    uma nova conversa com a saudação curta.
- **Execução sem scheduler externo + limitação honesta:**
  - **Varredura oportunista:** executada automaticamente ao final de cada
    webhook recebido (`POST /webhook` e `POST /webhook/vonage`).
  - **Rota interna opcional:** `POST /interno/encerrar-inativas?token=<PANEL_TOKEN>`
    pode ser chamada periodicamente por qualquer cron HTTP gratuito (ex.: a cada
    5 ou 10 minutos).
  - **Limitação honesta:** sem um cron chamando `/interno/encerrar-inativas` e
    sem tráfego novo chegando ao webhook (ou se o serviço gratuito do Render
    hibernar por inatividade), a mensagem de encerramento pode atrasar até a
    próxima requisição recebida.

