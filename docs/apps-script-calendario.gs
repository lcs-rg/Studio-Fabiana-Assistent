/**
 * Webhook Google Apps Script — Espelho imediato de agendamentos (Etapa 17)
 * Studio Fabiana Rocha
 *
 * Como usar:
 * 1. Abra https://script.google.com na sua conta Google e crie um novo projeto.
 * 2. Cole todo este código no arquivo Código.gs e salve.
 * 3. Em Configurações do projeto -> Propriedades do script, adicione:
 *      Chave: WEBHOOK_SECRET
 *      Valor: <um segredo forte criado por você; use o MESMO valor em
 *              CALENDAR_WEBHOOK_SECRET no Render>
 * 4. Clique em Implantar -> Nova implantação -> App da Web:
 *      - Executar como: Eu (sua conta)
 *      - Quem pode acessar: Qualquer pessoa
 * 5. Autorize o acesso ao Google Agenda quando o Google pedir.
 * 6. Copie a URL do App da Web gerada (termina em /exec) e cole em
 *    CALENDAR_WEBHOOK_URL no Render.
 */

function doPost(e) {
  try {
    var props = PropertiesService.getScriptProperties();
    var segredoEsperado = (props.getProperty('WEBHOOK_SECRET') || '').trim();
    if (!segredoEsperado) {
      return responderJson_({ ok: false, erro: 'WEBHOOK_SECRET nao configurado nas propriedades do script.' });
    }

    var corpoBruto = (e && e.postData && e.postData.contents) ? e.postData.contents : '{}';
    var payload = JSON.parse(corpoBruto);

    // Google Apps Script Web Apps não expõem headers customizados em `e`;
    // por isso validamos `payload.secret` (enviado junto com o header X-Webhook-Secret).
    var segredoRecebido = '';
    if (e && e.headers) {
      segredoRecebido = e.headers['X-Webhook-Secret'] || e.headers['x-webhook-secret'] || '';
    }
    if (!segredoRecebido && payload && payload.secret) {
      segredoRecebido = String(payload.secret);
    }

    if (segredoRecebido !== segredoEsperado) {
      return responderJson_({ ok: false, erro: 'Nao autorizado.' });
    }

    var acao = String(payload.acao || '').toLowerCase();
    var codigo = String(payload.codigo || '').trim();
    if (!codigo) {
      return responderJson_({ ok: false, erro: 'Campo codigo obrigatorio.' });
    }

    var cal = CalendarApp.getDefaultCalendar();

    if (acao === 'criar') {
      var inicio = new Date(payload.inicio_iso);
      var fim = new Date(payload.fim_iso);
      var desc = montarDescricao_(payload.descricao, codigo);
      var evento = cal.createEvent(String(payload.titulo || 'Agendamento'), inicio, fim, {
        description: desc
      });
      return responderJson_({ ok: true, acao: 'criar', event_id: evento.getId() });
    }

    if (acao === 'remover') {
      var removidos = removerEventosPorCodigo_(cal, codigo, payload.inicio_iso);
      return responderJson_({ ok: true, acao: 'remover', removidos: removidos });
    }

    if (acao === 'atualizar') {
      removerEventosPorCodigo_(cal, codigo, payload.inicio_iso);
      var novoCodigo = String(payload.novo_codigo || codigo).trim();
      var novoInicio = new Date(payload.inicio_iso);
      var novoFim = new Date(payload.fim_iso);
      var novaDesc = montarDescricao_(payload.descricao, novoCodigo);
      var novoEvento = cal.createEvent(String(payload.titulo || 'Agendamento'), novoInicio, novoFim, {
        description: novaDesc
      });
      return responderJson_({ ok: true, acao: 'atualizar', event_id: novoEvento.getId() });
    }

    return responderJson_({ ok: false, erro: 'Acao invalida: ' + acao });
  } catch (err) {
    return responderJson_({ ok: false, erro: String(err) });
  }
}

/** Garante que o código do agendamento esteja presente na descrição para buscas futuras. */
function montarDescricao_(descricaoBase, codigo) {
  var texto = String(descricaoBase || '').trim();
  if (texto.indexOf(codigo) === -1) {
    texto = texto ? (texto + '\nCodigo: ' + codigo) : ('Codigo: ' + codigo);
  }
  return texto;
}

/** Localiza e remove eventos cuja descrição contenha o código numa janela ampla. */
function removerEventosPorCodigo_(cal, codigo, inicioIsoOpcional) {
  var ref = inicioIsoOpcional ? new Date(inicioIsoOpcional) : new Date();
  if (isNaN(ref.getTime())) {
    ref = new Date();
  }
  var janelaInicio = new Date(ref.getTime() - 60 * 24 * 60 * 60 * 1000); // -60 dias
  var janelaFim = new Date(ref.getTime() + 180 * 24 * 60 * 60 * 1000);   // +180 dias

  var eventos = cal.getEvents(janelaInicio, janelaFim);
  var removidos = 0;
  for (var i = 0; i < eventos.length; i++) {
    var ev = eventos[i];
    var desc = ev.getDescription() || '';
    var titulo = ev.getTitle() || '';
    if (desc.indexOf(codigo) !== -1 || titulo.indexOf(codigo) !== -1) {
      ev.deleteEvent();
      removidos++;
    }
  }
  return removidos;
}

/** Responde sempre em JSON válido. */
function responderJson_(obj) {
  return ContentService
    .createTextOutput(JSON.stringify(obj))
    .setMimeType(ContentService.MimeType.JSON);
}
