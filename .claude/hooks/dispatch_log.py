#!/usr/bin/env python3
"""SubagentStart/SubagentStop: registra cada despacho em factory/dispatch.jsonl.
`python3 factory/factory.py stats` calcula a partir dele paralelismo de pico e duracao media; o `report` do card usa
o tempo e os tokens lidos do transcript no fim do agente."""
import json
import sys
from datetime import datetime, timezone

from _common import factory_home, read_input

TOKENS = {"input": "input_tokens", "cache_read": "cache_read_input_tokens", "cache_write": "cache_creation_input_tokens"}


def text_of(content):
    if isinstance(content, str):
        return content
    return "\n".join(b.get("text", "") for b in content or [] if isinstance(b, dict) and isinstance(b.get("text"), str))


def read_transcript(path):
    """{card, seconds, tokens} do que o transcript mostra. A mesma mensagem ocupa varias linhas com a mesma `usage`:
    conta uma vez por id. `output_tokens` por mensagem e provisorio no Claude Code e fica de fora."""
    import factory as F
    prompt, times, usage = None, [], {}
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                e = json.loads(line)
                m = e.get("message") or {}
                if e.get("timestamp"):
                    times.append(datetime.fromisoformat(e["timestamp"].replace("Z", "+00:00")))
                if e.get("type") == "user" and prompt is None:
                    prompt = text_of(m.get("content"))
                if e.get("type") == "assistant" and m.get("id") and isinstance(m.get("usage"), dict):
                    usage[m["id"]] = {k: int(m["usage"].get(name) or 0) for k, name in TOKENS.items()}
            except (ValueError, TypeError, AttributeError):
                continue  # ultima linha pode estar pela metade: o Claude Code grava em paralelo
    ids = set(F.CARD_ID_RE.findall(prompt or ""))
    return {"card": ids.pop() if len(ids) == 1 else None,
            "seconds": round((max(times) - min(times)).total_seconds(), 1) if len(times) > 1 else None,
            "tokens": {k: sum(u[k] for u in usage.values()) for k in TOKENS} if usage else None}


def main():
    event = sys.argv[1] if len(sys.argv) > 1 else "start"
    inp = read_input()
    row = {"ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"), "event": event,
           "agent_id": inp.get("agent_id"), "agent_type": inp.get("agent_type"),
           "session_id": inp.get("session_id")}
    if event == "stop" and inp.get("agent_transcript_path"):
        try:
            row.update(read_transcript(inp["agent_transcript_path"]))
        except Exception:
            pass  # sem transcript legivel: fica "nao medido", nunca zero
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
