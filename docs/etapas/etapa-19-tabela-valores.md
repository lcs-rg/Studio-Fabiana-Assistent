# Etapa 19 — Tabela oficial de valores no RAG e preços no menu

## Contexto

Com o envio da tabela oficial de valores do **Studio Fabiana Rocha**
(atualizada em `01/10/2026`), o bot passa a responder dúvidas de preço com base
exclusivamente na tabela transcrita e exibe o valor/faixa de cada serviço tanto
no menu de agendamento quanto na confirmação final.

Continua proibido inventar qualquer valor fora da tabela: perguntas sobre
serviços inexistentes na tabela caem em *"não sei"* com oferta de `atendente` e
`menu`.

---

## O que foi entregue

1. **Base de conhecimento e RAG (`docs/conhecimento/` + `salao_bot/rag.py`):**
   - Criado `docs/conhecimento/valores.md` com todas as categorias e valores
     exatos da tabela oficial (Unhas, Alongamentos, Escovas por tamanho,
     Promoções de segunda a quinta, Higienização, Tratamentos, Depilação,
     Estética, Maquiagem, Penteado/Cílios/Brow, Coloração, Químicas, Mechas e
     Terapia capilar).
   - Atualizados `docs/conhecimento/servicos.md` e `docs/conhecimento/pagamento.md`
     removendo a regra antiga de nunca informar preço e alinhando com a tabela
     oficial e promoções de segunda a quinta.
   - `salao_bot/rag.py`: ajustado para priorizar `valores.md` em perguntas de
     preço, evitar falsos positivos em itens fora da tabela e incluir o
     lembrete de que as promoções valem de segunda a quinta-feira.

2. **Preços oficiais no `salao.yaml`, menu e confirmação:**
   - `salao_bot/config.py`: `ServicoConfig` ganhou campos opcionais
     `preco_max` e `preco_obs` (100% retrocompatível com `preco: null`) e
     método `formatar_preco()`.
   - `salao.yaml`: preenchidos os 9 serviços do menu com os valores/faixas
     oficiais:
     - Corte feminino — `R$ 100`
     - Escova — `R$ 28 a R$ 72 (por tamanho)`
     - Coloração — `R$ 105 a R$ 125`
     - Iluminado / mechas — `R$ 612 a R$ 862 (pacote completo)`
     - Alisamento / sealing — `R$ 350 a R$ 500`
     - Terapia capilar — `R$ 400 a R$ 600 (avaliação R$ 100)`
     - Manicure — `R$ 32`
     - Pedicure — `R$ 32`
     - Design de sobrancelha — `R$ 26 a R$ 28`
   - `salao_bot/conversa.py` e `salao_bot/whatsapp.py`:
     - Menu numerado (Vonage/texto) exibe nome, duração e preço/faixa.
     - Lista interativa WhatsApp Cloud API mantém `title` <= 24 caracteres e
       exibe duração + preço/faixa na `description` (<= 72 caracteres).
     - Mensagem de confirmação do agendamento exibe a linha `- Valor: ...` com
       o valor/faixa do serviço escolhido.

3. **Testes (`tests/test_etapa19_tabela_valores.py`):**
   - 6 novos testes cobrindo `"quanto é a escova?"` (faixa por tamanho +
     segunda a quinta), `"quanto custa o loiro iluminado?"` (`R$ 812`),
     `"quais são as promoções?"` (segunda a quinta), serviço fora da tabela
     (não inventa valor), menu numerado + lista WhatsApp com valores e
     confirmação com valor, além da compatibilidade com `preco=None`.
