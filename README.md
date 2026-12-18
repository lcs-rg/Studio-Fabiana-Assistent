# Bot de agendamento do salão

Bot de WhatsApp para agendamento em um salão de beleza com 20+ profissionais,
cada uma com agenda própria. A cliente escolhe serviço, profissional e horário;
se o horário estiver ocupado, o bot pergunta se ela prioriza o **horário** ou a
**profissional** e oferece alternativas reais. O bot confirma sozinho, notifica
a recepcionista do caixa a cada agendamento, e a dona/recepção acompanham o dia
num painel simples.

## Por quê

Marcar horário hoje é trocar mensagens no WhatsApp no meio do atendimento:
parar, conferir a agenda da profissional certa, negociar alternativa e anotar —
o dia inteiro, com pico no sábado. Esse vai-e-vem consome quem atende e quem
está no caixa, e é onde nasce a dupla marcação. O bot automatiza a conversa e
a conferência de disponibilidade, sem remover a recepcionista do processo: ela
é notificada de tudo e reconcilia com a agenda física.

## Como funciona

- **WhatsApp Cloud API oficial da Meta** (número de teste no desenvolvimento).
- **Motor de disponibilidade determinístico**: expediente, folgas (domingo +
  um dia da semana por profissional), almoço, duração do serviço e agendamentos
  existentes. O modelo de linguagem, se usado, só interpreta texto livre —
  quem decide horário livre e confirma é o código.
- **Reserva com trava** contra dupla marcação e webhook idempotente.
- **Configuração num arquivo só** (`salao.yaml`): profissionais, serviços,
  durações e regras. O catálogo inicial é genérico e editável; o real será
  validado com a dona antes de produção.
- **Painel do dia** para dona e recepção, legível no celular.

## Estado atual (recorte honesto de MVP)

Este repositório entrega o **MVP completo para a Demo de Natal** (Etapas 0 a 5
de [`docs/SPEC.md`](docs/SPEC.md)), ainda **não** em produção:

- **O que é recorte demonstrável:** 3 profissionais de exemplo, 6 serviços sem
  preço (`preco: null`), fuso `America/Fortaleza`, simulador local offline,
  painel web mobile-friendly e adapter WhatsApp Cloud API testado sem rede real.
- **O que é `[GENÉRICO]` (editável em `salao.yaml`, não é dado real do salão):**
  nomes e durações dos 6 serviços, nomes e escalas das 3 profissionais de
  exemplo (`Profissional A/B/C (exemplo)`) e clientes fictícios do seed.
- **O que é `[HIPÓTESE]` (padrão configurável, a validar com a dona):**
  expediente seg–sáb 09:00–19:00 (domingo fechado), almoço de 1h por
  profissional, respiro de 10 min, antecedência mínima de 2h, janela máxima de
  30 dias, cancelamento automático até 3h antes e agenda serial (sem
  sobreposição).
- **O que falta validar com a dona depois do Natal:** ver a lista completa na
  seção *O que falta para produção* e em [`docs/SPEC.md`](docs/SPEC.md) (seção 8).

## Documentação

- [`DEMO.md`](DEMO.md) — roteiro da Demo de Natal em 3 cenas com comandos exatos
  e Plano B (simulador offline / vídeo).
- [`docs/SPEC.md`](docs/SPEC.md) — spec completa (motivo, regras de negócio,
  arquitetura, etapas de construção e testes). É o documento principal que um
  agente de código precisa ler para trabalhar neste repositório.
- [`docs/referencias-meta-whatsapp.md`](docs/referencias-meta-whatsapp.md) —
  resumo técnico do guia oficial *Get Started* da WhatsApp Cloud API e do
  repositório de exemplo *Jasper's Market* da Meta, mapeados para a nossa stack.
- [`docs/etapas/`](docs/etapas/) — histórico por etapa/commit para facilitar a
  continuidade entre CLI e mobile.

## Etapa 0 — Teste de viabilidade do canal (WhatsApp Cloud API)

