# Prompts para o Antigravity web — bot do salão (17/12/2026)

Cole um bloco por vez, na ordem. Não cole token, senha ou API key em nenhum
prompt: segredos entram só por variáveis de ambiente/.env fora do código.
Dados do salão são fictícios e rotulados até o levantamento real com a mãe.

## Etapa 0 — Viabilidade do canal (hello_world no número de teste)

Antes do código: no Meta for Developers, criar app com caso de uso WhatsApp,
adicionar seu número e o da sua mãe como destinatários verificados e enviar o
template hello_world pelo painel. Se não chegar, parar aqui e resolver o canal
antes de construir qualquer coisa. Depois, colar o prompt:

```
Crie apenas o teste de viabilidade do canal WhatsApp Cloud API oficial da Meta,
sem construir o bot ainda. Contexto: vou desenvolver com o número de teste da
Meta (destinatários verificados), nunca com número pessoal registrado na API.

Entregue:
1. Um script Python mínimo (scripts/send_hello.py) que envia o template
   hello_world para um destinatário verificado usando SOMENTE variáveis de
   ambiente: WHATSAPP_TOKEN, WHATSAPP_PHONE_NUMBER_ID e TEST_RECIPIENT.
   Nunca peça nem aceite o token colado no prompt ou no código; se faltar
   variável, o script deve falhar com mensagem clara dizendo qual falta.
2. .env.example com os nomes das variáveis e valores fictícios óbvios,
   e .gitignore cobrindo .env.
3. Um README curto com o passo a passo manual no painel da Meta: criar o app
   com caso de uso WhatsApp, onde fica o número de teste, como adicionar
   destinatários verificados, onde pegar phone_number_id e token temporário,
   e como confirmar que o hello_world chegou e que a resposta do destinatário
   abre a janela de 24h.
4. Tratamento de erro que mostre o código e a mensagem da API sem expor o token.

Não crie webhook, banco, painel nem fluxo de conversa nesta etapa. Ao terminar,
liste exatamente o que eu preciso fazer manualmente no painel e o comando para
rodar o script.
```

## Etapa 1 — Motor de disponibilidade + configuração + testes

```
Construa a base determinística de um bot de agendamento para um salão de beleza
com 20+ profissionais, cada uma com agenda própria e independente. Recorte do
MVP: 3 profissionais e 6 serviços. Stack: Python + FastAPI + SQLite, mas nesta
etapa só o domínio puro e testável, sem WhatsApp e sem painel.

Regras do negócio:
- Configuração num único arquivo salao.yaml: profissionais (nome, serviços que
  faz, folgas, almoço), serviços (nome, duração em minutos, preço opcional),
  horário de funcionamento por dia da semana e regras (respiro entre clientes,
  antecedência mínima, janela máxima de marcação, cancelamento até 3h antes).
- Folga: 2 dias/semana por profissional (domingo + um dia da semana); sábado é
  dia forte, quase nunca folga. Almoço de 1h por profissional.
- Duração depende do serviço (e futuramente do estilo): o motor usa a duração
  configurada, nunca estima.
- Dados fictícios e claramente rotulados como fictícios (nomes tipo
  "Profissional A (fictícia)"), porque o catálogo real ainda será levantado.

Entregue:
1. Modelos tipados (Pydantic) carregando e validando o salao.yaml, com erro
   claro se a configuração estiver inconsistente (ex.: profissional com serviço
   inexistente, almoço fora do expediente).
2. Motor de disponibilidade puro: dado serviço, profissional (opcional), data
   e agendamentos existentes, devolve os horários livres reais considerando
   expediente, folga, almoço, duração, respiro, antecedência mínima e janela
   máxima. Também responde as duas buscas de alternativa: (a) mesmo horário,
   outras profissionais que fazem o serviço e estão livres; (b) mesma
   profissional, próximos horários livres.
3. Testes automatizados cobrindo: slot ocupado oculto; serviço longo não cabe
   em buraco curto; folga de domingo e de dia de semana bloqueiam; sábado
   funciona; almoço bloqueia; antecedência mínima e janela máxima respeitadas;
   alternativas (a) e (b) só devolvem opções reais.
4. README curto: como editar o salao.yaml e rodar os testes.

O LLM não decide disponibilidade em nenhuma hipótese. Não invente dados reais do
salão. Rode os testes e mostre o resultado antes de encerrar.
```

