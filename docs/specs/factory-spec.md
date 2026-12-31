# Software Factory - especificacao

Fabrica de software agentica 100% autonoma do pedido ao PR pronto para revisao e merge no GitHub (aberto em rascunho logo apos o build para o CI rodar antes do QA, e promovido via `gh pr ready` ao entrar em `review`). **Zero paradas no terminal; a unica revisao humana e o merge no GitHub.**
Este documento e a fonte da verdade das regras; cada regra aponta onde e aplicada por MAQUINA, nao por prompt.

## Maquina de estados do card

```mermaid
stateDiagram-v2
    [*] --> backlog: open (so chief-of-staff)
    backlog --> ready: triage (criterio observavel)
    backlog --> blocked: vago / segredo / force-push
    ready --> build: gate implementation aprovado + plano disjunto
    build --> ready: replan (fatia faltando; gate implementation volta a pendente)
    qa --> ready: replan
    ready --> blocked: gate recusado / fatias sobrepostas
    build --> qa: builder entregou (escopo conferido)
    qa --> review: QA e Security desta rodada, sem FAIL vigente + criterios provados + docs (OpenWiki) apos o QA
    qa --> build: rework (max 2)
    review --> build: rework (max 2)
    qa --> blocked: 3a retentativa
    review --> done: gates merge+release aprovados + entrega registrada + sem FAIL vigente
    review --> blocked: gate recusado / 3a retentativa
    blocked --> backlog: unblock (pedido corrigido)
    blocked --> ready: unblock (fatias sobrepostas / gate implementation recusado)
    blocked --> build: unblock --by (limite de rework / gate merge ou release recusado)
    blocked --> qa: unblock --pr (PR ja mesclado)
    done --> [*]
```

Gates: `implementation` (antes de build; o orquestrador registra), `merge` (representa a decisao humana de merge no GitHub: suspenso ao entregar o PR pronto em `review`, aprovado com `--by <login do GitHub>` apos o merge real; **nunca** executa merge pela Factory), `release` (fecha o card; o orquestrador registra depois do merge real).

**Prova de merge.** `gate merge approve` consulta o GitHub e exige que o PR entregue (`delivery`) esteja mesclado por uma pessoa e que `--by` seja o login de quem mesclou. O PR tem de ser do repositorio do `origin` (nao de fork), ter o id do card como segmento da branch (`factory/FF-009` ou `fix/FF-009-r2`; titulo nao conta), e a versao verificada tem de estar no head mesclado ou ter o mesmo conteudo do card (abaixo). `delivery` de `pr` e `draft-pr` ja recusa URL que nao seja de PR do repositorio do `origin` (sem `origin` no GitHub, tambem recusa). A entrega so vale na rodada em que foi registrada. Depois de `rework`/`replan`, com o PR ainda aberto, registre `delivery` de novo com o mesmo PR; com o PR ja mesclado e codigo novo, o antigo nao vale: abra outro PR com o codigo novo e entregue esse. Sem resposta do GitHub recusa; basta repetir. `refuse` nao consulta. `done` exige essa prova: card sem PR nao chega a `done`. Antes de consultar o GitHub, `gate merge approve` com PR entregue (inclusive `draft-pr`) exige `ci-pr` como o `delivery --kind pr`.

**Versao verificada.** `move <id> review` grava no card o SHA de `factory/<id>` (sem branch local, o de `origin/factory/<id>`; sem nenhuma, recusa). `rework`, `replan`, `unblock` e bloqueio apagam; a nova ida a `review` grava de novo. No `gate merge approve` e no `done`, e esse SHA que se compara com o head mesclado. Alinhar a branch com o PR nao muda o que foi verificado: sem `rework` e nova verificacao, o PR com codigo a mais continua recusado. Branch local em SHA que nao e o verificado nem o head mesclado tambem recusa (codigo posterior a verificacao). O commit verificado precisa existir no clone, no gate `merge` e no `done`, mesmo quando e o proprio head mesclado. Ausente, recusa: rode `git fetch origin` e `git fetch origin pull/<n>/head` no clone que verificou o card e repita; se o commit se perdeu, `rework`. Card sem o campo recusa o gate `merge` e o `done`: pede `rework` e nova verificacao, e alinhar a branch nao libera. Card ja em `done` nao muda. As chamadas git ignoram `refs/replace`.

**Versao vista pelo QA.** Entrar em `qa` (`move qa` ou `unblock`) grava no card `qa_sha`, o SHA de `factory/<id>` (sem branch local, o de `origin/factory/<id>`; sem nenhuma, recusa: `git fetch origin`, `git fetch origin pull/<n>/head:factory/<id>` se o card ja entregou PR do repositorio do `origin` em qualquer rodada, ou `factory/wt.sh add`, que cria a branch a partir da base, sem o codigo do card). Worktree do card com mudanca pendente tambem recusa a entrada: o QA le o worktree, o PR leva o commit. `rework`, `replan`, `unblock` e bloqueio apagam. No `move review`, ponta diferente de `qa_sha` so passa se `qa_sha` for ancestral dela e tudo o que mudou estiver sob `wiki_dir` (padrao `openwiki/`, caixa exata e `/`) E na fatia `docs`. Senao recusa e pede `rework`: codigo, renomeacao de codigo para a fatia docs, branch reescrita ou apagada, commit ausente do clone e falha do git. Card sem `qa_sha` tambem recusa. O `move review` recusa ainda worktree com mudanca pendente: pagina do docs precisa de commit. Toda recusa que manda `rework` sem tentativa sobrando mostra tambem o `unblock` que vem depois.

