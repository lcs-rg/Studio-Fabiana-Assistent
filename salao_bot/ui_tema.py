"""Sistema visual unificado do painel web (Etapa 12 — Team Dashboard light/dark).

Sem frameworks externos e sem CDN: HTML, CSS e JS inline enxutos, com:
- Rail lateral estreita só de ícones em telas largas (barra superior compacta no celular)
- Tema claro (#F5F7FA / cards brancos) e escuro (carvão) com alternância em localStorage
  e detecção automática de `prefers-color-scheme`
- Destaque azul `#4468FB`, cards arredondados (`20px`), eyebrows em caixa-alta espaçada
- Avatar de iniciais com paleta pastel determinística por `prof_id`
- Anel circular SVG de ocupação do dia (minutos ocupados / expediente útil)
- Respeito a `prefers-reduced-motion`, foco visível e alvos de toque >= 44px
"""

from __future__ import annotations

import hashlib
import html
from datetime import datetime

# Paleta pastel fixa por profissional: (nome_cor, bg_light, fg_light, bg_dark, fg_dark)
_PALETA_AVATAR: tuple[tuple[str, str, str, str, str], ...] = (
    ("roxo", "#EFE9FF", "#5B21B6", "#2E244D", "#D8B4FE"),
    ("verde", "#E6F7EE", "#166534", "#1C3B2D", "#86EFAC"),
    ("amarelo", "#FEF5DC", "#92400E", "#3F3319", "#FDE68A"),
    ("rosa", "#FCE8F3", "#9D174D", "#452135", "#F9A8D4"),
    ("azul", "#E6EEFF", "#1D4ED8", "#1E2D52", "#93C5FD"),
)


def avatar_profissional(prof_id: str, nome: str) -> dict[str, str]:
    """Deriva iniciais e cor pastel determinística a partir de `prof_id`."""
    partes = [p for p in nome.replace("—", " ").split() if p and p[0].isalnum()]
    if len(partes) >= 2:
        iniciais = (partes[0][0] + partes[1][0]).upper()
    elif partes:
        iniciais = partes[0][:2].upper()
    else:
        iniciais = "PR"

    digest = hashlib.sha256(prof_id.encode("utf-8")).digest()
    nome_cor, bg_l, fg_l, bg_d, fg_d = _PALETA_AVATAR[digest[0] % len(_PALETA_AVATAR)]
    return {
        "iniciais": iniciais,
        "cor": nome_cor,
        "bg_light": bg_l,
        "fg_light": fg_l,
        "bg_dark": bg_d,
        "fg_dark": fg_d,
    }


def mascarar_telefone(telefone: str) -> str:
    """Mascara o número na exibição visual mantendo os 4 últimos dígitos."""
    digitos = "".join(ch for ch in telefone if ch.isdigit())
    if len(digitos) >= 4:
        return f"•••• {digitos[-4:]}"
    return "••••"


def calcular_ocupacao_dia(
    minutos_ocupados: int,
    expediente_inicio: object | None,
    expediente_fim: object | None,
    almoco_inicio: object | None = None,
    almoco_fim: object | None = None,
) -> int:
    """Calcula percentual inteiro (0..100) de ocupação sobre os minutos úteis do dia."""
    if expediente_inicio is None or expediente_fim is None:
        return 0
    hoje = datetime(2026, 1, 1)
    total_min = int(
        (datetime.combine(hoje.date(), expediente_fim) - datetime.combine(hoje.date(), expediente_inicio)).total_seconds()
        // 60
    )
    if almoco_inicio is not None and almoco_fim is not None:
        alm_min = int(
            (datetime.combine(hoje.date(), almoco_fim) - datetime.combine(hoje.date(), almoco_inicio)).total_seconds()
            // 60
        )
        total_min = max(0, total_min - max(0, alm_min))
    if total_min <= 0:
        return 0
    return max(0, min(100, round((minutos_ocupados / total_min) * 100)))


def renderizar_anel_ocupacao_svg(percentual: int) -> str:
    """Renderiza anel circular SVG de ocupação do dia (0..100%)."""
    pct = max(0, min(100, int(percentual)))
    raio = 20
    circunferencia = 2 * 3.14159265 * raio
    offset = circunferencia * (1 - pct / 100.0)
    return (
        f'<div class="anel-wrap" aria-label="Ocupação do dia: {pct}%" title="Ocupação do dia: {pct}%">'
        f'<svg class="anel-svg" width="52" height="52" viewBox="0 0 52 52" aria-hidden="true">'
        f'<circle class="anel-trilha" cx="26" cy="26" r="{raio}" fill="none" stroke-width="5"></circle>'
        f'<circle class="anel-prog" cx="26" cy="26" r="{raio}" fill="none" stroke-width="5" '
        f'stroke-dasharray="{circunferencia:.2f}" stroke-dashoffset="{offset:.2f}" '
        f'stroke-linecap="round" transform="rotate(-90 26 26)"></circle>'
        f"</svg>"
        f'<span class="anel-valor">{pct}%</span>'
        f"</div>"
    )


