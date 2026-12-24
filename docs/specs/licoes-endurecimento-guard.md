# Licoes do endurecimento do guard (FF-001 a FF-006, 08/12/2026)

Resumo curto para a proxima sessao. Fonte da verdade do estado: `python3 factory/factory.py board`, `followups` e `factory/reports/`.

## O que foi feito
- Piloto `ocr delegate` no `pr-review` (FF-001), `files_reviewed` e conferencia de cobertura/posicao no `ingest` (FF-002), regras de revisao por caminho (FF-003).
- Guard estrito do `bash_guard` (FF-005): saiu de lista negra por regex para **opcoes fechadas por comando** (`.claude/hooks/strict_allowlist.json`) mais **negacao de sintaxe de shell fora de aspas** (`\`, `#`, `$'..'`, `$".."`, `${`, `[^`, `{a,b}`).
- Correcoes de portabilidade (FF-004: teste de symlink no Windows; macOS: `/tmp` e link para `/private/tmp`) e de docs (FF-006: `ocr` 1.14.9, `factory-spec.md`, schema).

## Estado ao fechar
- `done`: FF-004, FF-006. `blocked` (por decisao humana, com motivo na trilha): FF-001, FF-002, FF-003, FF-005.
- O codigo de todos esta na `main` (PRs 22 a 25, 27, 29, 30, 32, 33). Falta aplicar `docs/specs/patches/FF-005-hotfix-v6.patch` (heredoc escondido por `${...}` e glob `[^x]`).
- Protecao de branch da `main`: **desligada** (GitHub 404). E a fronteira real; so um humano liga.

## Licoes
1. **Revisao por leitura de um filtro de shell nao converge.** Cada rodada de Security achou um contorno novo, porque a classe de problema e aberta. O que reduziu a superficie foi parar de *modelar* a sintaxe (escape, comentario, ANSI-C, chaves) e passar a *nega-la* fora de aspas.
2. **Reproduza antes de aceitar.** Dos achados de Security lidos, os criticos foram reproduzidos em copia local do guard antes de virarem patch; alguns "contornos" eram alarme falso (glob sem arquivo existente). Relatorio de agente e dado, nao fato.
3. **Evidencia `observed`/`ci` so com URL.** `PASS` com `kind=observed` e ref nao-URL e recusado pelo CLI; reproducao local do chief-of-staff entra como `read` com nota.
4. **Um card com `FAIL` vigente nao vai a `done`.** O CLI so aceita `done` sem `FAIL` vigente; `FAIL` antigo so e superado por verificacao nova (rework). Nao existe comando de bloqueio direto: o caminho e `rework` alem do limite (3 tentativas).
5. **CI observado antes do merge.** O merge do FF-004 aconteceu antes do job do Windows terminar; deu certo, mas o gate 3 deve ver o CI primeiro. Leia o log do job para saber se o teste **rodou** ou foi pulado (verde por skip nao prova nada). Ignore execucoes `cancelled` (concorrencia do GitHub).
6. **Teste que depende do ambiente falha so la**: caminho com `\` no Windows, `/tmp` -> `/private/tmp` no macOS, `cat ../README.md` que cai fora do projeto no clone do usuario. Simule o ambiente no proprio teste.
7. **Colisao de numeracao**: a branch remota `factory/FF-004` ja existia (card antigo). Antes de `wt.sh add`, rode `git ls-remote --heads origin 'factory/FF-NNN*'`.
8. **Patch protegido**: `.claude/` e `factory/` nao sao fatias de builder. O fluxo foi: builder escreve docs/testes (testes `skipUnless` o arquivo protegido existir), o chief-of-staff redige o patch e valida numa copia, o humano aplica e da push. Sempre valide `git apply --check` sobre o estado real do remoto e confira o push contra o patch (diff das linhas +/-).
9. **Custo**: o endurecimento consumiu a maior parte dos ~56 despachos. O fluxo normal de um card nao ganhou etapas. Para um proximo ciclo: menos rodadas de leitura, mais bateria de reproducao local.
10. **OpenWiki**: `openwiki_begin` escreve fora de `openwiki/` (`CLAUDE.md`, `AGENTS.md`). Sempre `scope-check` e reverter. O ciclo completo (5 paginas, 11 Claims) nao cabe nos turnos do agente `docs`: rode em card proprio.

## Se for investir mais no guard
Tire o Bash desses subagentes (ferramentas MCP de leitura) em vez de mais rodadas de regex. Ver `docs/specs/strict-allowlist.md` (desenho) e os followups do FF-005.
