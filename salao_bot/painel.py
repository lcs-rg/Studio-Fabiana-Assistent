"""Painel web do dia para dona e recepcionista (Etapa 3 — FastAPI + HTML simples).

Página única, legível no celular (texto grande, poucos botões, sem jargão),
protegida por token no link lido exclusivamente da variável de ambiente
`PANEL_TOKEN` (nunca embutido no código nem exibido em logs).
"""

from __future__ import annotations

import hmac
import html
import os
from datetime import date, datetime, time, timedelta
from pathlib import Path
from urllib.parse import urlencode

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from salao_bot.config import ConfigSalao, carregar_config_salao, dia_semana_de_data
from salao_bot.conversa import agora_no_fuso_salao
from salao_bot.ics_feed import gerar_feed_ics, gerar_link_google_calendar
from salao_bot.google_oauth import (
    ClienteGoogleOAuth,
    ClienteGoogleOAuthHTTP,
    ConfigGoogleOAuth,
    CriptografiaTokens,
    GerenciadorSessaoCookie,
    obter_config_google_oauth_env,
    obter_criptografia_tokens_env,
    obter_manager_emails_env,
    obter_session_secret_env,
)
from salao_bot.painel_google import (
    _pagina_simples_html,
    registrar_rotas_google_e_equipe,
    renderizar_secao_equipe_html,
    verificar_acesso_gerente,
)
from salao_bot.repositorio import AgendamentoRegistro, RepositorioSQLite
from salao_bot.ui_tema import (
    CSS_TEMA_PAINEL,
    SCRIPT_TEMA_INIT,
    SCRIPT_TEMA_TOGGLE,
    avatar_profissional,
    calcular_ocupacao_dia,
    mascarar_telefone,
    renderizar_anel_ocupacao_svg,
    renderizar_rail_lateral,
)

_PLACEHOLDERS_TOKEN = {
    "",
    "token_painel_ficticio_trocar",
    "trocar",
    "changeme",
    "seu_token_aqui",
}

_NOMES_DIAS_COMPLETOS = {
    "seg": "Segunda-feira",
    "ter": "Terça-feira",
    "qua": "Quarta-feira",
    "qui": "Quinta-feira",
    "sex": "Sexta-feira",
    "sab": "Sábado",
    "dom": "Domingo",
}

_MOTIVOS_HANDOFF_LEGIVEIS = {
    "solicitacao_cliente": "Pediu para falar com uma pessoa",
    "pediu_atendente_menu": "Escolheu falar com uma atendente no menu",
    "cancelamento_fora_do_prazo": "Cancelamento fora do prazo automático",
    "insistencia_fora_do_fluxo": "Dúvida fora do agendamento automático",
    "nao_entendeu_2x": "Bot não entendeu a resposta 2 vezes",
    "servico_requer_avaliacao": "Serviço exige avaliação prévia",
}


def obter_token_painel_env() -> str:
    """Lê `PANEL_TOKEN` do ambiente e rejeita valor ausente ou de exemplo."""
    token = os.environ.get("PANEL_TOKEN", "").strip()
    if not token or token.lower() in _PLACEHOLDERS_TOKEN:
        raise RuntimeError(
            "Variável de ambiente PANEL_TOKEN ausente ou com valor de exemplo. "
            "Defina PANEL_TOKEN antes de iniciar o painel."
        )
    return token


def _validar_token(token_recebido: str | None, token_esperado: str) -> None:
    if not token_recebido or not hmac.compare_digest(token_recebido, token_esperado):
        raise HTTPException(
            status_code=401,
            detail="Acesso não autorizado. Use o link completo com o token do painel.",
        )


def _formatar_data_extenso(data_alvo: date) -> str:
    dia_sigla = dia_semana_de_data(data_alvo)
    return f"{_NOMES_DIAS_COMPLETOS[dia_sigla]}, {data_alvo.strftime('%d/%m/%Y')}"


def _url_painel(token: str | None, data_alvo: date, **extras: str) -> str:
    params: dict[str, str] = {"data": data_alvo.isoformat(), **extras}
    if token:
        params["token"] = token
    return f"/painel?{urlencode(params)}"


def _qs_acao(token: str | None, data_alvo: date) -> str:
    params: dict[str, str] = {"data": data_alvo.isoformat()}
    if token:
        params["token"] = token
    return urlencode(params)