SCRIPT_TEMA_INIT = """<script>
(function(){
  try {
    var salvo = localStorage.getItem("studio_panel_theme");
    if (salvo === "dark" || salvo === "light") {
      document.documentElement.setAttribute("data-theme", salvo);
    } else if (window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches) {
      document.documentElement.setAttribute("data-theme", "dark");
    } else {
      document.documentElement.setAttribute("data-theme", "light");
    }
  } catch (e) {}
})();
</script>"""

SCRIPT_TEMA_TOGGLE = """<script>
(function(){
  function atualizarBotao() {
    var tema = document.documentElement.getAttribute("data-theme") || "light";
    var btns = document.querySelectorAll("[data-theme-toggle]");
    btns.forEach(function(btn) {
      btn.setAttribute("aria-pressed", tema === "dark" ? "true" : "false");
      btn.setAttribute("title", tema === "dark" ? "Mudar para tema claro" : "Mudar para tema escuro");
    });
  }
  document.addEventListener("click", function(ev) {
    var btn = ev.target.closest("[data-theme-toggle]");
    if (!btn) return;
    var atual = document.documentElement.getAttribute("data-theme") || "light";
    var proximo = atual === "dark" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", proximo);
    try { localStorage.setItem("studio_panel_theme", proximo); } catch (e) {}
    atualizarBotao();
  });
  atualizarBotao();
})();
</script>"""


