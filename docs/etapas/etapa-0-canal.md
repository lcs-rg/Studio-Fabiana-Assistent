# Etapa 0 — Viabilidade do canal (WhatsApp Cloud API)

- **Status:** Implementada e testada localmente; aguardando validação manual do envio real (`hello_world`) no painel da Meta.
- **Data:** 17/12/2026
- **Commit base:** `aa2f393` — `feat(etapa-0): inicializa repositorio, move README e cria teste do canal WhatsApp`
- **Branch / Remoto:** `main` (`https://github.com/lcs-rg/Studio-Fabiana-Assistent.git`)

## O que foi feito

1. **Estrutura inicial e repositório**
   - `docs/README.md` movido para a raiz (`README.md`) e atualizado com o guia manual da Etapa 0.
   - Repositório Git inicializado em `main` e conectado ao remoto no GitHub.
   - Criados `.gitignore` (cobrindo `.env`, caches Python e bancos locais) e `.env.example` (apenas variáveis e placeholders fictícios).

2. **Script mínimo do canal (`scripts/send_hello.py`)**
   - Usa apenas a biblioteca padrão do Python 3 (sem dependências externas).
   - Lê exclusivamente variáveis de ambiente (`WHATSAPP_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `TEST_RECIPIENT`, opcional `WHATSAPP_API_VERSION=v22.0`), com carregamento automático de `.env` local se presente.
   - Falha com mensagem clara indicando exatamente quais variáveis estão ausentes ou com valores de exemplo.
   - Trata erros HTTP/rede exibindo código, subcódigo e mensagem da API da Meta, com sanitização (`[REDACTED]`) para nunca expor o token.

3. **Testes (`tests/test_send_hello.py`)**
   - `python -m unittest discover -s tests -v`: **5/5 passando**.
   - Cobertura: variáveis ausentes, placeholders rejeitados, formato do payload `hello_world`, fluxo de sucesso e erro HTTP sem vazamento de token.
   - Validação direta via CLI (`python scripts/send_hello.py` sem `.env`): exit code `1` com listagem clara das 3 variáveis faltantes.

## Pendência manual antes da Etapa 1

- Configurar o app WhatsApp no Meta for Developers (número de teste + destinatário verificado + token temporário), criar o `.env` local e rodar `python scripts/send_hello.py`.
- Confirmar a chegada do `hello_world` no WhatsApp e responder à mensagem para validar a abertura da janela de 24h.
- Se não chegar, resolver o canal antes de avançar.

## Próximo passo (para continuidade via CLI ou mobile)

- **Etapa 1 — Domínio** (ver `docs/SPEC.md`, seção 6): criar `salao.yaml` com catálogo genérico da seção 2, modelos Pydantic, motor de disponibilidade puro com as duas buscas de alternativa e suíte completa de testes.
- Ao concluir a Etapa 1, registrar em `docs/etapas/etapa-1-dominio.md` e subir para `origin main`.