def _renderizar_html_painel(
    *,
    config: ConfigSalao,
    repo: RepositorioSQLite,
    data_alvo: date,
    token: str | None,
    hoje: date,
    aviso: str | None = None,
    codigo_aviso: str | None = None,
    convite_link: str | None = None,
    oauth_ativo: bool = False,
    token_feed: str | None = None,
) -> str:
    config_ativa = repo.config_efetiva(config)
    dia_sigla = dia_semana_de_data(data_alvo)
    expediente_dia = config_ativa.expediente[dia_sigla]
    agendamentos_dia = repo.listar_agendamentos_do_dia(data_alvo)
    proximos_agendamentos = repo.listar_proximos_agendamentos(
        datetime.combine(hoje, time.min),
        limite=20,
    )
    handoffs_pendentes = repo.listar_handoffs(apenas_pendentes=True)
    notificacoes_recentes = repo.listar_notificacoes(limite=8)
    todas_profissionais = repo.listar_profissionais(apenas_ativas=False)
    servicos_por_id = {s.id: s.nome for s in config_ativa.servicos}
    profs_por_id = {p.id: p.nome for p in config_ativa.profissionais}
    for p_reg in todas_profissionais:
        profs_por_id.setdefault(p_reg.id, p_reg.nome)

    por_prof: dict[str, list[AgendamentoRegistro]] = {p.id: [] for p in config_ativa.profissionais}
    for ag in agendamentos_dia:
        por_prof.setdefault(ag.profissional_id, []).append(ag)

    total_confirmados = sum(1 for a in agendamentos_dia if a.status == "confirmado")
    dia_anterior = data_alvo - timedelta(days=1)
    dia_seguinte = data_alvo + timedelta(days=1)

    banner_aviso = ""
    if aviso == "cancelado" and codigo_aviso:
        banner_aviso = (
            f'<div class="alerta alerta-ok" role="status">'
            f"Agendamento <strong>{html.escape(codigo_aviso)}</strong> cancelado pelo salão. "
            f"O horário foi liberado na agenda.</div>"
        )
    elif aviso == "handoff_resolvido":
        banner_aviso = (
            '<div class="alerta alerta-ok" role="status">'
            "Pedido de atendimento humano marcado como atendido.</div>"
        )
    elif aviso == "prof_criada":
        banner_aviso = (
            '<div class="alerta alerta-ok" role="status">'
            "Nova profissional cadastrada e já disponível para agendamentos.</div>"
        )
    elif aviso == "prof_desativada":
        banner_aviso = (
            '<div class="alerta alerta-ok" role="status">'
            "Profissional desativada e acesso ao Google Agenda revogado.</div>"
        )
    elif aviso == "prof_reativada":
        banner_aviso = (
            '<div class="alerta alerta-ok" role="status">'
            "Profissional reativada na agenda.</div>"
        )

    # Instrução + link do feed ICS no topo do card Próximos agendamentos
    tok_ics = token_feed or token
    if tok_ics:
        url_feed_ics = f"/agenda.ics?{urlencode({'token': tok_ics})}"
        bloco_feed_ics = (
            f'<div class="meta" data-feed-ics="true" style="margin-bottom:12px;padding:10px 12px;'
            f'border-radius:12px;background:var(--surface-2, rgba(68,104,251,0.06));line-height:1.45">'
            f'<strong>Google Agenda (assinatura):</strong> em <em>Outras agendas &rarr; Adicionar por URL</em>, '
            f'use <a href="{html.escape(url_feed_ics)}">{html.escape(url_feed_ics)}</a>. '
            f'A assinatura atualiza periodicamente no Google Agenda.'
            f"</div>"
        )
    else:
        bloco_feed_ics = ""

    # Card de próximos agendamentos confirmados (visível em qualquer data selecionada)
    if proximos_agendamentos:
        itens_proximos = []
        for ag in proximos_agendamentos:
            nome_srv = servicos_por_id.get(ag.servico_id, ag.servico_id)
            nome_prof = profs_por_id.get(ag.profissional_id, ag.profissional_id)
            tel_mascarado = mascarar_telefone(ag.telefone)
            link_dia = _url_painel(token, ag.inicio.date())
            link_gcal = gerar_link_google_calendar(
                nome_salao=config_ativa.salao.nome,
                servico_nome=nome_srv,
                profissional_nome=nome_prof,
                inicio=ag.inicio,
                duracao_minutos=ag.duracao_minutos,
                codigo=ag.codigo,
                telefone_mascarado=tel_mascarado,
                fuso_horario=config_ativa.salao.fuso_horario,
            )
            itens_proximos.append(
                f"""
                <div class="agendamento" data-proximo-codigo="{html.escape(ag.codigo)}" data-proximo-data="{ag.inicio.date().isoformat()}">
                  <div class="ag-principal">
                    <div class="ag-hora-grande" style="min-width:68px">{ag.inicio.strftime('%d/%m')}<div class="meta">{ag.inicio.strftime('%H:%M')}</div></div>
                    <div class="ag-detalhes">
                      <div class="ag-servico">{html.escape(nome_srv)}</div>
                      <div class="ag-meta">{html.escape(nome_prof)}</div>
                      <div class="ag-meta" title="Cliente: {html.escape(ag.telefone)}">
                        Cliente {html.escape(tel_mascarado)} · Código {html.escape(ag.codigo)}
                      </div>
                    </div>
                  </div>
                  <div style="display:flex;flex-wrap:wrap;gap:6px;align-items:center">
                    <a class="btn btn-secundario" href="{html.escape(link_dia)}">Abrir dia</a>
                    <a class="btn btn-secundario" data-gcal-link="true" href="{html.escape(link_gcal)}" target="_blank" rel="noopener">Adicionar ao Google Agenda</a>
                  </div>
                </div>
                """
            )
        secao_proximos = f"""
        <section class="card" data-card-proximos="true" aria-label="Próximos agendamentos">
          <div class="eyebrow">PRÓXIMOS</div>
          <div class="card-header">
            <h2 class="card-titulo">Próximos agendamentos</h2>
            <span class="pill pill-accent" data-proximos-count="true">{len(proximos_agendamentos)}</span>
          </div>
          {bloco_feed_ics}
          <div class="timeline">
            {''.join(itens_proximos)}
          </div>
        </section>
        """
    else:
        secao_proximos = f"""
        <section class="card" data-card-proximos="true" aria-label="Próximos agendamentos">
          <div class="eyebrow">PRÓXIMOS</div>
          <div class="card-header">
            <h2 class="card-titulo">Próximos agendamentos</h2>
            <span class="pill" data-proximos-count="true">0</span>
          </div>
          {bloco_feed_ics}
          <p class="vazio">Nenhum agendamento futuro confirmado no momento.</p>
        </section>
        """

    # Bloco de handoffs pendentes como card de notificações com badge numérico e ponto de não resolvido
    if handoffs_pendentes:
        itens_handoff = []
        for h in handoffs_pendentes:
            motivo_legivel = _MOTIVOS_HANDOFF_LEGIVEIS.get(h.motivo, h.motivo)
            hora_h = h.criado_em.strftime("%d/%m às %H:%M")
            action_url = f"/painel/handoff/{h.id}/resolver?{_qs_acao(token, data_alvo)}"
            itens_handoff.append(
                f"""
                <div class="handoff-item" data-handoff-id="{h.id}">
                  <div class="handoff-topo">
                    <span class="dot-unread" aria-hidden="true"></span>
                    <strong>{html.escape(mascarar_telefone(h.telefone))}</strong>
                    <span class="meta" title="{html.escape(h.telefone)}">({html.escape(h.telefone)})</span>
                  </div>
                  <div class="handoff-motivo">{html.escape(motivo_legivel)}</div>
                  <div class="meta">Recebido em {html.escape(hora_h)}</div>
                  <form method="post" action="{html.escape(action_url)}">
                    <button type="submit" class="btn btn-secundario">Marcar como atendido</button>
                  </form>
                </div>
                """
            )
        secao_handoff = f"""
        <section class="card" data-card-handoffs="true" aria-label="Pedidos aguardando humano">
          <div class="eyebrow">PRECISA DE ATENÇÃO</div>
          <div class="card-header">
            <h2 class="card-titulo">Aguardando atendimento humano ({len(handoffs_pendentes)})</h2>
            <span class="badge-num" data-handoff-badge="true">{len(handoffs_pendentes)}</span>
          </div>
          {''.join(itens_handoff)}
        </section>
        """
    else:
        secao_handoff = """
        <section class="card" data-card-handoffs="true" aria-label="Pedidos aguardando humano">
          <div class="eyebrow">PRECISA DE ATENÇÃO</div>
          <div class="card-header">
            <h2 class="card-titulo">Atendimento humano</h2>
            <span class="pill pill-ok" data-handoff-badge="true">0</span>
          </div>
          <p class="vazio">Nenhum pedido aguardando resposta humana no momento.</p>
        </section>
        """

    # Blocos por profissional (ativas do banco) com avatar pastel, anel de ocupação e timeline
    blocos_prof = []
    for prof in config_ativa.profissionais:
        ags_prof = por_prof.get(prof.id, [])
        confirmados = [a for a in ags_prof if a.status == "confirmado"]
        cancelados = [a for a in ags_prof if a.status == "cancelado"]

        av = avatar_profissional(prof.id, prof.nome)
        estilo_av = (
            f"--av-bg-light:{av['bg_light']};--av-fg-light:{av['fg_light']};"
            f"--av-bg-dark:{av['bg_dark']};--av-fg-dark:{av['fg_dark']};"
        )
        minutos_ocupados = sum(a.duracao_minutos for a in confirmados)

        if expediente_dia is None:
            status_dia = '<span class="pill">Salão fechado</span>'
            pct_ocup = 0
        elif dia_sigla in prof.folgas:
            status_dia = '<span class="pill pill-aviso">Folga hoje</span>'
            pct_ocup = 0
        else:
            status_dia = (
                f'<span class="pill pill-ok">Almoço '
                f'{prof.almoco.inicio.strftime("%H:%M")}–{prof.almoco.fim.strftime("%H:%M")}</span>'
            )
            pct_ocup = calcular_ocupacao_dia(
                minutos_ocupados,
                expediente_dia.inicio,
                expediente_dia.fim,
                prof.almoco.inicio,
                prof.almoco.fim,
            )

        nomes_servicos = [servicos_por_id.get(sid, sid) for sid in prof.servicos[:3]]
        meta_servicos = " · ".join(nomes_servicos)

        itens_html = []
        if not confirmados:
            itens_html.append('<p class="vazio">Nenhum horário marcado para este dia.</p>')
        else:
            for ag in confirmados:
                nome_srv = servicos_por_id.get(ag.servico_id, ag.servico_id)
                fim_ag = ag.inicio + timedelta(minutes=ag.duracao_minutos)
                cancel_url = f"/painel/cancelar/{ag.codigo}?{_qs_acao(token, data_alvo)}"
                tel_mascarado = mascarar_telefone(ag.telefone)
                link_gcal = gerar_link_google_calendar(
                    nome_salao=config_ativa.salao.nome,
                    servico_nome=nome_srv,
                    profissional_nome=prof.nome,
                    inicio=ag.inicio,
                    duracao_minutos=ag.duracao_minutos,
                    codigo=ag.codigo,
                    telefone_mascarado=tel_mascarado,
                    fuso_horario=config_ativa.salao.fuso_horario,
                )
                itens_html.append(
                    f"""
                    <div class="agendamento" data-codigo="{html.escape(ag.codigo)}" data-cliente="{html.escape(ag.telefone)}">
                      <div class="ag-principal">
                        <div class="ag-hora-grande">{ag.inicio.strftime('%H:%M')}</div>
                        <div class="ag-detalhes">
                          <div class="ag-servico">
                            {html.escape(nome_srv)}
                            <span class="pill pill-accent" style="margin-left:6px">{ag.duracao_minutos} min</span>
                          </div>
                          <div class="ag-meta" title="Cliente: {html.escape(ag.telefone)}">
                            {ag.inicio.strftime('%H:%M')}–{fim_ag.strftime('%H:%M')} · Cliente {html.escape(tel_mascarado)} · Código {html.escape(ag.codigo)}
                          </div>
                        </div>
                      </div>
                      <div style="display:flex;flex-wrap:wrap;gap:6px;align-items:center">
                        <a class="btn btn-secundario" data-gcal-link="true" href="{html.escape(link_gcal)}" target="_blank" rel="noopener">Adicionar ao Google Agenda</a>
                        <form method="post" action="{html.escape(cancel_url)}">
                          <button type="submit" class="btn btn-perigo">Cancelar pelo salão</button>
                        </form>
                      </div>
                    </div>
                    """
                )

        if cancelados:
            itens_cancelados = []
            for ag in cancelados:
                nome_srv = servicos_por_id.get(ag.servico_id, ag.servico_id)
                origem_txt = (
                    "cancelado pelo salão"
                    if ag.cancelado_por == "salao"
                    else "remarcado"
                    if ag.cancelado_por == "remarcacao"
                    else "cancelado pela cliente"
                )
                itens_cancelados.append(
                    f"""
                    <div class="agendamento ag-cancelado" data-cliente="{html.escape(ag.telefone)}">
                      <span>{ag.inicio.strftime('%H:%M')} · {html.escape(nome_srv)} · {html.escape(mascarar_telefone(ag.telefone))} · Código {html.escape(ag.codigo)} ({origem_txt})</span>
                    </div>
                    """
                )
            itens_html.append(
                f'<div style="margin-top:8px"><div class="eyebrow">Cancelados</div>{"".join(itens_cancelados)}</div>'
            )

        blocos_prof.append(
            f"""
            <article class="prof-bloco" data-prof-agenda="{html.escape(prof.id)}">
              <div class="prof-topo">
                <div class="prof-id-wrap">
                  <div class="avatar" data-avatar-cor="{av['cor']}" style="{estilo_av}">{html.escape(av['iniciais'])}</div>
                  <div style="min-width:0">
                    <div class="prof-nome">{html.escape(prof.nome)}</div>
                    <div class="prof-meta">{html.escape(meta_servicos)}</div>
                    <div style="margin-top:6px">{status_dia}</div>
                  </div>
                </div>
                {renderizar_anel_ocupacao_svg(pct_ocup)}
              </div>
              <div class="timeline">
                {"".join(itens_html)}
              </div>
            </article>
            """
        )

    # Notificações recentes à recepção
    if notificacoes_recentes:
        itens_notif = "".join(
            f"<li><strong>{n.criado_em.strftime('%d/%m %H:%M')}</strong> — {html.escape(n.mensagem)}</li>"
            for n in notificacoes_recentes
        )
        secao_notif = f"""
        <section class="card" aria-label="Últimos avisos à recepção">
          <div class="eyebrow">AVISOS</div>
          <div class="card-header">
            <h2 class="card-titulo">Últimos avisos à recepção</h2>
            <span class="pill">{len(notificacoes_recentes)}</span>
          </div>
          <ul class="lista-notifs">{itens_notif}</ul>
        </section>
        """
    else:
        secao_notif = """
        <section class="card" aria-label="Últimos avisos à recepção">
          <div class="eyebrow">AVISOS</div>
          <div class="card-header">
            <h2 class="card-titulo">Últimos avisos à recepção</h2>
          </div>
          <p class="vazio">Nenhum aviso registrado ainda.</p>
        </section>
        """

    # Dúvidas recebidas em texto livre (RAG — Etapa 18, sem telefone completo)
    duvidas_rag = repo.listar_duvidas_rag(limite=10)
    if duvidas_rag:
        itens_rag = []
        for d in duvidas_rag:
            badge_status = (
                '<span class="pill pill-ok">Respondida</span>'
                if d.respondida
                else '<span class="pill pill-aviso">Não soube</span>'
            )
            fontes_txt = ", ".join(d.fontes) if d.fontes else "sem documento"
            itens_rag.append(
                f"<li><strong>{d.criado_em.strftime('%d/%m %H:%M')}</strong> · "
                f"{html.escape(d.telefone_mascarado)} {badge_status}<br>"
                f"<span>{html.escape(d.pergunta)}</span> "
                f"<span class=\"meta\">({html.escape(fontes_txt)})</span></li>"
            )
        secao_duvidas_rag = f"""
        <section class="card" data-card-duvidas-rag="true" aria-label="Dúvidas recebidas pelo assistente">
          <div class="eyebrow">CURADORIA RAG</div>
          <div class="card-header">
            <h2 class="card-titulo">Dúvidas recebidas</h2>
            <span class="pill">{len(duvidas_rag)}</span>
          </div>
          <ul class="lista-notifs">{''.join(itens_rag)}</ul>
        </section>
        """
    else:
        secao_duvidas_rag = """
        <section class="card" data-card-duvidas-rag="true" aria-label="Dúvidas recebidas pelo assistente">
          <div class="eyebrow">CURADORIA RAG</div>
          <div class="card-header">
            <h2 class="card-titulo">Dúvidas recebidas</h2>
            <span class="pill">0</span>
          </div>
          <p class="vazio">Nenhuma dúvida registrada ainda.</p>
        </section>
        """

    # Avaliações do atendimento (1-5, Etapa 18 — sem telefone completo)
    media_av, total_av = repo.resumo_avaliacoes()
    avaliacoes_recentes = repo.listar_avaliacoes(limite=10)
    if avaliacoes_recentes:
        itens_av = []
        for av in avaliacoes_recentes:
            tag_ag = "Agendou" if av.houve_agendamento else "Sem agendamento"
            tag_rag = (
                "RAG respondeu"
                if av.duvida_rag_respondida is True
                else "RAG não soube"
                if av.duvida_rag_respondida is False
                else "Sem dúvida RAG"
            )
            itens_av.append(
                f"<li><strong>Nota {av.nota}/5</strong> · {av.criado_em.strftime('%d/%m %H:%M')} · "
                f"{html.escape(av.telefone_mascarado)} "
                f"<span class=\"meta\">({tag_ag} · {tag_rag})</span></li>"
            )
        media_str = f"{media_av:.1f}".replace(".", ",") if media_av is not None else "—"
        secao_avaliacoes = f"""
        <section class="card" data-card-avaliacoes="true" aria-label="Avaliações do atendimento">
          <div class="eyebrow">AVALIAÇÕES</div>
          <div class="card-header">
            <h2 class="card-titulo">Avaliações do atendimento</h2>
            <span class="pill pill-accent" data-avaliacoes-media="true">Média {media_str}/5 ({total_av})</span>
          </div>
          <ul class="lista-notifs">{''.join(itens_av)}</ul>
        </section>
        """
    else:
        secao_avaliacoes = """
        <section class="card" data-card-avaliacoes="true" aria-label="Avaliações do atendimento">
          <div class="eyebrow">AVALIAÇÕES</div>
          <div class="card-header">
            <h2 class="card-titulo">Avaliações do atendimento</h2>
            <span class="pill" data-avaliacoes-media="true">0</span>
          </div>
          <p class="vazio">Nenhuma avaliação registrada ainda.</p>
        </section>
        """

    ontem = hoje - timedelta(days=1)
    amanha = hoje + timedelta(days=1)
    cls_ontem = "seg-btn ativo" if data_alvo == ontem else "seg-btn"
    cls_hoje = "seg-btn ativo" if data_alvo == hoje else "seg-btn"
    cls_amanha = "seg-btn ativo" if data_alvo == amanha else "seg-btn"
    eyebrow_dia = "HOJE" if data_alvo == hoje else ("ONTEM" if data_alvo == ontem else ("AMANHÃ" if data_alvo == amanha else "AGENDA"))

    return f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Painel do Dia — {html.escape(config.salao.nome)}</title>
  {SCRIPT_TEMA_INIT}
  <style>{CSS_TEMA_PAINEL}</style>