**Comparacao de conteudo.** Versao verificada no mesmo SHA do head mesclado: aceita. O `unblock --pr` e outro caso: exige a branch LOCAL `factory/<id>` no head mesclado (a remota nao conta) e leva o card a `qa`. No `gate merge approve` e no `done`, com SHA diferente ("Update branch" ou rebase), o CLI exige que o head mesclado seja exatamente o codigo verificado aplicado sobre a base em que o PR se apoia: a base e o merge-base do primeiro pai do merge commit com o head mesclado (serve a merge, squash e rebase-merge), e a arvore de `git merge-tree --write-tree` dessa base com a versao verificada tem de ser a arvore do head mesclado. O comando so calcula: nao mescla nem muda branch, indice ou worktree. Arvore diferente, conflito, mudanca vazia, head que ja estava na base ou calculo impossivel recusam. Sem os commits no clone, recusa e pede os `git fetch`: a Factory nao busca sozinha. A recusa por divergencia mostra os dois SHAs e os comandos; o backup da branch chama `backup/<id>-<sha>`. No `unblock --pr`, se o head mesclado nao esta no clone, o `git fetch origin pull/<n>/head` vem antes do `git diff`.

Limites: o CLI nao confere de qual SHA sao o relatorio de QA e o `ci-pr` registrados; a prova nao mostra que a base nova e o card funcionam juntos (quem cobre e o CI do SHA final); conflito resolvido no PR pede nova verificacao; exige git 2.38 ou mais novo (`git worktree list -z` e `git merge-tree --write-tree`). O `doctor.py` acusa erro com git menor; o `wt.sh` para, sem criar nada, quando o git nao localiza o clone principal (anterior a 2.31) e cita a versao exigida; a falha desses dois comandos no CLI cita a versao exigida quando a local e menor ou ilegivel. O `wt.sh add` recusa (codigo 3, sem criar nada) pasta de destino apagada mas ainda registrada como worktree, ou branch do card ja existente, e diz os comandos que seguem sem apagar branch nem commit; se o `git worktree add` falhar depois de criar a branch, ela fica e a mensagem diz como seguir. Nas mensagens dele o caminho sai mascarado e o motivo do erro na mesma linha e mantido.

**Worktree limpo.** `move qa`, `move review`, `unblock --pr`, `gate merge approve` e `done` recusam worktree do card fora de `factory/<id>` (HEAD destacado, rebase ou outra branch), limpo ou sujo, e dizem como voltar. E do card: pasta cujo nome termina no id (nunca o clone principal so pelo nome), rebase dessa branch em andamento, ou HEAD destacado na ponta dela. **Nenhuma saida sugerida apaga trabalho.** Operacao parada na pasta (rebase, merge, cherry-pick, revert, `git am` ou entrada nao mesclada, como a de um `stash pop` em conflito), com o worktree na branch ou fora dela: a mensagem so pede para terminar, abortar ou resolver os conflitos e repetir. Commit fora de toda branch, remote e tag ganha antes `git branch backup/<id>-<sha>` a partir do SHA inteiro. Com a branch ja em checkout em outro worktree (o git negaria o `switch`), a pasta so destacada na ponta nao e do card, e a pasta com o nome do card sai do caminho com `git worktree move <pasta> <pasta>-extra`, que leva tudo, inclusive o ignorado. Sem isso, `git stash push -u` e `git switch --no-overwrite-ignore`, que recusa em vez de sobrescrever arquivo ignorado. Pasta registrada e apagada: a mensagem pede `git worktree remove <pasta apagada>` (com `unlock` antes, se travada), que limpa so o registro dela. Caminho com credencial ou caractere de controle nao e exibido: o comando sai com o marcador `<pasta do worktree>`, a trocar pelo que `git worktree list` mostra. `gate merge approve` recusa worktree do card com mudanca pendente, rastreada ou nova (ignorada pelo `.gitignore` nao conta; efeito do OpenWiki conta e sai com `wiki-clean`). `done` tambem recusa worktree com mudanca pendente e reconfere a branch local `factory/<id>`: se ela divergir do commit provado, exige a prova de novo. Branch local apagada: vale a prova gravada, desde que o commit verificado exista no clone.

**Desbloqueio.** Card em `blocked` so sai por `unblock <id> --reason "..."` (so o chief-of-staff). O destino vem da origem do bloqueio; o historico fica em `unblocks` e na trilha, e nenhuma evidencia e apagada.

