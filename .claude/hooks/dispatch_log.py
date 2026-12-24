#!/usr/bin/env python3
"""SubagentStart/SubagentStop: registra cada despacho em factory/dispatch.jsonl.
`python3 factory/factory.py stats` calcula a partir dele paralelismo de pico e duracao media."""
import json
import sys
from datetime import datetime, timezone

from _common import factory_home, read_input


def main():
    event = sys.argv[1] if len(sys.argv) > 1 else "start"
    inp = read_input()
    row = {"ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"), "event": event,
           "agent_id": inp.get("agent_id"), "agent_type": inp.get("agent_type"),
           "session_id": inp.get("session_id")}
    try:
        home = factory_home()
        home.mkdir(parents=True, exist_ok=True)
        with (home / "dispatch.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except Exception:
        pass  # telemetria nunca derruba o ciclo


if __name__ == "__main__":
    main()
    sys.exit(0)