CSS_TEMA_PAINEL = """
:root {
  --bg: #F5F7FA;
  --surface: #FFFFFF;
  --surface-2: #EEF2F7;
  --text: #111418;
  --muted: #667085;
  --accent: #4468FB;
  --accent-hover: #3454DA;
  --accent-soft: rgba(68, 104, 251, 0.12);
  --danger: #D92D20;
  --danger-soft: rgba(217, 45, 32, 0.10);
  --success: #15803D;
  --success-soft: rgba(21, 128, 61, 0.12);
  --warn: #B45309;
  --warn-soft: rgba(180, 83, 9, 0.12);
  --border-subtle: rgba(17, 20, 24, 0.06);
  --shadow: 0 2px 14px rgba(17, 20, 24, 0.04);
  --ring-track: #E5E9F2;
  --radius-card: 20px;
}
[data-theme="dark"] {
  --bg: #0E1015;
  --surface: #171A21;
  --surface-2: #202530;
  --text: #F2F4F8;
  --muted: #98A2B3;
  --accent: #4468FB;
  --accent-hover: #5A7BFF;
  --accent-soft: rgba(68, 104, 251, 0.22);
  --danger: #F97066;
  --danger-soft: rgba(249, 112, 102, 0.16);
  --success: #4ADE80;
  --success-soft: rgba(74, 222, 128, 0.16);
  --warn: #FBBF24;
  --warn-soft: rgba(251, 191, 36, 0.16);
  --border-subtle: rgba(255, 255, 255, 0.07);
  --shadow: 0 2px 16px rgba(0, 0, 0, 0.28);
  --ring-track: #2A303D;
}
* { box-sizing: border-box; }
html, body {
  margin: 0;
  padding: 0;
  background: var(--bg);
  color: var(--text);
  font-family: -apple-system, BlinkMacSystemFont, "Inter", "Segoe UI", Roboto, sans-serif;
  font-size: 15px;
  line-height: 1.45;
  -webkit-font-smoothing: antialiased;
}
:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: 2px;
}
.app-shell {
  display: flex;
  min-height: 100vh;
}
/* Rail lateral estreita só de ícones em telas largas; barra superior compacta no celular */
.rail {
  width: 76px;
  flex-shrink: 0;
  background: var(--surface);
  border-right: 1px solid var(--border-subtle);
  display: flex;
  flex-direction: column;
  align-items: center;
  padding: 18px 10px;
  gap: 12px;
  position: sticky;
  top: 0;
  height: 100vh;
}
.rail-brand {
  width: 44px;
  height: 44px;
  border-radius: 14px;
  background: var(--accent-soft);
  color: var(--accent);
  display: grid;
  place-items: center;
  font-weight: 800;
  font-size: 0.9rem;
  letter-spacing: 0.04em;
  margin-bottom: 8px;
}
.rail-nav {
  display: flex;
  flex-direction: column;
  gap: 10px;
  flex: 1;
}
.rail-btn {
  width: 46px;
  height: 46px;
  border-radius: 14px;
  border: 0;
  background: transparent;
  color: var(--muted);
  display: grid;
  place-items: center;
  text-decoration: none;
  cursor: pointer;
  transition: background-color 140ms ease, color 140ms ease;
}
.rail-btn:hover {
  background: var(--surface-2);
  color: var(--text);
}
.rail-btn.ativo {
  background: var(--accent);
  color: #FFFFFF;
}
.rail-footer {
  display: flex;
  flex-direction: column;
  gap: 10px;
  align-items: center;
}
.conteudo {
  flex: 1;
  max-width: 1180px;
  width: 100%;
  margin: 0 auto;
  padding: 24px 24px 48px;
}
.eyebrow {
  font-size: 0.72rem;
  font-weight: 700;
  letter-spacing: 0.09em;
  text-transform: uppercase;
  color: var(--muted);
  margin: 0 0 6px;
}
.topo-header {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: flex-end;
  gap: 16px;
  margin-bottom: 20px;
}
.titulo-pagina {
  font-size: 1.65rem;
  font-weight: 700;
  letter-spacing: -0.02em;
  margin: 0;
}
.subtitulo-meta {
  font-size: 0.9rem;
  color: var(--muted);
  margin: 4px 0 0;
}
/* Alternância segmentada Ontem / Hoje / Amanhã */
.segmented {
  display: inline-flex;
  background: var(--surface);
  padding: 4px;
  border-radius: 14px;
  box-shadow: var(--shadow);
  gap: 4px;
}
.seg-btn {
  min-height: 44px;
  padding: 8px 14px;
  border-radius: 10px;
  text-decoration: none;
  color: var(--muted);
  font-weight: 600;
  font-size: 0.9rem;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  transition: background-color 140ms ease, color 140ms ease;
}
.seg-btn:hover { color: var(--text); background: var(--surface-2); }
.seg-btn.ativo {
  background: var(--accent);
  color: #FFFFFF;
}
/* Stats do dia no topo */
.stats-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 16px;
  margin-bottom: 20px;
}
.card {
  background: var(--surface);
  border-radius: var(--radius-card);
  padding: 20px 22px;
  box-shadow: var(--shadow);
}
.stat-card {
  padding: 18px 20px;
}
.stat-valor {
  font-size: 1.9rem;
  font-weight: 700;
  letter-spacing: -0.02em;
  line-height: 1.1;
  margin: 4px 0 2px;
}
.stat-meta {
  font-size: 0.85rem;
  color: var(--muted);
}
/* Grade principal: Agenda à esquerda, Handoffs + Avisos à direita */
.dashboard-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.75fr) minmax(300px, 1fr);
  gap: 20px;
  align-items: start;
}
.coluna-stack {
  display: flex;
  flex-direction: column;
  gap: 20px;
}
.card-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  margin-bottom: 16px;
}
.card-titulo {
  font-size: 1.15rem;
  font-weight: 700;
  margin: 0;
}
.pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 10px;
  border-radius: 999px;
  font-size: 0.7rem;
  font-weight: 700;
  letter-spacing: 0.06em;
  text-transform: uppercase;
  background: var(--surface-2);
  color: var(--muted);
}
.pill-accent { background: var(--accent-soft); color: var(--accent); }
.pill-ok { background: var(--success-soft); color: var(--success); }
.pill-aviso { background: var(--warn-soft); color: var(--warn); }
.pill-perigo { background: var(--danger-soft); color: var(--danger); }
/* Bloco de profissional dentro da agenda */
.prof-bloco {
  background: var(--surface-2);
  border-radius: 16px;
  padding: 16px 18px;
  margin-bottom: 14px;
}
.prof-bloco:last-child { margin-bottom: 0; }
.prof-topo {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 12px;
}
.prof-id-wrap {
  display: flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
}
.avatar {
  width: 44px;
  height: 44px;
  border-radius: 14px;
  display: grid;
  place-items: center;
  font-weight: 700;
  font-size: 0.92rem;
  flex-shrink: 0;
  background: var(--av-bg-light);
  color: var(--av-fg-light);
}
[data-theme="dark"] .avatar {
  background: var(--av-bg-dark);
  color: var(--av-fg-dark);
}
.prof-nome {
  font-weight: 700;
  font-size: 1rem;
  margin: 0;
}
.prof-meta {
  font-size: 0.82rem;
  color: var(--muted);
  margin-top: 2px;
}
.anel-wrap {
  position: relative;
  width: 52px;
  height: 52px;
  flex-shrink: 0;
  display: grid;
  place-items: center;
}
.anel-svg { display: block; }
.anel-trilha { stroke: var(--ring-track); }
.anel-prog { stroke: var(--accent); }
.anel-valor {
  position: absolute;
  font-size: 0.72rem;
  font-weight: 700;
  color: var(--text);
}
/* Timeline de marcações */
.timeline {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.agendamento {
  background: var(--surface);
  border-radius: 14px;
  padding: 14px 16px;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.ag-principal {
  display: flex;
  align-items: center;
  gap: 14px;
  min-width: 0;
}
.ag-hora-grande {
  font-size: 1.15rem;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
  color: var(--text);
  white-space: nowrap;
}
.ag-detalhes { min-width: 0; }
.ag-servico { font-weight: 600; font-size: 0.95rem; }
.ag-meta { font-size: 0.82rem; color: var(--muted); margin-top: 2px; }
.ag-cancelado {
  opacity: 0.65;
  font-size: 0.84rem;
  padding: 10px 14px;
}
/* Handoffs como card de notificações */
.badge-num {
  min-width: 26px;
  height: 26px;
  padding: 0 8px;
  border-radius: 999px;
  background: var(--accent);
  color: #FFFFFF;
  font-size: 0.8rem;
  font-weight: 700;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}
.handoff-item {
  background: var(--surface-2);
  border-radius: 14px;
  padding: 14px 16px;
  margin-bottom: 10px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.handoff-item:last-child { margin-bottom: 0; }
.handoff-topo {
  display: flex;
  align-items: center;
  gap: 8px;
}
.dot-unread {
  width: 9px;
  height: 9px;
  border-radius: 50%;
  background: var(--accent);
  flex-shrink: 0;
}
.handoff-motivo { font-size: 0.9rem; font-weight: 600; }
.meta { font-size: 0.82rem; color: var(--muted); }
/* Botões com alvo de toque >= 44px */
.btn, .btn-secundario, .btn-cancelar, .btn-perigo, .btn-google {
  min-height: 44px;
  padding: 10px 16px;
  border-radius: 12px;
  border: 0;
  font-weight: 600;
  font-size: 0.9rem;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  text-decoration: none;
  transition: background-color 140ms ease, opacity 140ms ease;
}
.btn-primario, .btn-google {
  background: var(--accent);
  color: #FFFFFF;
}
.btn-primario:hover, .btn-google:hover { background: var(--accent-hover); }
.btn-secundario {
  background: var(--surface-2);
  color: var(--text);
}
.btn-secundario:hover { opacity: 0.88; }
.btn-perigo, .btn-cancelar {
  background: var(--danger-soft);
  color: var(--danger);
}
.btn-perigo:hover, .btn-cancelar:hover { opacity: 0.88; }
.alerta {
  border-radius: 14px;
  padding: 14px 16px;
  margin-bottom: 16px;
  font-size: 0.92rem;
  word-break: break-word;
}
.alerta-ok { background: var(--success-soft); color: var(--success); }
.alerta-aviso { background: var(--warn-soft); color: var(--warn); }
.vazio { color: var(--muted); font-size: 0.9rem; margin: 6px 0; }
.lista-notifs {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.lista-notifs li {
  background: var(--surface-2);
  border-radius: 12px;
  padding: 10px 12px;
  font-size: 0.84rem;
}
/* Equipe / Profissionais */
.equipe-secao { margin-top: 24px; }
.equipe-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(280px, 1fr));
  gap: 14px;
}
.cartao-ag {
  background: var(--surface-2);
  border-radius: 16px;
  padding: 16px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.form-campo {
  width: 100%;
  min-height: 44px;
  padding: 10px 12px;
  border-radius: 10px;
  border: 1px solid var(--border-subtle);
  background: var(--surface);
  color: var(--text);
  font-size: 0.95rem;
}
/* Página centrada (login / convite) */
.auth-wrap {
  min-height: 100vh;
  display: grid;
  place-items: center;
  padding: 24px 16px;
}
.auth-card {
  width: 100%;
  max-width: 440px;
  background: var(--surface);
  border-radius: var(--radius-card);
  padding: 28px 26px;
  box-shadow: var(--shadow);
}
.auth-topo {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 14px;
}
@media (max-width: 860px) {
  .app-shell { flex-direction: column; }
  .rail {
    width: 100%;
    height: auto;
    position: sticky;
    top: 0;
    z-index: 20;
    flex-direction: row;
    justify-content: space-between;
    padding: 10px 14px;
    border-right: 0;
    border-bottom: 1px solid var(--border-subtle);
  }
  .rail-brand { margin-bottom: 0; }
  .rail-nav, .rail-footer { flex-direction: row; flex: 0; }
  .conteudo { padding: 16px 14px 40px; }
  .stats-grid { grid-template-columns: 1fr; gap: 10px; }
  .dashboard-grid { grid-template-columns: 1fr; }
}
@media (prefers-reduced-motion: reduce) {
  *, *::before, *::after {
    transition: none !important;
    animation: none !important;
  }
}
"""