| Origem | Destino | Quem decide | Exige |
|---|---|---|---|
| Pedido vago, com segredo ou force-push | `backlog` | orquestrador | texto corrigido que passe na triagem |
| Fatias sobrepostas | `ready` | orquestrador ate 2 vezes; depois pessoa | motivo (`--by` depois das 2) |
| Gate implementation recusado, ou motivo desconhecido | `ready` | pessoa | `--by` |
| Gate merge ou release recusado; limite de rework | `build` | pessoa | `--by` |
| As duas origens acima, com PR ja mesclado | `qa` | quem mesclou | `--pr` e `--by <login>`, conferidos no GitHub |

Ha no maximo 2 voltas a `build` por card e `attempts` nao zera; o caminho `--pr` nao conta. Para `build` ou `qa`, o CLI recusa caminho ocupado por card em `build`, `qa` ou `review` e diz qual card; `unblock --pr` recusa worktree do card com mudanca pendente. No limite de rework cada ida a `build` da uma tentativa; gate recusado antes do limite mantem as tentativas que restavam. Apos o limite, `replan` em `qa` recusa sempre, com ou sem FAIL: so `rework`.

Apos gate `merge` ou `release` recusado, o card guarda a data (`refused_at`, nunca limpa por `unblock`, `rework` ou `replan`) e so vale merge (`mergedAt`) posterior a ela, no `unblock --pr` de qualquer origem, no `gate merge approve` e no `done`; bloqueado por recusa sem essa data, `--pr` recusa, e o `unblock` sem `--pr` grava como data da recusa a hora do desbloqueio. `--by` e recusado nas origens que nao exigem pessoa e tem segredo mascarado em todo comando. `--criterion` substitui a lista inteira de criterios.

**Windows e macOS** (job `cross-platform`). Informativos: fora dos checks obrigatorios, sem registro de check nem espera, e nao bloqueiam `delivery` nem `gate merge`. Em PR so o Windows roda, quando a mudanca nao e so de produto; os dois rodam por execucao manual e uma vez por semana; nenhum roda no push em `main`. Job que falhou com passos executados vira pendencia (`followup`).

**Aviso de despacho.** Relatorio de um papel sem despacho registrado desde a ultima rodada entra com `AVISO:` no stderr, `warnings` no retorno e evento `dispatch_missing`. Nunca bloqueia; o driver headless pode avisar mesmo sendo legitimo.

**Orcamento por card.** Cada card guarda, ao abrir, quantos agentes pode acionar (`max_agents_per_card`, padrao 12). Mudar a configuracao nao muda card aberto.

- Conta: cada chamada da ferramenta `Agent` por um papel da Factory, antes de o agente comecar e sob o lock; nova tentativa conta de novo. O pedido cita exatamente um card. Agente de fora da Factory so conta quando cita um card do quadro.
- No limite: o acionamento, `move build`, `move qa`, `rework` e `replan` sao recusados. Continuam livres `ingest`, `evidence`, `prove`, `move review`, `delivery`, os gates e `done`: card verificado nao fica preso por orcamento. O card fica na coluna em que esta; `blocked` tiraria a escrita do agente que ainda trabalha.
- Liberar: `budget <id> --add N --by <pessoa> --reason "<resposta dela>"`. Soma ao limite, nao apaga evidencia e vai para a trilha. A regra `ask` faz o Claude Code pedir confirmacao; ela cobre a forma usual do comando e nao e barreira contra quem quer contornar.
- Sem hooks (nuvem sem o plugin, Cursor): relatorio sem acionamento registrado soma 1 e aparece como inferido. Agente que nao entrega relatorio nao e visto, e a trava vale so nos comandos do CLI.
- Card aberto antes da regra: "nao medido" e sem trava.
- Tokens nao travam. No fim do agente, `dispatch_log` le o transcript e grava entrada, leitura e escrita de cache, uma vez por mensagem. O numero e um minimo: o Claude Code grava o transcript em paralelo e a saida por mensagem e provisoria, por isso fica de fora. O consumo do orquestrador nao se divide por card.
- Retomar um agente ja acionado nao passa pela ferramenta `Agent` e nao conta de novo.

**Rodadas.** `rework` e `replan` abrem uma rodada nova: os gates `merge` e `release` voltam a pendente e todo PASS anterior vale `NOT_RUN` ate ser refeito (excecao: PASS do `integrations`, que so prova a issue e o PR abertos; teste do produto vence sempre). Entrar em `qa` tambem vence o PASS de verificacao feito antes. FAIL anterior continua vigente ate o mesmo papel refazer a checagem. Um FAIL de escopo so vira PASS quando a Factory confere no git a branch inteira do card (nao a lista declarada); sem resposta do git, o FAIL fica. Em card empilhado o diff inclui o pai: o chief-of-staff registra a substituicao. `escopo-do-*` e reservado a Factory. O replan so perdoa o que o plano novo permite; um PASS do `docs` so perdoa a pagina que ele declarou. Verificacao registrada fora de `qa`/`review` nao substitui um FAIL. Card que entrou em `qa` antes desta regra pede QA e Security de novo no primeiro `move review`. O gate `merge` so existe com o card em `review`: a pessoa aprova o que foi verificado.

