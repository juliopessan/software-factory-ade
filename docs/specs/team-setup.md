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

## Limites conhecidos
- Hooks sao defesa em profundidade, nao sandbox; a protecao de branch do GitHub e a parede final.
- No Cursor / Grok Build, `.cursor/hooks.json` aplica os mesmos guards. A escrita segue; merge, force-push e estado da Factory continuam bloqueados. A pessoa confirma no merge do PR.
- No Windows, `python3` precisa existir no PATH e o shell dos hooks e o Git Bash (a doc do Claude Code cai para PowerShell se nao houver Git Bash, e ai os hooks podem nao rodar).
- A extensao nao tem todos os comandos do CLI (`/config` nao abre no painel); edite `.claude/settings.json` direto.