</head>
<body>
  <div class="app-shell">
    {renderizar_rail_lateral(ativo="agenda", oauth_ativo=oauth_ativo)}
    <main class="conteudo">
      <header class="topo-header">
        <div>
          <div class="eyebrow">{eyebrow_dia} · {html.escape(config.salao.nome)}</div>
          <h1 class="titulo-pagina">{html.escape(_formatar_data_extenso(data_alvo))}</h1>
          <p class="subtitulo-meta">Fuso: {html.escape(config.salao.fuso_horario)} · Dados configuráveis</p>
        </div>
        <nav class="segmented" aria-label="Navegação de dias">
          <a class="seg-btn" href="{html.escape(_url_painel(token, dia_anterior))}" title="Dia anterior" aria-label="Dia anterior">←</a>
          <a class="{cls_ontem}" href="{html.escape(_url_painel(token, ontem))}">Ontem</a>
          <a class="{cls_hoje}" href="{html.escape(_url_painel(token, hoje))}">Hoje</a>
          <a class="{cls_amanha}" href="{html.escape(_url_painel(token, amanha))}">Amanhã</a>
          <a class="seg-btn" href="{html.escape(_url_painel(token, dia_seguinte))}" title="Próximo dia" aria-label="Próximo dia">→</a>
        </nav>
      </header>

      {banner_aviso}

      <section class="stats-grid" aria-label="Resumo do dia">
        <div class="card stat-card">
          <div class="eyebrow">MARCAÇÕES</div>
          <div class="stat-valor">{total_confirmados}</div>
          <div class="stat-meta">confirmadas no dia</div>
        </div>
        <div class="card stat-card">
          <div class="eyebrow">ATENDIMENTO HUMANO</div>
          <div class="stat-valor">{len(handoffs_pendentes)}</div>
          <div class="stat-meta">aguardando resposta</div>
        </div>
        <div class="card stat-card">
          <div class="eyebrow">AVISOS</div>
          <div class="stat-valor">{len(notificacoes_recentes)}</div>
          <div class="stat-meta">enviados à recepção</div>
        </div>
      </section>

      <div class="dashboard-grid">
        <section id="agenda" class="card" aria-label="Agenda do dia por profissional">
          <div class="eyebrow">AGENDA DO DIA</div>
          <div class="card-header">
            <h2 class="card-titulo">Agenda por profissional</h2>
            <span class="pill pill-accent">{len(config_ativa.profissionais)} ativa(s)</span>
          </div>
          {''.join(blocos_prof) or '<p class="vazio">Nenhuma profissional ativa na agenda.</p>'}
        </section>

        <div class="coluna-stack">
          {secao_proximos}
          {secao_handoff}
          {secao_avaliacoes}
          {secao_duvidas_rag}
          {secao_notif}
        </div>
      </div>

      {renderizar_secao_equipe_html(
          config=config_ativa,
          profissionais=todas_profissionais,
          data_alvo=data_alvo,
          token_query=token,
          link_convite_gerado=convite_link,
          oauth_ativo=oauth_ativo,
      )}
    </main>
  </div>
  {SCRIPT_TEMA_TOGGLE}
