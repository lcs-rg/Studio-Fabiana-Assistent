"""Modelos Pydantic e carregamento validado de `salao.yaml`."""

from __future__ import annotations

from datetime import date, time
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

DiaSemana = Literal["seg", "ter", "qua", "qui", "sex", "sab", "dom"]

DIAS_SEMANA_ORDEM: tuple[DiaSemana, ...] = (
    "seg",
    "ter",
    "qua",
    "qui",
    "sex",
    "sab",
    "dom",
)


def dia_semana_de_data(data: date) -> DiaSemana:
    """Converte `datetime.date` para a sigla usada no `salao.yaml`."""
    return DIAS_SEMANA_ORDEM[data.weekday()]


class IntervaloHorario(BaseModel):
    """Intervalo de horário dentro de um mesmo dia (`inicio < fim`)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    inicio: time
    fim: time

    @model_validator(mode="after")
    def validar_ordem(self) -> IntervaloHorario:
        if self.fim <= self.inicio:
            raise ValueError(
                f"Horário final ({self.fim.strftime('%H:%M')}) deve ser posterior "
                f"ao horário inicial ({self.inicio.strftime('%H:%M')})."
            )
        return self


class SalaoInfo(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    nome: str = Field(min_length=1)
    fuso_horario: str = Field(default="America/Fortaleza", min_length=1)


class RegrasConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    respiro_minutos: int = Field(default=10, ge=0, le=120)
    antecedencia_minima_minutos: int = Field(default=120, ge=0)
    janela_maxima_dias: int = Field(default=30, ge=1, le=365)
    cancelamento_limite_horas: int = Field(default=3, ge=0, le=168)
    passo_grade_minutos: int = Field(default=15, ge=5, le=60)
    inatividade_encerramento_minutos: int = Field(default=30, ge=1, le=1440)


def _formatar_reais(valor: float) -> str:
    if float(valor).is_integer():
        return f"R$ {int(valor)}"
    return f"R$ {valor:.2f}".replace(".", ",")


class ServicoConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(min_length=1)
    nome: str = Field(min_length=1)
    duracao_minutos: int = Field(gt=0, le=600)
    preco: float | None = Field(default=None, ge=0)
    preco_max: float | None = Field(default=None, ge=0)
    preco_obs: str | None = None
    requer_avaliacao: bool = False
    observacao: str | None = None

    @model_validator(mode="after")
    def validar_faixa_preco(self) -> ServicoConfig:
        if self.preco_max is not None:
            if self.preco is None:
                raise ValueError(f"Serviço '{self.id}': preco_max exige preco definido.")
            if self.preco_max < self.preco:
                raise ValueError(
                    f"Serviço '{self.id}': preco_max ({self.preco_max}) não pode ser menor que preco ({self.preco})."
                )
        return self

    def formatar_preco(self) -> str | None:
        """Retorna preço ou faixa formatada (ex.: 'R$ 28 a R$ 72 (por tamanho)') ou None."""
        if self.preco is None:
            return None
        if self.preco_max is not None and self.preco_max > self.preco:
            base = f"{_formatar_reais(self.preco)} a {_formatar_reais(self.preco_max)}"
        else:
            base = _formatar_reais(self.preco)
        if self.preco_obs:
            return f"{base} ({self.preco_obs})"
        return base


class ProfissionalConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(min_length=1)
    nome: str = Field(min_length=1)
    servicos: list[str] = Field(min_length=1)
    folgas: list[DiaSemana] = Field(default_factory=list)
    almoco: IntervaloHorario
    google_calendar_id: str | None = None

    @field_validator("servicos")
    @classmethod
    def validar_servicos_unicos(cls, valores: list[str]) -> list[str]:
        vistos: set[str] = set()
        for item in valores:
            if item in vistos:
                raise ValueError(f"Serviço duplicado na profissional: '{item}'.")
            vistos.add(item)
        return valores

    @field_validator("folgas")
    @classmethod
    def validar_folgas_unicas(cls, valores: list[DiaSemana]) -> list[DiaSemana]:
        if len(valores) != len(set(valores)):
            raise ValueError("Há dias de folga repetidos na profissional.")
        return valores


class ConfigSalao(BaseModel):
    """Configuração completa e validada do salão."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    salao: SalaoInfo
    regras: RegrasConfig
    expediente: dict[DiaSemana, IntervaloHorario | None]
    servicos: list[ServicoConfig] = Field(min_length=1)
    profissionais: list[ProfissionalConfig] = Field(min_length=1)

    @model_validator(mode="after")
    def validar_consistencia(self) -> ConfigSalao:
        # 1. Todos os 7 dias da semana devem estar presentes no expediente
        faltantes = [d for d in DIAS_SEMANA_ORDEM if d not in self.expediente]
        if faltantes:
            raise ValueError(
                "Expediente incompleto; faltam os dias: " + ", ".join(faltantes)
            )

        # 2. IDs de serviços únicos
        servicos_por_id: dict[str, ServicoConfig] = {}
        for servico in self.servicos:
            if servico.id in servicos_por_id:
                raise ValueError(f"ID de serviço duplicado: '{servico.id}'.")
            servicos_por_id[servico.id] = servico

        # 3. IDs de profissionais únicos + referências válidas + almoço dentro do expediente
        profs_por_id: set[str] = set()
        for prof in self.profissionais:
            if prof.id in profs_por_id:
                raise ValueError(f"ID de profissional duplicado: '{prof.id}'.")
            profs_por_id.add(prof.id)

            for servico_id in prof.servicos:
                if servico_id not in servicos_por_id:
                    raise ValueError(
                        f"Profissional '{prof.id}' referencia serviço inexistente: '{servico_id}'."
                    )

            for dia, intervalo_exp in self.expediente.items():
                if intervalo_exp is None or dia in prof.folgas:
                    continue
                if (
                    prof.almoco.inicio < intervalo_exp.inicio
                    or prof.almoco.fim > intervalo_exp.fim
                ):
                    raise ValueError(
                        f"Almoço da profissional '{prof.id}' "
                        f"({prof.almoco.inicio.strftime('%H:%M')}-{prof.almoco.fim.strftime('%H:%M')}) "
                        f"está fora do expediente de '{dia}' "
                        f"({intervalo_exp.inicio.strftime('%H:%M')}-{intervalo_exp.fim.strftime('%H:%M')})."
                    )

        return self

    def obter_servico(self, servico_id: str) -> ServicoConfig:
        for servico in self.servicos:
            if servico.id == servico_id:
                return servico
        raise KeyError(f"Serviço não encontrado: '{servico_id}'.")

    def obter_profissional(self, profissional_id: str) -> ProfissionalConfig:
        for prof in self.profissionais:
            if prof.id == profissional_id:
                return prof
        raise KeyError(f"Profissional não encontrada: '{profissional_id}'.")

    def profissionais_do_servico(self, servico_id: str) -> list[ProfissionalConfig]:
        self.obter_servico(servico_id)
        return [p for p in self.profissionais if servico_id in p.servicos]


def carregar_config_salao(caminho: str | Path = "salao.yaml") -> ConfigSalao:
    """Lê e valida o arquivo YAML de configuração do salão."""
    path = Path(caminho)
    if not path.is_file():
        raise FileNotFoundError(f"Arquivo de configuração não encontrado: {path}")

    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("O arquivo salao.yaml deve conter um objeto YAML válido na raiz.")

    return ConfigSalao.model_validate(raw)
