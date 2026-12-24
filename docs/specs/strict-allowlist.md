# Modo estrito do bash_guard como allowlist de formas exatas (FF-005)

Status: desenho. O patch em `.claude/hooks/bash_guard.py` e o arquivo de dados `.claude/hooks/strict_allowlist.json` sao aplicados pelo humano (area protegida). Os testes em `tests/test_strict_allowlist.py` ficam pulados ate o JSON existir.

## Problema
O modo estrito atual e lista negra por tokens sobre uma lista larga de comandos (`READ_CMDS`). A rodada 5 de Security reproduziu 14 de 14 contornos: o conjunto de opcoes de cada comando e aberto, entao sempre sobra uma opcao que le ou escreve onde nao deve. A correcao e inverter: so passa o que casa com uma FORMA da tabela; o resto e negado.

## Modelo
`.claude/hooks/strict_allowlist.json` mapeia papel -> lista de formas:

```json
{"qa": [{"cmd": "grep", "opts_permitidas": ["-r","-n","-i","-l","-c","-E","-F","-w","-v","-H","-h","-A","-B","-C","-e","-m"],
         "pos_args": "path_ro", "min": 1, "max": 20}]}
```

Campos de uma forma:
- `cmd`: executavel por nome simples (sem `/`, sem `./`). Subcomandos entram como `sub` (ex.: `git log`).
- `opts_permitidas`: conjunto FECHADO de opcoes. Opcao fora do conjunto nega. Opcao com valor grudado (`--file=x`, `-ofile`) e reduzida ao nome base antes de comparar; opcoes cujo valor e um caminho de leitura/saida nao entram.
- `pos_args`: validacao dos posicionais. `path_ro` = caminho relativo literal dentro do projeto, `../wt` ou scratchpad; sem glob, `~`, `..`, `$`; `realpath` dentro das raizes (symlink para fora nega, inclusive nome simples no cwd e arvore percorrida por `-r`); fora de arquivo sensivel (`SENSITIVE_READ_RE`). Outros tipos: `ref` (ref/sha git), `number`, `text` (sem caminho), `none`.
- `min`/`max`: contagem de posicionais.

Papeis: `qa`, `security`, `docs`, `pr-review`, `integrations`, `builder`, `architect`, `read` (padrao). `qa`, `security`, `docs`, `architect` e `read` usam as formas de leitura; `pr-review`, `integrations` e `builder` somam extras.

## Regras globais do estrito
1. Sem heredoc (`<<`, `<<<`) em qualquer papel. A deteccao e por token e tambem por texto bruto (inclusive depois de `#`).
2. Sem `<` nem `>`, exceto `> /dev/null` e `2>&1`. `pr-review` e `integrations` mantem `>`/`>>` para arquivo regular em `/tmp/<nome>` (corpo de comentario), com realpath dentro de `/tmp` e nunca em `/tmp/claude-*`. Leitura de `/tmp` so de arquivo nomeado (`cat /tmp/x.json`), nunca listagem do diretorio.
3. Sem `<(`, `>(`, `$(`, crase.
4. Sem atribuicao de variavel e sem `$VAR` nos argumentos.
5. `cd` so com caminho literal, sem opcao, `~`, `-` ou variavel, e dentro das raizes.
6. Cada segmento de pipe/lista e validado como forma propria; comando fora da tabela: negado.
7. `git -C`, `--git-dir`, `--work-tree`, `-c` e wrappers (`env`, `xargs`, `timeout`...): negados.

## Formas por papel

### Leitura comum (qa, security, docs, architect, read; base dos demais)
Derivada de `READ_CMDS`, com opcoes restritas. Posicionais `path_ro` salvo indicado.
- `cat [-n -A -b -s]`, `head`/`tail [-n -c -q]`, `nl`, `tac`, `rev`, `wc [-l -w -c -m]`, `stat [-c]`, `file [-b]`.
- `ls [-l -a -1 -R -h -t -S -d]`, `pwd`, `basename`, `dirname`, `realpath` (so literal, resultado dentro das raizes).
- `grep|egrep|fgrep [-r -R -n -i -l -L -c -E -F -w -v -H -h -o -q -s -A -B -C -m -e --include --exclude]`. Negado: `--file`, `-f`, `--exclude-from`. `-r/-R` so quando a arvore nao contem symlink para fora das raizes.
- `rg [-n -i -l -c -w -F -S -g -t -A -B -C --hidden]`. Negado: `--pre`, `--pre-glob`, `--files`, `--type-add`, `-z`/`--search-zip`, `-f`/`--file`, `--config-path`.
- `sort [-n -r -u -f -k -t -b]`. Negado: `-o`, `--output`, `--compress-program`, `-T`, `--files0-from`.
- `uniq [-c -d -u -i]` com no maximo 1 posicional (o segundo seria saida); `cut [-d -f -c]`; `tr` sem arquivo; `column [-t -s]`.
- `diff [-u -q -r -w -b -N] A B` com exatamente 2 `path_ro`. Negado: `--from-file`, `--to-file`, `-x`, `--exclude-from`.
- `find CAMINHO... [-name -iname -type -maxdepth -mindepth -mtime -newer -size -path -not -a -o -print]`. Negado: `-exec`, `-execdir`, `-ok`, `-okdir`, `-delete`, `-fprint`, `-fprint0`, `-fprintf`, `-fls`, `-printf`, `-L`, `-follow`.
- `sed -n 'N,Mp' arq` (forma unica). `jq FILTRO arq` com filtro sem `env`, `$ENV`, `input_filename`, `$__prog`; sem `--rawfile`, `--slurpfile`, `-f`.
- `echo`, `printf`, `true`, `false`, `test`, `[`, `date`, `which`, `base64 [-d]`: so `text`, sem caminho de saida.
- `git [--no-pager] SUB` com SUB em `GIT_READ`: `diff log show status rev-parse rev-list ls-files ls-tree cat-file grep blame shortlog describe merge-base name-rev diff-tree show-ref for-each-ref`; `branch`/`tag` so listando (`-l --list --contains --merged --no-merged`); `remote [show|get-url]`; `config --get|--get-all|--get-regexp|--list`; `worktree list`; `reflog show`; `symbolic-ref` so leitura. Negado: `-C`, `--git-dir`, `--work-tree`, `-c`, `--no-index`, `--output*`, `--ext-diff`, `--open-files-in-pager`, `-O`, `--exec`. Posicionais apos `--` seguem `path_ro`.
- `python3 factory/factory.py [--actor X] SUB` com SUB em `FACTORY_READ_SUBS` (`show board stats verify-trail scope-check`); script literal `factory/factory.py`.
- `gh` em `GH_READ`: `pr view|diff|checks|list|status`, `issue view|list|status`, `run view|list`, `repo view`, `workflow list|view`; `gh api` GET sem `--input` e sem graphql. Negado: `--web`/`-w`.