</body>
</html>
"""


def criar_app_painel(
    *,
    config: ConfigSalao | None = None,
    repositorio: RepositorioSQLite | None = None,
    panel_token: str | None = None,
    caminho_config: str | Path = "salao.yaml",
    caminho_banco: str | Path = "salao_bot.db",
    sincronizador_calendario: object | None = None,
    config_oauth: ConfigGoogleOAuth | None = None,
    cliente_oauth: ClienteGoogleOAuth | None = None,
    session_secret: str | None = None,
    manager_emails: set[str] | None = None,
    criptografia: CriptografiaTokens | None = None,
    relogio: object | None = None,
) -> FastAPI:
    """Cria a aplicação FastAPI do painel do dia (Etapas 3 e 11)."""
    cfg = config or carregar_config_salao(caminho_config)
    repo = repositorio or RepositorioSQLite(caminho_banco)
    repo.semear_profissionais_se_vazio(cfg)

    cfg_oauth = config_oauth if config_oauth is not None else obter_config_google_oauth_env()
    cli_oauth = (
        cliente_oauth
        if cliente_oauth is not None
        else (ClienteGoogleOAuthHTTP(cfg_oauth) if cfg_oauth is not None else None)
    )
    oauth_ativo = cli_oauth is not None

    secret_sessao = session_secret if session_secret is not None else obter_session_secret_env()
    sessao_mgr = (
        GerenciadorSessaoCookie(secret_sessao)
        if (oauth_ativo and secret_sessao)
        else None
    )
    emails_gerentes = (
        {e.strip().lower() for e in manager_emails if e.strip()}
        if manager_emails is not None
        else obter_manager_emails_env()
    )
    cripto = criptografia if criptografia is not None else obter_criptografia_tokens_env()

    # PANEL_TOKEN é obrigatório quando Google OAuth não está ativo;
    # com Google OAuth ativo, funciona apenas como fallback de emergência se definido.
    if panel_token is not None:
        token_esperado: str | None = panel_token
        if not token_esperado or token_esperado.strip().lower() in _PLACEHOLDERS_TOKEN:
            raise RuntimeError("Token do painel inválido ou placeholder.")
    else:
        bruto_env = os.environ.get("PANEL_TOKEN", "").strip()
        if bruto_env and bruto_env.lower() not in _PLACEHOLDERS_TOKEN:
            token_esperado = bruto_env
        elif oauth_ativo and sessao_mgr is not None:
            token_esperado = None
        else:
            token_esperado = obter_token_painel_env()

    app = FastAPI(title=f"Painel do Dia — {cfg.salao.nome}", docs_url=None, redoc_url=None)
    app.state.config = cfg
    app.state.repo = repo

    def _exigir_acesso_gerente(request: Request, token: str | None) -> tuple[str | None, str | None]:
        ok, email, tok = verificar_acesso_gerente(
            request=request,
            token_query=token,
            panel_token_esperado=token_esperado,
            sessao_mgr=sessao_mgr,
            manager_emails=emails_gerentes,
        )
        if not ok:
            raise HTTPException(
                status_code=401,
                detail="Acesso não autorizado. Entre com Google ou use o link completo com o token do painel.",
            )
        return email, tok

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "fuso_horario": cfg.salao.fuso_horario}

    @app.get("/")
    def raiz(
        request: Request,
        token: str | None = Query(default=None),
        data: str | None = Query(default=None),
    ):
        ok, _email, tok = verificar_acesso_gerente(
            request=request,
            token_query=token,
            panel_token_esperado=token_esperado,
            sessao_mgr=sessao_mgr,
            manager_emails=emails_gerentes,
        )
        if not ok:
            if oauth_ativo and sessao_mgr is not None:
                return RedirectResponse(url="/login", status_code=302)
            raise HTTPException(
                status_code=401,
                detail="Acesso não autorizado. Use o link completo com o token do painel.",
            )
        destino_data = data or agora_no_fuso_salao(cfg).date().isoformat()
        params = {"data": destino_data}
        if tok:
            params["token"] = tok
        return RedirectResponse(
            url=f"/painel?{urlencode(params)}",
            status_code=302,
        )

    @app.get("/painel", response_class=HTMLResponse)
    def ver_painel(
        request: Request,
        token: str | None = Query(default=None),
        data: str | None = Query(default=None),
        aviso: str | None = Query(default=None),
        codigo: str | None = Query(default=None),
        convite_link: str | None = Query(default=None),
    ) -> HTMLResponse:
        ok, _email, tok_usado = verificar_acesso_gerente(
            request=request,
            token_query=token,
            panel_token_esperado=token_esperado,
            sessao_mgr=sessao_mgr,
            manager_emails=emails_gerentes,
        )
        if not ok:
            if oauth_ativo and sessao_mgr is not None:
                return HTMLResponse(
                    _pagina_simples_html(
                        f"Entrar — {cfg.salao.nome}",
                        f"<h1>Painel de gerência — {html.escape(cfg.salao.nome)}</h1>"
                        "<p>Acesso restrito às gerentes autorizadas.</p>"
                        '<a class="btn-google" href="/auth/google/login">Entrar com Google</a>',
                    ),
                    status_code=401,
                )
            raise HTTPException(
                status_code=401,
                detail="Acesso não autorizado. Use o link completo com o token do painel.",
            )

        agora_salao = relogio() if callable(relogio) else agora_no_fuso_salao(cfg)
        hoje = agora_salao.date()
        if data:
            try:
                data_alvo = date.fromisoformat(data)
            except ValueError as exc:
                raise HTTPException(
                    status_code=400,
                    detail="Parâmetro 'data' inválido. Use o formato YYYY-MM-DD.",
                ) from exc
        else:
            data_alvo = hoje

        conteudo = _renderizar_html_painel(
            config=cfg,
            repo=repo,
            data_alvo=data_alvo,
            token=tok_usado,
            hoje=hoje,
            aviso=aviso,
            codigo_aviso=codigo,
            convite_link=convite_link,
            oauth_ativo=oauth_ativo and sessao_mgr is not None,
            token_feed=tok_usado or token_esperado,
        )
        return HTMLResponse(content=conteudo, status_code=200)

    @app.get("/agenda.ics")
    def feed_agenda_ics(
        token: str | None = Query(default=None),
    ) -> Response:
        """Feed iCalendar assinável (RFC 5545) protegido por `PANEL_TOKEN`."""
        if not token_esperado:
            raise HTTPException(
                status_code=401,
                detail="Feed ICS indisponível: configure PANEL_TOKEN.",
            )
        _validar_token(token, token_esperado)

        agora_salao = relogio() if callable(relogio) else agora_no_fuso_salao(cfg)
        inicio_hoje = datetime.combine(agora_salao.date(), time.min)
        ate_90_dias = inicio_hoje + timedelta(days=90, hours=23, minutes=59, seconds=59)

        agendamentos = repo.listar_proximos_agendamentos(
            inicio_hoje,
            limite=None,
            ate=ate_90_dias,
        )
        config_ativa = repo.config_efetiva(cfg)
        nomes_profs = {p.id: p.nome for p in repo.listar_profissionais(apenas_ativas=False)}
        conteudo_ics = gerar_feed_ics(
            config=config_ativa,
            agendamentos=agendamentos,
            nomes_profissionais=nomes_profs,
        )
        return Response(
            content=conteudo_ics,
            status_code=200,
            media_type="text/calendar; charset=utf-8",
            headers={
                "Content-Disposition": 'inline; filename="agenda.ics"',
                "Cache-Control": "no-cache",
            },
        )

    @app.post("/painel/cancelar/{codigo}")
    def cancelar_pelo_salao(
        codigo: str,
        request: Request,
        token: str | None = Query(default=None),
        data: str | None = Query(default=None),
    ) -> RedirectResponse:
        _, tok_usado = _exigir_acesso_gerente(request, token)
        agora = agora_no_fuso_salao(cfg)
        ag = repo.cancelar_agendamento(codigo, agora, origem="salao")
        if ag is None:
            raise HTTPException(status_code=404, detail="Agendamento ativo não encontrado.")
        if sincronizador_calendario is not None:
            sincronizador_calendario.ao_cancelar(ag, agora=agora)

        data_alvo = date.fromisoformat(data) if data else ag.inicio.date()
        return RedirectResponse(
            url=_url_painel(
                tok_usado,
                data_alvo,
                aviso="cancelado",
                codigo=ag.codigo,
            ),
            status_code=303,
        )

    @app.post("/painel/handoff/{handoff_id}/resolver")
    def resolver_handoff(
        handoff_id: int,
        request: Request,
        token: str | None = Query(default=None),
        data: str | None = Query(default=None),
    ) -> RedirectResponse:
        _, tok_usado = _exigir_acesso_gerente(request, token)
        if not repo.resolver_handoff(handoff_id):
            raise HTTPException(status_code=404, detail="Pedido pendente não encontrado.")

        data_alvo = date.fromisoformat(data) if data else agora_no_fuso_salao(cfg).date()
        return RedirectResponse(
            url=_url_painel(tok_usado, data_alvo, aviso="handoff_resolvido"),
            status_code=303,
        )

    registrar_rotas_google_e_equipe(
        app,
        config=cfg,
        repo=repo,
        panel_token_esperado=token_esperado,
        config_oauth=cfg_oauth,
        cliente_oauth=cli_oauth,
        sessao_mgr=sessao_mgr,
        manager_emails=emails_gerentes,
        criptografia=cripto,
        relogio=relogio,  # type: ignore[arg-type]
    )

    return app
