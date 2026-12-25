"""Testes automatizados da Etapa 11: profissionais no SQLite, login Google de gerentes, convite e espelho por funcionária."""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from salao_bot.calendario import (
    ClienteGoogleCalendar,
    EspelhoGoogleCalendarPorProfissional,
    SincronizadorCalendario,
)
from salao_bot.config import carregar_config_salao
from salao_bot.conversa import MotorConversa
from salao_bot.google_oauth import (
    ClienteGoogleOAuth,
    ConfigGoogleOAuth,
    CriptografiaTokens,
    ErroGoogleOAuth,
    PerfilGoogle,
    TokensGoogleOAuth,
    gerar_token_convite,
)
from salao_bot.painel import criar_app_painel
from salao_bot.repositorio import RepositorioSQLite

RAIZ = Path(__file__).resolve().parent.parent
SALAO_YAML = RAIZ / "salao.yaml"

AGORA_REF = datetime(2026, 12, 25, 9, 0)
SESSION_SECRET_TESTE = "segredo-sessao-etapa11-teste-32bytes"
FERNET_KEY_TESTE = Fernet.generate_key().decode("ascii")


class _ClienteGoogleOAuthFake(ClienteGoogleOAuth):
    """Fake em memória do Google OAuth + criação de calendário (zero rede real)."""

    def __init__(self) -> None:
        self.perfis_por_code: dict[str, tuple[PerfilGoogle, str | None]] = {}
        self.calendarios_criados: list[tuple[str, str, str]] = []
        self.renovacoes: list[str] = []
        self.falhar_renovacao_para: set[str] = set()

    def montar_url_autorizacao(
        self,
        *,
        redirect_uri: str,
        escopos: tuple[str, ...],
        state: str,
        access_type: str | None = None,
        prompt: str | None = None,
    ) -> str:
        params = f"redirect_uri={redirect_uri}&scope={'+'.join(escopos)}&state={state}"
        if access_type:
            params += f"&access_type={access_type}"
        if prompt:
            params += f"&prompt={prompt}"
        return f"https://accounts.google.com/o/oauth2/v2/auth?{params}"

    def trocar_code_por_tokens(self, *, code: str, redirect_uri: str) -> TokensGoogleOAuth:
        if code not in self.perfis_por_code:
            raise ErroGoogleOAuth("code inválido", http_status=400, error_code="invalid_grant")
        _perfil, refresh_tok = self.perfis_por_code[code]
        return TokensGoogleOAuth(
            access_token=f"access_{code}",
            refresh_token=refresh_tok,
            expires_in=3600,
        )

    def obter_userinfo(self, *, access_token: str) -> PerfilGoogle:
        code = access_token.replace("access_", "", 1)
        perfil, _ = self.perfis_por_code[code]
        return perfil

    def criar_calendario_secundario(
        self,
        *,
        access_token: str,
        resumo: str,
        fuso_horario: str,
    ) -> str:
        cal_id = f"cal_{len(self.calendarios_criados) + 1}@group.calendar.google.com"
        self.calendarios_criados.append((access_token, resumo, fuso_horario))
        return cal_id

    def renovar_access_token(self, *, refresh_token: str) -> tuple[str, int]:
        self.renovacoes.append(refresh_token)
        if refresh_token in self.falhar_renovacao_para:
            raise ErroGoogleOAuth("Token revogado", http_status=400, error_code="invalid_grant")
        return f"at_for_{refresh_token}", 3600


class _ClienteEventosFake(ClienteGoogleCalendar):
    def __init__(self, access_token: str, registro: list[dict[str, Any]]) -> None:
        self.access_token = access_token
        self.registro = registro

    def inserir_evento(self, calendar_id: str, corpo: dict[str, Any]) -> str:
        ev_id = f"ev_{len(self.registro) + 1}"
        self.registro.append(
            {
                "op": "inserir",
                "access_token": self.access_token,
                "calendar_id": calendar_id,
                "event_id": ev_id,
                "corpo": corpo,
            }
        )
        return ev_id

    def atualizar_evento(self, calendar_id: str, event_id: str, corpo: dict[str, Any]) -> str:
        self.registro.append(
            {
                "op": "atualizar",
                "access_token": self.access_token,
                "calendar_id": calendar_id,
                "event_id": event_id,
                "corpo": corpo,
            }
        )
        return event_id

    def deletar_evento(self, calendar_id: str, event_id: str) -> None:
        self.registro.append(
            {
                "op": "deletar",
                "access_token": self.access_token,
                "calendar_id": calendar_id,
                "event_id": event_id,
            }
        )