O ciclo executavel esta em `docs/specs/factory-map.json`. `tests.test_factory_map` roda cada passo no CLI, do `open` ao `done`, mais os bloqueios (vago, segredo, force-push, fatia sobreposta, recusa, replan, rework na terceira, review sem docs) e os desbloqueios. Todo comando publicado em `factory.py` tem um passo. Comando novo sem passo falha o teste.

### Ordem do fluxo: PR em rascunho logo apos o build (FF-007)

Nenhuma coluna, gate ou comando de card muda; muda so o momento em que issue e PR sao abertos. Antes, a entrega saia depois do gate 2 e QA/Security liam codigo sem CI. Agora:

1. `build`: o builder entrega dentro das fatias.
2. `integrations` abre a issue e o PR **em rascunho** (head = branch do card, base = branch padrao; PR empilhado: base = branch do pai).
3. O CI roda sobre o PR.
4. `qa` e `security` leem os check-runs do PR (somente leitura) e registram `kind=ci` com a URL do job. `PASS` so com `conclusion=success` da execucao valida; execucao `cancelled` nao conta; o log diz se o teste rodou ou foi pulado (pulado = `NOT_RUN`). Quando necessario, o `chief-of-staff` tambem aciona o `client-agent` (sob demanda, caixa-preta) para analisar **somente screenshots** (sem videos) de execucao observada (o CI deste repositorio nao publica screenshots); `FAIL` segue o mesmo loop de `rework` (max 2).
5. `docs` (OpenWiki) roda **depois do QA**; as paginas entram no mesmo PR (push na branch do card).
6. `review`, entrega e promocao do PR: sem parar no terminal, apos o push final das paginas do `docs` o orquestrador espera o CI do SHA final, registra `evidence <id> --check ci-pr --status PASS --kind ci --ref <URL da execucao>`, registra `delivery` (`--kind pr`), promove o PR de rascunho a pronto para revisao (`gh pr ready`) e suspende o **gate 2** (`merge`). A pessoa revisa e mescla apenas no GitHub (a Factory nao tem merge).
7. Apos o merge real no GitHub, o orquestrador registra o **gate 2** (`merge`, com `--by` = login do GitHub de quem mesclou) e o **gate 3** (`release`), fechando o card em `done`.

Riscos desta ordem:

- Um FAIL gera push extra na mesma branch e um novo CI; o QA le o check-run da nova execucao.
- As paginas do `docs` entram no PR depois do QA; se o QA rodar de novo depois de um push, o `docs` roda de novo (`docs_after_qa`).
- Um `rework` volta o card a `build` com o PR aberto; o PR segue o mesmo.
- PR em conflito com a base: sem merge e sem force-push. Em rodada nova (`replan` em `qa`, sem gastar tentativa; `rework` em `review`), a branch do card e recriada a partir de `origin/<base>` com as mudancas reaplicadas por `git apply --3way`, e um PR em rascunho novo de `fix/<id>-rN` substitui o anterior; CI, QA e Security valem para o commit novo. Todo push seguinte usa o refspec `factory/<id>:refs/heads/fix/<id>-rN`; o PR antigo fica aberto e recebe comentario com o link do novo. Arquivo apagado na base pode fazer o `apply` recusar o patch inteiro: repete-se com `--exclude=<arquivo>` e o dono da fatia decide (passos na etapa 7 do `chief-of-staff.md`).
- Issue e PR existem antes de o card chegar a `review` (o `delivery` so entra em `review`, antes do gate 2); ate la o PR e rascunho sem entrega registrada.

### Ajustes da retrospectiva de 07/12/2026 (68 cards num projeto real)

