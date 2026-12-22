"""Rotas OAuth Google de gerentes, gestão de profissionais e convite da funcionária (Etapa 11)."""

from __future__ import annotations

import hmac
import html
import re
import unicodedata
from datetime import date, datetime, timedelta
from typing import Any, Callable
from urllib.parse import urlencode

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from salao_bot.config import ConfigSalao
from salao_bot.conversa import agora_no_fuso_salao
from salao_bot.google_oauth import (
    COOKIE_OAUTH_STATE,
    COOKIE_SESSAO_GERENTE,
    ESCOPOS_CONVITE_FUNCIONARIA,
    ESCOPOS_GERENTE,
    ClienteGoogleOAuth,
    ConfigGoogleOAuth,
    CriptografiaTokens,
    ErroCriptografiaToken,
    ErroGoogleOAuth,
    GerenciadorSessaoCookie,
    gerar_token_convite,
    hash_token_convite,
)
from salao_bot.repositorio import ProfissionalRegistro, RepositorioSQLite

CONVITE_VALIDADE_DIAS = 7


def _slug_profissional(nome: str) -> str:
    sem_acento = "".join(
        ch for ch in unicodedata.normalize("NFKD", nome) if not unicodedata.combining(ch)
    )
    slug = re.sub(r"[^a-z0-9]+", "_", sem_acento.strip().lower()).strip("_")
    return f"prof_{slug[:24]}" if slug else "prof_nova"


def _base_url_request(request: Request, config_oauth: ConfigGoogleOAuth | None) -> str:
    if config_oauth and config_oauth.public_base_url:
        return config_oauth.public_base_url
    return str(request.base_url).rstrip("/")


def _eh_https(request: Request, config_oauth: ConfigGoogleOAuth | None) -> bool:
    if config_oauth and config_oauth.public_base_url:
        return config_oauth.public_base_url.startswith("https://")
    proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "").lower()
    return proto == "https"


