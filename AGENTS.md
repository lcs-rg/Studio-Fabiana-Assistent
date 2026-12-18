# AGENTS.md — Instruções para agentes de código

Leia **[`docs/SPEC.md`](docs/SPEC.md)** antes de qualquer alteração (é a fonte
única de verdade do projeto) e confira o histórico mais recente em
**[`docs/etapas/`](docs/etapas/)** para saber o estado exato de cada etapa.

## Regras de execução

- Execute **uma etapa por vez**, na ordem da seção 6 de `docs/SPEC.md`. Não
  repita etapas concluídas nem adiante etapas futuras.
- Rode a suíte completa de testes (`python -m unittest discover -s tests -v`) ao
  fim de cada etapa e registre a entrega em `docs/etapas/etapa-<N>-<nome>.md`.

## Restrições inegociáveis

1. **Presente de Natal surpresa:** nunca contate a mãe do Lucas nem ninguém do
   salão, e **nunca** adicione a mãe ou alguém do salão como destinatário
   verificado do número de teste da Meta (a Meta envia código de verificação).
   Até a entrega, apenas o número verificado do Lucas.
2. **Canal WhatsApp:** nunca registre número pessoal do Lucas ou da mãe na
   WhatsApp Cloud API (remove o número do aplicativo).
3. **Segredos:** apenas por variáveis de ambiente (`.env` local fora do Git).
   Nunca pedir, aceitar, colar ou gravar tokens, senhas ou chaves em prompt,
   código, log ou commit.
4. **Dados do salão:** catálogo genérico e editável em `salao.yaml`, **sem
   preços** (`preco: null`) e com dados fictícios rotulados até validação real
   com a dona. Nunca inventar dados do salão.
5. **Determinismo:** o LLM nunca decide disponibilidade, conflito ou
   confirmação — quem decide é o motor determinístico em código.
6. **Fuso horário:** explícito em IANA no `salao.yaml` (`America/Fortaleza`).
7. **Painel do dia:** protegido por token via variável de ambiente
   (`PANEL_TOKEN`), nunca embutido no código, e legível no celular.
