# CI/CD: o que roda no PR e depois do merge

Tres workflows em `.github/workflows/`. Nenhum deles mescla, aprova ou tira PR do rascunho: o merge e humano (a protecao da `main` no GitHub e a parede; ver `factory-spec.md`).

| Workflow | Quando roda | O que faz | Permissoes |
|---|---|---|---|
| `ci.yml` | PR aberto/atualizado, push em `main`, manual, semanal | `travas` (identifica o que mudou, `branch-protection`, `workflow-lint`, `wiki-check`), `factory-tests` e `product-tests` (testes da interface e da leitura do quadro; ver abaixo) | `contents: read`; **sem segredos** |
| `post-merge.yml` | PR **mesclado** (`closed` + `merged == true`) | identifica card e tipo de mudanca pela API do PR, reexecuta as verificacoes no commit de merge e **comenta no PR com a URL da execucao** (PR de fork: so no resumo da execucao, pois o token e somente leitura) | `contents: read`, `pull-requests: write` |
| `openwiki-update.yml` | push em `main` que muda algo **fora** de `openwiki/` | se a wiki ficou desatualizada **e** ha chave de provedor, roda `openwiki code --update --print` e abre um PR **em rascunho** so com `openwiki/` | `contents: write`, `pull-requests: write` (so este job) |

## Como o workflow "identifica" (`factory/ci_identify.py`)

- **Card**: a branch exata `factory/FF-NNN` tem prioridade; senao o primeiro `FF-NNN` do titulo (fallback so indicativo).
- **Tipo de mudanca** (por caminho): `wiki` (`openwiki/`), `workflows` (`.github/`), `agents` (`.claude/`, `.cursor/`, `.mcp.json`, `CLAUDE.md`, `AGENTS.md`), `factory` (`factory/`, `tools/review_rules*`, testes da fabrica), `product` (`apps/`, `packages/`, `infra/`, `src/`, `tests/test_orders*`, `tests/test_product_*`), `docs` (`docs/`, `README.md`), `other`.
- **O que roda**: `travas` sempre, com os quatro passos rodando mesmo se um falhar (`wiki-check` valida JSON, frontmatter e manifesto da wiki). `factory-tests` nunca e dispensado. Em PR, `product-tests` e dispensado quando a mudanca e so de docs/wiki, e `cross-platform` roda so o Windows, dispensado quando a mudanca e so de produto (com ou sem docs/wiki). **Pulado conta como aprovado** em check obrigatorio, por isso a dispensa exige `false` explicito e identificacao com sucesso; push em `main` roda tudo menos `cross-platform`, execucao manual e semanal (segunda, 06:00 UTC) rodam tudo, e o `post-merge` sempre roda os testes da fabrica.
- **Lista de arquivos vazia** (desconhecida) roda o `product-tests`. Apagar testes num PR nao dispensa: o caminho apagado continua na lista e nao e docs/wiki.
- **O que o `product-tests` cobre**: a suite completa de `apps/web` (projetos `unit` e `browser`, este em Chromium headless) e os testes de `apps/server/src/factory` (leitura do quadro). **Fica fora** e vale `NOT_RUN`: os demais testes de `apps/server`, o desktop, o mobile, os testes de `packages/` e `infra/` e o projeto `render-scenarios` de `apps/web`. Uma mudanca ali roda o job, mas o verde nao prova essa parte. Os tres comandos rodam mesmo se um falhar; qualquer falha, ou um comando que nao ache teste, deixa o job vermelho. O job usa a imagem fixa `ubuntu-24.04`, porque o Playwright instalado nao tem Chromium para o `ubuntu-26.04`.
- **Resultado por teste**: `factory-tests` e `product-tests` publicam no proprio log o nome e o resultado de cada teste (linhas `test-results:v1:`, compactadas por `factory/ci_results.py`; em artefato, a rede das sessoes de nuvem bloquearia a leitura). E o que `factory.py prove` le para provar os criterios (ver `factory-spec.md`). Ele sai mesmo com teste vermelho; suite que nao rodou fica sem resultado, logo sem prova. Renomear esses jobs ou o `ci.yml` quebra o `prove`. Log apagado pelo prazo de retencao do GitHub, rode o CI de novo.
- **Deriva da wiki**: se codigo/agentes/fabrica mudaram desde o `gitHead` de `openwiki/.last-update.json`, o `openwiki-update` entra em acao.
- **Seguranca das saidas**: titulo e branch do PR sao entrada nao confiavel. Chegam por `env:` (nunca interpolados em `run:`) e so saem como valores de dominio fechado (card validado por regex, categorias fixas, booleanos). O `workflow-lint` impede regressao dessa regra.

