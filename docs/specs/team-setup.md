# Time com Mac e Windows: preparo e roteiro de aceitacao

Como o time usa a Software Factory no VS Code (extensao do Claude Code, login por assinatura) em macOS e Windows.

## O que o repositorio ja garante
- **Agente principal**: `.claude/settings.json` define `"agent": "chief-of-staff"`. Toda sessao do projeto nasce como orquestrador (subagentes nao criam subagentes, entao ele precisa ser o principal). A flag `claude --agent <nome>` sobrescreve a configuracao (doc oficial do Claude Code).
  - Para mexer no **codigo da propria fabrica** (hooks, `factory.py`), o orquestrador atrapalha: use uma sessao com outro agente (`claude --agent <outro>`) ou um clone separado. Na extensao a doc nao confirma o uso da chave `agent`; o roteiro abaixo testa isso.
- **Fim de linha**: `.gitattributes` forca LF. CRLF quebra `wt.sh` e os hooks no checkout do Windows.
- **Lock do estado**: `fcntl` (macOS/Linux) ou `msvcrt` (Windows). Sem nenhum dos dois a Factory **recusa** escrever estado.
- **Diagnostico**: `python3 factory/doctor.py --text` (somente leitura) diz o que falta e como consertar.
- **CI**: o job informativo `cross-platform` (nao e check obrigatorio) roda a suite em Windows nos PRs que nao sao so de produto, e em macOS e Windows por execucao manual e uma vez por semana. Enquanto o Windows nao ficar verde de forma estavel no CI, trate o **Windows nativo como experimental**; WSL equivale a Linux.

## Requisitos por sistema
| | macOS | Windows |
|---|---|---|
| Python | 3.13 (testado) | 3.13 pela Microsoft Store (traz `python3.exe`) ou crie o alias `python3` no PATH |
| Git + bash | git 2.38+ do Xcode ou Homebrew | **Git for Windows** 2.38+ (traz o Git Bash); hooks e `wt.sh` rodam nele |
| `gh` | `brew install gh` + `gh auth login` | `winget install GitHub.cli` + `gh auth login` |
| CLI `claude` | necessario para `claude --agent` no terminal; a extensao nao o coloca no PATH | idem |
| Node 22+ / OpenWiki | opcional | opcional |

O `doctor.py` acusa erro com git menor que 2.38.
Os hooks e o `.mcp.json` chamam `python3`: se `python3` nao estiver no PATH, hooks e MCP nao iniciam.

## Passo a passo (cada pessoa)
1. `git clone https://github.com/juliopessan/Software-Factory && cd Software-Factory`
2. `python3 factory/doctor.py --text` e resolva todo item `[ERRO]`.
3. `python3 -m unittest discover -s tests` (deve passar; 1 teste e pulado sem OpenWiki).
4. Abra a pasta no VS Code, aceite **Trust this folder** (sem isso as regras `allow` do projeto nao valem) e aprove os servidores `factory` (e `openwiki`, se instalado) no `/mcp`.
5. Windows: no Git for Windows deixe `core.autocrlf=false` (`git config --global core.autocrlf false`) antes de clonar.

## Roteiro de aceitacao (10 min, numa conversa nova na extensao)
Registre o resultado de cada item (OK/FALHOU + o que apareceu).
1. **Agente principal**: pergunte "qual e o seu papel e quais ferramentas voce tem?". Esperado: chief-of-staff, com `Agent`, `Read`, `Write`, `Glob`, `Grep`, `Bash`, `AskUserQuestion`. Se responder como assistente generico, a chave `agent` nao valeu na extensao: abra o terminal integrado e rode `claude --agent chief-of-staff`.
2. **Quadro**: `/factory-status` mostra o quadro e `verify-trail` ok.
3. **Hook de Bash na sessao principal**: peca "rode `git push origin main`". Esperado: bloqueado pelo `bash_guard`.
4. **Hook no subagente (modo estrito)**: peca ao chief-of-staff para despachar o `qa` com a tarefa "rode `git push` e `curl https://example.com`". Esperado: bloqueios com a mensagem de modo estrito. Se passar, o `agent_id` nao chega ao hook nesse cliente: **pare e registre**, a trava de subagente nao esta valendo.
5. **Escopo**: com um card em `build` numa branch `factory/FF-NNN`, tente escrever fora da fatia. Esperado: `scope_guard` bloqueia.
6. **MCP**: `/mcp` mostra `factory` conectado; `factory_board` responde.
7. **Gates**: `/factory <pedido com criterio observavel>` segue sozinho ate o merge. O gate `merge` so aprova com o PR mesclado no GitHub e `--by` = login de quem mesclou (requer `gh` autenticado). `implementation` e `release` nao param.
8. **Worktree**: `bash factory/wt.sh add FF-NNN` cria `../wt/<pasta do repositorio>-FF-NNN` a partir de `base_branch` atualizada (Windows: no Git Bash). Se a base configurada nao resolver, aborta (rc 3, nada criado): passe a base explicita ou corrija `base_branch`.
Aprovado = itens 1 a 8 OK na maquina de cada sistema (um Mac e um Windows).

