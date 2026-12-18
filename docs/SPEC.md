# Bot de agendamento do salão — SPEC única

> Este é o único documento que o agente de código precisa ler. Fica em
> `docs/SPEC.md` na raiz do repositório. Os prompts do Lucas serão curtos
> ("leia docs/SPEC.md e execute a Etapa X"); todo o contexto está aqui.
> Não pedir contexto fora daqui, não inventar o que está marcado como hipótese.

## 0. Motivo, propósito e restrições

**Por que este projeto existe.** A mãe do Lucas tem um salão de beleza com
20+ profissionais, cada uma com agenda própria. Hoje, marcar horário significa
trocar mensagens no WhatsApp no meio do atendimento: a cliente pergunta, alguém
precisa parar, conferir a agenda da profissional certa, responder, negociar
alternativa se o horário estiver ocupado e anotar — para cada cliente, o dia
inteiro, com sábado (dia forte) no pico. Esse vai-e-vem é o gargalo: consome o
tempo de quem deveria estar atendendo e de quem está no caixa, e é onde nasce
o erro clássico de dupla marcação.

**O que a aplicação faz.** Um bot no WhatsApp (Cloud API oficial da Meta) que
conduz a cliente por serviço → profissional → horário, verifica disponibilidade
real num motor determinístico, resolve conflito perguntando se ela prioriza o
horário ou a profissional, confirma sozinho e **notifica a recepcionista do
caixa a cada agendamento**. A dona e a recepção veem o dia num painel simples.
Fora do fluxo, o bot responde o básico e, se a cliente insistir, chama uma
pessoa (handoff) em vez de improvisar.

**Para quem.** Cliente do salão (marca sem esperar resposta humana), recepcionista
(recebe cada agendamento e reconcilia com a agenda física), profissionais
(agenda respeitada: folgas, almoço, duração de cada serviço) e a dona (visão do
dia sem depender de conversa solta).

**O que é sucesso.** No Natal: demonstrar a conversa agendando (incluindo um
conflito resolvido) e o painel mostrando o agendamento — um recorte honesto
(3 profissionais, 6 serviços genéricos, número de teste), apresentado como
recorte. Depois: validar catálogo e regras com a dona, decidir o número de
produção e colocar para rodar de verdade, com o painel como fonte única da
agenda. Nunca afirmar produção enquanto estiver em número de teste.

**O que não é.** Não é chatbot genérico de atendimento, não substitui a
recepcionista (ela é notificada, não removida), não cobra pagamento no MVP e
não usa automação não-oficial sobre o número da dona (risco de banimento).

- Projeto real para o salão da mãe do Lucas, pensado para produção, e é um
  **presente de Natal surpresa**: ninguém do salão será consultado nesta fase.
  Não contatar, notificar ou cadastrar nenhuma pessoa real.
- Prioridade do Lucas até 21/12/2026: entrevista final da Blip (21/12, 10h).
  Este projeto tem timebox de ~6h entre 18 e 20/12, parada domingo 18h.
- Lucas constrói no Antigravity (web/Remote Agents durante viagem de ônibus
  para o Piauí em 18/12). Muse revisa e testa.
- **Nunca inventar dados do salão.** Toda informação abaixo tem um selo:
  - `[CONFIRMADO]` — dito pelo Lucas em 17/12/2026.
  - `[HIPÓTESE]` — padrão assumido, configurável, a validar com a dona depois.
  - `[GENÉRICO]` — valor típico de mercado, só para o sistema funcionar e a
    demo parecer real; **não é dado do salão** e deve estar rotulado como
    editável onde aparecer.
  - `[INSTAGRAM]` — inferido do Instagram do salão (~50 mil seguidores)
    quando a análise for feita; tratar como pista, não como fato operacional.
- Segredos só por variáveis de ambiente. Nunca pedir, aceitar ou gravar token,
  senha ou API key em prompt, código, log ou commit. `.env.example` sem valores.
- Canal: WhatsApp Cloud API oficial da Meta, **número de teste** no
  desenvolvimento (destinatários verificados). **Nunca registrar número
  pessoal do Lucas ou da mãe na API** (tiraria o número do app).

## 1. Operação do salão

- `[CONFIRMADO]` 20+ profissionais, cada uma com **agenda própria e
  independente** (manicure 14h e cabeleireira 12h não interferem entre si).
