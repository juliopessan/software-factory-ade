# Template de feature (padrão do PRD)

Copie o bloco, preencha e use o texto como pedido: `/factory <Pedido + Critério observável>`.
Referência: [`../prd-marketplace-b2b.md`](../prd-marketplace-b2b.md).

```
ID / Épico:            F1.4 / E1
Pedido (1 frase):      Aprovar o seller cria a conta Stripe Express
Critério observável:   [verificável por teste/CI; com números quando houver dinheiro. Só escopo, documento ou configuração se provam lendo: [leitura:escopo] não muda a API]
Fora de escopo:        [o que NÃO entra]
Rótulo:                NATIVO | CONFIG | EXTENSÃO | DECISÃO
Blocos Mercur:         módulo / link / workflow / rota / subscriber / tela
Fatias (dono:caminho): backend:src/workflows/seller/ · frontend:src/admin/routes/sellers/ · docs:openwiki/
Dinheiro/fisco:        sim/não → se sim, gate humano com responsável de negócio
Integrações e MCPs:    [quais; sempre sandbox]
Automação de navegador: Playwright no CI (evidência) | exploração (computer use / browser use / Playwright MCP — nunca PASS)
UX de espera:          [se houver chat/assistente: estados, etapa real, reduced-motion]
Evidência esperada:    product-tests (e e2e, se houver) verde no CI (URL) + teste de compensação
Context pack:          arquivos-alvo + tipos relevantes (teto do papel)
Riscos:                [ex.: conta órfã na Stripe]
```

## Regras de preenchimento
- **Critério observável** é obrigatório e precisa ser checável por teste: valores em centavos, prazos com relógio simulado.
- **Um critério, um comportamento.** Sem marcador, ele é de execução: só passa com teste aprovado no CI. Só três tipos passam por leitura, com o marcador no início: `[leitura:escopo]`, `[leitura:documento]` e `[leitura:configuracao]`. Aparência, movimento e acessibilidade são comportamento.
- Pedido vago, com segredo ou com force-push vai para `blocked` (invariante 7).
- Fatias de um mesmo plano nunca cobrem o mesmo caminho; onda ≤ 5 cards.
- Nada de chave real, caminho de máquina local ou dado pessoal no card.
