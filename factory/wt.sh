#!/usr/bin/env bash
# Worktree isolado por card (paralelismo sem pisar nos arquivos de ninguem).
#   factory/wt.sh add FF-002 [base]   -> ../wt/<repo>-FF-002 na branch factory/FF-002 (base padrao: base_branch do config)
#   factory/wt.sh rm  FF-002          -> remove o worktree (a branch permanece)
# O nome do repositorio entra na pasta porque ../wt e dividida por todos os projetos vizinhos.
# Cards empilhados: passe a branch do card pai como base (ex.: factory/FF-001).
set -euo pipefail
cmd="${1:?uso: wt.sh add|rm <FF-NNN> [base]}"; card="${2:?card}"; base="${3:-}"
[[ "$card" =~ ^FF-[0-9]{3,}$ ]] || { echo "card invalido: $card" >&2; exit 2; }
here="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# checkout principal, mesmo se chamado de dentro de um worktree: e la que fica o estado
# git anterior ao --path-format nao falha: devolve a propria opcao na saida
common="$(git -C "$here" rev-parse --path-format=absolute --git-common-dir)" && [[ "$common" != --* ]] \
  || { echo "git nao localizou o clone principal: a fabrica exige git 2.38 ou mais novo (nada foi criado)" >&2; exit 3; }
main="$(dirname "$common")"
dest="$(dirname "$main")/wt/$(basename "$main")-$card"
branch="factory/$card"
path=""
# Caminho so sai como o factory.pending_name mostraria (sem credencial nem caractere de controle). Texto pelo stdin:
# no Git Bash, argumento com cara de caminho seria convertido. Cada caminho conhecido (do maior para o menor) vira um
# marcador antes do corte em linhas e so volta, ja mascarado, depois: um nome com quebra de linha nao escapa e a
# mascara do caminho nao leva junto o motivo que vem na mesma linha. Nome de pasta que a mascara mudaria tambem e
# conhecido sozinho: o git pode citar o caminho relativo.
mask_text() {
  python3 -c '
import os, re, sys
sys.path.insert(0, sys.argv[1])
import factory
text = sys.stdin.buffer.read().decode("utf-8", "surrogateescape")
known = set(filter(None, sys.argv[2:]))
known |= {p for k in known for p in re.split(r"[/\\]", k) if factory.pending_name(p) != p}
left, right = "\u27e6", "\u27e7"
while any(left in t or right in t for t in (text, *known)):
    left, right = left + "\u27e6", right + "\u27e7"
marks = []
for i, k in enumerate(sorted(known, key=len, reverse=True)):
    marks.append((f"{left}{i}{right}", k))
    text = text.replace(k, marks[-1][0])
text = "\n".join(map(factory.pending_name, text.split("\n")))
for mark, k in marks:
    text = text.replace(mark, factory.pending_name(k))
sys.stdout.buffer.write(text.encode("utf-8"))
' "$main/factory" "$path" "$dest" "$(dirname "$dest")" "$main" 2>/dev/null
}
# Orientacao quando a branch do card ou o registro do worktree impedem o add; vazia se nada impede. $1: "" sem branch
# local, "existe" (recusa antes de criar) ou "ficou" (criada agora por um add que falhou).
add_advice() {
  python3 -c '
import os, sys
sys.path.insert(0, sys.argv[1])
import factory as F
card, dest, state = sys.argv[2:5]
branch = f"factory/{card}"

def same(a, b):
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))

def forget(record):
    """Passos para o git esquecer a pasta apagada, guardando antes o commit que so existe no HEAD dela."""
    steps, sha = [], record.get("HEAD", "")
    if "detached" in record and sha:
        r = F._git("rev-list", "--max-count=1", sha, "--not", "--branches", "--remotes", "--tags", timeout=60)
        if r.returncode:
            raise F.FactoryError("git rev-list falhou" + F.git_hint())
        if r.stdout.strip():
            steps.append(f"`git branch backup/{card}-{sha[:12]} {sha}`")
    return steps + F.gone_steps(record["worktree"])

def advice():
    records = F.worktree_records()
    stale = next((r for r in records if same(r["worktree"], dest) and not os.path.exists(r["worktree"])), None)
    held = next((r for r in records if r.get("branch") == f"refs/heads/{branch}"), None)
    if not state:
        if not stale:
            return ""
        steps = ", ".join(forget(stale))
        return ("a pasta de destino foi apagada, mas segue registrada como worktree (nada foi criado): rode "
                f"{steps}, e repita o wt.sh add")
    head = f"a branch {branch} ja existe neste clone" + (" (nada foi criado)" if state == "existe" else "")
    if held and os.path.isdir(held["worktree"]):
        shown = F.pending_name(held["worktree"])
        return f"{head}: ja esta em checkout em {shown}; trabalhe nessa pasta"
    steps = []
    for record in ([held] if held else []) + ([stale] if stale and stale != held else []):
        steps += forget(record)
    steps.append(F.tree_command(f"git worktree add {{}} {branch}", dest))
    steps = ", ".join(steps)
    return f"{head}. Para ter um worktree nela, sem apagar a branch nem os commits, rode {steps}"