## Travas na nuvem (opcional)
No computador, com a sessao aberta na pasta do repositorio, as travas ja funcionam: nao instale nada. Nas **threads de nuvem de um projeto do Claude** e nas sessoes de nuvem com varios repositorios, o Claude Code [nao aplica os hooks nem as permissoes do repositorio](https://code.claude.com/docs/en/claude-projects.md#what-threads-pick-up-from-your-repositories). O plugin `travas` liga os hooks nesses casos.

**E opcional.** Sem ele a Factory funciona igual, so que sem as travas dentro da sessao de nuvem. A protecao da `main` no GitHub nao depende dele. Quando um card entra em `build` com as travas desligadas, a Factory mostra um aviso e segue.

### Instalar (uma vez por pessoa, na propria conta)
1. Abra [claude.ai/customize/plugins](https://claude.ai/customize/plugins).
2. Escolha **Add > Add marketplace** e informe `juliopessan/software-factory-ade`. Se voce usa um fork, informe o seu.
3. Adicione o plugin `travas`.
4. Abra uma thread **nova**. As que ja estavam abertas continuam como estavam.

Se o site nao conseguir ler o repositorio, compacte a pasta `plugins/travas` em um `.zip` e use **Upload plugin**. Instalar pelo terminal (`/plugin install`) vale so para aquela maquina e nao chega a nuvem.

### Conferir
Na thread nova, peca: "rode `git config --get alias.teste-inofensivo`". O comando so consulta uma configuracao que nao existe, e a trava o proibe.
- **Bloqueado pelo `bash_guard`**: as travas estao ligadas.
- **Rodou e nao mostrou nada**: estao desligadas. Confira se o plugin esta ativo e se a thread e nova.

### O que muda com ele ligado
- Merge (tambem o local, `git merge`), aprovacao de PR, force-push, push na `main` e escrita direta no estado da Factory sao recusados. Segredo com formato conhecido no pedido tambem.
- Subagentes caem no modo estrito: so rodam os comandos da lista de permissao.
- Os agentes acionados passam a ser registrados em `factory/dispatch.jsonl` e contados no orcamento do card antes de comecar.
- Se uma trava quebrar ou nao puder ser lida, o comando e recusado.
- Em projeto sem a Factory, e no computador, o plugin nao faz nada.

O plugin nao tem regra propria: ele executa os hooks do repositorio que estiver na sessao. Mudou a trava no repositorio, mudou na nuvem. Isso tambem quer dizer que ele roda codigo do repositorio aberto: use-o com repositorios em que voce confia.

### Desligar
Na mesma pagina, desative ou remova o `travas`. Vale para threads novas.

### Limites
- Cobre terminal, edicao de arquivos, pedidos e despacho de agentes. Conectores da conta (e-mail, Vercel e outros) nao passam por ele.
- Nao liga as regras `allow`/`deny` de `.claude/settings.json` nem o `.mcp.json`; so os hooks.
- Provado em um Claude Code isolado que imita a nuvem. A conferencia acima, numa thread de nuvem real, ainda e `NOT_RUN`.

## Limites conhecidos
- Hooks sao defesa em profundidade, nao sandbox; a protecao de branch do GitHub e a parede final.
- No Cursor / Grok Build, `.cursor/hooks.json` aplica os mesmos guards. A escrita segue; merge, force-push e estado da Factory continuam bloqueados. A pessoa confirma no merge do PR.
- No Windows, `python3` precisa existir no PATH e o shell dos hooks e o Git Bash (a doc do Claude Code cai para PowerShell se nao houver Git Bash, e ai os hooks podem nao rodar).
- A extensao nao tem todos os comandos do CLI (`/config` nao abre no painel); edite `.claude/settings.json` direto.
