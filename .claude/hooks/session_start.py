#!/usr/bin/env python3
"""SessionStart: devolve ao modelo o estado do quadro, gates pendentes e integridade da trilha.
Assim uma sessao retomada sabe onde parou, sem depender de memoria da conversa."""
import json
import shutil
import sys

from _common import read_input


def main():
    read_input()
    try:
        import factory as F
        board = F.board_data()
        cards = F.all_cards()
        lines = ["[Software Factory] Estado do quadro: " + ", ".join(f"{c} {len(v)}" for c, v in board.items())]
        for c in cards:
            pend = [g for g, s in c["gates"].items() if s == "suspended"]
            if pend and c["column"] not in ("done", "blocked"):
                human_pend = [g for g in pend if g == "merge"]
                auto_pend = [g for g in pend if g != "merge"]
                if human_pend:
                    lines.append(f"- {c['id']} ({c['column']}) AGUARDA decisao humana no gate: {', '.join(human_pend)}")
                if auto_pend:
                    lines.append(f"- {c['id']} ({c['column']}) gate suspenso (orquestrador registra): {', '.join(auto_pend)}")
            if c["column"] == "blocked":
                lines.append(f"- {c['id']} BLOQUEADO: {c['blocked_reason']}")
                lines.append(f"  desbloqueio: {F.unblock_hint(c)}")
            if c.get("attempts"):
                lines.append(f"- {c['id']} retentativas: {c['attempts']}/{F.MAX_ATTEMPTS}")
            if c["column"] not in ("done", "blocked", "review") and F.at_budget_limit(c):
                b = F.budget_view(c)
                lines.append(f"- {c['id']} NO LIMITE DO ORCAMENTO: {b['used']} de {b['limit']} agentes; so uma pessoa libera mais: "
                             f"{F.budget_step(c)}")
        if F.config()["docs_after_qa"] and not shutil.which("openwiki"):
            lines.append("- AVISO: docs_after_qa ligado, mas o CLI `openwiki` nao esta no PATH: o agente docs registrara NOT_RUN "
                         "(instale com `npm install -g openwiki`; veja o README)")
        v = F.verify_trail()
        if not v["ok"]:
            lines.append(f"- ALERTA: trilha adulterada na linha {v['broken_at']} ({v['reason']})")
        ctx = "\n".join(lines)
    except Exception as e:  # nunca derruba a sessao por causa do hook
        ctx = f"[Software Factory] estado indisponivel: {e}"
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": ctx}}))


if __name__ == "__main__":
    main()
    sys.exit(0)
