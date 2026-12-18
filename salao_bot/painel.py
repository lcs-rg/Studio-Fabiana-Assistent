"""Painel web do dia para dona e recepcionista (Etapa 3 — FastAPI + HTML simples).

Página única, legível no celular (texto grande, poucos botões, sem jargão),
protegida por token no link lido exclusivamente da variável de ambiente
`PANEL_TOKEN` (nunca embutido no código nem exibido em logs).
"""

from __future__ import annotations

import hmac
import html
import os
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlencode

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse, RedirectResponse

from salao_bot.config import ConfigSalao, carregar_config_salao, dia_semana_de_data
from salao_bot.conversa import agora_no_fuso_salao
from salao_bot.repositorio import AgendamentoRegistro, RepositorioSQLite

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


def _url_painel(token: str, data_alvo: date, **extras: str) -> str:
    params = {"token": token, "data": data_alvo.isoformat(), **extras}
    return f"/painel?{urlencode(params)}"


def _renderizar_html_painel(
    *,
    config: ConfigSalao,
    repo: RepositorioSQLite,
    data_alvo: date,
    token: str,
    hoje: date,
    aviso: str | None = None,
    codigo_aviso: str | None = None,
) -> str:
    dia_sigla = dia_semana_de_data(data_alvo)
    expediente_dia = config.expediente[dia_sigla]
    agendamentos_dia = repo.listar_agendamentos_do_dia(data_alvo)
    handoffs_pendentes = repo.listar_handoffs(apenas_pendentes=True)
    notificacoes_recentes = repo.listar_notificacoes(limite=8)

    por_prof: dict[str, list[AgendamentoRegistro]] = {p.id: [] for p in config.profissionais}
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

    # Bloco de handoffs pendentes em destaque
    if handoffs_pendentes:
        itens_handoff = []
        for h in handoffs_pendentes:
            motivo_legivel = _MOTIVOS_HANDOFF_LEGIVEIS.get(h.motivo, h.motivo)
            hora_h = h.criado_em.strftime("%d/%m às %H:%M")
            action_url = f"/painel/handoff/{h.id}/resolver?{urlencode({'token': token, 'data': data_alvo.isoformat()})}"
            itens_handoff.append(
                f"""
                <div class="handoff-item">
                  <div class="handoff-info">
                    <div class="handoff-tel">Cliente: <strong>{html.escape(h.telefone)}</strong></div>
                    <div class="handoff-motivo">{html.escape(motivo_legivel)}</div>
                    <div class="meta">Recebido em {html.escape(hora_h)}</div>
                  </div>
                  <form method="post" action="{html.escape(action_url)}">
                    <button type="submit" class="btn btn-secundario">Marcar como atendido</button>
                  </form>
                </div>
                """
            )
        secao_handoff = f"""
        <section class="card card-handoff" aria-label="Pedidos aguardando humano">
          <h2>Aguardando atendimento humano ({len(handoffs_pendentes)})</h2>
          {''.join(itens_handoff)}
        </section>
        """
    else:
        secao_handoff = """
        <section class="card card-handoff-ok" aria-label="Pedidos aguardando humano">
          <h2>Atendimento humano</h2>
          <p class="vazio">Nenhum pedido aguardando resposta humana no momento.</p>
        </section>
        """

    # Blocos por profissional
    blocos_prof = []
    for prof in config.profissionais:
        ags_prof = por_prof.get(prof.id, [])
        confirmados = [a for a in ags_prof if a.status == "confirmado"]
        cancelados = [a for a in ags_prof if a.status == "cancelado"]

        if expediente_dia is None:
            status_dia = '<span class="badge badge-neutro">Salão fechado</span>'
        elif dia_sigla in prof.folgas:
            status_dia = '<span class="badge badge-aviso">Folga hoje</span>'
        else:
            status_dia = (
                f'<span class="badge badge-ok">Almoço '
                f'{prof.almoco.inicio.strftime("%H:%M")}–{prof.almoco.fim.strftime("%H:%M")}</span>'
            )

        itens_html = []
        if not confirmados:
            itens_html.append('<p class="vazio">Nenhum horário marcado para este dia.</p>')
        else:
            for ag in confirmados:
                srv = config.obter_servico(ag.servico_id)
                fim_ag = ag.inicio + timedelta(minutes=ag.duracao_minutos)
                cancel_url = f"/painel/cancelar/{ag.codigo}?{urlencode({'token': token, 'data': data_alvo.isoformat()})}"
                itens_html.append(
                    f"""
                    <div class="agendamento" data-codigo="{html.escape(ag.codigo)}">
                      <div class="ag-topo">
                        <span class="ag-hora">{ag.inicio.strftime('%H:%M')} – {fim_ag.strftime('%H:%M')}</span>
                        <span class="ag-codigo">Código: {html.escape(ag.codigo)}</span>
                      </div>
                      <div class="ag-servico">{html.escape(srv.nome)} ({ag.duracao_minutos} min)</div>
                      <div class="ag-cliente">Cliente: {html.escape(ag.telefone)}</div>
                      <form method="post" action="{html.escape(cancel_url)}" class="ag-acoes">
                        <button type="submit" class="btn btn-perigo">Cancelar pelo salão</button>
                      </form>
                    </div>
                    """
                )

        if cancelados:
            itens_cancelados = []
            for ag in cancelados:
                srv = config.obter_servico(ag.servico_id)
                origem_txt = (
                    "cancelado pelo salão"
                    if ag.cancelado_por == "salao"
                    else "remarcado"
                    if ag.cancelado_por == "remarcacao"
                    else "cancelado pela cliente"
                )
                itens_cancelados.append(
                    f"""
                    <div class="agendamento ag-cancelado">
                      <span>{ag.inicio.strftime('%H:%M')} · {html.escape(srv.nome)} · {html.escape(ag.telefone)} · Código {html.escape(ag.codigo)} ({origem_txt})</span>
                    </div>
                    """
                )
            itens_html.append(
                f'<div class="lista-cancelados"><div class="subtitulo">Cancelados do dia</div>{"".join(itens_cancelados)}</div>'
            )

        blocos_prof.append(
            f"""
            <section class="card card-prof">
              <div class="prof-cabecalho">
                <h3>{html.escape(prof.nome)}</h3>
                {status_dia}
              </div>
              {''.join(itens_html)}
            </section>
            """
        )

    # Notificações recentes à recepção
    if notificacoes_recentes:
        itens_notif = "".join(
            f'<li class="notif-item"><span class="meta">{n.criado_em.strftime("%d/%m %H:%M")}</span> — {html.escape(n.mensagem)}</li>'
            for n in notificacoes_recentes
        )
        secao_notif = f"""
        <section class="card">
          <h2>Últimos avisos à recepção ({len(notificacoes_recentes)})</h2>
          <ul class="notif-lista">{itens_notif}</ul>
        </section>
        """
    else:
        secao_notif = """
        <section class="card">
          <h2>Avisos à recepção</h2>
          <p class="vazio">Nenhum aviso registrado ainda.</p>
        </section>
        """

    return f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Painel do Dia — {html.escape(config.salao.nome)}</title>
  <style>
    :root {{
      --bg: #f6f4f0;
      --card: #ffffff;
      --texto: #1e1b18;
      --muted: #5c554e;
      --borda: #e2dcd3;
      --primaria: #6b3e26;
      --perigo: #b42318;
      --perigo-bg: #fef3f2;
      --aviso-bg: #fff7ed;
      --aviso-borda: #ea580c;
      --ok-bg: #ecfdf3;
      --ok-texto: #027a48;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      padding: 16px;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      font-size: 18px;
      line-height: 1.45;
      background: var(--bg);
      color: var(--texto);
    }}
    .container {{
      max-width: 720px;
      margin: 0 auto;
    }}
    header {{
      margin-bottom: 16px;
    }}
    h1 {{
      font-size: 1.5rem;
      margin: 0 0 6px 0;
    }}
    h2 {{
      font-size: 1.2rem;
      margin: 0 0 12px 0;
    }}
    h3 {{
      font-size: 1.1rem;
      margin: 0;
    }}
    .selo-demo {{
      display: inline-block;
      font-size: 0.85rem;
      background: #efe9df;
      color: #52483e;
      padding: 4px 10px;
      border-radius: 6px;
      margin-bottom: 8px;
    }}
    .nav-dias {{
      display: flex;
      gap: 8px;
      flex-wrap: wrap;
      margin: 12px 0;
    }}
    .data-atual {{
      font-size: 1.25rem;
      font-weight: 700;
      margin: 8px 0 4px 0;
    }}
    .resumo {{
      color: var(--muted);
      font-size: 0.95rem;
      margin-bottom: 12px;
    }}
    .card {{
      background: var(--card);
      border: 1px solid var(--borda);
      border-radius: 12px;
      padding: 16px;
      margin-bottom: 16px;
      box-shadow: 0 1px 2px rgba(0,0,0,0.04);
    }}
    .card-handoff {{
      background: var(--aviso-bg);
      border: 2px solid var(--aviso-borda);
    }}
    .card-handoff-ok {{
      background: var(--ok-bg);
      border: 1px solid #a6f4c5;
    }}
    .handoff-item {{
      border-top: 1px solid #fed7aa;
      padding-top: 12px;
      margin-top: 12px;
      display: flex;
      flex-direction: column;
      gap: 10px;
    }}
    .handoff-item:first-of-type {{
      border-top: none;
      padding-top: 0;
      margin-top: 0;
    }}
    .prof-cabecalho {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 8px;
      margin-bottom: 12px;
      padding-bottom: 8px;
      border-bottom: 1px solid var(--borda);
    }}
    .badge {{
      display: inline-block;
      padding: 4px 10px;
      border-radius: 999px;
      font-size: 0.85rem;
      font-weight: 600;
    }}
    .badge-ok {{ background: var(--ok-bg); color: var(--ok-texto); }}
    .badge-aviso {{ background: var(--aviso-bg); color: #c2410c; }}
    .badge-neutro {{ background: #eee; color: #555; }}
    .agendamento {{
      border: 1px solid var(--borda);
      border-radius: 10px;
      padding: 12px;
      margin-bottom: 10px;
      background: #fcfbfa;
    }}
    .ag-topo {{
      display: flex;
      justify-content: space-between;
      align-items: baseline;
      flex-wrap: wrap;
      gap: 8px;
      margin-bottom: 4px;
    }}
    .ag-hora {{
      font-size: 1.15rem;
      font-weight: 700;
    }}
    .ag-codigo {{
      font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
      font-size: 0.9rem;
      background: #efe9df;
      padding: 2px 8px;
      border-radius: 6px;
    }}
    .ag-servico {{
      font-weight: 600;
    }}
    .ag-cliente {{
      color: var(--muted);
      font-size: 0.95rem;
    }}
    .ag-acoes {{
      margin-top: 10px;
    }}
    .ag-cancelado {{
      color: var(--muted);
      text-decoration: line-through;
      background: #f5f5f5;
      font-size: 0.9rem;
      padding: 8px 10px;
    }}
    .subtitulo {{
      font-size: 0.9rem;
      font-weight: 600;
      color: var(--muted);
      margin: 12px 0 6px 0;
    }}
    .btn {{
      display: inline-block;
      min-height: 46px;
      padding: 10px 16px;
      border-radius: 8px;
      font-size: 1rem;
      font-weight: 600;
      text-decoration: none;
      text-align: center;
      cursor: pointer;
      border: none;
    }}
    .btn-nav {{
      background: var(--card);
      color: var(--texto);
      border: 1px solid var(--borda);
      flex: 1;
      min-width: 110px;
    }}
    .btn-perigo {{
      background: var(--perigo);
      color: #ffffff;
      width: 100%;
    }}
    .btn-secundario {{
      background: var(--primaria);
      color: #ffffff;
      width: 100%;
    }}
    .alerta {{
      padding: 12px 14px;
      border-radius: 10px;
      margin-bottom: 14px;
      font-weight: 500;
    }}
    .alerta-ok {{
      background: var(--ok-bg);
      color: var(--ok-texto);
      border: 1px solid #a6f4c5;
    }}
    .vazio {{
      color: var(--muted);
      margin: 0;
    }}
    .meta {{
      color: var(--muted);
      font-size: 0.88rem;
    }}
    .notif-lista {{
      margin: 0;
      padding-left: 18px;
    }}
    .notif-item {{
      margin-bottom: 8px;
      font-size: 0.95rem;
    }}
  </style>
</head>
<body>
  <main class="container">
    <header>
      <div class="selo-demo">MVP · Dados fictícios editáveis · Fuso: {html.escape(config.salao.fuso_horario)}</div>
      <h1>{html.escape(config.salao.nome)}</h1>
      <div class="data-atual">{html.escape(_formatar_data_extenso(data_alvo))}</div>
      <div class="resumo">{total_confirmados} agendamento(s) confirmado(s) neste dia</div>
      <nav class="nav-dias" aria-label="Navegação de dias">
        <a class="btn btn-nav" href="{html.escape(_url_painel(token, dia_anterior))}">← Dia anterior</a>
        <a class="btn btn-nav" href="{html.escape(_url_painel(token, hoje))}">Hoje</a>
        <a class="btn btn-nav" href="{html.escape(_url_painel(token, dia_seguinte))}">Próximo dia →</a>
      </nav>
    </header>

    {banner_aviso}
    {secao_handoff}

    <section aria-label="Agenda do dia por profissional">
      <h2>Agenda por profissional</h2>
      {''.join(blocos_prof)}
    </section>

    {secao_notif}
  </main>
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
) -> FastAPI:
    """Cria a aplicação FastAPI do painel do dia (Etapa 3)."""
    cfg = config or carregar_config_salao(caminho_config)
    repo = repositorio or RepositorioSQLite(caminho_banco)
    token_esperado = panel_token if panel_token is not None else obter_token_painel_env()
    if not token_esperado or token_esperado.strip().lower() in _PLACEHOLDERS_TOKEN:
        raise RuntimeError("Token do painel inválido ou placeholder.")

    app = FastAPI(title="Painel do Dia — Salão (MVP)", docs_url=None, redoc_url=None)
    app.state.config = cfg
    app.state.repo = repo

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "fuso_horario": cfg.salao.fuso_horario}

    @app.get("/")
    def raiz(
        token: str | None = Query(default=None),
        data: str | None = Query(default=None),
    ) -> RedirectResponse:
        _validar_token(token, token_esperado)
        destino_data = data or agora_no_fuso_salao(cfg).date().isoformat()
        return RedirectResponse(
            url=f"/painel?{urlencode({'token': token, 'data': destino_data})}",
            status_code=302,
        )

    @app.get("/painel", response_class=HTMLResponse)
    def ver_painel(
        token: str | None = Query(default=None),
        data: str | None = Query(default=None),
        aviso: str | None = Query(default=None),
        codigo: str | None = Query(default=None),
    ) -> HTMLResponse:
        _validar_token(token, token_esperado)
        hoje = agora_no_fuso_salao(cfg).date()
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
            token=token_esperado,
            hoje=hoje,
            aviso=aviso,
            codigo_aviso=codigo,
        )
        return HTMLResponse(content=conteudo, status_code=200)

    @app.post("/painel/cancelar/{codigo}")
    def cancelar_pelo_salao(
        codigo: str,
        token: str | None = Query(default=None),
        data: str | None = Query(default=None),
    ) -> RedirectResponse:
        _validar_token(token, token_esperado)
        agora = agora_no_fuso_salao(cfg)
        ag = repo.cancelar_agendamento(codigo, agora, origem="salao")
        if ag is None:
            raise HTTPException(status_code=404, detail="Agendamento ativo não encontrado.")

        data_alvo = date.fromisoformat(data) if data else ag.inicio.date()
        return RedirectResponse(
            url=_url_painel(
                token_esperado,
                data_alvo,
                aviso="cancelado",
                codigo=ag.codigo,
            ),
            status_code=303,
        )

    @app.post("/painel/handoff/{handoff_id}/resolver")
    def resolver_handoff(
        handoff_id: int,
        token: str | None = Query(default=None),
        data: str | None = Query(default=None),
    ) -> RedirectResponse:
        _validar_token(token, token_esperado)
        if not repo.resolver_handoff(handoff_id):
            raise HTTPException(status_code=404, detail="Pedido pendente não encontrado.")

        data_alvo = date.fromisoformat(data) if data else agora_no_fuso_salao(cfg).date()
        return RedirectResponse(
            url=_url_painel(token_esperado, data_alvo, aviso="handoff_resolvido"),
            status_code=303,
        )

    return app
