#!/usr/bin/env python3
"""Traduz eventos do Cursor para os hooks da Factory e devolve o JSON deste host.

A politica fica em .claude/hooks/*.py. Este arquivo so muda o envelope:
  sessionStart          -> session_start.py     -> additional_context
  beforeSubmitPrompt    -> prompt_guard.py      -> continue
  beforeShellExecution  -> bash_guard.py        -> permission allow|deny
  preToolUse (escrita)  -> scope_guard.py       -> permission allow|deny

preToolUse neste host nao pausa o agente. A pessoa confirma no merge do PR.
Merge, force-push e escrita de estado continuam negados.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GUARD = ROOT / ".claude" / "hooks"
WRITE_TOOLS = {
    "Write", "Edit", "MultiEdit", "NotebookEdit", "EditNotebook",
    "StrReplace", "Delete", "ApplyPatch",
}
WRITE_INPUT_KEYS = ("new_string", "contents", "old_string", "edits", "streamContent")


def read_input():
    try:
        data = json.load(sys.stdin)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def emit(payload):
    print(json.dumps(payload, ensure_ascii=False))


def message(err, fallback):
    text = (err or "").strip() or fallback
    return text[:800]


def run_guard(name, payload):
    env = os.environ.copy()
    env.setdefault("CLAUDE_PROJECT_DIR", env.get("CURSOR_PROJECT_DIR") or str(ROOT))
    return subprocess.run(
        [sys.executable, str(GUARD / name)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )


def claude_decision(stdout):
    try:
        data = json.loads(stdout)
    except Exception:
        return None, ""
    out = data.get("hookSpecificOutput") or {}
    return out.get("permissionDecision"), out.get("permissionDecisionReason") or ""


def file_path_of(inp):
    ti = inp.get("tool_input") if isinstance(inp.get("tool_input"), dict) else {}
    for key in ("file_path", "path", "filePath", "target_file", "notebook_path"):
        raw = ti.get(key) or inp.get(key)
        if isinstance(raw, str) and raw.strip():
            return raw
    return ""


def is_write(inp):
    name = inp.get("tool_name") or ""
    if name in WRITE_TOOLS:
        return True
    ti = inp.get("tool_input") if isinstance(inp.get("tool_input"), dict) else {}
    return any(k in ti for k in WRITE_INPUT_KEYS)


def guard_result(proc, ask_becomes):
    """ask_becomes: 'ask' no shell, 'allow' na escrita. O merge ja e deny no bash_guard."""
    if proc.returncode == 0:
        decision, reason = claude_decision(proc.stdout)
        if decision == "ask":
            why = reason or "[Software Factory] esta alteracao pede confirmacao humana"
            return ask_becomes, why
        return "allow", ""
    why = message(proc.stderr, "[Software Factory] BLOQUEADO: o guard recusou a acao")
    return "deny", why


def on_session(inp):
    try:
        proc = run_guard("session_start.py", inp)
        data = json.loads(proc.stdout or "{}")
        ctx = (data.get("hookSpecificOutput") or {}).get("additionalContext") or ""
    except Exception as e:
        ctx = f"[Software Factory] estado indisponivel: {e}"
    emit({"additional_context": ctx})


def on_prompt(inp):
    try:
        proc = run_guard("prompt_guard.py", {"prompt": inp.get("prompt") or ""})
    except Exception as e:
        emit({"continue": False, "user_message": f"[Software Factory] BLOQUEADO: guard indisponivel ({e})"})
        return
    if proc.returncode == 0:
        emit({"continue": True})
        return
    emit({"continue": False, "user_message": message(proc.stderr, "[Software Factory] pedido bloqueado")})


def on_shell(inp):
    payload = {"tool_input": {"command": inp.get("command") or ""}, "cwd": inp.get("cwd") or ""}
    for src, dst in (("agent_id", "agent_id"), ("subagent_id", "agent_id"),
                     ("agent_type", "agent_type"), ("subagent_type", "agent_type")):
        if inp.get(src) and dst not in payload:
            payload[dst] = inp[src]
    try:
        proc = run_guard("bash_guard.py", payload)
        permission, why = guard_result(proc, "ask")
    except Exception as e:
        permission, why = "deny", f"[Software Factory] BLOQUEADO: guard indisponivel ({e})"
    if permission == "allow":
        emit({"permission": "allow"})
        return
    emit({"permission": permission, "user_message": why, "agent_message": why})


def on_tool(inp):
    if not is_write(inp):
        emit({"permission": "allow"})
        return
    name = inp.get("tool_name") or "Write"
    tool = "NotebookEdit" if "notebook" in name.lower() or "Notebook" in name else "Write"
    ti = {"file_path": file_path_of(inp)}
    payload = {"tool_name": tool, "tool_input": ti, "cwd": inp.get("cwd") or ""}
    try:
        proc = run_guard("scope_guard.py", payload)
        permission, why = guard_result(proc, "allow")
    except Exception as e:
        permission, why = "deny", f"[Software Factory] BLOQUEADO: guard indisponivel ({e})"
    if permission == "allow":
        emit({"permission": "allow"})
        return
    emit({"permission": "deny", "user_message": why, "agent_message": why})


def refuse(why):
    emit({"permission": "deny", "continue": False, "user_message": why, "agent_message": why})


def main():
    inp = read_input()
    event = sys.argv[1] if len(sys.argv) > 1 else ((inp or {}).get("hook_event_name") or "")
    if inp is None:
        if event == "sessionStart":
            on_session({})
        else:
            refuse("[Software Factory] BLOQUEADO: evento ilegivel (esperado um objeto JSON); falha fechada")
    elif event == "sessionStart":
        on_session(inp)
    elif event == "beforeSubmitPrompt":
        on_prompt(inp)
    elif event == "beforeShellExecution":
        on_shell(inp)
    elif event == "preToolUse":
        on_tool(inp)
    else:
        emit({"permission": "allow"})


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as e:
        refuse(f"[Software Factory] BLOQUEADO: adaptador ({type(e).__name__}: {e})")
    sys.exit(0)