O job `cross-platform` (macOS e Windows) e **informativo** para o GitHub: fora dos checks obrigatorios, com `continue-on-error` so em PR (falha manual ou semanal aparece vermelha). Um CI novo no mesmo PR cancela o que estiver rodando, para nao atrasar os checks obrigatorios. A Factory nao o registra nem espera por ele; job que falhou com passos executados vira pendencia.

## Checks para a protecao de branch (nomes exatos)

O passo `branch-protection` do job `travas` le `GET /repos/{o}/{r}/rules/branches/main` e falha se a `main` nao exigir PR, um numero de aprovacoes inteiro (0 vale para um operador so), os checks abaixo, e o bloqueio de force-push e de exclusao. Checks obrigatorios: `travas`, `factory-tests`, `product-tests`.

**Nota da troca (FF-016, passo humano):** no ruleset da `main`, os checks exigidos mudam para esses tres **antes do merge** do PR que faz a troca. Sem isso o `travas` fica vermelho e os nomes antigos ficam esperando uma execucao que nao vem.

## Do CI para a Factory: evidencia `ci`

A Factory nao executa nada; o CI executa. O `post-merge` nao executa os testes do produto: o comentario dele diz `NOT_RUN` para `product-tests` e aponta o workflow `ci` na `main`. Com a URL de uma execucao do `ci` em que o `product-tests` passou:

```bash
python3 factory/factory.py evidence FF-004 --check product-tests --status PASS --kind ci --ref https://github.com/<o>/<r>/actions/runs/<id>
```

A entrega `pr` exige antes o check `ci-pr` do SHA final, registrado pelo chief-of-staff com o card em `review` (`product-tests` sozinho nao libera): `evidence <id> --check ci-pr --status PASS --kind ci --ref <URL da execucao>`. Vale PASS so com todos os checks obrigatorios em `success`; `product-tests` pulado so quando a identificacao do `travas` o dispensou (PR so de docs/wiki); `cancelled` nao conta.

So `kind` `ci`/`observed` com URL valida contam como execucao: com isso o desfecho de um card pode deixar de ser `aceito-com-ressalvas`. O QA pode obter a mesma URL por `gh api repos/<o>/<r>/commits/<sha>/check-runs` (somente leitura). **Atencao:** `kind: ci` prova que a referencia e uma URL valida, nao que o CI existe: confira o link.

## Configuracao (uma vez)

| Onde | Nome | Para que |
|---|---|---|
| Variavel | `OPENWIKI_PROVIDER` (padrao `anthropic`) e, opcional, `OPENWIKI_MODEL_ID` | provedor do `openwiki-update` |
| Segredo | `ANTHROPIC_API_KEY` \| `OPENAI_API_KEY` \| `OPENROUTER_API_KEY` \| `GEMINI_API_KEY` (o do provedor escolhido) | sem ele o job so avisa e termina verde |
| Segredo (opcional) | `OPENWIKI_PR_TOKEN` | PRs criados com o token padrao **nao disparam o CI**; use um PAT/GitHub App restrito se quiser o CI no PR da wiki |
| Settings > Actions > General | *Allow GitHub Actions to create and approve pull requests* | necessario para o `openwiki-update` abrir o PR; **mantenha a aprovacao de PR por Actions desligada** |

## Garantias dos workflows (verificadas por `ci_lint_workflows.py` em todo PR)

W1 toda `uses:` fixada em SHA de 40 hex; W2 `permissions:` no topo; W3 nunca `pull_request_target`; W4 nenhuma expressao nao confiavel em `run:`; W5 sem auto-merge nem aprovacao automatica; W6 PR de workflow sempre rascunho e `add-paths` restrito (sem `.github`).

## Limites

- Os workflows **nao foram executados antes do primeiro PR que os contem**: a validacao local e lint, parse YAML e testes da logica (`ci_identify`, `ci_lint_workflows`). O primeiro run real e o proprio PR.
- O `openwiki-update` depende de segredo e de rede e **nao** foi exercitado de ponta a ponta (so a logica de deriva e o driver, contra o OpenWiki real em repositorio descartavel).
- O OpenWiki tambem reescreve `CLAUDE.md`/`AGENTS.md` e instala um workflow proprio: o PR da wiki leva **so** `openwiki/` (`add-paths`), e o workflow gerado pelo OpenWiki **nao deve ser adotado** (sem rascunho, com `add-paths` amplo).
- Editar `.github/` e area proibida para o builder (e para o `scope_guard` em branch de card). A protecao da `main` no GitHub e a parede final.
