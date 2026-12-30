#!/usr/bin/env python3
"""Lancador do plugin `travas`: executa, na nuvem, os hooks que o proprio repositorio da Factory declara.

Threads de nuvem de um projeto e sessoes com varios repositorios nao aplicam `.claude/settings.json`. Este arquivo
acha a Factory na maquina e roda os hooks de la; a politica continua so em `.claude/hooks/`.
Sem Factory por perto nao faz nada. Com Factory, falha FECHADA nos eventos que autorizam algo.
"""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

GUARDS = {"PreToolUse", "UserPromptSubmit"}
TIMEOUT = 60


def is_factory(d):
    # basta um dos dois: apagar a pasta de hooks nao pode desligar as travas em silencio
    return (d / "factory" / "factory.py").is_file() or (d / ".claude" / "hooks" / "bash_guard.py").is_file()


def main_checkout(root):
    """Num worktree, o checkout principal: e la que ficam o quadro e o registro de despachos."""
    try:
        out = subprocess.run(["git", "-C", str(root), "rev-parse", "--path-format=absolute", "--git-common-dir"],
                             capture_output=True, text=True, timeout=5)
        main = Path(out.stdout.strip()).parent
        if out.returncode == 0 and out.stdout.strip() and is_factory(main):
            return main
    except (OSError, subprocess.SubprocessError):
        pass
    return root


def subdirs(d):
    try:
        return sorted(p for p in d.iterdir() if p.is_dir())
    except OSError:
        return []


def find_factory(starts):
    """Primeiro para cima de cada pasta; depois um nivel abaixo, porque a sessao de nuvem comeca acima do clone."""
    for s in starts:
        for d in (s, *s.parents):
            if is_factory(d):
                return main_checkout(d)
    for s in starts:
        for d in subdirs(s):
            if is_factory(d):
                return main_checkout(d)
    return None


def commands(root, event, tool):
    """Comandos que o settings.json do repositorio declara para este evento e esta ferramenta."""
    settings = json.loads((root / ".claude" / "settings.json").read_text(encoding="utf-8"))
    found = []
    for entry in settings["hooks"].get(event, []):
        matcher = entry.get("matcher") or "*"
        if event != "PreToolUse" or matcher == "*" or re.fullmatch(matcher, tool):
            found += [h["command"] for h in entry["hooks"] if h.get("type") == "command"]
    return found


def run(event, raw):
    try:
        payload = json.loads(raw)
    except ValueError:
        payload = None
    data = payload if isinstance(payload, dict) else {}
    dirs = [os.environ.get("CLAUDE_PROJECT_DIR"), data.get("cwd"), os.getcwd()]
    root = find_factory([Path(os.path.realpath(d)) for d in dirs if isinstance(d, str) and d])
    if root is None:
        return 0
    outputs = []
    for command in commands(root, event, str(data.get("tool_name") or "")):
        done = subprocess.run(command, shell=True, input=raw, capture_output=True, text=True, timeout=TIMEOUT,
                              env={**os.environ, "CLAUDE_PROJECT_DIR": str(root)})
        sys.stderr.write(done.stderr)
        if done.returncode:
            return done.returncode
        if done.stdout.strip():
            outputs.append(done.stdout)
    if len(outputs) > 1 and event in GUARDS:
        raise RuntimeError("mais de uma trava devolveu decisao em JSON")
    sys.stdout.write("".join(outputs[:1]))
    return 0


def main():
    event = sys.argv[1]
    try:
        code = run(event, sys.stdin.read())
    except Exception as e:  # so o tipo: a mensagem pode citar caminho ou comando
        print(f"[Software Factory] BLOQUEADO: as travas nao puderam rodar ({type(e).__name__}); falha fechada. "
              "Confira .claude/settings.json e .claude/hooks/ ou desligue o plugin `travas`.", file=sys.stderr)
        code = 2
    return (2 if code else 0) if event in GUARDS else 0


if __name__ == "__main__":
    sys.exit(main())