class Etapa11GoogleLoginEquipeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = carregar_config_salao(SALAO_YAML)
        self.repo = RepositorioSQLite(":memory:")
        self.oauth_fake = _ClienteGoogleOAuthFake()
        self.cripto = CriptografiaTokens(FERNET_KEY_TESTE)
        self.cfg_oauth = ConfigGoogleOAuth(
            client_id="client-id-fake",
            client_secret="client-secret-fake",
            public_base_url="https://salao.exemplo.com",
        )

    def tearDown(self) -> None:
        self.repo.fechar()

    def _criar_app_com_oauth(
        self,
        *,
        criptografia: CriptografiaTokens | None = None,
        relogio=None,
    ):
        return criar_app_painel(
            config=self.config,
            repositorio=self.repo,
            config_oauth=self.cfg_oauth,
            cliente_oauth=self.oauth_fake,
            session_secret=SESSION_SECRET_TESTE,
            manager_emails={"Fabiana@Studio.com"},
            criptografia=criptografia,
            relogio=relogio or (lambda: AGORA_REF),
        )

    def test_semente_do_yaml_roda_so_na_primeira_vez(self) -> None:
        inseridas_1 = self.repo.semear_profissionais_se_vazio(self.config, agora=AGORA_REF)
        self.assertEqual(inseridas_1, 3)

        # Altera nome de uma profissional no banco e desativa outra
        self.repo.atualizar_profissional(
            "prof_a",
            nome="Ana Editada no Banco",
            servicos=["corte_feminino"],
            folgas=["dom", "seg"],
            almoco_inicio="12:00",
            almoco_fim="13:00",
            agora=AGORA_REF,
        )
        self.repo.desativar_profissional("prof_b", AGORA_REF)

        # Nova chamada à semente NÃO sobrescreve nem reinsere nada
        inseridas_2 = self.repo.semear_profissionais_se_vazio(self.config, agora=AGORA_REF)
        self.assertEqual(inseridas_2, 0)
        self.assertEqual(self.repo.obter_profissional("prof_a").nome, "Ana Editada no Banco")
        self.assertFalse(self.repo.obter_profissional("prof_b").ativa)

    def test_profissional_nova_no_banco_aparece_no_fluxo_sem_tocar_yaml(self) -> None:
        motor = MotorConversa(self.config, self.repo)
        self.repo.criar_profissional(
            profissional_id="prof_camila",
            nome="Camila (cadastrada no banco)",
            servicos=["manicure"],
            folgas=["dom", "qua"],
            almoco_inicio="12:00",
            almoco_fim="13:00",
            agora=AGORA_REF,
        )

        # Cliente escolhe Manicure (opção 7) -> Camila aparece junto com Profissional B
        motor.processar_mensagem("5585900000601", "menu", agora=AGORA_REF)
        r_profs = motor.processar_mensagem("5585900000601", "7", agora=AGORA_REF)
        nomes = [op.label for op in r_profs.opcoes]
        self.assertIn("Camila (cadastrada no banco)", nomes)

    def test_gerente_autorizada_entra_com_google_e_fora_da_lista_e_barrada(self) -> None:
        app = self._criar_app_com_oauth(criptografia=self.cripto)
        http = TestClient(app, base_url="https://salao.exemplo.com")

        # Sem login -> 401 com botão Entrar com Google
        r_unauth = http.get("/painel")
        self.assertEqual(r_unauth.status_code, 401)
        self.assertIn("Entrar com Google", r_unauth.text)

        # 1. Conta fora da lista MANAGER_EMAILS -> 403
        self.oauth_fake.perfis_por_code["code_intruso"] = (
            PerfilGoogle(email="intruso@outro.com", nome="Intruso"),
            None,
        )
        r_login_1 = http.get("/auth/google/login", follow_redirects=False)
        self.assertEqual(r_login_1.status_code, 302)
        state_1 = parse_qs(urlparse(r_login_1.headers["location"]).query)["state"][0]
        r_cb_negado = http.get(
            "/auth/google/callback",
            params={"code": "code_intruso", "state": state_1},
            follow_redirects=False,
        )
        self.assertEqual(r_cb_negado.status_code, 403)
        self.assertEqual(http.get("/painel").status_code, 401)

        # 2. Gerente autorizada (case-insensitive) -> cookie HttpOnly e acesso ao painel
        self.oauth_fake.perfis_por_code["code_gerente"] = (
            PerfilGoogle(email="FABIANA@studio.COM", nome="Fabiana"),
            None,
        )
        r_login_2 = http.get("/auth/google/login", follow_redirects=False)
        state_2 = parse_qs(urlparse(r_login_2.headers["location"]).query)["state"][0]
        r_cb_ok = http.get(
            "/auth/google/callback",
            params={"code": "code_gerente", "state": state_2},
            follow_redirects=False,
        )
        self.assertEqual(r_cb_ok.status_code, 303)
        set_cookie = r_cb_ok.headers.get("set-cookie", "").lower()
        self.assertIn("httponly", set_cookie)
        self.assertIn("samesite=lax", set_cookie)
        self.assertIn("secure", set_cookie)

        r_painel = http.get("/painel", params={"data": "2026-12-26"})
        self.assertEqual(r_painel.status_code, 200)
        self.assertIn("Equipe / Profissionais", r_painel.text)

    def test_convite_valido_conecta_cria_calendario_e_reuso_ou_expirado_recusados(self) -> None:
        relogio_atual = [AGORA_REF]
        app = self._criar_app_com_oauth(
            criptografia=self.cripto,
            relogio=lambda: relogio_atual[0],
        )
        http = TestClient(app, base_url="https://salao.exemplo.com")

        token_puro, token_hash = gerar_token_convite()
        ok = self.repo.salvar_convite_profissional(
            "prof_a",
            token_hash=token_hash,
            expira_em=AGORA_REF + timedelta(days=7),
            agora=AGORA_REF,
        )
        self.assertTrue(ok)

        # Página pública do convite explica e mostra botão Entrar com Google
        r_page = http.get(f"/convite/{token_puro}")
        self.assertEqual(r_page.status_code, 200)
        self.assertIn("Google Agenda", r_page.text)
        self.assertIn("Entrar com Google", r_page.text)

        # Inicia OAuth com escopo mínimo calendar.app.created + access_type=offline + prompt=consent
        r_init = http.get(f"/convite/{token_puro}/iniciar", follow_redirects=False)
        self.assertEqual(r_init.status_code, 302)
        loc = r_init.headers["location"]
        self.assertIn("calendar.app.created", loc)
        self.assertIn("access_type=offline", loc)
        self.assertIn("prompt=consent", loc)
        state = parse_qs(urlparse(loc).query)["state"][0]

        # Callback troca code, cria calendário 'Studio Fabiana Rocha' e salva refresh_token criptografado
        self.oauth_fake.perfis_por_code["code_prof_a"] = (
            PerfilGoogle(email="ana@gmail.com", nome="Ana"),
            "refresh-secreto-da-ana",
        )
        r_cb = http.get(
            "/convite/callback",
            params={"code": "code_prof_a", "state": state},
        )
        self.assertEqual(r_cb.status_code, 200)
        self.assertIn("conectado com sucesso", r_cb.text.lower())

        prof_a = self.repo.obter_profissional("prof_a")
        self.assertEqual(prof_a.google_email, "ana@gmail.com")
        self.assertTrue(prof_a.google_calendar_id.endswith("@group.calendar.google.com"))
        self.assertIsNotNone(prof_a.refresh_token_enc)
        self.assertNotIn("refresh-secreto-da-ana", prof_a.refresh_token_enc)
        self.assertEqual(self.cripto.descriptografar(prof_a.refresh_token_enc), "refresh-secreto-da-ana")
        self.assertEqual(self.oauth_fake.calendarios_criados[0][1], "Studio Fabiana Rocha")

        # Reuso do mesmo link -> 410 amigável pedindo novo convite
        r_reuso = http.get(f"/convite/{token_puro}")
        self.assertEqual(r_reuso.status_code, 410)
        self.assertIn("novo link de convite", r_reuso.text.lower())

        # Convite expirado -> 410 amigável
        tok_exp, hash_exp = gerar_token_convite()
        self.repo.salvar_convite_profissional(
            "prof_b",
            token_hash=hash_exp,
            expira_em=AGORA_REF + timedelta(days=7),
            agora=AGORA_REF,
        )
        relogio_atual[0] = AGORA_REF + timedelta(days=8)
        r_exp = http.get(f"/convite/{tok_exp}")
        self.assertEqual(r_exp.status_code, 410)
        self.assertIn("expirou", r_exp.text.lower())

    def test_convite_sem_token_encryption_key_recusa_conectar(self) -> None:
        app = self._criar_app_com_oauth(criptografia=None)
        http = TestClient(app)

        tok, tok_hash = gerar_token_convite()
        self.repo.salvar_convite_profissional(
            "prof_a",
            token_hash=tok_hash,
            expira_em=AGORA_REF + timedelta(days=7),
            agora=AGORA_REF,
        )
        r = http.get(f"/convite/{tok}")
        self.assertEqual(r.status_code, 503)
        self.assertIn("TOKEN_ENCRYPTION_KEY", r.text)

    def test_desativar_profissional_remove_da_agenda_e_revoga_token(self) -> None:
        motor = MotorConversa(self.config, self.repo)
        self.repo.concluir_conexao_google_profissional(
            "prof_a",
            google_email="ana@gmail.com",
            google_calendar_id="cal_ana@group.calendar.google.com",
            refresh_token_enc=self.cripto.criptografar("refresh-ana"),
            agora=AGORA_REF,
        )

        self.repo.desativar_profissional("prof_a", AGORA_REF)
        prof_a = self.repo.obter_profissional("prof_a")
        self.assertFalse(prof_a.ativa)
        self.assertIsNone(prof_a.refresh_token_enc)
        self.assertIsNone(prof_a.google_calendar_id)
        self.assertIsNone(prof_a.google_email)

        # No fluxo de agendamento de Corte feminino (1), prof_a não aparece mais (só prof_c)
        motor.processar_mensagem("5585900000602", "menu", agora=AGORA_REF)
        r_profs = motor.processar_mensagem("5585900000602", "1", agora=AGORA_REF)
        ids_profs = [op.id for op in r_profs.opcoes]
        self.assertNotIn("prof_a", ids_profs)
        self.assertIn("prof_c", ids_profs)

    def test_espelho_usa_token_da_profissional_certa_e_marca_conexao_quebrada_em_revogacao(self) -> None:
        self.repo.semear_profissionais_se_vazio(self.config, agora=AGORA_REF)
        self.repo.concluir_conexao_google_profissional(
            "prof_a",
            google_email="ana@gmail.com",
            google_calendar_id="cal_ana@group.calendar.google.com",
            refresh_token_enc=self.cripto.criptografar("rt-ana"),
            agora=AGORA_REF,
        )
        self.repo.concluir_conexao_google_profissional(
            "prof_c",
            google_email="carla@gmail.com",
            google_calendar_id="cal_carla@group.calendar.google.com",
            refresh_token_enc=self.cripto.criptografar("rt-carla"),
            agora=AGORA_REF,
        )

        eventos_enviados: list[dict[str, Any]] = []
        espelho = EspelhoGoogleCalendarPorProfissional(
            self.repo,
            self.oauth_fake,
            self.cripto,
            fabrica_cliente_eventos=lambda at: _ClienteEventosFake(at, eventos_enviados),
        )
        sinc = SincronizadorCalendario(self.config, self.repo, espelho=espelho)
        motor = MotorConversa(self.config, self.repo, sincronizador_calendario=sinc)

        # Agendamento para prof_a usa access_token renovado do rt-ana e cal_ana
        motor.processar_mensagem("5585900000603", "menu", agora=AGORA_REF)
        motor.processar_mensagem("5585900000603", "1", agora=AGORA_REF)  # Corte feminino
        motor.processar_mensagem("5585900000603", "1", agora=AGORA_REF)  # prof_a
        motor.processar_mensagem("5585900000603", "26/12 10:00", agora=AGORA_REF)
        motor.processar_mensagem("5585900000603", "1", agora=AGORA_REF)

        self.assertEqual(len(eventos_enviados), 1)
        self.assertEqual(eventos_enviados[0]["access_token"], "at_for_rt-ana")
        self.assertEqual(eventos_enviados[0]["calendar_id"], "cal_ana@group.calendar.google.com")

        # Agendamento para prof_b (sem conexão Google) confirma normalmente sem erro nem evento
        motor.processar_mensagem("5585900000604", "menu", agora=AGORA_REF)
        motor.processar_mensagem("5585900000604", "7", agora=AGORA_REF)  # Manicure
        motor.processar_mensagem("5585900000604", "1", agora=AGORA_REF)  # prof_b
        motor.processar_mensagem("5585900000604", "26/12 14:00", agora=AGORA_REF)
        r_b = motor.processar_mensagem("5585900000604", "1", agora=AGORA_REF)
        self.assertIn("Agendamento confirmado!", r_b.texto)
        self.assertEqual(len(eventos_enviados), 1)

        # Revogação do token de prof_c: não bloqueia agendamento e marca conexao_quebrada=True
        self.oauth_fake.falhar_renovacao_para.add("rt-carla")
        motor.processar_mensagem("5585900000605", "menu", agora=AGORA_REF)
        motor.processar_mensagem("5585900000605", "1", agora=AGORA_REF)  # Corte feminino
        motor.processar_mensagem("5585900000605", "2", agora=AGORA_REF)  # prof_c
        motor.processar_mensagem("5585900000605", "26/12 11:00", agora=AGORA_REF)
        r_c = motor.processar_mensagem("5585900000605", "1", agora=AGORA_REF)
        self.assertIn("Agendamento confirmado!", r_c.texto)
        self.assertTrue(self.repo.obter_profissional("prof_c").conexao_quebrada)


if __name__ == "__main__":
    unittest.main()