- `[CONFIRMADO]` Duração depende do serviço **e do estilo** (um estilo de
  cabelo demora mais que outro). O catálogo real exige levantamento com a
  dona depois do Natal; até lá, durações são `[GENÉRICO]` e editáveis.
- `[CONFIRMADO]` Folga: **2 dias/semana por profissional** — domingo + um dia
  da semana. Sábado quase nunca é folga (dia forte).
- `[HIPÓTESE]` Almoço de 1h por profissional, horário configurável por pessoa.
- `[HIPÓTESE]` Expediente padrão para demo: seg–sáb 9h–19h, domingo fechado.
  Configurável por dia da semana no `salao.yaml`.
- `[A VALIDAR]` Onde a agenda oficial vive hoje (caderno/sistema/WhatsApp) e
  quem reconcilia marcações feitas por fora. Risco nº 1 de dupla reserva em
  produção; o painel precisa virar a fonte única, com a recepcionista lançando
  o que for marcado por telefone/presencial.
- `[CONFIRMADO]` Existe uma **recepcionista no caixa**, peça central da operação.

## 2. Catálogo genérico inicial `[GENÉRICO]`

Serviços típicos de salão, com duração estimada de mercado, só para o MVP e a
demo. **Preço: não mostrar** até a dona validar (`preco: null` = bot não fala
de preço; se um dia houver, usar "a partir de"). Tudo editável no `salao.yaml`
sem tocar em código. Quando o Instagram for analisado, ajustar nomes de
serviços/estilos para os que o salão realmente divulga `[INSTAGRAM]`, mantendo
durações como estimativa.

MVP (6 serviços):

| Serviço | Duração `[GENÉRICO]` | Observação |
|---|---|---|
| Corte feminino | 60 min | varia com estilo/comprimento |
| Escova | 45 min | |
| Coloração | 120 min | química: ver regra abaixo |
| Manicure | 45 min | |
| Pedicure | 45 min | |
| Design de sobrancelha | 30 min | |

Fora do MVP, já previstos no modelo de dados: mechas/luzes (180 min),
progressiva/alinhamento (150 min), hidratação/tratamento (60 min),
maquiagem (60 min), combos como soma de durações `[HIPÓTESE]`.

Regras ligadas ao catálogo:

- `[HIPÓTESE]` Agenda serial: sem sobreposição (tempo de espera de química
  atendendo outra cliente não é modelado no MVP).
- `[HIPÓTESE]` Serviços químicos podem exigir avaliação/teste antes; o modelo
  de dados deve ter flag `requer_avaliacao` por serviço. No MVP, se a flag
  estiver ligada, o bot não confirma sozinho: faz handoff para humano.
  Padrão inicial: flag desligada nos 6 serviços do MVP, ligada em
  mechas/progressiva quando entrarem.
