@AGENTS.md

# software-factory-ade

ADE com a interface do T3 Code (`apps/`, `packages/`, `infra/`; origem em `UPSTREAM.md`) e o motor da **Software Factory** (`factory/`, `.claude/`, `docs/specs/`).

- O `AGENTS.md` importado acima e do T3 e vale para o **codigo do T3** (comandos `vp`, estilo, testes). Se ele divergir da Factory em fluxo, estado, delegacao, PR ou merge, **vale a Factory**.
- Agente so nasce pela Factory: as ferramentas `mcp__t3-code__*` que criam ou comandam agentes (ex.: `delegate_task`, `watch_pull_request`) estao negadas em `.claude/settings.json`. Teste: `tests/test_t3_tools_denied.py`.
- O quadro vive no checkout principal e nao e versionado: em worktree criado pelo T3 ele aparece vazio. Por isso `t3.json` usa `"defaultThreadEnvMode": "local"`.
- O produto de exemplo da Factory (`src/`) nao veio. `tests.test_orders`, `tests.test_product_live` e `tests.test_product_screen` dependem dele e ficaram fora; o job `product-tests` do CI cobre os testes unitarios e de Chromium de `apps/web` (o projeto `render-scenarios` fica fora) e a leitura do quadro no servidor (`apps/server/src/factory`); os demais testes de `apps/server`, o desktop e o mobile ficam fora e valem `NOT_RUN` (ver `docs/specs/ci-cd.md`).
- SPEC padrao do marketplace: `docs/specs/prd-marketplace-b2b.md`; todo pedido de feature segue `docs/specs/templates/feature.md`.

## Software Factory

Leia o `README.md` (instalacao passo a passo) e `docs/specs/`. `client-agent` (caixa-preta de frontend, **somente screenshots, sem videos**) entra **sob demanda** do `chief-of-staff`. Docs (OpenWiki) atuam **depois do QA**: o card so vai a `review` com `openwiki-update` do papel `docs` mais novo que o ultimo QA/Security/Client-Agent (`factory/config.json`: `docs_after_qa`).

Rodar: `claude --agent chief-of-staff` (subagentes nao criam subagentes: o orquestrador precisa ser o agente principal) ou `/factory <pedido>`; `/factory-wave` roda uma onda paralela; `/factory-status` mostra quadro, gates e trilha.

Fonte da verdade: `docs/specs/factory-spec.md` (regras e onde cada uma e aplicada) e `docs/specs/harness-playbook.md` (raciocinio, paralelismo e resultado). Contrato dos agentes: `docs/specs/agent-report.schema.json`.

Invariantes (aplicadas por CLI, hooks, permissoes e MCP, nao so por prompt):

1. So o chief-of-staff abre card e so ele registra evidencia (`ingest`).
2. Estado so muda por `python3 factory/factory.py`; Write/Edit em `factory/{cards,specs,reports,trail}` e bloqueado.
3. Nenhuma parada no terminal, com uma excecao (liberar orcamento, item 9): `implementation` e `release` o orquestrador registra; ao entrar em `review`, a fabrica espera o CI do SHA final, registra `ci-pr`, registra `delivery` (`--kind pr` exige o `ci-pr`), promove o PR de rascunho a pronto (`gh pr ready`) e suspende o gate `merge`. A unica acao humana do ciclo e revisar e mesclar o PR no GitHub; depois disso o gate `merge` e aprovado com `--by` = login de quem mesclou, conferido no GitHub. Git merge, approve de PR e force-push continuam negados.
4. Sem merge, sem approve de PR, sem force-push, sem push em main; PR nasce em rascunho (`--draft`) e so sai do rascunho (`gh pr ready`) apos verificacao em `review`.
5. Em branch `factory/FF-NNN` so se escreve dentro das fatias do card e dentro do proprio worktree (inclusive em `factory/`, `.claude/` e `.github/` quando declarados em fatia; `.git` e o estado `factory/{cards,specs,reports,trail.jsonl,dispatch.jsonl,.lock,.guard}` sao sempre proibidos): com o card em `build`, as fatias de codigo (builder); com o card em `qa`, **somente a fatia `docs`** (agente de docs apos o QA, `docs_after_qa`). Nas demais colunas, nada.
6. PASS exige referencia; so CI/execucao observada conta como execucao; teste do produto sem isso e `NOT_RUN`. Criterio de comportamento so passa por `factory.py prove`: teste citado pelo QA aprovado no CI do commit que ele viu, ou gravacao confirmada por pessoa; ler o codigo nao prova.
7. Fatias disjuntas; onda <= 5; falha -> `rework` (max 2) -> `blocked`. Sai de `blocked` so por `unblock`: pedido corrigido ou fatias refeitas o orquestrador resolve; limite de rework e gate recusado exigem decisao de pessoa (`--by`), com no maximo duas voltas a `build` por card.
8. Subagentes rodam em modo estrito (lista de permissao no `bash_guard`). A protecao de branch do GitHub e a parede final; o job `branch-protection` le as regras ativas e falha se a parede nao estiver de pe.
9. Orcamento por card: 12 agentes por padrao (`factory/config.json`: `max_agents_per_card`, gravado no card ao abrir). Todo acionamento de agente cita exatamente um card e conta antes de comecar. No limite nada novo comeca ate uma pessoa liberar: `factory.py budget <id> --add N --by <pessoa> --reason "<resposta dela>"`, que o Claude Code pede para confirmar. Tokens so sao registrados, nunca travam.

Sessao do projeto = `chief-of-staff` (`"agent"` em `.claude/settings.json`). Time Mac/Windows, `python3 factory/doctor.py` e roteiro de aceitacao: `docs/specs/team-setup.md`.

CI/CD em `.github/workflows/` (`ci`, `post-merge`, `openwiki-update`; ver `docs/specs/ci-cd.md`); driver headless do OpenWiki em `factory/openwiki_driver.py`.

Hooks em `.claude/hooks/` (`bash_guard`, `scope_guard`, `prompt_guard`, `budget_guard`, `session_start`, `dispatch_log`); MCP `factory` em `factory/mcp_server.py` (leitura + `ingest`; sem gate, sem open, sem merge); MCP `openwiki` (docs). Testes: `python3 -m unittest discover -s tests`.
