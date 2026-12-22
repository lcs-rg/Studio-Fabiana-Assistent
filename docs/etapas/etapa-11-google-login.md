# Etapa 11 — Acesso só com Google: painel de gerentes + agenda por funcionária

- **Status:** Concluída e validada com testes automatizados usando fakes/mocks do Google (zero rede real, zero segredos no repositório).
- **Data:** 22/12/2026
- **Branch / Remoto:** `main`

## O que foi entregue

1. **Profissionais no SQLite (`salao_bot/repositorio.py`, `salao_bot/conversa.py`)**
   - Nova tabela `profissionais` com `id`, `nome`, `servicos_json`, `folgas_json`, `almoco_inicio`, `almoco_fim`, `ativa`, `google_email`, `google_calendar_id`, `refresh_token_enc`, `conexao_quebrada`, `convite_token_hash`, `convite_expira_em`, `convite_usado_em`.
   - `salao.yaml` vira **semente**: na primeira subida (tabela vazia), `semear_profissionais_se_vazio()` importa as profissionais do YAML; depois o banco manda e cadastrar, editar ou desativar profissional não exige editar YAML nem fazer deploy.
   - `MotorConversa` lê profissionais ativas direto do SQLite via `config_efetiva`. Profissional desativada some das opções de agendamento e tem tokens/acesso revogados.

2. **Painel de gerentes com "Entrar com Google" (`salao_bot/google_oauth.py`, `salao_bot/painel_google.py`, `salao_bot/painel.py`)**
   - OAuth 2.0 / OpenID Connect com escopos mínimos `openid email profile` e `state` anti-CSRF assinado.
   - Apenas e-mails listados em `MANAGER_EMAILS` (separados por vírgula, comparação case-insensitive) entram no painel; demais contas recebem HTTP `403`.
   - Sessão em cookie `HttpOnly`, `SameSite=Lax` e `Secure` (em HTTPS) assinado com `SESSION_SECRET`.
   - `PANEL_TOKEN` segue disponível como **fallback de emergência** apenas se definido no ambiente.
   - Sem `GOOGLE_CLIENT_ID`/`GOOGLE_CLIENT_SECRET`, o botão "Entrar com Google" some e o painel funciona exatamente como antes.

3. **Convite único da funcionária (`/convite/<token>`)**
   - Gerente cadastra a profissional no painel e gera link único válido por **7 dias** (token aleatório guardado no banco apenas como hash SHA-256).
   - Página pública `/convite/<token>` explica em português simples que ela verá a agenda dela no Google Agenda e oferece botão **"Entrar com Google"** solicitando `calendar.app.created openid email`, `access_type=offline`, `prompt=consent`.
   - Callback `/convite/callback` valida `state` anti-CSRF e convite, troca `code` por tokens, cria calendário secundário **`Studio Fabiana Rocha`** na conta dela, criptografa `refresh_token` com Fernet (`TOKEN_ENCRYPTION_KEY`; sem essa variável, recusa conectar com erro claro) e marca o convite como usado.
   - Link reusado ou expirado exibe página amigável (HTTP `410`) pedindo novo convite à gerência.

4. **Espelho por funcionária (`salao_bot/calendario.py`)**
   - `EspelhoGoogleCalendarPorProfissional` usa o `refresh_token` criptografado + `google_calendar_id` de cada profissional, renovando o `access_token` automaticamente.
   - Profissional sem conexão simplesmente não espelha e nunca bloqueia agendamentos.
   - Falha de renovação ou revogação marca `conexao_quebrada=True` visível no painel para a gerência gerar novo convite.

---

## Passo a passo para criar o cliente OAuth no Google Cloud (sem valores reais)

1. Acesse [console.cloud.google.com](https://console.cloud.google.com/) e selecione (ou crie) o projeto do studio.
2. Em **APIs e Serviços → Biblioteca**, ative a **Google Calendar API**.
3. Em **APIs e Serviços → Tela de permissão OAuth** (*OAuth consent screen*):
   - Escolha **Externo** (*External*).
   - Preencha nome do app (`Studio Fabiana Rocha`), e-mail de suporte e contato do desenvolvedor.
   - Adicione os escopos: `openid`, `email`, `profile` e `https://www.googleapis.com/auth/calendar.app.created`.
   - **Aviso importante sobre modo de teste / verificação do app:** enquanto o app estiver em **Modo de teste (Testing)**, apenas os e-mails adicionados manualmente em **Usuários de teste** (*Test users*) conseguirão fazer login (gerentes e funcionárias que forem conectar a agenda; limite de até 100 usuários de teste, suficiente para o salão!). Além disso, em modo de teste o Google pode expirar `refresh_token` após 7 dias — para evitar isso em produção contínua, clique em **Publicar aplicativo** (*Publish app*) e conclua a verificação da Google para o escopo de calendário quando o studio for para uso definitivo.
4. Em **APIs e Serviços → Credenciais → Criar credenciais → ID do cliente OAuth**:
   - Tipo: **Aplicativo da Web** (*Web application*).
   - **Origens JavaScript autorizadas** (*Authorized JavaScript origins*):
     - `https://<seu-dominio>` (ex.: `https://studio-fabiana-assistent.onrender.com`)
   - **URIs de redirecionamento autorizados** (*Authorized redirect URIs*):
     - `https://<seu-dominio>/auth/google/callback`
     - `https://<seu-dominio>/convite/callback`
     - *(Para teste local, opcionalmente adicione `http://127.0.0.1:8000/auth/google/callback` e `http://127.0.0.1:8000/convite/callback`.)*
5. Copie o **ID do cliente** (`GOOGLE_CLIENT_ID`) e a **Chave secreta do cliente** (`GOOGLE_CLIENT_SECRET`) apenas para as variáveis de ambiente do servidor/Render (nunca em código ou Git).

### Variáveis de ambiente da Etapa 11

| Variável | Descrição |
|---|---|
| `GOOGLE_CLIENT_ID` | Client ID OAuth 2.0 criado no Google Cloud. |
| `GOOGLE_CLIENT_SECRET` | Client Secret OAuth 2.0 criado no Google Cloud. |
| `MANAGER_EMAILS` | Lista de e-mails de gerentes autorizadas, separados por vírgula (case-insensitive). |
| `SESSION_SECRET` | Segredo aleatório longo para assinar cookies de sessão e `state` anti-CSRF. |
| `TOKEN_ENCRYPTION_KEY` | Chave Fernet para criptografar `refresh_token` das funcionárias (gerar com `python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`). |
| `PUBLIC_BASE_URL` | URL pública HTTPS do servidor (ex.: `https://studio-fabiana-assistent.onrender.com`), usada para montar `redirect_uri` e links de convite. |
| `PANEL_TOKEN` | Opcional quando OAuth está ativo — mantido apenas como fallback de emergência. |