_ICONE_AGENDA = (
    '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
    'stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
    '<rect x="3" y="4" width="18" height="18" rx="3"></rect>'
    '<line x1="16" y1="2" x2="16" y2="6"></line>'
    '<line x1="8" y1="2" x2="8" y2="6"></line>'
    '<line x1="3" y1="10" x2="21" y2="10"></line></svg>'
)
_ICONE_EQUIPE = (
    '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
    'stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
    '<path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"></path>'
    '<circle cx="9" cy="7" r="4"></circle>'
    '<path d="M23 21v-2a4 4 0 0 0-3-3.87"></path>'
    '<path d="M16 3.13a4 4 0 0 1 0 7.75"></path></svg>'
)
_ICONE_TEMA = (
    '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
    'stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
    '<circle cx="12" cy="12" r="4"></circle>'
    '<path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"></path></svg>'
)
_ICONE_SAIR = (
    '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
    'stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
    '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"></path>'
    '<polyline points="16 17 21 12 16 7"></polyline>'
    '<line x1="21" y1="12" x2="9" y2="12"></line></svg>'
)


def renderizar_rail_lateral(*, ativo: str = "agenda", oauth_ativo: bool = False) -> str:
    """Renderiza a rail lateral de ícones (Agenda, Equipe, Tema, Login/Sair)."""
    cls_agenda = "rail-btn ativo" if ativo == "agenda" else "rail-btn"
    cls_equipe = "rail-btn ativo" if ativo == "equipe" else "rail-btn"

    if oauth_ativo:
        acao_conta = (
            '<form method="post" action="/auth/logout" style="margin:0">'
            f'<button type="submit" class="rail-btn" title="Sair" aria-label="Sair">{_ICONE_SAIR}</button>'
            "</form>"
        )
    else:
        acao_conta = (
            f'<a href="/login" class="rail-btn" title="Acesso" aria-label="Acesso">{_ICONE_SAIR}</a>'
        )

    return f"""
    <aside class="rail" aria-label="Navegação principal">
      <div class="rail-brand" title="Studio Fabiana Rocha">FR</div>
      <nav class="rail-nav">
        <a href="#agenda" class="{cls_agenda}" title="Agenda do dia" aria-label="Agenda do dia" aria-current="page">{_ICONE_AGENDA}</a>
        <a href="#equipe" class="{cls_equipe}" title="Equipe e profissionais" aria-label="Equipe e profissionais">{_ICONE_EQUIPE}</a>
      </nav>
      <div class="rail-footer">
        <button type="button" class="rail-btn" data-theme-toggle="true" aria-label="Alternar tema claro e escuro" title="Alternar tema">{_ICONE_TEMA}</button>
        {acao_conta}
      </div>
    </aside>
    """


def renderizar_pagina_autenticacao(titulo: str, eyebrow: str, corpo_html: str) -> str:
    """Renderiza páginas de login, convite e avisos com o mesmo sistema visual light/dark."""
    return f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{html.escape(titulo)}</title>
  {SCRIPT_TEMA_INIT}
  <style>{CSS_TEMA_PAINEL}</style>
</head>
<body>
  <div class="auth-wrap">
    <main class="auth-card">
      <div class="auth-topo">
        <span class="eyebrow" style="margin:0">{html.escape(eyebrow)}</span>
        <button type="button" class="rail-btn" data-theme-toggle="true" aria-label="Alternar tema claro e escuro" title="Alternar tema">{_ICONE_TEMA}</button>
      </div>
      {corpo_html}
    </main>
  </div>
  {SCRIPT_TEMA_TOGGLE}
</body>
</html>"""