Antes de construir o motor, webhook ou bot, validamos o envio real de uma
mensagem pelo **número de teste da Meta** (destinatários verificados).
**Nunca registre número pessoal na API** — isso remove o número do aplicativo
do WhatsApp.

### 1. Passo a passo manual no painel Meta for Developers

1. Acesse [developers.facebook.com](https://developers.facebook.com/) e clique
   em **Meus Aplicativos → Criar aplicativo**.
2. Escolha o caso de uso **Outro** (ou diretamente **WhatsApp** / **Conectar-se
   com clientes pelo WhatsApp**) e tipo **Empresa (Business)**, vinculando ou
   criando um portfólio empresarial de teste.
3. No menu lateral do app criado, abra **WhatsApp → Configuração da API**
   (*API Setup*).
4. **Número de teste:** na seção *De* (*From*), selecione o **número de
   telefone de teste** fornecido pela Meta. Logo abaixo dele aparece o
   **ID do número de telefone** (`WHATSAPP_PHONE_NUMBER_ID`).
5. **Token temporário:** no topo da mesma tela, clique em **Gerar token de
   acesso** (*Generate access token*) — esse valor é o `WHATSAPP_TOKEN` (expira
   em ~24h, suficiente para testes).
6. **Destinatários verificados:** na seção *Para* (*To*), clique em **Gerenciar
   lista de números de telefone** e adicione o seu número (formato internacional
   com DDI + DDD + número, ex.: `5511999999999`). Confirme o código recebido no
   WhatsApp. Se quiser testar com outro aparelho, adicione-o também como
   destinatário verificado.
7. **Teste rápido pelo painel (opcional):** clique em **Enviar mensagem** para
   disparar o template `hello_world` direto do painel e confirmar que chega.

### 2. Configurar variáveis de ambiente e rodar o script

Copie `.env.example` para `.env` na raiz do projeto (o `.env` está no
`.gitignore` e **nunca** deve ser commitado) e preencha:

```env
WHATSAPP_TOKEN=<token temporário copiado do painel>
WHATSAPP_PHONE_NUMBER_ID=<ID do número de teste>
TEST_RECIPIENT=<seu número verificado, ex: 5511999999999>
```

Execute o script (usa apenas a biblioteca padrão do Python 3, sem dependências
extras):

```bash
python scripts/send_hello.py
```

### 3. Confirmar entrega e janela de 24h

1. Verifique se a mensagem do template **`hello_world`** chegou no WhatsApp do
   `TEST_RECIPIENT`.
2. **Responda à mensagem** no WhatsApp (ex.: `"oi"`): a resposta do
   destinatário abre a **janela de atendimento de 24h**, permitindo mensagens
   livres de teste nas próximas etapas.
3. Se o `hello_world` não chegar, **pare aqui** e resolva o canal no painel da
   Meta antes de avançar para a Etapa 1.

### Rodar os testes da Etapa 0

```bash
python -m unittest discover -s tests -v
```

## Etapa 1 — Motor de disponibilidade e configuração (`salao.yaml`)

Toda a operação do salão (expediente, regras, serviços e profissionais) fica em
[`salao.yaml`](salao.yaml) — hoje com 3 profissionais e 6 serviços `[GENÉRICO]`
rotulados e editáveis sem tocar em código.

### Como editar `salao.yaml`

- **`regras`**: ajuste `respiro_minutos`, `antecedencia_minima_minutos`,
  `janela_maxima_dias`, `cancelamento_limite_horas` e `passo_grade_minutos`.
- **`expediente`**: intervalo `{ inicio, fim }` por dia (`seg`–`dom`), ou `null`
  para dia fechado.
- **`servicos`**: `id`, `nome`, `duracao_minutos`, `preco` (`null` oculta preço)
  e `requer_avaliacao`.
- **`profissionais`**: `id`, `nome`, lista de `servicos` (IDs válidos), `folgas`
  e intervalo `almoco` (validado contra o expediente).

### Instalar dependências e rodar todos os testes

```bash
pip install -r requirements.txt
python -m unittest discover -s tests -v
```

## Etapa 2 — Fluxo conversacional e simulador local (offline)

Máquina de estados determinística por telefone persistida em SQLite
(`salao_bot/repositorio.py` e `salao_bot/conversa.py`), sem dependência da Meta
e sem LLM. Usa o fuso horário IANA explícito de `salao.yaml` (`America/Fortaleza`).

### Rodar o simulador local em terminal

Modo interativo (persiste estado e agenda em `simulador_local.db`, ignorado pelo Git):

```bash
python scripts/simulador.py
```

Modo demonstrativo (executa uma conversa simulada completa em memória com
agendamento direto + conflito resolvido priorizando horário):

```bash
python scripts/simulador.py --demo
```

## Etapa 3 — Trava de reserva, idempotência e painel do dia

- **Reserva com trava (`BEGIN IMMEDIATE`):** revalida o slot antes de gravar;
  em confirmações simultâneas, uma vence e a outra recebe alternativas reais.
- **Idempotência por `message_id`:** reprocessar a mesma mensagem não duplica
  agendamento nem notificação à recepcionista.
- **Interface `NotificadorRecepcao`** (`salao_bot/notificacao.py`): desacopla
  notificação em log/painel (MVP) do futuro envio via WhatsApp (Etapa 4).
- **Painel web do dia** (`salao_bot/painel.py`, FastAPI + HTML simples legível
  no celular): agenda por profissional, navegação entre dias, cancelamento pelo
  salão (liberando o slot) e pedidos de handoff em destaque.

### Abrir o painel localmente

Defina `PANEL_TOKEN` no ambiente (ou no `.env`, nunca no código) e rode:

```bash
PANEL_TOKEN=seu_token_seguro python scripts/rodar_painel.py --db simulador_local.db
```

Depois abra no navegador: `http://127.0.0.1:8000/painel?token=seu_token_seguro`

## Etapa 4 — Adapter WhatsApp Cloud API

O adapter em `salao_bot/whatsapp.py` conecta a WhatsApp Cloud API oficial da Meta
ao mesmo `MotorConversa` determinístico (sem LLM decidindo disponibilidade) e ao
mesmo SQLite com trava de reserva e deduplicação por `message_id`. O simulador
local (`scripts/simulador.py`) continua funcionando 100% offline.

### O que o adapter implementa

- **`GET /webhook`**: handshake de verificação da Meta (`hub.mode=subscribe` +
  `WHATSAPP_VERIFY_TOKEN`), devolvendo `hub.challenge` (HTTP 200) ou rejeitando
  com HTTP 403.
- **`POST /webhook`**: valida obrigatoriamente `X-Hub-Signature-256` com
  `WHATSAPP_APP_SECRET` (`hmac.compare_digest`), rejeitando ausente/inválida com
  HTTP 401; ignora eventos de `statuses`; deduplica por `message_id` (`wamid`).
- **Mensagens interativas**:
  - 1 a 3 opções → **botões interativos** (`type: "button"`); na pergunta de
    conflito horário-ou-profissional, envia exatamente **2 botões**
    (`Priorizar horário` e `Mesma profissional`).
  - 4+ opções → **lista interativa** (`type: "list"`, até 10 linhas, dentro dos
    limites de caracteres da Meta).
  - Respostas de texto, `button_reply` e `list_reply` são mapeadas para o
    `MotorConversa`.
- **Notificação à recepcionista via WhatsApp**: `NotificadorWhatsApp` (atrás da
  interface `NotificadorRecepcao`) envia o aviso para o número definido em
  `RECEPTIONIST_WHATSAPP` (quando configurado), sem alterar a máquina de estados.

### Variáveis de ambiente necessárias

Veja `.env.example` (apenas nomes de variáveis, sem valores reais). Defina no
ambiente ou em `.env` local (fora do Git):

- `WHATSAPP_TOKEN` — token da WhatsApp Cloud API (nunca colar em código/log).
- `WHATSAPP_PHONE_NUMBER_ID` — ID do número de teste (ou dedicado em produção).
- `WHATSAPP_API_VERSION` — opcional, padrão `v22.0`.
- `WHATSAPP_VERIFY_TOKEN` — token escolhido para verificação `GET /webhook`.
- `WHATSAPP_APP_SECRET` — segredo do aplicativo Meta para validar `X-Hub-Signature-256`.
- `RECEPTIONIST_WHATSAPP` — opcional; número da recepção (no desenvolvimento,
  apenas destinatário verificado do próprio Lucas — nunca cadastrar mãe/equipe
  antes da entrega surpresa).
- `PANEL_TOKEN` — necessário apenas se quiser servir também `/painel` na mesma porta.

### Como operar localmente / com túnel HTTPS

Subir apenas o webhook:

```bash
python scripts/rodar_webhook.py --db simulador_local.db --host 127.0.0.1 --port 8000
```

Subir webhook + painel do dia na mesma porta (útil com túnel HTTPS único):

```bash
python scripts/rodar_webhook.py --db simulador_local.db --host 127.0.0.1 --port 8000 --com-painel
```

No painel **Meta for Developers → WhatsApp → Configuration**, configure:
1. **Callback URL**: `https://<seu-dominio-ou-tunel>/webhook`
2. **Verify token**: mesmo valor de `WHATSAPP_VERIFY_TOKEN`
3. Assine o campo **`messages`** nos eventos do webhook.

### O que falta para produção (pendências manuais)

Este repositório ainda está em recorte de MVP (3 profissionais e 6 serviços
`[GENÉRICO]`, regras `[HIPÓTESE]`, número de teste da Meta). Antes de colocar
em produção real no salão:

1. **Validar operação real com a dona (depois do Natal):** catálogo real de
   serviços, durações por estilo, preços (se decidir exibir, usando "a partir de"),
   profissionais reais, folgas, almoço, expediente, antecedência/janela, prazo de
   cancelamento e serviços que exigem avaliação prévia (`requer_avaliacao`).
2. **Decidir a rota do número oficial:** recomendada = **número dedicado novo só
   do bot** (mantém o WhatsApp pessoal/Business da dona intacto). **Nunca**
   registrar número pessoal na Cloud API.
3. **Conta Meta definitiva:** trocar token temporário por token permanente de
   **System User**, aprovar **nome de exibição** e configurar pagamento se
   ultrapassar a franquia gratuita.
4. **Template *utility* para notificação à recepcionista:** fora da janela de
   atendimento de 24h da recepcionista, a Meta exige template *utility* aprovado
   para entregar o aviso via WhatsApp (enquanto a janela estiver fechada, o aviso
   continua salvo no SQLite e visível no painel).
5. **Infraestrutura de produção:** hospedar o servidor FastAPI atrás de HTTPS
   estável, com backup periódico do SQLite, monitoramento de `/health` e
   rotação/gestão segura das variáveis de ambiente.
6. **Reconciliação da agenda:** adotar o painel do dia como fonte única (com a
   recepção lançando/cancelando marcações feitas por telefone ou presencialmente)
   para evitar dupla marcação.

## Etapa 5 — Demo de Natal

Roteiro completo em [`DEMO.md`](DEMO.md) (3 cenas + Plano B offline/vídeo).

### Popular um dia demonstrável com conflito proposital

```bash
python3 scripts/seed_demo.py --db demo_natal.db --data 2026-12-26 --limpar
```

### Rodar a demo automática gravando no mesmo banco que o painel lê

```bash
python3 scripts/simulador.py --demo --db demo_natal.db --data 2026-12-26 --limpar
PANEL_TOKEN=demo_natal_seguro python3 scripts/rodar_painel.py --db demo_natal.db
```

Abra: `http://127.0.0.1:8000/painel?token=demo_natal_seguro&data=2026-12-26`



