#!/usr/bin/env python3
"""PreToolUse(Write|Edit|MultiEdit|NotebookEdit) da Software Factory. Falha FECHADA.

1. Estado da Factory (cards, specs, reports, trilha) nunca e escrito por Write/Edit: so via CLI.
   Vale para o checkout principal E para qualquer worktree (resolvido por --git-common-dir).
2. Em branch de card (`factory/FF-NNN`) so se escreve dentro das fatias do card:
     * card em `build`: fatias de dono diferente de `docs` (builder);
     * card em `qa`:    somente fatias de dono `docs` (agente de docs apos o QA, ex.: openwiki/).
   Qualquer outra coluna: bloqueado. Branch `factory/FF-*` sem card valido, HEAD solto e nomes
   parecidos (factory/FF-001-x, factory/ff-001) tambem sao bloqueados.
3. Fora de branch de card a escrita segue. A confirmacao humana e o merge
   (gate `merge` e o merge do PR). Estado, HEAD solto, branch parecida com card
   e fatia errada continuam bloqueados.
"""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from _common import PROJECT, deny, factory_home, read_input

STATE_DIRS = ("cards", "specs", "reports")
STATE_FILES = ("trail.jsonl", "dispatch.jsonl", ".lock", ".guard")
WRITE_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit"}


def git(top, *args):
    try:
        out = subprocess.run(["git", "-C", str(top), *args], capture_output=True, text=True, timeout=5)
        return out.stdout.strip() if out.returncode == 0 else ""
    except Exception:
        return ""


def toplevel(start):
    p = Path(start)
    for d in [p, *p.parents]:
        if (d / ".git").exists():
            return d
    return None


def branch_of(top):
    return git(top, "symbolic-ref", "--short", "HEAD") or ""


def fold(p):
    """Texto comparavel: macOS e Windows abrem `factory/Cards` como `factory/cards`."""
    return str(p).replace("\\", "/").casefold()


def is_state(path, home):
    p, h = fold(path), fold(home)
    return p in {f"{h}/{n}" for n in STATE_FILES} or any(p == f"{h}/{d}" or p.startswith(f"{h}/{d}/") for d in STATE_DIRS)


def state_roots(top):
    """factory_home() (ativo, primeiro) + o factory/ do checkout principal que este worktree compartilha."""
    roots = [Path(os.path.realpath(factory_home()))]
    common = git(top, "rev-parse", "--path-format=absolute", "--git-common-dir") if top else ""
    extra = [Path(os.path.realpath(Path(common).parent / "factory"))] if common else []
    extra.append(Path(os.path.realpath(PROJECT / "factory")))
    return roots + [r for r in extra if r not in roots]


def main():
    inp = read_input(required=True)
    tool = inp.get("tool_name", "")
    ti = inp.get("tool_input") or {}
    raw = ti.get("file_path") or ti.get("notebook_path")
    if not isinstance(raw, str) or not raw.strip():
        if tool in WRITE_TOOLS or not tool:
            deny("escrita sem caminho identificavel (file_path/notebook_path ausente): bloqueada por seguranca")
        return
    path = Path(raw)
    if not path.is_absolute():
        path = Path(inp.get("cwd") or ".") / path
    path = Path(os.path.realpath(path))

    top = toplevel(path.parent)
    for home in state_roots(top):
        if is_state(path, home):
            deny("estado da Factory so muda via `python3 factory/factory.py` (nunca Write/Edit)")
    # Vinculo ao worktree do agente: se o cwd dele esta numa branch de card, o destino TEM de estar dentro desse
    # checkout (ja com symlinks resolvidos). Caminho absoluto para fora (outro repo, checkout principal, /tmp) e recusado.
    raw_cwd = inp.get("cwd")
    if isinstance(raw_cwd, str) and raw_cwd.strip():
        cwd_top = toplevel(os.path.realpath(raw_cwd))
        if cwd_top is not None and re.match(r"(?i)^factory/ff-", branch_of(cwd_top)):
            real_top = Path(os.path.realpath(cwd_top))
            if real_top != path and real_top not in path.parents:
                try:  # os caminhos so saem sem segredo nem controle; a recusa nao depende disso
                    import factory as F
                    what = (f"escrita fora do worktree do card ({F.pending_name(str(real_top))}): destino "
                            f"{F.pending_name(str(path))} recusado")
                except BaseException:
                    what = "escrita fora do worktree do card: destino recusado"
                deny(f"{what}; um builder so escreve dentro do proprio worktree e das fatias do card")
    if top is None:
        return
    branch = branch_of(top)
    in_card_ctx = bool(re.match(r"(?i)^factory/ff-", branch)) or re.search(r"/wt/([^/]+-)?ff-\d+(/|$)", fold(path)) is not None
    m = re.fullmatch(r"factory/(FF-\d+)", branch)

    if not branch and not in_card_ctx:
        deny("HEAD solto (detached): faca checkout de uma branch antes de escrever; escopo de card nao pode ser verificado")
    if not in_card_ctx:
        return
    if not m:
        deny(f"branch '{branch or 'HEAD solto'}' parece de card mas nao e exatamente factory/FF-NNN: escopo nao verificavel")

    card_file = next((h / "cards" / f"{m.group(1)}.json" for h in state_roots(top) if (h / "cards" / f"{m.group(1)}.json").exists()), None)
    if card_file is None:
        deny(f"branch {m.group(0)} sem card correspondente")
    card = json.loads(card_file.read_text(encoding="utf-8"))
    column = card.get("column")
    if column not in ("build", "qa"):
        deny(f"{card.get('id')} esta em '{column}': so se escreve com o card em 'build' (codigo) ou 'qa' (docs apos o QA)")
    import factory as F  # modulo da Factory (resolvido por _common)
    if column == "build":
        owners = [s for s in card["slices"] if s["owner"] != "docs"]
    else:
        owners = [s for s in card["slices"] if s["owner"] == "docs"]
    view = {"slices": owners}
    rel = os.path.relpath(path, top)
    bad = F.scope_violations(view, [rel])
    if bad:
        allowed = ", ".join(p for s in owners for p in s["paths"]) or "(nenhuma fatia permitida nesta coluna)"
        try:  # o caminho so sai sem segredo nem controle; a recusa nao depende disso
            what = f"{F.pending_name(rel)} ({bad[0].rpartition(' (')[2]}"
        except BaseException:
            what = "destino recusado"
        deny(f"{what}. Fatias permitidas com {card['id']} em '{column}': {allowed}")


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as e:  # falha FECHADA; so o tipo: a mensagem da excecao pode citar caminho
        print(f"[Software Factory] BLOQUEADO: erro interno do guard ({type(e).__name__}); falha fechada", file=sys.stderr)
        sys.exit(2)
    sys.exit(0)
