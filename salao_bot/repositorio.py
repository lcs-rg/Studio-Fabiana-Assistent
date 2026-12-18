"""Persistência SQLite da Etapa 2 (sessões, agendamentos, notificações e handoffs)."""

from __future__ import annotations

import json
import secrets
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from salao_bot.disponibilidade import AgendamentoExistente

_ALFABETO_CODIGO = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def gerar_codigo_curto(tamanho: int = 6) -> str:
    """Gera código de confirmação curto e legível (sem caracteres ambíguos)."""
    return "".join(secrets.choice(_ALFABETO_CODIGO) for _ in range(tamanho))


class SessaoConversa(BaseModel):
    """Estado persistido da máquina de estados para um número de telefone."""

    model_config = ConfigDict(extra="forbid")

    telefone: str = Field(min_length=1)
    estado: str = "inicio"
    dados: dict[str, Any] = Field(default_factory=dict)
    atualizado_em: datetime


class AgendamentoRegistro(BaseModel):
    """Agendamento persistido em SQLite."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: int
    codigo: str
    telefone: str
    servico_id: str
    profissional_id: str
    inicio: datetime
    duracao_minutos: int
    status: Literal["confirmado", "cancelado"]
    criado_em: datetime
    cancelado_em: datetime | None = None

    def para_existente(self) -> AgendamentoExistente:
        return AgendamentoExistente(
            profissional_id=self.profissional_id,
            inicio=self.inicio,
            duracao_minutos=self.duracao_minutos,
            status=self.status,
        )


class NotificacaoRegistro(BaseModel):
    """Notificação registrada para a recepcionista do caixa."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: int
    agendamento_id: int
    codigo: str
    tipo: Literal["novo_agendamento", "remarcacao"]
    mensagem: str
    criado_em: datetime


