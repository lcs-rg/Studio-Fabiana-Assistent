"""RAG local sobre documentos Markdown em `docs/conhecimento/` (Etapa 18).

Características:
- Recuperação 100% local em Python puro usando BM25 (sem custo, sem API externa,
  sem chave obrigatória).
- Resposta extrativa curta e acolhedora, baseada exclusivamente nos trechos
  recuperados dos documentos — nunca inventa preço, horário livre ou serviço.
- Limiar mínimo de relevância: abaixo dele, admite honestamente que não sabe e
  oferece `atendente` ou `menu`.
- Ponto de extensão opcional (`gerador_llm`) documentado para plugar um LLM
  futuro via variável de ambiente sem alterar o fluxo determinístico.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

_STOPWORDS_PT = {
    "a",
    "ao",
    "aos",
    "as",
    "ate",
    "com",
    "como",
    "da",
    "das",
    "de",
    "do",
    "dos",
    "e",
    "eh",
    "ela",
    "ele",
    "em",
    "entre",
    "era",
    "essa",
    "esse",
    "esta",
    "estao",
    "este",
    "eu",
    "fabiana",
    "faz",
    "fazem",
    "fazer",
    "foi",
    "gostaria",
    "ha",
    "isso",
    "ja",
    "la",
    "mais",
    "mas",
    "me",
    "meu",
    "minha",
    "muito",
    "na",
    "nao",
    "nas",
    "no",
    "nos",
    "nosso",
    "nossa",
    "o",
    "oi",
    "ola",
    "os",
    "ou",
    "para",
    "pela",
    "pelo",
    "pode",
    "podem",
    "por",
    "pra",
    "pro",
    "quais",
    "qual",
    "quando",
    "quanto",
    "que",
    "quem",
    "quero",
    "rocha",
    "saber",
    "salao",
    "se",
    "sem",
    "ser",
    "seu",
    "sobre",
    "so",
    "studio",
    "sua",
    "tambem",
    "tem",
    "ter",
    "tudo",
    "um",
    "uma",
    "uns",
    "umas",
    "vai",
    "voce",
    "voces",
    "custa",
    "custam",
    "ta",
    "sai",
    "fica",
    "ficam",
}

_TERMOS_PRECO_GENERICOS = {"preco", "precos", "valor", "valores", "tabela"}

_SINONIMOS_CONSULTA: dict[str, tuple[str, ...]] = {
    "pix": ("pagamento", "formas"),
    "cartao": ("pagamento", "credito", "debito"),
    "dinheiro": ("pagamento",),
    "parcela": ("pagamento", "parcelamento"),
    "parcelam": ("pagamento", "parcelamento"),
    "onde": ("endereco", "localizacao"),
    "local": ("endereco", "localizacao"),
    "abre": ("horario", "funcionamento", "expediente"),
    "abrem": ("horario", "funcionamento", "expediente"),
    "aberto": ("horario", "funcionamento", "expediente"),
    "fecha": ("horario", "funcionamento", "expediente"),
    "fecham": ("horario", "funcionamento", "expediente"),
    "domingo": ("horario", "funcionamento", "fechado"),
    "sabado": ("horario", "funcionamento"),
    "desmarcar": ("cancelamento", "cancelar"),
    "reagendar": ("remarcacao", "remarcar"),
    "trocar": ("remarcacao", "remarcar"),
    "unha": ("manicure", "pedicure", "unhas"),
    "unhas": ("manicure", "pedicure"),
    "pe": ("pedicure", "unhas"),
    "mao": ("manicure", "unhas"),
    "cabelo": ("corte", "escova", "coloracao", "mechas", "alisamento", "terapia"),
    "progressiva": ("alisamento", "realinhamento", "botox"),
    "sealing": ("alisamento", "realinhamento"),
    "luzes": ("iluminado", "mechas"),
    "moreno": ("morelo", "iluminado", "mechas"),
    "morena": ("morelo", "iluminado", "mechas"),
    "loiro": ("iluminado", "mechas", "blond"),
    "hidratacao": ("tratamentos", "terapia", "capilar"),
    "sobrancelhas": ("sobrancelha", "design"),
    "tinta": ("coloracao",),
    "pintar": ("coloracao",),
    "promo": ("promocoes", "segunda", "quinta"),
    "promocao": ("promocoes", "segunda", "quinta"),
    "promocoes": ("promocao", "segunda", "quinta"),
    "combo": ("promocoes", "segunda", "quinta"),
    "combos": ("promocoes", "segunda", "quinta"),
    "make": ("maquiagem",),
}

_PADROES_DISPONIBILIDADE_ESPECIFICA = (
    "tem vaga",
    "tem horario livre",
    "tem horario disponivel",
    "horario livre",
    "horarios livres",
    "horario disponivel",
    "horarios disponiveis",
    "esta livre",
    "ta livre",
    "tem vaga hoje",
    "tem vaga amanha",
    "vaga para hoje",
    "vaga para amanha",
    "vaga amanha",
    "vaga hoje",
)


def _normalizar(texto: str) -> str:
    sem_acento = unicodedata.normalize("NFKD", texto.lower())
    sem_acento = "".join(ch for ch in sem_acento if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", sem_acento).strip()


def _radical(token: str) -> str:
    """Normalização leve de sufixos comuns em português para melhorar recall."""
    if len(token) <= 4:
        return token
    for sufixo in ("acoes", "acao", "mentos", "mento", "aveis", "avel", "oes", "aes", "eis"):
        if token.endswith(sufixo) and len(token) - len(sufixo) >= 3:
            return token[: -len(sufixo)]
    if token.endswith("s") and len(token) > 4:
        return token[:-1]
    return token


def _tokenizar(texto: str, *, expandir_sinonimos: bool = False) -> list[str]:
    norm = _normalizar(texto)
    brutos = re.findall(r"[a-z0-9]{2,}", norm)
    filtrados = [t for t in brutos if t not in _STOPWORDS_PT]
    # Se houver termos específicos além de "preco"/"valor"/"tabela", remove os termos
    # genéricos de preço da consulta para evitar falsos positivos com serviços fora da tabela.
    if expandir_sinonimos:
        especificos = [t for t in filtrados if t not in _TERMOS_PRECO_GENERICOS]
        if especificos:
            filtrados = especificos
    tokens: list[str] = []
    for tok in filtrados:
        tokens.append(_radical(tok))
        if expandir_sinonimos and tok in _SINONIMOS_CONSULTA:
            for sin in _SINONIMOS_CONSULTA[tok]:
                tokens.append(_radical(sin))
    return tokens


def _limpar_markdown_para_whatsapp(texto: str) -> str:
    linhas_limpas: list[str] = []
    for linha in texto.splitlines():
        l = linha.strip()
        if not l or l.startswith(">"):
            continue
        l = re.sub(r"\*\*(.+?)\*\*", r"\1", l)
        l = re.sub(r"`([^`]+)`", r"'\1'", l)
        linhas_limpas.append(l)
    return "\n".join(linhas_limpas).strip()


@dataclass(frozen=True)
class TrechoConhecimento:
    """Seção indexada de um arquivo Markdown em `docs/conhecimento/`."""

    arquivo: str
    secao: str
    conteudo_bruto: str
    conteudo_limpo: str
    tokens: tuple[str, ...]


@dataclass(frozen=True)
class RespostaRAG:
    """Resultado de uma consulta à base de conhecimento."""

    respondida: bool
    texto: str
    fontes: tuple[str, ...]
    pontuacao: float


def carregar_trechos_conhecimento(diretorio: str | Path) -> list[TrechoConhecimento]:
    """Lê todos os `.md` de `diretorio` e divide cada documento por seções `## `."""
    base = Path(diretorio)
    if not base.is_dir():
        return []

    trechos: list[TrechoConhecimento] = []
    for caminho in sorted(base.glob("*.md")):
        bruto = caminho.read_text(encoding="utf-8")
        titulo_doc = caminho.stem
        secao_atual = titulo_doc
        buffer_linhas: list[str] = []

        def _flush() -> None:
            corpo = "\n".join(buffer_linhas).strip()
            limpo = _limpar_markdown_para_whatsapp(corpo)
            if not limpo:
                return
            tokens = tuple(_tokenizar(f"{secao_atual} {limpo}", expandir_sinonimos=False))
            if not tokens:
                return
            trechos.append(
                TrechoConhecimento(
                    arquivo=caminho.name,
                    secao=secao_atual,
                    conteudo_bruto=corpo,
                    conteudo_limpo=limpo,
                    tokens=tokens,
                )
            )

        for linha in bruto.splitlines():
            if linha.startswith("# ") and not linha.startswith("## "):
                titulo_doc = linha[2:].strip()
                continue
            if linha.startswith("## "):
                _flush()
                secao_atual = linha[3:].strip()
                buffer_linhas = []
                continue
            buffer_linhas.append(linha)
        _flush()

    return trechos


class IndiceRAGLocal:
    """Índice BM25 em Python puro sobre os documentos Markdown do salão.

    Ponto de extensão futuro para LLM: passe `gerador_llm(pergunta, trechos) -> str`
    (por exemplo, lendo `RAG_LLM_PROVIDER` em produção). Sem `gerador_llm`, gera
    respostas extrativas curtas 100% locais, sem chave e sem chamadas de rede.
    """

    def __init__(
        self,
        diretorio_conhecimento: str | Path | None = None,
        *,
        nome_salao: str = "Studio Fabiana Rocha",
        limiar_minimo: float = 0.85,
        gerador_llm: Callable[[str, list[TrechoConhecimento]], str] | None = None,
    ) -> None:
        if diretorio_conhecimento is None:
            diretorio_conhecimento = Path(__file__).resolve().parent.parent / "docs" / "conhecimento"
        self.diretorio = Path(diretorio_conhecimento)
        self.nome_salao = nome_salao
        self.limiar_minimo = limiar_minimo
        self.gerador_llm = gerador_llm

        self.trechos = carregar_trechos_conhecimento(self.diretorio)
        self._contagens = [Counter(t.tokens) for t in self.trechos]
        self._tam_docs = [len(t.tokens) for t in self.trechos]
        self._media_tam = (sum(self._tam_docs) / len(self._tam_docs)) if self._tam_docs else 1.0

        df: Counter[str] = Counter()
        for c in self._contagens:
            for termo in c:
                df[termo] += 1
        n_docs = len(self.trechos)
        self._idf: dict[str, float] = {
            termo: math.log(1.0 + (n_docs - freq + 0.5) / (freq + 0.5))
            for termo, freq in df.items()
        }

    def buscar(self, pergunta: str, *, top_k: int = 2) -> list[tuple[TrechoConhecimento, float]]:
        """Retorna até `top_k` trechos ordenados por relevância BM25."""
        if not self.trechos:
            return []
        tokens_consulta = _tokenizar(pergunta, expandir_sinonimos=True)
        if not tokens_consulta:
            return []

        termos_unicos = list(dict.fromkeys(tokens_consulta))
        k1 = 1.5
        b = 0.75
        resultados: list[tuple[TrechoConhecimento, float]] = []

        norm_pergunta = _normalizar(pergunta)
        intencao_preco = any(
            w in norm_pergunta
            for w in ("quanto", "preco", "valor", "custa", "promocao", "promocoes", "combo")
        )
        for idx, trecho in enumerate(self.trechos):
            cont = self._contagens[idx]
            dl = self._tam_docs[idx]
            score = 0.0
            for termo in termos_unicos:
                tf = cont.get(termo, 0)
                if tf == 0:
                    continue
                idf = self._idf.get(termo, 0.0)
                num = tf * (k1 + 1.0)
                den = tf + k1 * (1.0 - b + b * (dl / self._media_tam))
                score += idf * (num / den)
            if score > 0.0:
                if intencao_preco and trecho.arquivo == "valores.md":
                    score *= 1.15
                resultados.append((trecho, score))

        resultados.sort(key=lambda par: par[1], reverse=True)
        return resultados[:top_k]

    def _eh_pergunta_disponibilidade_especifica(self, pergunta: str) -> bool:
        norm = _normalizar(pergunta)
        if any(p in norm for p in _PADROES_DISPONIBILIDADE_ESPECIFICA):
            return True
        # Ex.: "tem horario amanha as 14h?" / "vaga sabado 10:00"
        tem_sinal_vaga = any(w in norm for w in ("vaga", "livre", "disponivel", "horario"))
        tem_dia_ou_hora = bool(
            re.search(r"\b(\d{1,2}h|\d{1,2}:\d{2}|hoje|amanha|sabado|segunda|terca|quarta|quinta|sexta)\b", norm)
        )
        return tem_sinal_vaga and tem_dia_ou_hora and "funcionamento" not in norm and "abre" not in norm and "fecha" not in norm

    def responder(self, pergunta: str) -> RespostaRAG:
        """Responde à dúvida usando apenas os documentos locais ou cai em 'não sei'."""
        rodape = (
            "Se quiser agendar, digite 'menu'. "
            "Se preferir falar com alguém da equipe, digite 'atendente'."
        )

        # Guardrail determinístico: disponibilidade específica nunca é adivinhada via RAG
        if self._eh_pergunta_disponibilidade_especifica(pergunta):
            texto = (
                "Para consultar horários livres em tempo real, eu preciso verificar "
                "direto na agenda do studio conforme o serviço e a profissional.\n\n"
                f"{rodape}"
            )
            return RespostaRAG(
                respondida=True,
                texto=texto,
                fontes=("horarios-e-endereco.md",),
                pontuacao=1.0,
            )

        encontrados = self.buscar(pergunta, top_k=2)
        if not encontrados or encontrados[0][1] < self.limiar_minimo:
            texto_nao_sei = (
                f"Desculpe, não encontrei essa informação nos materiais do {self.nome_salao}. "
                "Prefiro não chutar nada errado!\n\n"
                "Você pode digitar 'atendente' para falar com nossa equipe ou 'menu' para agendar um horário."
            )
            return RespostaRAG(
                respondida=False,
                texto=texto_nao_sei,
                fontes=(),
                pontuacao=encontrados[0][1] if encontrados else 0.0,
            )

        melhor_trecho, melhor_score = encontrados[0]
        selecionados = [melhor_trecho]
        # Inclui um segundo trecho apenas se for bem próximo em relevância
        if len(encontrados) > 1 and encontrados[1][1] >= max(self.limiar_minimo, melhor_score * 0.72):
            selecionados.append(encontrados[1][0])

        fontes = tuple(dict.fromkeys(t.arquivo for t in selecionados))

        if self.gerador_llm is not None:
            corpo = self.gerador_llm(pergunta, selecionados).strip()
        else:
            partes = [t.conteudo_limpo for t in selecionados]
            corpo = "\n\n".join(partes)

        nota_promo = ""
        if "valores.md" in fontes and "segunda a quinta" not in _normalizar(corpo):
            nota_promo = "\n\nLembrete: nossas promoções valem de segunda a quinta-feira."

        texto = f"{corpo}{nota_promo}\n\n{rodape}"
        return RespostaRAG(
            respondida=True,
            texto=texto,
            fontes=fontes,
            pontuacao=melhor_score,
        )