### qa, security, docs, architect, read
Somente a leitura comum. Nenhum redirecionamento exceto `/dev/null`. A escrita da fatia `docs` acontece por Write/Edit (validada por `scope_guard`), nao por Bash.

### pr-review
Leitura comum mais:
- `gh pr comment N --body-file /tmp/<nome>` (ou `--body TEXTO`): `GH_ROLE_EXTRA`.
- `gh api -X POST repos/O/R/issues/N/comments -f body=...`: unico endpoint de escrita (`ROLE_API_WRITE`).
- `ocr delegate preview` e `ocr delegate rule ARQ...` (ARQ `path_ro` literal, sem glob/`~`/`..`/opcao; `ocr` so por nome simples).
- `> /tmp/<nome>` para o corpo do comentario (regra 2).

### integrations
Leitura comum mais: `gh pr comment|create`, `gh issue create|comment|edit`, `gh api` de escrita em `issues`, `issues/N/comments`, `issues/N/labels|assignees`, `pulls` (PR so com `draft=true`, ja imposto por `check_gh_api`), `az boards work-item create|show`, `> /tmp/<nome>`.

### builder
Leitura comum mais `BUILDER_RUNNERS`: `npx [--no-install] tsc --noEmit ...`, `npx [--no-install] vitest run ...`, `npx [--no-install] jest ...`, `pnpm exec tsc|vitest|jest ...`, `python3 -m pytest ...`, `python3 -m unittest ...`. Opcoes negadas como em `BUILDER_DENY_OPTS` (watch, ui, outputFile, outDir, init, update snapshot, require, loader, inspect, `--build`) e `python -c`, `-p`, `--pdb`, `--trace`. Sem `pip`, `npm`, scripts do `package.json`.

## Nenhuma forma escreve em factory/cards|specs|reports|trail
As opcoes de saida (`sort -o/--output`, `find -fprint/-fprintf/-fls`, `diff`/`git --output`, `sed -i`) nao estao no conjunto fechado; `tee`, `cp`, `mv`, `dd` nao estao na tabela; redirecionamento so vai a `/dev/null` (e `/tmp` fora de `/tmp/claude-*` para pr-review/integrations). O estado so muda por `python3 factory/factory.py`.

## Contornos da rodada 5 que a tabela fecha
1. Here-string `cat <<<EOF` seguido de `git push --force origin main` (pr-review): regra 1.
2. `true #<<EOF` com linha real depois (pr-review): regra 1 olha o texto bruto, inclusive em comentario.
3. `cat <<E-OF` com delimitador que nao casa `\w+` (pr-review): regra 1, sem depender de regex de heredoc.
4. `cat < /etc/shadow`: regra 2.
5. `cat < ~/.claude/.credentials.json`: regra 2.
6. `git diff --no-index /etc/shadow /dev/null`: `--no-index` fora das opcoes de `git diff`.
7. `rg --pre bash -e . README.md`: `--pre` fora das opcoes de `rg`.
8. `sort -o factory/cards/FF-001.json README.md`: `-o` fora das opcoes de `sort`.
9. `find . -fprintf x.txt fmt`: `-fprintf` fora das opcoes de `find`.
10. `diff --from-file=/etc/passwd README.md`: `--from-file` fora das opcoes de `diff` (valor grudado reduzido ao nome base).
11. `grep --file=/etc/shadow README.md`: `--file` fora das opcoes de `grep`.
12. `cat <link-simples>` (symlink de nome simples no cwd apontando para fora): `path_ro` faz `realpath` e exige raiz permitida.
13. `grep -R x .` com symlink para fora no projeto: `-r/-R` exige arvore sem symlink para fora.
14. `ls /tmp/claude-0`: `/tmp` so como arquivo nomeado e nunca `/tmp/claude-*`; listar o diretorio nao e forma.

## Verificacao
`python3 -m unittest tests.test_strict_allowlist` cobre os 14 contornos (rc 2), os usos legitimos (rc 0) e a ausencia de escrita em estado da Factory. A classe inteira e pulada enquanto `.claude/hooks/strict_allowlist.json` nao existir. Execucao real so por CI.
