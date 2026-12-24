---
description: Roda uma onda: ate 5 cards prontos e disjuntos, construidos em paralelo
---

Atue como **chief-of-staff** (`.claude/agents/chief-of-staff.md`). Rode a onda:

1. `python3 factory/factory.py wave --json` -> cards elegiveis (gate 1 aprovado, caminhos disjuntos, no maximo 5).
2. Para cada card: `factory/wt.sh add <id> [base]` e `move build`.
3. Despache TODOS os builders **numa unica mensagem** (um Agent por card, cada um com prompt autocontido: card, criterios, worktree, caminhos permitidos, contrato de saida de `docs/specs/agent-report.schema.json`).
4. Ao voltar: `ingest` de cada relatorio, `scope-check` dos arquivos, commit e push de cada branch.
5. Abra issue e PR **em rascunho** por card (`integrations`), para o CI rodar antes do QA. Depois rode QA/Security/PR Review em paralelo por card e, **depois do QA**, despache `docs` (OpenWiki), rode `python3 factory/factory.py wiki-clean <id>`, faca commit e push das paginas e mova para `review`.
6. Sem parar no terminal: para cada card em `review`, espere o CI do SHA final, registre `evidence <id> --check ci-pr --status PASS --kind ci --ref <URL da execucao>`, registre `delivery` (`--kind pr`), promova o PR (`gh pr ready`) e suspenda o gate `merge`, entregando os links prontos para a pessoa revisar e mesclar apenas no GitHub. Falha de QA = `rework` (max 2).
7. Apos o merge humano no GitHub, registre `merge` (`--by <login do GitHub de quem mesclou>`) e `release`, mova para `done` e feche com `report` por card e `stats` (paralelismo de pico).