def _pagina_simples_html(titulo: str, corpo_html: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{html.escape(titulo)}</title>
  <style>
    body {{
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: #f6f4f0;
      color: #1f1f1f;
      margin: 0;
      padding: 24px 16px;
    }}
    .card {{
      max-width: 480px;
      margin: 32px auto;
      background: #fff;
      border-radius: 16px;
      padding: 28px 24px;
      box-shadow: 0 2px 12px rgba(0, 0, 0, 0.06);
    }}
    h1 {{ font-size: 1.35rem; margin: 0 0 12px; }}
    p {{ font-size: 1rem; line-height: 1.5; color: #444; margin: 0 0 16px; }}
    .btn-google {{
      display: inline-block;
      width: 100%;
      box-sizing: border-box;
      text-align: center;
      padding: 14px 18px;
      border-radius: 10px;
      background: #1a73e8;
      color: #fff;
      text-decoration: none;
      font-weight: 600;
      font-size: 1rem;
    }}
    .aviso {{
      background: #fff3cd;
      color: #664d03;
      padding: 12px 14px;
      border-radius: 10px;
      font-size: 0.95rem;
      margin-bottom: 16px;
    }}
    .ok {{
      background: #e7f6ec;
      color: #14532d;
      padding: 12px 14px;
      border-radius: 10px;
      font-size: 0.95rem;
      margin-bottom: 16px;
    }}
  </style>
</head>
<body>
  <main class="card">
    {corpo_html}
  </main>
</body>
</html>"""


def verificar_acesso_gerente(
    *,
    request: Request,
    token_query: str | None,
    panel_token_esperado: str | None,
    sessao_mgr: GerenciadorSessaoCookie | None,
    manager_emails: set[str],
) -> tuple[bool, str | None, str | None]:
    """Retorna `(autorizado, email_gerente, token_fallback_usado)`.

    Aceita cookie de sessão assinado (se e-mail estiver em `MANAGER_EMAILS`) OU
    `?token=<PANEL_TOKEN>` (fallback de emergência, apenas se definido).
    """
    if sessao_mgr is not None:
        cookie_val = request.cookies.get(COOKIE_SESSAO_GERENTE)
        dados = sessao_mgr.ler_cookie_gerente(cookie_val)
        if dados is not None:
            email = str(dados.get("email") or "").strip().lower()
            if email and email in manager_emails:
                return True, email, None

    if panel_token_esperado and token_query:
        if hmac.compare_digest(token_query, panel_token_esperado):
            return True, None, panel_token_esperado

    return False, None, None


def renderizar_secao_equipe_html(
    *,
    config: ConfigSalao,
    profissionais: list[ProfissionalRegistro],
    data_alvo: date,
    token_query: str | None,
    link_convite_gerado: str | None = None,
    oauth_ativo: bool = False,
) -> str:
    """Renderiza a seção de gestão de profissionais e convites dentro do painel."""
    qs_base: dict[str, str] = {"data": data_alvo.isoformat()}
    if token_query:
        qs_base["token"] = token_query
    qs = urlencode(qs_base)

    banner_convite = ""
    if link_convite_gerado:
        banner_convite = (
            '<div class="alerta alerta-ok" role="status">'
            "Link de convite único gerado (válido por 7 dias). Envie para a profissional:<br>"
            f"<code>{html.escape(link_convite_gerado)}</code>"
            "</div>"
        )

    linhas_prof: list[str] = []
    for p in profissionais:
        if not p.ativa:
            badge_status = "Desativada"
            badge_cal = "Acesso revogado"
            acoes = (
                f'<form method="post" action="/painel/profissionais/{html.escape(p.id)}/reativar?{qs}" '
                f'style="display:inline">'
                '<button type="submit" class="btn-secundario">Reativar</button></form>'
            )
        else:
            badge_status = "Ativa"
            if p.conexao_quebrada:
                badge_cal = "Conexão quebrada — gere novo convite"
            elif p.google_calendar_id and p.refresh_token_enc:
                badge_cal = f"Google Agenda conectado ({html.escape(p.google_email or 'OK')})"
            else:
                badge_cal = "Google Agenda não conectado"

            btn_convite = ""
            if oauth_ativo:
                btn_convite = (
                    f'<form method="post" action="/painel/profissionais/{html.escape(p.id)}/convite?{qs}" '
                    f'style="display:inline;margin-right:8px">'
                    '<button type="submit" class="btn-secundario">Gerar link de convite</button></form>'
                )
            btn_desativar = (
                f'<form method="post" action="/painel/profissionais/{html.escape(p.id)}/desativar?{qs}" '
                f'style="display:inline">'
                '<button type="submit" class="btn-cancelar">Desativar</button></form>'
            )
            acoes = btn_convite + btn_desativar

        folgas_str = ", ".join(p.folgas) if p.folgas else "nenhuma"
        linhas_prof.append(
            f'<div class="cartao-ag">'
            f"<div><strong>{html.escape(p.nome)}</strong> ({badge_status})</div>"
            f'<div class="meta">Folgas: {html.escape(folgas_str)} · Almoço: {html.escape(p.almoco_inicio)}–{html.escape(p.almoco_fim)}</div>'
            f'<div class="meta">Agenda: {badge_cal}</div>'
            f'<div style="margin-top:8px">{acoes}</div>'
            f"</div>"
        )

    checkboxes_servicos = "".join(
        f'<label style="display:inline-block;margin-right:10px;font-size:0.9rem">'
        f'<input type="checkbox" name="servicos" value="{html.escape(s.id)}"> {html.escape(s.nome)}'
        f"</label>"
        for s in config.servicos
    )

    return f"""
    <section class="secao" aria-label="Equipe e profissionais">
      <h2>Equipe / Profissionais</h2>
      {banner_convite}
      {''.join(linhas_prof) or '<p class="vazio">Nenhuma profissional cadastrada.</p>'}
      <details style="margin-top:14px">
        <summary style="cursor:pointer;font-weight:600">+ Cadastrar nova profissional</summary>
        <form method="post" action="/painel/profissionais?{qs}" style="margin-top:12px">
          <div style="margin-bottom:8px">
            <label>Nome:<br><input type="text" name="nome" required style="width:100%;padding:8px"></label>
          </div>
          <div style="margin-bottom:8px">
            Serviços:<br>{checkboxes_servicos}
          </div>
          <div style="margin-bottom:8px">
            <label>Folga na semana (além do domingo):
              <select name="folga_semana" style="padding:6px">
                <option value="seg">Segunda</option>
                <option value="ter">Terça</option>
                <option value="qua">Quarta</option>
                <option value="qui">Quinta</option>
                <option value="sex">Sexta</option>
                <option value="">Nenhuma</option>
              </select>
            </label>
          </div>
          <div style="margin-bottom:10px">
            <label>Almoço: <input type="time" name="almoco_inicio" value="12:00" required> até
            <input type="time" name="almoco_fim" value="13:00" required></label>
          </div>
          <button type="submit" class="btn-secundario">Salvar profissional</button>
        </form>
      </details>
    </section>
    """


def registrar_rotas_google_e_equipe(
    app: FastAPI,
    *,
    config: ConfigSalao,
    repo: RepositorioSQLite,
    panel_token_esperado: str | None,
    config_oauth: ConfigGoogleOAuth | None,
    cliente_oauth: ClienteGoogleOAuth | None,
    sessao_mgr: GerenciadorSessaoCookie | None,
    manager_emails: set[str],
    criptografia: CriptografiaTokens | None,
    relogio: Callable[[], datetime] | None = None,
) -> None:
    """Registra rotas de login Google para gerentes, CRUD de equipe e convite de funcionárias."""

    def _agora() -> datetime:
        return relogio() if relogio is not None else agora_no_fuso_salao(config)

    def _exigir_gerente(request: Request, token: str | None) -> tuple[str | None, str | None]:
        ok, email, tok = verificar_acesso_gerente(
            request=request,
            token_query=token,
            panel_token_esperado=panel_token_esperado,
            sessao_mgr=sessao_mgr,
            manager_emails=manager_emails,
        )
        if not ok:
            raise HTTPException(
                status_code=401,
                detail="Acesso restrito às gerentes. Faça login com Google ou use o token do painel.",
            )
        return email, tok

    def _url_painel_destino(token_fallback: str | None, data_str: str | None, **extras: str) -> str:
        params: dict[str, str] = {}
        if token_fallback:
            params["token"] = token_fallback
        if data_str:
            params["data"] = data_str
        params.update(extras)
        return f"/painel?{urlencode(params)}" if params else "/painel"

    # --- Login Google das gerentes ---

    @app.get("/login", response_class=HTMLResponse)
    def pagina_login() -> HTMLResponse:
        if cliente_oauth is None or sessao_mgr is None:
            return HTMLResponse(
                _pagina_simples_html(
                    f"Acesso — {config.salao.nome}",
                    f"<h1>{html.escape(config.salao.nome)}</h1>"
                    "<p>Use o link completo com o token do painel para acessar.</p>",
                ),
                status_code=200,
            )
        return HTMLResponse(
            _pagina_simples_html(
                f"Entrar — {config.salao.nome}",
                f"<h1>Painel de gerência — {html.escape(config.salao.nome)}</h1>"
                "<p>Acesso restrito às gerentes autorizadas.</p>"
                '<a class="btn-google" href="/auth/google/login">Entrar com Google</a>',
            ),
            status_code=200,
        )

    if cliente_oauth is not None and sessao_mgr is not None:

        @app.get("/auth/google/login")
        def auth_google_login(request: Request) -> RedirectResponse:
            state = sessao_mgr.criar_state_oauth(fluxo="gerente")
            redirect_uri = f"{_base_url_request(request, config_oauth)}/auth/google/callback"
            url_google = cliente_oauth.montar_url_autorizacao(
                redirect_uri=redirect_uri,
                escopos=ESCOPOS_GERENTE,
                state=state,
            )
            resp = RedirectResponse(url=url_google, status_code=302)
            resp.set_cookie(
                key=COOKIE_OAUTH_STATE,
                value=state,
                httponly=True,
                secure=_eh_https(request, config_oauth),
                samesite="lax",
                max_age=600,
            )
            return resp

        @app.get("/auth/google/callback")
        def auth_google_callback(
            request: Request,
            code: str | None = Query(default=None),
            state: str | None = Query(default=None),
            error: str | None = Query(default=None),
        ):
            if error or not code:
                return HTMLResponse(
                    _pagina_simples_html(
                        "Login cancelado",
                        "<h1>Login não concluído</h1>"
                        "<p>Não foi possível autenticar com o Google. Tente novamente.</p>"
                        '<a class="btn-google" href="/login">Voltar</a>',
                    ),
                    status_code=400,
                )

            state_cookie = request.cookies.get(COOKIE_OAUTH_STATE)
            validado = sessao_mgr.validar_state_oauth(
                state_query=state,
                state_cookie=state_cookie,
                fluxo_esperado="gerente",
            )
            if validado is None:
                return HTMLResponse(
                    _pagina_simples_html(
                        "Sessão inválida",
                        "<h1>Verificação de segurança falhou</h1>"
                        "<p>Tente entrar novamente pela página de login.</p>"
                        '<a class="btn-google" href="/login">Tentar novamente</a>',
                    ),
                    status_code=400,
                )

            redirect_uri = f"{_base_url_request(request, config_oauth)}/auth/google/callback"
            try:
                tokens = cliente_oauth.trocar_code_por_tokens(code=code, redirect_uri=redirect_uri)
                perfil = cliente_oauth.obter_userinfo(access_token=tokens.access_token)
            except ErroGoogleOAuth:
                return HTMLResponse(
                    _pagina_simples_html(
                        "Erro ao autenticar",
                        "<h1>Não foi possível validar sua conta Google</h1>"
                        "<p>Tente novamente em alguns instantes.</p>",
                    ),
                    status_code=502,
                )

            if perfil.email.lower() not in manager_emails:
                resp_negado = HTMLResponse(
                    _pagina_simples_html(
                        "Acesso restrito",
                        f"<h1>Acesso restrito — {html.escape(config.salao.nome)}</h1>"
                        "<p>Esta conta Google não está autorizada como gerente do painel.</p>",
                    ),
                    status_code=403,
                )
                resp_negado.delete_cookie(COOKIE_OAUTH_STATE)
                return resp_negado

            cookie_val = sessao_mgr.criar_cookie_gerente(
                email=perfil.email,
                nome=perfil.nome,
            )
            resp = RedirectResponse(url="/painel", status_code=303)
            resp.delete_cookie(COOKIE_OAUTH_STATE)
            resp.set_cookie(
                key=COOKIE_SESSAO_GERENTE,
                value=cookie_val,
                httponly=True,
                secure=_eh_https(request, config_oauth),
                samesite="lax",
                max_age=8 * 3600,
            )
            return resp

        @app.post("/auth/logout")
        def auth_logout() -> RedirectResponse:
            resp = RedirectResponse(url="/login", status_code=303)
            resp.delete_cookie(COOKIE_SESSAO_GERENTE)
            return resp

    # --- CRUD de profissionais e geração de convites no painel (só gerentes) ---

    @app.post("/painel/profissionais")
    async def cadastrar_profissional(
        request: Request,
        token: str | None = Query(default=None),
        data: str | None = Query(default=None),
    ) -> RedirectResponse:
        _, tok_fallback = _exigir_gerente(request, token)
        form = await request.form()
        nome = str(form.get("nome") or "").strip()
        servicos_raw = [str(v).strip() for v in form.getlist("servicos") if str(v).strip()]
        folga_semana = str(form.get("folga_semana") or "").strip()
        almoco_inicio = str(form.get("almoco_inicio") or "12:00").strip()
        almoco_fim = str(form.get("almoco_fim") or "13:00").strip()

        if not nome:
            raise HTTPException(status_code=400, detail="Informe o nome da profissional.")
        ids_servicos_validos = {s.id for s in config.servicos}
        servicos = [s for s in servicos_raw if s in ids_servicos_validos]
        if not servicos:
            raise HTTPException(status_code=400, detail="Selecione ao menos um serviço válido.")

        folgas = ["dom"]
        if folga_semana in {"seg", "ter", "qua", "qui", "sex", "sab"}:
            folgas.append(folga_semana)

        base_id = _slug_profissional(nome)
        prof_id = base_id
        sufixo = 2
        while repo.obter_profissional(prof_id) is not None:
            prof_id = f"{base_id}_{sufixo}"
            sufixo += 1

        repo.criar_profissional(
            profissional_id=prof_id,
            nome=nome,
            servicos=servicos,
            folgas=folgas,
            almoco_inicio=almoco_inicio,
            almoco_fim=almoco_fim,
            agora=_agora(),
        )
        return RedirectResponse(
            url=_url_painel_destino(tok_fallback, data, aviso="prof_criada"),
            status_code=303,
        )

    @app.post("/painel/profissionais/{prof_id}/desativar")
    def desativar_profissional_rota(
        prof_id: str,
        request: Request,
        token: str | None = Query(default=None),
        data: str | None = Query(default=None),
    ) -> RedirectResponse:
        _, tok_fallback = _exigir_gerente(request, token)
        atualizada = repo.desativar_profissional(prof_id, _agora())
        if atualizada is None:
            raise HTTPException(status_code=404, detail="Profissional não encontrada.")
        return RedirectResponse(
            url=_url_painel_destino(tok_fallback, data, aviso="prof_desativada"),
            status_code=303,
        )

    @app.post("/painel/profissionais/{prof_id}/reativar")
    def reativar_profissional_rota(
        prof_id: str,
        request: Request,
        token: str | None = Query(default=None),
        data: str | None = Query(default=None),
    ) -> RedirectResponse:
        _, tok_fallback = _exigir_gerente(request, token)
        atualizada = repo.reativar_profissional(prof_id, _agora())
        if atualizada is None:
            raise HTTPException(status_code=404, detail="Profissional não encontrada.")
        return RedirectResponse(
            url=_url_painel_destino(tok_fallback, data, aviso="prof_reativada"),
            status_code=303,
        )

    @app.post("/painel/profissionais/{prof_id}/convite")
    def gerar_convite_profissional_rota(
        prof_id: str,
        request: Request,
        token: str | None = Query(default=None),
        data: str | None = Query(default=None),
    ) -> RedirectResponse:
        _, tok_fallback = _exigir_gerente(request, token)
        agora = _agora()
        token_puro, token_hash = gerar_token_convite()
        ok = repo.salvar_convite_profissional(
            prof_id,
            token_hash=token_hash,
            expira_em=agora + timedelta(days=CONVITE_VALIDADE_DIAS),
            agora=agora,
        )
        if not ok:
            raise HTTPException(status_code=404, detail="Profissional ativa não encontrada.")
        link_convite = f"{_base_url_request(request, config_oauth)}/convite/{token_puro}"
        return RedirectResponse(
            url=_url_painel_destino(tok_fallback, data, aviso="convite_gerado", convite_link=link_convite),
            status_code=303,
        )

    # --- Fluxo público de convite da funcionária (/convite/<token>) ---

    def _validar_convite_por_hash(token_hash: str) -> tuple[ProfissionalRegistro | None, str | None]:
        prof = repo.obter_profissional_por_convite_hash(token_hash)
        if prof is None or not prof.ativa:
            return None, "invalido"
        if prof.convite_usado_em is not None:
            return None, "usado"
        if prof.convite_expira_em is None or _agora() > prof.convite_expira_em:
            return None, "expirado"
        return prof, None

    def _pagina_convite_invalido(motivo: str) -> HTMLResponse:
        if motivo == "usado":
            msg = "Este link de convite já foi utilizado."
        elif motivo == "expirado":
            msg = "Este link de convite expirou."
        else:
            msg = "Este link de convite não é válido."
        return HTMLResponse(
            _pagina_simples_html(
                f"Convite indisponível — {config.salao.nome}",
                f"<h1>Convite indisponível</h1>"
                f'<div class="aviso">{html.escape(msg)}</div>'
                f"<p>Peça um novo link de convite à gerência do {html.escape(config.salao.nome)}.</p>",
            ),
            status_code=410 if motivo in {"usado", "expirado"} else 404,
        )

    @app.get("/convite/callback")
    def convite_google_callback(
        request: Request,
        code: str | None = Query(default=None),
        state: str | None = Query(default=None),
        error: str | None = Query(default=None),
    ) -> HTMLResponse:
        if cliente_oauth is None or sessao_mgr is None:
            return HTMLResponse(
                _pagina_simples_html(
                    "Integração indisponível",
                    "<h1>Conexão Google não configurada</h1>"
                    "<p>Avise a gerência que o login com Google não está configurado neste servidor.</p>",
                ),
                status_code=503,
            )

        if criptografia is None:
            return HTMLResponse(
                _pagina_simples_html(
                    "Configuração pendente",
                    "<h1>Não foi possível conectar com segurança</h1>"
                    "<p>A chave TOKEN_ENCRYPTION_KEY não está configurada no servidor. Avise a gerência.</p>",
                ),
                status_code=503,
            )

        if error or not code:
            return HTMLResponse(
                _pagina_simples_html(
                    "Conexão cancelada",
                    "<h1>Conexão não concluída</h1>"
                    "<p>Você pode abrir o link de convite novamente quando quiser conectar seu Google Agenda.</p>",
                ),
                status_code=400,
            )

        state_cookie = request.cookies.get(COOKIE_OAUTH_STATE)
        validado = sessao_mgr.validar_state_oauth(
            state_query=state,
            state_cookie=state_cookie,
            fluxo_esperado="convite",
        )
        if validado is None or not validado.get("convite_hash"):
            return HTMLResponse(
                _pagina_simples_html(
                    "Verificação inválida",
                    "<h1>Verificação de segurança falhou</h1>"
                    "<p>Abra novamente o link de convite enviado pela gerência.</p>",
                ),
                status_code=400,
            )

        prof, erro_convite = _validar_convite_por_hash(str(validado["convite_hash"]))
        if erro_convite is not None or prof is None:
            return _pagina_convite_invalido(erro_convite or "invalido")

        redirect_uri = f"{_base_url_request(request, config_oauth)}/convite/callback"
        try:
            tokens = cliente_oauth.trocar_code_por_tokens(code=code, redirect_uri=redirect_uri)
            if not tokens.refresh_token:
                return HTMLResponse(
                    _pagina_simples_html(
                        "Permissão incompleta",
                        "<h1>Faltou permissão de sincronização contínua</h1>"
                        "<p>Tente conectar novamente aceitando o acesso ao calendário.</p>",
                    ),
                    status_code=400,
                )
            perfil = cliente_oauth.obter_userinfo(access_token=tokens.access_token)
            calendar_id = cliente_oauth.criar_calendario_secundario(
                access_token=tokens.access_token,
                resumo=config.salao.nome,
                fuso_horario=config.salao.fuso_horario,
            )
            refresh_enc = criptografia.criptografar(tokens.refresh_token)
        except (ErroGoogleOAuth, ErroCriptografiaToken):
            return HTMLResponse(
                _pagina_simples_html(
                    "Erro na conexão",
                    "<h1>Não foi possível conectar seu Google Agenda</h1>"
                    "<p>Tente novamente pelo link de convite ou avise a gerência.</p>",
                ),
                status_code=502,
            )

        repo.concluir_conexao_google_profissional(
            prof.id,
            google_email=perfil.email,
            google_calendar_id=calendar_id,
            refresh_token_enc=refresh_enc,
            agora=_agora(),
        )
        resp = HTMLResponse(
            _pagina_simples_html(
                f"Agenda conectada — {config.salao.nome}",
                f"<h1>Tudo pronto, {html.escape(prof.nome)}!</h1>"
                f'<div class="ok">Seu Google Agenda foi conectado com sucesso ao {html.escape(config.salao.nome)}.</div>'
                "<p>Os novos horários marcados pelo WhatsApp vão aparecer automaticamente na agenda "
                f"<strong>{html.escape(config.salao.nome)}</strong> do seu celular.</p>",
            ),
            status_code=200,
        )
        resp.delete_cookie(COOKIE_OAUTH_STATE)
        return resp

    @app.get("/convite/{token_puro}")
    def pagina_convite(token_puro: str) -> HTMLResponse:
        prof, erro = _validar_convite_por_hash(hash_token_convite(token_puro))
        if erro is not None or prof is None:
            return _pagina_convite_invalido(erro or "invalido")

        if criptografia is None:
            return HTMLResponse(
                _pagina_simples_html(
                    f"Convite — {config.salao.nome}",
                    f"<h1>Olá, {html.escape(prof.nome)}</h1>"
                    '<div class="aviso">Não é possível conectar agora: a chave TOKEN_ENCRYPTION_KEY '
                    "precisa ser configurada no servidor pela gerência.</div>",
                ),
                status_code=503,
            )

        if cliente_oauth is None or sessao_mgr is None:
            return HTMLResponse(
                _pagina_simples_html(
                    f"Convite — {config.salao.nome}",
                    f"<h1>Olá, {html.escape(prof.nome)}</h1>"
                    '<div class="aviso">O login com Google ainda não está habilitado neste servidor.</div>',
                ),
                status_code=503,
            )

        return HTMLResponse(
            _pagina_simples_html(
                f"Conectar agenda — {config.salao.nome}",
                f"<h1>Olá, {html.escape(prof.nome)}!</h1>"
                f"<p>Ao conectar sua conta Google, vamos criar um calendário chamado "
                f"<strong>{html.escape(config.salao.nome)}</strong> no seu Google Agenda para você "
                "acompanhar seus horários pelo celular.</p>"
                "<p>Não lemos nem alteramos seus eventos pessoais.</p>"
                f'<a class="btn-google" href="/convite/{html.escape(token_puro)}/iniciar">Entrar com Google</a>',
            ),
            status_code=200,
        )

    @app.get("/convite/{token_puro}/iniciar")
    def iniciar_convite_google(token_puro: str, request: Request):
        token_hash = hash_token_convite(token_puro)
        prof, erro = _validar_convite_por_hash(token_hash)
        if erro is not None or prof is None:
            return _pagina_convite_invalido(erro or "invalido")
        if criptografia is None or cliente_oauth is None or sessao_mgr is None:
            raise HTTPException(
                status_code=503,
                detail="Conexão Google indisponível: verifique GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, SESSION_SECRET e TOKEN_ENCRYPTION_KEY.",
            )

        state = sessao_mgr.criar_state_oauth(fluxo="convite", convite_hash=token_hash)
        redirect_uri = f"{_base_url_request(request, config_oauth)}/convite/callback"
        url_google = cliente_oauth.montar_url_autorizacao(
            redirect_uri=redirect_uri,
            escopos=ESCOPOS_CONVITE_FUNCIONARIA,
            state=state,
            access_type="offline",
            prompt="consent",
        )
        resp = RedirectResponse(url=url_google, status_code=302)
        resp.set_cookie(
            key=COOKIE_OAUTH_STATE,
            value=state,
            httponly=True,
            secure=_eh_https(request, config_oauth),
            samesite="lax",
            max_age=600,
        )
        return resp