class HandoffRegistro(BaseModel):
    """Pedido de atendimento humano pendente para a dona/recepção."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: int
    telefone: str
    motivo: str
    contexto: dict[str, Any]
    status: Literal["pendente", "resolvido"]
    criado_em: datetime


def _normalizar_naive(dt: datetime) -> datetime:
    return dt.replace(tzinfo=None) if dt.tzinfo is not None else dt


class RepositorioSQLite:
    """Camada de persistência SQLite para a máquina de estados e agendamentos."""

    def __init__(self, caminho_banco: str | Path = ":memory:") -> None:
        self.caminho_banco = str(caminho_banco)
        self._conn = sqlite3.connect(self.caminho_banco)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON;")
        self._criar_tabelas()

    def fechar(self) -> None:
        self._conn.close()

    def _criar_tabelas(self) -> None:
        with self._conn:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS sessoes (
                    telefone TEXT PRIMARY KEY,
                    estado TEXT NOT NULL,
                    dados_json TEXT NOT NULL,
                    atualizado_em TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS agendamentos (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    codigo TEXT UNIQUE NOT NULL,
                    telefone TEXT NOT NULL,
                    servico_id TEXT NOT NULL,
                    profissional_id TEXT NOT NULL,
                    inicio TEXT NOT NULL,
                    duracao_minutos INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    criado_em TEXT NOT NULL,
                    cancelado_em TEXT
                );

                CREATE INDEX IF NOT EXISTS idx_agendamentos_prof_status
                    ON agendamentos (profissional_id, status);

                CREATE INDEX IF NOT EXISTS idx_agendamentos_telefone
                    ON agendamentos (telefone, status);

                CREATE TABLE IF NOT EXISTS notificacoes_recepcao (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    agendamento_id INTEGER UNIQUE NOT NULL,
                    codigo TEXT NOT NULL,
                    tipo TEXT NOT NULL,
                    mensagem TEXT NOT NULL,
                    criado_em TEXT NOT NULL,
                    FOREIGN KEY (agendamento_id) REFERENCES agendamentos (id)
                );

                CREATE TABLE IF NOT EXISTS handoffs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    telefone TEXT NOT NULL,
                    motivo TEXT NOT NULL,
                    contexto_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    criado_em TEXT NOT NULL
                );
                """
            )

    def _gerar_codigo_unico(self) -> str:
        for _ in range(20):
            codigo = gerar_codigo_curto()
            row = self._conn.execute(
                "SELECT 1 FROM agendamentos WHERE codigo = ?",
                (codigo,),
            ).fetchone()
            if row is None:
                return codigo
        raise RuntimeError("Não foi possível gerar código único de agendamento.")

    # --- Sessões ---

    def carregar_sessao(
        self,
        telefone: str,
        agora: datetime,
        expiracao_minutos: int = 30,
    ) -> tuple[SessaoConversa, bool]:
        """Carrega sessão do telefone; se expirada, reinicia limpa e retorna `expirou=True`."""
        ref_agora = _normalizar_naive(agora)
        row = self._conn.execute(
            "SELECT telefone, estado, dados_json, atualizado_em FROM sessoes WHERE telefone = ?",
            (telefone,),
        ).fetchone()

        if row is None:
            return SessaoConversa(
                telefone=telefone,
                estado="inicio",
                dados={},
                atualizado_em=ref_agora,
            ), False

        atualizado_em = datetime.fromisoformat(row["atualizado_em"])
        expirou = (
            row["estado"] != "inicio"
            and (ref_agora - atualizado_em) > timedelta(minutes=expiracao_minutos)
        )
        if expirou:
            sessao_limpa = SessaoConversa(
                telefone=telefone,
                estado="inicio",
                dados={},
                atualizado_em=ref_agora,
            )
            self.salvar_sessao(sessao_limpa, ref_agora)
            return sessao_limpa, True

        return SessaoConversa(
            telefone=row["telefone"],
            estado=row["estado"],
            dados=json.loads(row["dados_json"]),
            atualizado_em=atualizado_em,
        ), False

    def salvar_sessao(self, sessao: SessaoConversa, agora: datetime) -> None:
        ref_agora = _normalizar_naive(agora)
        sessao.atualizado_em = ref_agora
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO sessoes (telefone, estado, dados_json, atualizado_em)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(telefone) DO UPDATE SET
                    estado = excluded.estado,
                    dados_json = excluded.dados_json,
                    atualizado_em = excluded.atualizado_em
                """,
                (
                    sessao.telefone,
                    sessao.estado,
                    json.dumps(sessao.dados, ensure_ascii=False),
                    ref_agora.isoformat(),
                ),
            )

    def limpar_sessao(self, telefone: str, agora: datetime) -> None:
        self.salvar_sessao(
            SessaoConversa(
                telefone=telefone,
                estado="inicio",
                dados={},
                atualizado_em=_normalizar_naive(agora),
            ),
            agora,
        )

    # --- Agendamentos ---

    @staticmethod
    def _row_para_agendamento(row: sqlite3.Row) -> AgendamentoRegistro:
        return AgendamentoRegistro(
            id=row["id"],
            codigo=row["codigo"],
            telefone=row["telefone"],
            servico_id=row["servico_id"],
            profissional_id=row["profissional_id"],
            inicio=datetime.fromisoformat(row["inicio"]),
            duracao_minutos=row["duracao_minutos"],
            status=row["status"],
            criado_em=datetime.fromisoformat(row["criado_em"]),
            cancelado_em=(
                datetime.fromisoformat(row["cancelado_em"])
                if row["cancelado_em"] is not None
                else None
            ),
        )

    def listar_agendamentos(
        self,
        *,
        apenas_confirmados: bool = False,
        excluir_codigo: str | None = None,
    ) -> list[AgendamentoRegistro]:
        clausulas: list[str] = []
        params: list[Any] = []
        if apenas_confirmados:
            clausulas.append("status = 'confirmado'")
        if excluir_codigo is not None:
            clausulas.append("codigo != ?")
            params.append(excluir_codigo)

        where = f"WHERE {' AND '.join(clausulas)}" if clausulas else ""
        rows = self._conn.execute(
            f"SELECT * FROM agendamentos {where} ORDER BY inicio ASC, id ASC",
            params,
        ).fetchall()
        return [self._row_para_agendamento(r) for r in rows]

    def listar_agendamentos_existentes(
        self,
        excluir_codigo: str | None = None,
    ) -> list[AgendamentoExistente]:
        return [
            ag.para_existente()
            for ag in self.listar_agendamentos(
                apenas_confirmados=True,
                excluir_codigo=excluir_codigo,
            )
        ]

    def listar_agendamentos_cliente(
        self,
        telefone: str,
        *,
        apenas_confirmados: bool = True,
        a_partir_de: datetime | None = None,
    ) -> list[AgendamentoRegistro]:
        clausulas = ["telefone = ?"]
        params: list[Any] = [telefone]
        if apenas_confirmados:
            clausulas.append("status = 'confirmado'")
        if a_partir_de is not None:
            clausulas.append("inicio >= ?")
            params.append(_normalizar_naive(a_partir_de).isoformat())

        rows = self._conn.execute(
            f"SELECT * FROM agendamentos WHERE {' AND '.join(clausulas)} ORDER BY inicio ASC",
            params,
        ).fetchall()
        return [self._row_para_agendamento(r) for r in rows]

    def obter_agendamento_por_codigo(self, codigo: str) -> AgendamentoRegistro | None:
        row = self._conn.execute(
            "SELECT * FROM agendamentos WHERE UPPER(codigo) = UPPER(?)",
            (codigo.strip(),),
        ).fetchone()
        return self._row_para_agendamento(row) if row is not None else None

    def criar_agendamento_com_notificacao(
        self,
        *,
        telefone: str,
        servico_id: str,
        profissional_id: str,
        inicio: datetime,
        duracao_minutos: int,
        agora: datetime,
        montar_mensagem_notificacao: Any,
        tipo_notificacao: Literal["novo_agendamento", "remarcacao"] = "novo_agendamento",
    ) -> tuple[AgendamentoRegistro, NotificacaoRegistro]:
        """Cria agendamento confirmado e exatamente uma notificação para a recepcionista."""
        ref_agora = _normalizar_naive(agora)
        inicio_naive = _normalizar_naive(inicio)
        codigo = self._gerar_codigo_unico()
        mensagem = montar_mensagem_notificacao(codigo)

        with self._conn:
            cur_ag = self._conn.execute(
                """
                INSERT INTO agendamentos (
                    codigo, telefone, servico_id, profissional_id,
                    inicio, duracao_minutos, status, criado_em, cancelado_em
                ) VALUES (?, ?, ?, ?, ?, ?, 'confirmado', ?, NULL)
                """,
                (
                    codigo,
                    telefone,
                    servico_id,
                    profissional_id,
                    inicio_naive.isoformat(),
                    duracao_minutos,
                    ref_agora.isoformat(),
                ),
            )
            ag_id = int(cur_ag.lastrowid)

            cur_not = self._conn.execute(
                """
                INSERT INTO notificacoes_recepcao (
                    agendamento_id, codigo, tipo, mensagem, criado_em
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    ag_id,
                    codigo,
                    tipo_notificacao,
                    mensagem,
                    ref_agora.isoformat(),
                ),
            )
            not_id = int(cur_not.lastrowid)

        agendamento = AgendamentoRegistro(
            id=ag_id,
            codigo=codigo,
            telefone=telefone,
            servico_id=servico_id,
            profissional_id=profissional_id,
            inicio=inicio_naive,
            duracao_minutos=duracao_minutos,
            status="confirmado",
            criado_em=ref_agora,
            cancelado_em=None,
        )
        notificacao = NotificacaoRegistro(
            id=not_id,
            agendamento_id=ag_id,
            codigo=codigo,
            tipo=tipo_notificacao,
            mensagem=mensagem,
            criado_em=ref_agora,
        )
        return agendamento, notificacao

    def cancelar_agendamento(
        self,
        codigo: str,
        agora: datetime,
    ) -> AgendamentoRegistro | None:
        """Cancela um agendamento confirmado, liberando o slot na agenda."""
        ref_agora = _normalizar_naive(agora)
        atual = self.obter_agendamento_por_codigo(codigo)
        if atual is None or atual.status != "confirmado":
            return None

        with self._conn:
            self._conn.execute(
                """
                UPDATE agendamentos
                SET status = 'cancelado', cancelado_em = ?
                WHERE id = ? AND status = 'confirmado'
                """,
                (ref_agora.isoformat(), atual.id),
            )

        return self.obter_agendamento_por_codigo(atual.codigo)

    def remarcar_agendamento(
        self,
        *,
        codigo_antigo: str,
        telefone: str,
        servico_id: str,
        profissional_id: str,
        novo_inicio: datetime,
        duracao_minutos: int,
        agora: datetime,
        montar_mensagem_notificacao: Any,
    ) -> tuple[AgendamentoRegistro, NotificacaoRegistro]:
        """Remarcação atômica: só cancela o original quando o novo agendamento é gravado."""
        ref_agora = _normalizar_naive(agora)
        inicio_naive = _normalizar_naive(novo_inicio)
        antigo = self.obter_agendamento_por_codigo(codigo_antigo)
        if antigo is None or antigo.status != "confirmado":
            raise ValueError(f"Agendamento original '{codigo_antigo}' não está mais ativo.")

        novo_codigo = self._gerar_codigo_unico()
        mensagem = montar_mensagem_notificacao(novo_codigo)

        with self._conn:
            self._conn.execute(
                """
                UPDATE agendamentos
                SET status = 'cancelado', cancelado_em = ?
                WHERE id = ? AND status = 'confirmado'
                """,
                (ref_agora.isoformat(), antigo.id),
            )
            cur_ag = self._conn.execute(
                """
                INSERT INTO agendamentos (
                    codigo, telefone, servico_id, profissional_id,
                    inicio, duracao_minutos, status, criado_em, cancelado_em
                ) VALUES (?, ?, ?, ?, ?, ?, 'confirmado', ?, NULL)
                """,
                (
                    novo_codigo,
                    telefone,
                    servico_id,
                    profissional_id,
                    inicio_naive.isoformat(),
                    duracao_minutos,
                    ref_agora.isoformat(),
                ),
            )
            ag_id = int(cur_ag.lastrowid)

            cur_not = self._conn.execute(
                """
                INSERT INTO notificacoes_recepcao (
                    agendamento_id, codigo, tipo, mensagem, criado_em
                ) VALUES (?, ?, 'remarcacao', ?, ?)
                """,
                (
                    ag_id,
                    novo_codigo,
                    mensagem,
                    ref_agora.isoformat(),
                ),
            )
            not_id = int(cur_not.lastrowid)

        novo_ag = AgendamentoRegistro(
            id=ag_id,
            codigo=novo_codigo,
            telefone=telefone,
            servico_id=servico_id,
            profissional_id=profissional_id,
            inicio=inicio_naive,
            duracao_minutos=duracao_minutos,
            status="confirmado",
            criado_em=ref_agora,
            cancelado_em=None,
        )
        notificacao = NotificacaoRegistro(
            id=not_id,
            agendamento_id=ag_id,
            codigo=novo_codigo,
            tipo="remarcacao",
            mensagem=mensagem,
            criado_em=ref_agora,
        )
        return novo_ag, notificacao

    # --- Notificações ---

    def listar_notificacoes(self) -> list[NotificacaoRegistro]:
        rows = self._conn.execute(
            "SELECT * FROM notificacoes_recepcao ORDER BY id ASC"
        ).fetchall()
        return [
            NotificacaoRegistro(
                id=r["id"],
                agendamento_id=r["agendamento_id"],
                codigo=r["codigo"],
                tipo=r["tipo"],
                mensagem=r["mensagem"],
                criado_em=datetime.fromisoformat(r["criado_em"]),
            )
            for r in rows
        ]

    # --- Handoffs ---

    def registrar_handoff(
        self,
        *,
        telefone: str,
        motivo: str,
        contexto: dict[str, Any],
        agora: datetime,
    ) -> HandoffRegistro:
        ref_agora = _normalizar_naive(agora)
        with self._conn:
            cur = self._conn.execute(
                """
                INSERT INTO handoffs (telefone, motivo, contexto_json, status, criado_em)
                VALUES (?, ?, ?, 'pendente', ?)
                """,
                (
                    telefone,
                    motivo,
                    json.dumps(contexto, ensure_ascii=False),
                    ref_agora.isoformat(),
                ),
            )
            handoff_id = int(cur.lastrowid)

        return HandoffRegistro(
            id=handoff_id,
            telefone=telefone,
            motivo=motivo,
            contexto=contexto,
            status="pendente",
            criado_em=ref_agora,
        )

    def listar_handoffs(self, *, apenas_pendentes: bool = True) -> list[HandoffRegistro]:
        where = "WHERE status = 'pendente'" if apenas_pendentes else ""
        rows = self._conn.execute(
            f"SELECT * FROM handoffs {where} ORDER BY id ASC"
        ).fetchall()
        return [
            HandoffRegistro(
                id=r["id"],
                telefone=r["telefone"],
                motivo=r["motivo"],
                contexto=json.loads(r["contexto_json"]),
                status=r["status"],
                criado_em=datetime.fromisoformat(r["criado_em"]),
            )
            for r in rows
        ]
