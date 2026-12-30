#!/usr/bin/env python3
"""PreToolUse (Agent): conta o agente no orcamento do card ANTES de ele comecar; no limite, recusa."""
import sys

from _common import deny, read_input


def main():
    data = read_input(required=True)
    call = data.get("tool_input")
    if not isinstance(call, dict):
        deny("acionamento de agente sem tool_input: falha fechada")
    import factory as F
    role = str(call.get("subagent_type") or "general-purpose")
    text = f"{call.get('description') or ''}\n{call.get('prompt') or ''}"
    try:
        with F.locked():
            F.count_dispatch(role, text, data.get("tool_use_id"))
    except F.FactoryError as e:
        deny(str(e))


if __name__ == "__main__":
    main()
    sys.exit(0)