## Etapa 2 — Fluxo de conversa + simulador local

```
Sobre a base da etapa anterior (motor de disponibilidade + salao.yaml), construa
o fluxo conversacional completo com um simulador local em terminal, sem WhatsApp
ainda. O simulador deve permitir conversar como cliente e ver as respostas do bot
e as notificações que seriam enviadas, para testar na viagem sem webhook público.

Fluxo desenhado:
1. Cliente escolhe serviço, depois profissional, depois dia e horário.
   Apresente opções numeradas (no WhatsApp serão botões/listas).
2. Se o horário pedido não estiver disponível, pergunte explicitamente se ela
   prioriza o HORÁRIO ou a PROFISSIONAL. Se horário: ofereça outras
   profissionais livres naquele horário. Se profissional: ofereça os próximos
   horários livres dela. Só ofereça o que o motor de disponibilidade devolver.
3. Confirmação direta pelo bot (sem aprovação manual), com resumo e código de
   confirmação curto. A cada agendamento confirmado, gere uma notificação para
   a recepcionista do caixa (no simulador, apenas exiba/registre; o envio real
   vem depois) — exatamente uma por agendamento.
4. Cancelar e remarcar pela conversa: cancelamento permitido até 3h antes
   (regra configurável no salao.yaml); depois disso, recuse com educação e
   ofereça falar com uma pessoa. Remarcar que falhar no meio não pode perder o
   agendamento original. Cancelar libera o slot.
5. Fora do fluxo: responda só o básico a partir da configuração (horário de
   funcionamento, serviços e durações) e traga de volta ao agendamento. Se a
   cliente insistir, pedir humano ou o bot não entender 2 vezes, faça handoff
   para a dona do salão: mensagem clara de que uma pessoa vai responder e
   registro do pedido como pendente para humano.
6. Máquina de estados por telefone, persistida em SQLite, com expiração de
   sessão; cancelar, remarcar e humano acessíveis de qualquer estado.

Regras inegociáveis: nunca inventar horário, preço ou serviço fora do
salao.yaml; o LLM, se usado, só extrai intenção/serviço/profissional/data de
texto livre para um schema validado — quem decide disponibilidade e confirma é
o código determinístico. Nesta etapa, prefira não usar LLM: opções numeradas e
parsing simples bastam.

Entregue testes do fluxo: caminho feliz; conflito resolvido priorizando horário;
conflito priorizando profissional; cancelamento dentro e fora do prazo de 3h;
remarcação segura; handoff por insistência e por não-entendimento; sessão
expirada recomeçando limpa; notificação à recepcionista exatamente uma vez.
Rode os testes e uma conversa simulada completa, e mostre os dois resultados.
```

## Etapa 3 — Reserva com trava, idempotência e painel do dia