- Profissionais do MVP: 3 placeholders rotulados ("Profissional A — cabelo
  (exemplo)", "Profissional B — unhas (exemplo)", "Profissional C — cabelo e
  sobrancelha (exemplo)"), cada uma com serviços que faz, folgas e almoço
  próprios `[GENÉRICO]`. Nomes reais só depois do levantamento.

## 3. Fluxo conversacional `[CONFIRMADO]`

1. Cliente escolhe **serviço → profissional → dia/horário** (botões/listas
   interativas; texto livre só como entrada alternativa).
2. Bot verifica disponibilidade real no motor. **O LLM nunca inventa horário.**
3. Sem disponibilidade no horário pedido, o bot pergunta se a cliente prioriza
   o **HORÁRIO** ou a **PROFISSIONAL**:
   - horário → outras profissionais livres naquele horário que fazem o serviço;
   - profissional → próximos horários livres dela.
   Só oferecer opções reais devolvidas pelo motor.
4. **Bot confirma sozinho** (sem aprovação manual), com resumo e código curto.
5. **Recepcionista do caixa é notificada a cada agendamento** — exatamente
   uma notificação por agendamento confirmado.
6. Cancelar/remarcar pela conversa: cancelamento até **3h antes**
   `[HIPÓTESE — padrão a confirmar]`; depois disso, recusar com educação e
   oferecer humano. Cancelar libera o slot; remarcar que falhar no meio não
   perde o original.
7. Fora do fluxo: responder só o básico a partir da configuração (expediente,
   serviços/durações) e voltar ao agendamento, sem fugir do propósito. Se a
   cliente insistir, pedir humano ou o bot não entender 2x: **handoff para a
   dona**, com pedido marcado no painel.
8. Antecedência mínima `[HIPÓTESE: 2h]` e janela máxima `[HIPÓTESE: 30 dias]`,
   respiro entre clientes `[HIPÓTESE: 10 min]` — tudo configurável.

## 4. Arquitetura (determinística onde importa)

**O LLM entende, o código decide.** Stack: Python + FastAPI + SQLite.

1. **Configuração única** `salao.yaml`: profissionais (serviços, folgas,
   almoço), serviços (duração, preço opcional, `requer_avaliacao`), expediente
   por dia, regras (cancelamento, antecedência, janela, respiro). Validada por
   Pydantic com erro claro se inconsistente.
2. **Motor de disponibilidade** puro e testável, por profissional:
   expediente − folgas − almoço − agendamentos − duração − respiro, respeitando
   antecedência/janela. Responde também as duas buscas de alternativa
   (mesmo horário/outras profissionais; mesma profissional/outros horários).
3. **Máquina de estados** por telefone, persistida, com expiração de sessão:
   `início → serviço → profissional → dia/horário → [conflito →
   horário-ou-profissional → alternativas] → confirmação → agendado`, com
   `cancelar`, `remarcar` e `humano` de qualquer estado. Botões/listas primeiro;
   LLM, se usado, só extrai `{intenção, serviço, profissional, data, hora}` de
   texto livre para schema validado. No MVP, preferir sem LLM.
4. **Reserva com trava**: transação que revalida o slot antes de gravar; duas
   clientes no mesmo horário = uma ganha, a outra recebe alternativas.
5. **Webhook idempotente** por `message_id`, com validação de assinatura
   (`X-Hub-Signature-256`). Reprocessar não duplica agendamento nem notificação.
6. **Notificação à recepcionista** atrás de interface própria
   (`NotificadorRecepcao`): log/painel no MVP, WhatsApp depois (número por
   variável de ambiente; fora da janela de 24h exige template utility aprovado).
7. **Painel do dia**: página única, agenda por profissional, cancelar pelo
   salão, pedidos de handoff em destaque; token no link (variável de ambiente),
   legível no celular, texto grande e poucos botões — dona e recepcionista
   usam sem ajuda. É a peça que se mostra no Natal junto com a conversa.
8. **Simulador local/offline** que roda o fluxo inteiro sem a Meta (essencial
   na viagem e como plano B da demo).
9. **Fallback honesto**: nunca inventar horário, preço ou serviço fora do
   `salao.yaml`.

## 5. Canal e produção (decidir depois do Natal)

- Desenvolvimento: número de teste da Meta, sem pagamento, só destinatários
  verificados (Lucas e, na entrega, a mãe). Template `hello_world` abre a
  janela de 24h.
- Troca de número = trocar `phone_number_id`/token em variáveis de ambiente;
  código não muda. Templates, nome de exibição e qualidade são por
  número/conta e precisam de aprovação da Meta.
- Rotas de produção: (1) **número dedicado novo só do bot (recomendada)** —
  mãe mantém o dela; (2) coexistência no número atual dela com WhatsApp
  Business app, só via provedor parceiro/Embedded Signup; (3) migração direta
  — evitar (tira o número do app).
- Custo: 1.000 respostas de serviço grátis/mês desde out/2026; template
  utility no Brasil ~US$ 0,0068/mensagem. Conversa curta e estruturada =
  custo por atendimento baixo.

## 6. Etapas de construção

Executar uma etapa por prompt, na ordem, rodando os testes ao fim de cada uma
e relatando o resultado antes de encerrar. Não adiantar etapa futura.

**Registro contínuo por etapa/commit (alternância CLI ↔ mobile):** ao iniciar
uma etapa, verificar os registros em `docs/etapas/` para saber o estado exato
do projeto. Ao concluir cada etapa (ou commit relevante), criar/atualizar um
arquivo `.md` em `docs/etapas/` (ex.: `docs/etapas/etapa-0-canal.md`,
`docs/etapas/etapa-1-dominio.md`) com o resumo do que mudou, testes rodados,
pendências e próximo passo, e subir no repositório remoto.

- **Etapa 0 — Canal.** Script mínimo que envia `hello_world` ao destinatário
  verificado usando só variáveis de ambiente (`WHATSAPP_TOKEN`,
  `WHATSAPP_PHONE_NUMBER_ID`, `TEST_RECIPIENT`), `.env.example`, `.gitignore`
  e README com o passo a passo manual no painel da Meta. Sem webhook/bot ainda.
  Se o `hello_world` não chegar, parar e resolver o canal primeiro.
- **Etapa 1 — Domínio.** `salao.yaml` com o catálogo genérico da seção 2,
  modelos Pydantic e motor de disponibilidade com as duas buscas de
  alternativa. Testes: slot ocupado oculto; serviço longo não cabe em buraco
  curto; folgas (domingo e dia de semana) e almoço bloqueiam; sábado funciona;
  antecedência/janela respeitadas; alternativas só reais.
- **Etapa 2 — Conversa + simulador.** Fluxo da seção 3 completo no simulador
  local (opções numeradas), incluindo pergunta horário-ou-profissional,
  notificação à recepcionista exibida/registrada, cancelar/remarcar e handoff.
  Testes de cada caminho, incluindo cancelamento dentro/fora das 3h,
  remarcação segura, handoff por insistência e sessão expirada.
- **Etapa 3 — Trava, idempotência e painel.** Reserva transacional com teste
  de concorrência, deduplicação por `message_id` com teste, painel do dia da
  seção 4.7 e interface `NotificadorRecepcao`.
- **Etapa 4 — WhatsApp.** Webhook (verificação + assinatura + deduplicação),
  mensagens interativas (botões/listas; horário-ou-profissional = 2 botões),
  notificação à recepcionista via WhatsApp para número de variável de
  ambiente. Simulador continua funcionando sem a Meta. README de operação e
  do que falta para produção.
- **Etapa 5 — Demo de Natal.** Seed de um dia demonstrável (conflito
  proposital incluído), `DEMO.md` em 3 cenas — agendamento direto; conflito →
  horário-ou-profissional → agendamento; painel + notificação — com plano B
  (simulador/vídeo). Suíte completa verde. README honesto: o que é recorte,
  o que é `[GENÉRICO]`/`[HIPÓTESE]` e o que falta validar com a dona.
- **Etapa 6 — Servidor único pronto para deploy.** Processo FastAPI único
  servindo webhook (`/webhook`), painel do dia (`/painel` protegido por
  `PANEL_TOKEN`) e healthcheck (`/healthz`), com `scripts/rodar_servidor.py`,
  `Dockerfile` enxuto (usuário não-root, volume `/data` para SQLite) e guia de
  deploy HTTPS.
- **Etapa 7 — Espelho no Google Calendar (somente leitura para humanos).**
  O SQLite continua sendo a **única fonte da verdade** e quem decide
  disponibilidade; o Google Calendar é apenas vitrine (confirmar cria evento no
  calendário da profissional, cancelar remove, remarcar atualiza). Interface
  `EspelhoAgenda` atrás de cliente mockável, credencial Service Account só por
  variável de ambiente (`GOOGLE_SERVICE_ACCOUNT_JSON` ou
  `GOOGLE_APPLICATION_CREDENTIALS`), `google_calendar_id` opcional por
  profissional no `salao.yaml` e fila/outbox no SQLite para retry sem bloquear
  a confirmação. Sem credencial configurada, espelho desligado e bot funciona
  igual.

## 7. Testes mínimos (não é brinquedo)

Slot ocupado oculto · serviço longo em buraco curto · folga/almoço bloqueiam ·
sábado funciona · conflito nos dois sentidos só com opções reais · dupla
confirmação simultânea: uma vence · webhook duplicado não duplica nada ·
cancelar libera slot e respeita as 3h · remarcar seguro · handoff nunca vira
horário inventado · sessão expirada limpa · notificação exatamente 1x.

## 8. Depois do Natal (levantamento com a dona)

Catálogo real (serviços, durações por estilo, quem faz o quê, preços) ·
expediente e almoço reais · onde a agenda vive e quem reconcilia ·
antecedência/janela · cancelamento e no-show · serviços que o bot nunca marca
sozinho · recepcionista quer aviso no WhatsApp dela? · número dela é Business
ou pessoal (decide a rota de produção) · nome de exibição e templates.
