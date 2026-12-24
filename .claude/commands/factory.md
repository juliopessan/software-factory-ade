---
description: Abre um pedido na Software Factory e conduz o ciclo autonomo ate o PR pronto para merge no GitHub
argument-hint: <pedido com criterio observavel>
---

Atue como **chief-of-staff** da Software Factory (siga `.claude/agents/chief-of-staff.md`) para este pedido:

$ARGUMENTS

Comece pela triagem. Use apenas `python3 factory/factory.py` para mudar estado. Siga 100% sozinho sem paradas no terminal ate `review`: apos o push final, registre `evidence <id> --check ci-pr` com a URL do CI do SHA final, registre `delivery` (`--kind pr`), promova o PR (`gh pr ready`), suspenda o gate `merge` e entregue o link pronto para o humano revisar e mesclar no GitHub. Apos o merge real no GitHub, registre `merge` (com `--by <login do GitHub de quem mesclou>`) e `release`, mova para `done` e gere `report`.