```
Sobre as etapas anteriores, adicione persistência robusta e o painel do dia.

1. Reserva com trava: confirmar agendamento é uma transação que revalida o slot
   (profissional, início, duração, respiro) antes de gravar. Duas confirmações
   simultâneas no mesmo horário: uma vence, a outra recebe alternativas reais
   do motor. Teste de concorrência provando isso.
2. Idempotência: cada mensagem de entrada tem um id; processar o mesmo id duas
   vezes não duplica agendamento nem notificação à recepcionista. Teste disso.
3. Painel web de página única (FastAPI + HTML simples, legível no celular,
   sem framework pesado): agenda do dia agrupada por profissional, com serviço,
   cliente, horário e código; navegação para dia anterior/seguinte; botão de
   cancelar pelo lado do salão (libera o slot e registra o cancelamento);
   lista de pedidos aguardando humano (handoff) em destaque. Acesso por token
   no link, lido de variável de ambiente; sem login complexo no MVP.
4. A notificação à recepcionista fica atrás de uma interface própria
   (ex.: NotificadorRecepcao) com implementação de log/painel agora e espaço
   para WhatsApp depois, sem mudar o fluxo.

Critério do painel: a dona e a recepcionista usam sem ajuda — texto grande,
poucos botões, nada de jargão. Dados continuam fictícios e rotulados.
Rode todos os testes (antigos e novos) e mostre como abrir o painel localmente.
```

## Etapa 4 — Adapter WhatsApp Cloud API

```
Conecte o fluxo existente à WhatsApp Cloud API oficial da Meta, usando o número
de teste (destinatários verificados). O simulador local deve continuar
funcionando sem a Meta.

1. Webhook FastAPI: verificação do webhook (GET com verify token de variável de
   ambiente) e recebimento de mensagens (POST) com validação de assinatura
   (X-Hub-Signature-256, app secret por variável de ambiente) e deduplicação
   por message_id usando a idempotência já construída.
2. Envio de mensagens: texto e interativas (botões e listas) para serviço,
   profissional, dia e horário, respeitando os limites da API (máx. 3 botões,
   listas para o resto). A pergunta horário-ou-profissional vira 2 botões.
3. Notificação à recepcionista via WhatsApp para um número configurado por
   variável de ambiente (no teste, destinatário verificado), usando a interface
   NotificadorRecepcao existente. Documente no README que, em produção, aviso
   fora da janela de 24h exige template utility aprovado.
4. Configuração só por variáveis de ambiente: WHATSAPP_TOKEN,
   WHATSAPP_PHONE_NUMBER_ID, WHATSAPP_VERIFY_TOKEN, WHATSAPP_APP_SECRET,
   RECEPTIONIST_PHONE, PANEL_TOKEN. Atualize .env.example sem valores reais.
   Nunca peça segredo colado no prompt nem grave segredo em código ou log.
5. README de operação: como expor o webhook para teste (túnel ou deploy),
   como configurar a URL no painel da Meta, como rodar o simulador offline e
   o que falta para produção (número dedicado ou coexistência via provedor,
   nome de exibição e templates aprovados, levantamento real do catálogo).

Teste o que der sem a Meta (assinatura inválida rejeitada, webhook duplicado
ignorado, montagem das mensagens interativas) e liste o que só dá para validar
com o número de teste de verdade.
```

## Etapa 5 — Demo, revisão e parada

```
Prepare a demo e feche o MVP sem adicionar funcionalidade nova.

1. Script de seed que popula um dia demonstrável: 3 profissionais fictícias,
   alguns horários ocupados de propósito para o conflito acontecer na demo,
   folga e almoço visíveis no painel.
2. Roteiro de demo em DEMO.md, em 3 cenas: (a) agendamento direto pelo
   WhatsApp/simulador; (b) horário ocupado → bot pergunta horário ou
   profissional → cliente escolhe e agenda; (c) painel do dia mostrando o
   agendamento e a notificação à recepcionista. Inclua o plano B se o ao vivo
   falhar (simulador local e vídeo curto gravado antes).
3. Rode a suíte completa de testes e corrija só o que estiver quebrando.
4. README final honesto: o que é recorte (3 profissionais, 6 serviços, dados
   fictícios, número de teste), o que falta para produção (catálogo real com a
   dona, decisão do número, templates, onde a agenda oficial vive e quem
   reconcilia marcações feitas por fora) e os custos por mensagem da Meta.
5. Liste qualquer hipótese que você assumiu e onde ela está configurável no
   salao.yaml. Não invente dado do salão para "completar" a demo.
```