| Problema observado | Ajuste |
|---|---|
| Fatia esquecida depois do gate 1 virava card de remendo | `architect` mapeia as fatias **antes** do gate 1 (chief-of-staff). Se ainda faltar: `replan <id> --reason`, que devolve o card a `ready` e pede nova aprovacao do gate `implementation` (o orquestrador registra, sem pergunta). O historico das fatias fica em `replans`. |
| Rotas dinamicas do Next.js (`[locale]`, `[...slug]`) recusadas nas fatias (#17) | `canon` aceita colchete so como segmento inteiro de rota dinamica; glob (`[abc]x`, `*`, `{a,b}`) continua invalido. |
| Verificacao so possivel no stg (chave real, tela sem dados) ficava so no texto do PR | `followup <id> --add` antes do `done`; `followups` lista as abertas de todos os cards; so humano fecha (`--done N --by`). Vale mesmo com o card em `done`. |
| `Closes #N` nao fecha issue quando o merge vai para branch que nao e a padrao | `open --issue N` / `link-issue`; o gate `release` aprovado lista as issues ligadas e os followups abertos. |
| PR mesclado dentro de uma branch que ja tinha ido para o alvo ficou perdido sem ninguem ver | `factory/audit_merged.py --target <branch>` (le o JSON do `gh pr list --state merged`, so leitura do git): lista PR cuja cabeca e commit de merge nao estao no alvo. |
| Builder sem shell: cada erro de tipo ou teste voltava uma rodada | Papel `builder` no `bash_guard` estrito: so `tsc --noEmit`, `vitest run`, `jest`, `pytest`/`unittest`, via `npx`/`pnpm exec`/`python3 -m`, sem watch, sem instalar pacote, sem script do `package.json`, sem gravar arquivo. O que ele roda **nao** e evidencia: `product-tests` segue `NOT_RUN` ate CI ou execucao observada. |
| Driver do OpenWiki: evidencia como objeto, numero da linha no lugar da ocorrencia, paginas afetadas descobertas uma por rodada | `resolve_evidence` aceita `{"resource": ...}` e, quando N nao e ocorrencia mas e a linha que contem o trecho, usa a linha. No `update`, as `claimIssuePages` do begin sao conferidas antes de gerar qualquer pagina e a falha lista **todas** as que faltam no spec (run retomavel). |

## Onde cada invariante e aplicada

| Invariante | CLI (`factory.py`) | Hook | Permissao | MCP |
|---|---|---|---|---|
| So o chief-of-staff abre card | `open` recusa outro ator | | | nao expoe `open` |
| Humano so no merge (GitHub) | gate `merge`: `--by` obrigatorio, nao pode ser nome de agente e, no `approve`, tem de ser o login de quem mesclou o PR entregue (conferido no GitHub; `done` exige a prova). `implementation` e `release` o orquestrador registra; `delivery` sai em `review` sem parada no terminal | | sem `ask` no merge; `gh pr ready` em `allow` e `gh pr merge` em `deny` | nao expoe gate |
| Estado so muda pelo CLI | escrita atomica + lock + trilha encadeada | `scope_guard` nega Write/Edit em cards/specs/reports/trilha; `bash_guard` nega `>`/`sed -i`/`rm`/`cp` neles (inclusive com alvo dinamico) | | somente leitura (+`ingest`) |
| Builder so escreve na propria fatia | `scope-check`, `ingest` (files_changed fora = FAIL); `FORBIDDEN_WRITE` blinda `.git` e o estado `factory/{cards,specs,reports,trail,dispatch,.lock,.guard}`, permitindo cards com fatia explicita em `factory/`, `.claude/` e `.github/` | `scope_guard`: em branch `factory/FF-NNN`, so dentro das fatias e so com card em `build` | | `factory_scope_check` |
| Nao existe merge / approve de PR / force-push | `delivery --kind merge` recusado | `bash_guard`: `git merge`, `gh pr merge/close/review --approve`, endpoints `/merge`, `/reviews`, `auto_merge`, mutations GraphQL, `push --force/-f/+ref`, refspec dinamico, push em main/master | `deny` | |
| PR nasce em rascunho e sai em review | `delivery` exige coluna `review`; `pr` e `draft-pr` so com PR do repositorio do `origin`; `--kind pr` exige `ci-pr` em PASS `ci` (`product-tests` sozinho nao libera), registrado com o card em `review`; `draft-pr` nao exige, mas o `gate merge approve` exige | `bash_guard`: `gh pr create` exige `--draft`; `gh pr ready` permitido ao orquestrador e ao `integrations` | | |
| Teste do produto = NOT_RUN | `product-tests` nunca vira PASS por leitura/operador; `aceito` exige `product-tests` em PASS com execucao observada (ci/observed) | | | |
| Review so com verificacao da rodada | `move review` exige relatorio de `qa` **e** `security` posterior ao ultimo `rework`/`replan` e a entrada em `qa`, e nenhum FAIL vigente | | | |
| Aprovacao vale para o codigo visto | `rework`/`replan` devolvem `merge` e `release` a pendente; `replan` tambem limpa as fatias (o plano antigo fica em `replans`) | | | |
| Guard quebrado = bloqueio | | `_common.py` sai com 2 se `factory.py` nao carrega; em `settings.json` os guards terminam em `\|\| exit 2` (o Claude Code so bloqueia com 2) | | |
| PASS exige evidencia observada | `PASS` sem `--ref` recusado; `ci`/`observed` exigem URL | | | |
| Comportamento so passa executado | `ingest` rebaixa a NOT_RUN o PASS por leitura; `prove` confere os testes no CI; `move review` recusa criterio sem prova | | | `ingest` com a mesma regra; nao expoe `prove` |
| Fatias disjuntas; onda <= 5 | `plan` bloqueia sobreposicao; `wave` tambem desconta os caminhos de cards em `build`, `qa` e `review` | | | `factory_wave` |
| Sem segredo | `open` troca o campo inteiro antes de gravar e `triage` bloqueia; os outros comandos e o `ingest` recusam formato forte sem gravar e mascaram atribuicao com cara de senha; credencial em URL (`usuario:senha@host` e parametros, inclusive de assinatura `sig`/`signature`) e recusada; hook com entrada ilegivel recusa | `prompt_guard` (pedido), `bash_guard` (comando) | | |
| Trilha confiavel | hash encadeado; `verify-trail` | `session_start` alerta se quebrada | | `factory_verify_trail` |
| Falha nao gira em loop | `rework` max 2, depois `blocked`; `unblock` para `build` exige `--by`, max 2 voltas por card | | | |
| Gasto do card tem teto | limite gravado no `open`; `move build`/`qa`, `rework` e `replan` recusam no limite; `budget` exige pessoa e motivo | `budget_guard`: conta e recusa a ferramenta `Agent`; falha fechada | `ask` em `budget` | `ingest` conta o inferido; nao expoe `budget` |
| Workflows nao furam os gates | cards com fatia `.github/` passam pelo mesmo ciclo e revisao no merge | `scope_guard`: em branch de card, `.github/` so quando declarado na fatia do card | | `workflow-lint` (passo do job `travas`, em todo PR): SHA fixado, `permissions`, sem `pull_request_target`, sem injecao, sem auto-merge, PR de workflow em rascunho |
| Execucao real de testes | `evidence --kind ci --ref <URL da execucao>` | | | CI: `product-tests`/`factory-tests` (ver `ci-cd.md`) |
| Docs (OpenWiki) atuam DEPOIS do QA | `docs_after_qa`: `plan` exige a fatia `docs:openwiki/`; `move review` exige `openwiki-update` do papel `docs`, mais novo que o ultimo QA/Security/Client-Agent; `ingest` do docs so com o card em `qa` | `scope_guard`: com o card em `qa` so se escreve na fatia de dono `docs`; em `build` so nas fatias de codigo | | `openwiki_*` (MCP) so no agente `docs` |
| Efeitos do OpenWiki fora de `openwiki/` | `wiki-clean <id>` (em `qa`/`review`, antes do commit das paginas) desfaz `AGENTS.md`, o bloco `OPENWIKI` do `CLAUDE.md` e o workflow `openwiki-update.yml`, preservando edicao propria; rc 1 com conflito, sem worktree, em coluna errada ou em falha do git; nao desfaz o que ja foi commitado | | | |
| `client-agent` (sob demanda, so screenshots) | `ROLES` inclui `client-agent`; `ROLE_PASS_KINDS` exige `ci`/`observed` com URL real; `docs_gate` exige docs mais novo | sem Write/Edit; `bash_guard` estrito somente leitura | | o CI nao publica screenshots neste repositorio |

### Cobertura e posicao da revisao (FF-002)

Regras deterministicas no `ingest` de `pr-review` quando ha diff (codigo mesclado em `factory/factory.py`: `review_diff_for`, `check_review_against_diff`, `diff_new_ranges`):

- **Origem do diff**: a derivacao pelo git e OPCIONAL, controlada por `review_diff_from_branch` (padrao `false` em `factory/config.json`). Desligada, vale o diff informado pelo chamador (`ingest --diff <arquivo>` / argumento de diff do MCP). Ligada, `--diff`/`diff` do chamador sao IGNORADOS e o diff vem de `base...factory/<id>` (`base_branch`), com refs explicitas resolvidas para SHA (`refs/heads/`, `refs/remotes/`; uma tag homonima nao ganha) e limite de tamanho.
1. **Diff valido**: diff vazio ou sem arquivos reconhecidos (cabecalhos a/ b/) = recusado. Os arquivos lidos pelo parser sao cruzados com `git diff --name-only -z`; divergencia = recusado.
2. **Cobertura**: `files_reviewed` (campo do schema) e obrigatorio quando ha diff e deve conter todo arquivo do diff; faltou algum = relatorio recusado, nada gravado (ingest atomico).
3. **Posicao**: `findings[].where` deve ser vazio (achado geral) ou `arquivo:linha` (ou `arquivo:ini-fim`) apontando para arquivo do diff e linha dentro de um hunk (lado novo); outro formato, arquivo fora do diff ou linha fora dos hunks = recusado (reduz position drift). So `where` vazio dispensa a checagem.
4. **Arquivos sensiveis**: se o diff toca `docs/specs/review-rules.json` ou `tools/review_rules.py` (o PR altera as proprias regras de revisao), e obrigatorio um achado `medium` (ou maior) com `where` nesse arquivo (`arquivo:linha`). Se o arquivo sensivel nao tem hunk (apagado, binario, so modo), o `where` e o caminho sem linha.

Onde: `validate_report`/`ingest` em `factory/factory.py` e o mesmo caminho em `factory/mcp_server.py` (`factory_ingest_report`). Testes: `tests/test_ingest_review.py`.

## Evidencia

`kind` diz **como** foi observado: `read` (lido no codigo/diff), `ci` (resultado de CI, ref em URL), `observed` (execucao observada, ref em URL), `operator` (humano rodou fora da Factory).
Uma checagem nova com o mesmo nome **substitui** a anterior (FAIL corrigido deixa de pesar).

**Regua.** FAIL e rework so com achado `blocker` (critical) ou `high` REAL, com caso concreto que reproduz, ou check obrigatorio da CI vermelho; `medium`, `low` e `info` vao em `findings`, viram pendencia (`followup`) e nunca reprovam nem abrem rodada. Criterio de aceite nao cumprido e `high`; `high` verdadeiro nao e rebaixado para passar.

### Prova por criterio

Ler o codigo nao prova comportamento (o FF-010 passou assim em nove criterios de tela). Cada criterio tem um id pela posicao (`c1`, `c2`...) e um tipo pelo texto:

- **Execucao** (padrao, sem marcador). O `qa` cita em `tests` os testes que o provam, sempre `NOT_RUN`: PASS por leitura e rebaixado. `prove <id> --run <URL>` da o veredito: **PASS** so com todos os testes citados aprovados; **FAIL** se algum falhou; teste pulado, inexistente ou com nome repetido fica **NOT_RUN**.
- **Leitura** (`[leitura:escopo]`, `[leitura:documento]`, `[leitura:configuracao]`): o `qa` confere e cita o commit que leu (`qa_sha`). Outro marcador e recusado no `open`. Card com fatia de codigo do produto ou da Factory exige ao menos um criterio de execucao (`plan`).

`prove --run` so aceita execucao terminada do `ci.yml` deste repositorio, no `qa_sha`, com o resultado dos testes no log. URL inventada, outro commit, outro workflow, fork, resultado ausente ou GitHub sem resposta: recusa e nada e gravado.

**Excecao.** Achado com `criterion` de qualquer papel prende o criterio mesmo com teste verde, ate o mesmo papel reportar de novo sem ele. FAIL do `qa` so sai com novo relatorio dele.

**Pessoa.** O que o CI nao alcanca so pessoa resolve, com `--by` e `--reason`: `prove <id> --criterion cN --ref <URL da gravacao>` confirma; `--waive` dispensa (segue NOT_RUN, abre pendencia e o desfecho e `aceito-com-ressalvas`). O CLI recusa nome de agente.

`move review` lista os criterios sem prova. `rework` e `replan` vencem as provas. Card aberto antes desta regra (sem `proof_rule`) termina pelo fluxo antigo.

Limites: a Factory confere que o teste citado rodou e passou, nao que ele e bom (quem le o teste e o `qa`); `--by` e declarativo, como no resto do CLI; os testes fora do `product-tests` (desktop, mobile, resto de `apps/server`) nao geram prova. Codigo: `factory/ci_results.py` e `prove` em `factory/factory.py`. Testes: `tests/test_proof.py`.

`ci-pr` PASS (`kind=ci`, URL da execucao do SHA final, registrado pelo chief-of-staff) = todos os checks obrigatorios (`travas`, `factory-tests`, `product-tests`) com `success`. `product-tests` pulado so vale quando a identificacao do job `travas` o dispensou (PR so de docs/wiki; ver `ci-cd.md`) e continua `NOT_RUN`; `factory-tests` roda em todo PR; `cancelled` nao conta.

Desfecho (calculado, nunca digitado):
- `reprovado`: existe FAIL vigente (o card nao fecha; use `rework` ou bloqueie).
- `aceito`: `product-tests` em PASS com `ci`/`observed` **e** nenhum NOT_RUN. Abrir PR ou passar lint nao prova o produto.
- `aceito-com-ressalvas`: todo o resto (inclui "so lido, nada executado").

Verificacao ao vivo do produto de exemplo: `tests.test_product_live` sobe o servidor real e confronta as entradas `via: http` de `docs/specs/feature-map.json`. `tests.test_product_screen` abre a tela no Chromium quando o pacote `playwright` esta instalado; sem ele o discover pula, e com `FACTORY_SCREEN=required` a ausencia falha em vez de pular. Rota publicada em `server.py` ou campo `<input>` da tela sem entrada no mapa falha o teste. Esses testes dependem do produto de exemplo (`src/`), que este repositorio nao tem, e o CI nao os roda: o job `product-tests` cobre a suite completa de `apps/web` (unitarios e Chromium) e os testes de `apps/server/src/factory`; os demais testes de `apps/server`, o desktop e o mobile ficam fora e valem `NOT_RUN` (ver `ci-cd.md`). Nao viram PASS so por existirem: falta `--ref` com URL (`kind=observed` ou `ci`).

## Onde esta a parede de verdade (e onde esta o cinto de seguranca)

| Camada | O que garante | O que NAO garante |
|---|---|---|
| **GitHub (branch protection / rulesets)** | Ninguem atualiza a `main` sem pull request, sem os checks, com force-push ou apagando a branch. **E a unica parede real contra merge indevido.** Com um operador so, 0 aprovacoes e parede valida: o ato humano e mesclar o PR com o CI verde. Com um segundo revisor, o numero sobe. O passo `branch-protection` do job `travas` le as regras ativas e falha se faltar PR, o numero de aprovacoes, um check, o bloqueio de force-push ou o de exclusao. A Factory nao altera o ruleset. | Sem a regra ligada no GitHub, o job fica vermelho. |
| Sem `ask` no terminal (settings.json) | A esteira nao trava esperando prompt local: promove o PR (`gh pr ready`) ao chegar em `review` e deixa a decisao para o merge humano no GitHub. | `gh pr merge` e `git merge` continuam em `deny`, e o ruleset do GitHub continua sendo a parede. |
| CLI `factory.py` | Regras de estado, evidencia, escopo, trilha encadeada (HMAC se `FACTORY_TRAIL_KEY`). | `--actor` e declarativo; sem a `tools` do agente, qualquer processo local pode chamar o CLI. |
| `tools` de cada agente (frontmatter) | Builder tem Bash so para verificacao local (lista do `bash_guard` estrito, papel `builder`); reviewers nao tem Write. | So vale para os agentes `.claude/agents/*` carregados (se um agente generico for usado, nao vale). |
| `bash_guard` **estrito** (subagentes) | Lista de permissao: leitores so leem; `pr-review` so comenta; `integrations` so abre issue/work item/PR em rascunho; `builder` so roda verificacao local (sem watch, sem instalar pacote, sem script do `package.json`). | Rodar teste e executar codigo do proprio worktree: o builder pode escrever um teste que faz qualquer coisa que o processo do teste puder. O limite e o worktree isolado e a revisao humana, nao o hook. | Depende de o hook receber `agent_id` do subagente (ou `FACTORY_BASH_MODE=strict`). |
| `bash_guard` **principal** (sessao do orquestrador/humano) | Cinto de seguranca por tokens contra erro e prompt injection: aspas, escapes, variaveis atribuidas antes, `sh -c`, `eval`, `find -exec`, flags combinadas de push, endpoints `gh api`. | **Nao e sandbox**: `python3 -c`, scripts externos, `$(...)` no lugar do executavel sao bloqueados quando detectados, mas codigo arbitrario via interpretador continua possivel. |
| `scope_guard` | Em branch de card so se escreve nas fatias certas, na coluna certa; estado da Factory nunca por Write/Edit; falha fechada. | Escrita por shell nao passa por ele (por isso o builder nao tem Bash). |
| Host Cursor | `.cursor/hooks/adapt.py` executa os mesmos quatro guards. Nao ha segunda politica. | Escrita segue sem pausa. Merge, force-push, push em branch protegida e estado da Factory continuam `deny`. |

## Riscos residuais (honestidade)

- Sessao do Claude Code sem os hooks (nuvem sem o plugin opcional `travas`): `move build` segue e avisa no stderr. O `bash_guard` marca `factory/.guard` antes de cada chamada ao CLI; sem marca nos ultimos 5 minutos, sai o aviso. Pega esquecimento, nao falsificacao; outra sessao com travas no mesmo checkout pode esconder o aviso, e fora do Claude Code nao ha aviso.
- A parede da `main` o passo `branch-protection` do job `travas` consulta. Lista vazia ou regra faltando falha o CI. Com um operador so, 0 aprovacoes vale: o ato humano e o merge do PR verde, e uma segunda conta nao seria revisao. A Factory nao cria nem edita o ruleset. Scanning de codigo continua sem consulta (`NOT_RUN`).
- O `--by` do desbloqueio por pessoa e declarativo (o CLI so confere o nome); exigir a resposta dela na sessao e regra de prompt. So o caminho `--pr` e conferido no GitHub.
- A triagem recusa texto que apenas cita uma operacao proibida. A saida e reescrever o texto e desbloquear.
- A prova de merge confia no `gh` do host e na conta autenticada nele. `FACTORY_HUMANS` (logins do GitHub) e allowlist opcional.
- Guard de chave `sk-` partida entre argumentos: `sk-refactor configuration` ainda e recusado; chave que comeca como nome comum e segue so com letras passa; inicio curto e comum (ex.: `sk-fix`) seguido de pedacos com menos de 8 caracteres passa, mesmo com digitos.
- `sk-` sozinho seguido de pedacos curtos so com letras passa no guard.
- `spec --text`, `rework --reason` e textos livres mascaram atribuicao com letras e digitos, mas gravam senha so com letras ou so com digitos (a triagem do `open` e mais estrita).
- A consulta ao GitHub no gate `merge` segura o lock por ate 30 s.
- `ci-pr` prova URL valida; nao confere SHA nem conclusao.
- `verify-trail` so detecta truncamento/reescrita se voce guardar um **ancora** (hash de ponta) fora do alcance dos agentes (`verify-trail --anchor <hash>`); sem `FACTORY_TRAIL_KEY` um atacante local consegue refazer a cadeia.
- Os workflows de CI/CD sao novos e **nao foram executados antes do primeiro PR que os contem**; `kind: ci` prova URL valida, nao que o CI existe (ver `ci-cd.md`).
- Sem `fcntl` (Windows) nao ha lock de arquivo: use WSL/Linux/macOS.
- O estado (`factory/cards`, trilha) nao e versionado: cada clone tem o seu quadro. Com `id_from_git` o numero do card continua a partir das branches e dos titulos de commit; dois clones que abrem card ao mesmo tempo ainda podem repetir o numero (o `wt.sh add` recusa se a branch ja existe no origin).
- Cards paralelos que alteram `openwiki/` podem conflitar no merge: a wiki e gerada; resolva regenerando (ver `openwiki-integration.md`).
