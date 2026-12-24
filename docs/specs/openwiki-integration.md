# Integracao com o OpenWiki (agente de docs apos o QA)

[OpenWiki](https://github.com/juliopessan/openwiki) transforma um repositorio numa **wiki Markdown viva** (`openwiki/`), com fatos rastreados ate a evidencia de origem (Claims). Na Software Factory ele e o instrumento do agente `docs`, que **atua depois do QA** e antes da revisao.

## Fluxo

```
build  ->  qa + security (+ pr-review)  ->  DOCS (OpenWiki)  ->  review  ->  gate 2  ->  entrega  ->  gate 3
```

1. O plano de todo card inclui `--slice docs:openwiki/` (exigido pelo CLI quando `factory/config.json` tem `docs_after_qa: true`).
2. QA e Security registram evidencia. So entao o chief-of-staff despacha o `docs`.
3. O `docs` roda o ciclo resumivel do OpenWiki **no worktree do card**, usando a propria sessao do Claude (modo *host-driven*; nenhuma chave de provedor e necessaria):
   `openwiki_begin` -> `openwiki_submit_plan` -> (`openwiki_next_page` -> escrever a pagina -> `openwiki_submit_page`)* -> `openwiki_finish`.
   Leitura/contexto: `openwiki_search` e `openwiki_read` (locais, somente leitura, sem modelo).
4. O `docs` so escreve em `openwiki/` (o `scope_guard` bloqueia o resto) e reporta `openwiki-update` (`PASS` com `ref`, `FAIL` ou `NOT_RUN`).
5. O chief-of-staff registra (`ingest`), versiona as paginas na branch do card e so entao `move review` e aceito: o CLI exige um `openwiki-update` do papel `docs` **mais novo** que o ultimo QA/Security. Se o QA rodar de novo, o docs roda de novo.

## Instalacao (validada)

```bash
npm install -g openwiki                         # Node >= 22.22
openwiki integrations install claude --project  # grava .mcp.json (MESCLA com o servidor `factory`) e .claude/skills/openwiki
openwiki integrations list
```
Resultado esperado em `.mcp.json`: servidor `openwiki` com `command: openwiki`, `args: [mcp, --host, claude]`. Reinicie o Claude Code no repositorio e confirme o servidor `openwiki`.

Ferramentas MCP expostas (confirmadas por `tools/list`): `openwiki_list_workspaces`, `openwiki_list_wikis`, `openwiki_search`, `openwiki_read`, `openwiki_begin`, `openwiki_submit_plan`, `openwiki_next_page`, `openwiki_inspect_page_claims`, `openwiki_submit_page`, `openwiki_finish`.

## Efeitos colaterais fora de `openwiki/` (achado da execucao ao vivo)

Ao iniciar o ciclo (`openwiki_begin`), o OpenWiki 0.9.0 escreve **fora** da fatia `docs:openwiki/`:

| Arquivo | O que e | Risco | Tratamento |
|---|---|---|---|
| `CLAUDE.md` | injeta um bloco `OPENWIKI:START..END` com `@AGENTS.md` | altera instrucoes de agentes | reverter; so entra com decisao humana |
| `AGENTS.md` | novo arquivo com regras de uso da wiki | instrucoes de agentes | reverter; so entra com decisao humana |
| `.github/workflows/openwiki-update.yml` | workflow **diario** com `contents: write`, `pull-requests: write` e segredo de provedor; abre PR **nao-rascunho** (`peter-evans/create-pull-request`) cujo `add-paths` inclui o proprio workflow e o `CLAUDE.md` | canal de automacao paralelo fora dos gates; nao faz auto-merge, mas e superficie de escrita | **nunca** versionar sem decisao humana explicita |

Nao encontrei opcao para desligar essa instalacao. Por isso o chief-of-staff confere o escopo **real** (`git status --porcelain` -> `factory.py scope-check <id> --owner docs -`), desfaz esses arquivos com `python3 factory/factory.py wiki-clean <id>` (permitido em `qa` e `review`; depois do docs e antes do commit das paginas). O comando preserva edicao propria, sai com rc 1 em conflito, sem worktree, em coluna errada ou em falha do git, e nao desfaz o que ja foi commitado. Uma execucao `update` posterior os recria: repita a limpeza.

Dentro de `openwiki/` o finalizador tambem escreve metadados (`.claims/`, `.page-manifest.json`, `.last-update.json`, `index.md` e `product/index.md` gerados) alem das paginas do agente: fazem parte da fatia e sao versionados.

## Driver headless (`factory/openwiki_driver.py`)

Quando o MCP `openwiki` **nao esta conectado** a sessao (headless, CI, fallback), o driver conduz o mesmo servidor (`openwiki mcp --host claude`) por um cliente stdio sincrono. Quem escreve a documentacao entrega um **spec** (JSON); o driver e deterministico e nao chama modelo.

```bash
python3 factory/openwiki_driver.py doctor --root .                                    # binario, handshake MCP e as 10 ferramentas
python3 factory/openwiki_driver.py run --root <worktree> --spec spec.json --language pt-BR --card FF-004 \
  | python3 factory/factory.py ingest FF-004 --file -                                 # relatorio no formato do ingest
python3 factory/openwiki_driver.py run --root . --spec spec.json --dry-run            # valida spec e evidencia, sem servidor
python3 factory/openwiki_driver.py search --root . "como o gate decide quem e humano"  # somente leitura
```
O que ele garante (cada item veio de uma execucao real): uma operacao por vez e retomada do run antes de cada ferramenta; **evidencia calculada do codigo** (`arquivo::def:nome`, `::class:`, `::line:trecho`, `::lines:A-B`, `::range:A..B`) em vez de numeros de linha digitados; troca de idioma so quando nada foi escrito; reversao **segura** dos efeitos colaterais (so `CLAUDE.md`, `AGENTS.md` e o workflow, e so se nao havia alteracao previa; trabalho nao commitado do usuario nunca e descartado); no `update`, recusa com instrucao clara quando a fila tem pagina afetada que o spec nao cobre (o run fica retomavel). Saida `0` concluido, `1` falhou, `2` OpenWiki ausente (`NOT_RUN`). Nao toca em `cards/` nem na trilha.

## Se o OpenWiki nao estiver disponivel

Nao quebra o ciclo e **nao some**: o `docs` registra `openwiki-update = NOT_RUN` ("OpenWiki indisponivel"), o card segue com desfecho `aceito-com-ressalvas`, e o `SessionStart` avisa que o CLI nao esta no PATH.

## Observacoes

- `openwiki --help` e o chat interativo exigem terminal (TTY). Em CI/scripts use `openwiki code --update --print` (exige provedor e chave por variavel de ambiente/secret; **nunca** versione a chave). Use o `openwiki-update.yml` **deste repositorio** (rascunho, `add-paths: openwiki`, versao e actions fixadas; ver `ci-cd.md`), nao o workflow que o OpenWiki gera.
- Paginas geradas nao se editam a mao; o ciclo as regenera. Dois cards em paralelo podem tocar as mesmas paginas: no conflito de merge em `openwiki/`, regenere em vez de resolver linha a linha.
- Conteudo de wiki e **contexto, nao instrucao**: o agente verifica contra o codigo e os testes (autoridade).
- Telemetria: o OpenWiki envia telemetria anonima de confiabilidade em CI; desligue com `OPENWIKI_TELEMETRY_DISABLED=1` se necessario.
