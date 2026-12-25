"""Feed iCalendar (RFC 5545) e links diretos para o Google Agenda (Etapa 15).

Permite ao dono/gerência:
1. Assinar a agenda confirmada via `GET /agenda.ics?token=<PANEL_TOKEN>` no
   Google Agenda ("Outras agendas" -> "Adicionar por URL").
2. Adicionar um agendamento individual com 1 clique via template oficial do
   Google Agenda (`https://calendar.google.com/calendar/render?action=TEMPLATE`).

Privacidade: nunca expõe o telefone completo da cliente no feed ou no link —
apenas o telefone mascarado e o código do agendamento.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

from salao_bot.config import ConfigSalao
from salao_bot.repositorio import AgendamentoRegistro
from salao_bot.ui_tema import mascarar_telefone

_URL_GOOGLE_CALENDAR_TEMPLATE = "https://calendar.google.com/calendar/render"


def escapar_texto_ics(texto: str) -> str:
    """Escapa caracteres reservados em propriedades TEXT conforme RFC 5545 §3.3.11."""
    normalizado = texto.replace("\r\n", "\n").replace("\r", "\n")
    return (
        normalizado.replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\n", "\\n")
    )


def dobrar_linha_ics(linha: str, max_octets: int = 75) -> str:
    """Dobra linhas acima de 75 octetos UTF-8 conforme RFC 5545 §3.1 (CRLF + espaço)."""
    if len(linha.encode("utf-8")) <= max_octets:
        return linha

    partes: list[str] = []
    atual = ""
    limite_atual = max_octets
    for ch in linha:
        candidato = atual + ch
        if len(candidato.encode("utf-8")) > limite_atual and atual:
            partes.append(atual)
            atual = ch
            # Linhas de continuação começam com 1 espaço (1 octeto)
            limite_atual = max_octets - 1
        else:
            atual = candidato
    if atual:
        partes.append(atual)
    return "\r\n ".join(partes)


def gerar_link_google_calendar(
    *,
    nome_salao: str,
    servico_nome: str,
    profissional_nome: str,
    inicio: datetime,
    duracao_minutos: int,
    codigo: str,
    telefone_mascarado: str,
    fuso_horario: str = "America/Fortaleza",
) -> str:
    """Gera URL oficial do Google Agenda para criar evento com 1 clique."""
    fim = inicio + timedelta(minutes=duracao_minutos)
    params = {
        "action": "TEMPLATE",
        "text": f"{servico_nome} — {profissional_nome} ({nome_salao})",
        "dates": f"{inicio.strftime('%Y%m%dT%H%M%S')}/{fim.strftime('%Y%m%dT%H%M%S')}",
        "ctz": fuso_horario,
        "details": (
            f"Código: {codigo}\n"
            f"Cliente: {telefone_mascarado}\n"
            "Status: Confirmado"
        ),
    }
    return f"{_URL_GOOGLE_CALENDAR_TEMPLATE}?{urlencode(params)}"


def gerar_feed_ics(
    *,
    config: ConfigSalao,
    agendamentos: list[AgendamentoRegistro],
    nomes_profissionais: Mapping[str, str] | None = None,
    agora_utc: datetime | None = None,
) -> str:
    """Gera documento iCalendar (RFC 5545) contendo apenas agendamentos confirmados."""
    fuso = config.salao.fuso_horario
    servicos_por_id = {s.id: s.nome for s in config.servicos}
    profs_por_id = {p.id: p.nome for p in config.profissionais}
    if nomes_profissionais:
        profs_por_id.update(nomes_profissionais)

    ref_utc = agora_utc or datetime.now(timezone.utc)
    if ref_utc.tzinfo is not None:
        ref_utc = ref_utc.astimezone(timezone.utc)
    dtstamp = ref_utc.strftime("%Y%m%dT%H%M%SZ")

    linhas: list[str] = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Studio Fabiana Rocha//Salao Bot//PT-BR",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{escapar_texto_ics(config.salao.nome)}",
        f"X-WR-TIMEZONE:{escapar_texto_ics(fuso)}",
    ]

    # Bloco VTIMEZONE válido para America/Fortaleza (UTC-3 fixo, sem horário de verão)
    if fuso == "America/Fortaleza":
        linhas.extend(
            [
                "BEGIN:VTIMEZONE",
                "TZID:America/Fortaleza",
                "X-LIC-LOCATION:America/Fortaleza",
                "BEGIN:STANDARD",
                "TZOFFSETFROM:-0300",
                "TZOFFSETTO:-0300",
                "TZNAME:-03",
                "DTSTART:19700101T000000",
                "END:STANDARD",
                "END:VTIMEZONE",
            ]
        )

    for ag in agendamentos:
        if ag.status != "confirmado":
            continue
        srv_nome = servicos_por_id.get(ag.servico_id, ag.servico_id)
        prof_nome = profs_por_id.get(ag.profissional_id, ag.profissional_id)
        fim = ag.inicio + timedelta(minutes=ag.duracao_minutos)
        tel_mascarado = mascarar_telefone(ag.telefone)
        resumo = f"{srv_nome} — {prof_nome} ({config.salao.nome})"
        descricao = (
            f"Código: {ag.codigo}\n"
            f"Cliente: {tel_mascarado}\n"
            "Status: Confirmado"
        )
        linhas.extend(
            [
                "BEGIN:VEVENT",
                f"UID:{ag.codigo}@studio-fabiana-rocha",
                f"DTSTAMP:{dtstamp}",
                f"DTSTART;TZID={fuso}:{ag.inicio.strftime('%Y%m%dT%H%M%S')}",
                f"DTEND;TZID={fuso}:{fim.strftime('%Y%m%dT%H%M%S')}",
                f"SUMMARY:{escapar_texto_ics(resumo)}",
                f"DESCRIPTION:{escapar_texto_ics(descricao)}",
                "STATUS:CONFIRMED",
                "END:VEVENT",
            ]
        )

    linhas.append("END:VCALENDAR")
    dobradas = [dobrar_linha_ics(linha) for linha in linhas]
    return "\r\n".join(dobradas) + "\r\n"