try:
    text = advice()
except F.FactoryError as e:
    sys.exit(f"{e} (veja git worktree list)")
except Exception as e:
    sys.exit(f"orientacao omitida ({type(e).__name__}): veja git worktree list")
sys.stdout.buffer.write(text.encode("utf-8", "surrogateescape"))
' "$main/factory" "$card" "$dest" "$1"
}
# "<antes><caminho><depois>"; com a mascara quebrada, a frase sem o caminho. Nunca muda o codigo de saida.
say_path() {
  local shown
  if shown="$(printf '%s' "$2" | mask_text)"; then echo "$1: $shown$3"; else echo "$1$3"; fi
}
# roda o comando e repassa o stderr dele (o git cita o caminho) mascarado; o codigo de saida e o do comando
masked_stderr() {
  local rc=0 err shown
  { err="$("$@" 2>&1 >&3)" || rc=$?; } 3>&1
  if [ -n "$err" ]; then
    if shown="$(printf '%s' "$err" | mask_text)"; then printf '%s\n' "$shown" >&2
    else echo "(mensagem do git omitida: a mascara de caminho falhou)" >&2; fi
  fi
  return "$rc"
}
case "$cmd" in
  add)
    python3 "$main/factory/factory.py" show "$card" >/dev/null   # o card precisa existir
    # tudo e conferido ANTES de criar a branch: falha nao deixa branch orfa
    [ ! -e "$dest" ] || { say_path "ja existe" "$dest" " (nada foi criado)" >&2; exit 3; }
    # pasta apagada e ainda registrada: o `worktree add -b` criaria a branch e so depois falharia
    state=""
    if git -C "$main" show-ref --verify --quiet "refs/heads/$branch"; then state="existe"; fi
    advice="$(add_advice "$state")" || { echo "nada foi criado" >&2; exit 3; }
    [ -z "$advice" ] || { printf '%s\n' "$advice" >&2; exit 3; }
    remote=""
    if git -C "$main" remote get-url origin >/dev/null 2>&1; then
      remote=1
      rc=0
      git -C "$main" ls-remote --exit-code --heads origin "refs/heads/$branch" >/dev/null 2>&1 || rc=$?
      case "$rc" in
        0) echo "a branch $branch ja existe no origin (nada foi criado)" >&2; exit 3 ;;
        2) ;;  # nao existe
        *) echo "nao foi possivel consultar o origin (git ls-remote saiu $rc); nada foi criado" >&2; exit 3 ;;
      esac
    fi
    if [ -z "$base" ]; then
      base="$(python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); import factory; print(factory.config()["base_branch"])' "$main/factory")"
      if [[ -n "$remote" && "$base" == origin/* ]]; then
        # refspec explicito: em clone single-branch o fetch simples nao atualiza a referencia
        git -C "$main" fetch --quiet origin "+refs/heads/${base#origin/}:refs/remotes/$base" 2>/dev/null \
          || { echo "nao foi possivel atualizar $base; nada foi criado" >&2; exit 3; }
      fi
    fi
    # sem cair para main: o card nasceria de uma base que ninguem pediu
    if ! git -C "$main" rev-parse --verify --quiet "$base^{commit}" >/dev/null; then
      echo "a base $base nao existe neste clone; nada foi criado. Passe a base explicita (factory/wt.sh add $card main) ou corrija base_branch em factory/config.json" >&2
      exit 3
    fi
    masked_stderr mkdir -p "$(dirname "$dest")"
    rc=0
    masked_stderr git -C "$main" worktree add --no-track -b "$branch" "$dest" "$base" || rc=$?
    if [ "$rc" -ne 0 ]; then
      # a branch nao e apagada em silencio: diz que ficou e como seguir
      if git -C "$main" show-ref --verify --quiet "refs/heads/$branch"; then
        echo "o git worktree add falhou e a branch $branch ficou criada. Corrija a causa acima antes de seguir" >&2
        advice="$(add_advice ficou)" && printf '%s\n' "$advice" >&2
      fi
      exit "$rc"
    fi
    if shown="$(printf '%s' "$dest" | mask_text)"; then echo "$shown"
    else echo "worktree criado (caminho omitido: veja git worktree list)" >&2; fi ;;
  rm)
    # pela branch, nao pelo nome da pasta: nunca aponta para worktree de outro repositorio
    # card_worktree le com -z: nome com quebra de linha chega inteiro (o x guarda uma quebra no fim)
    path="$(python3 -c '
import sys
sys.path.insert(0, sys.argv[1])
import factory
try:
    found = factory.card_worktree(sys.argv[2])
except factory.FactoryError as e:
    sys.exit(f"{e} (nada foi removido)")
sys.stdout.buffer.write((found or "").encode("utf-8", "surrogateescape") + b"x")
' "$main/factory" "$card")" || exit 3
    path="${path%x}"
    [ -n "$path" ] || { echo "nenhum worktree deste repositorio na branch $branch" >&2; exit 3; }
    masked_stderr git -C "$main" worktree remove "$path" && say_path "removido" "$path" "" ;;
  *) echo "uso: wt.sh add|rm <FF-NNN> [base]" >&2; exit 2 ;;
esac
