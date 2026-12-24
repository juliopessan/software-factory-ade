#!/usr/bin/env python3
"""Diagnostico do ambiente da Software Factory (Mac, Linux, WSL e Windows nativo com Git Bash). Somente leitura.

    python3 factory/doctor.py          # JSON legivel; exit 1 se algo OBRIGATORIO faltar
    python3 factory/doctor.py --text   # uma linha por verificacao

Nao executa o produto nem muda estado: so procura binarios, le arquivos de configuracao e testa o lock.
"""
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MIN_PY = (3, 9)


def _run(cmd):
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        return out.returncode, (out.stdout or out.stderr).strip().splitlines()[:1]
    except Exception as e:  # binario ausente, timeout...
        return 1, [type(e).__name__]


def check(name, ok, detail="", required=True, fix=""):
    return {"name": name, "ok": bool(ok), "required": required, "detail": detail, "fix": "" if ok else fix}


def lock_backend():
    sys.path.insert(0, str(ROOT / "factory"))
    try:
        import factory as F
    except Exception as e:
        return None, f"{type(e).__name__}: {e}"
    return ("fcntl" if F.fcntl is not None else "msvcrt" if F.msvcrt is not None else None), ""


def git_check():
    path = shutil.which("git")
    line = (_run(["git", "--version"])[1] or [""])[0]
    sys.path.insert(0, str(ROOT / "factory"))
    try:
        import factory as F
    except Exception:  # o check de lock ja acusa; aqui sobra a presenca
        return check("git", path, line, fix="instale o git")
    version = F.parse_git_version(line)
    return check("git", path and version is not None and version >= F.MIN_GIT, line,
                 fix="instale o git {}.{} ou mais novo".format(*F.MIN_GIT))


def lock_roundtrip():
    """Pega e solta o lock num FACTORY_HOME temporario (nunca no estado real)."""
    code = ("import os,sys;sys.path.insert(0,%r);import factory as F\n"
            "with F.locked(): pass\nprint('ok')" % str(ROOT / "factory"))
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(os.environ, FACTORY_HOME=tmp)
        try:
            out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=20, env=env)
        except Exception as e:
            return False, type(e).__name__
        return out.returncode == 0 and "ok" in out.stdout, (out.stderr or out.stdout).strip()[-120:]


def collect():
    osname = platform.system()
    is_win = osname == "Windows"
    checks = []
    py_ok = sys.version_info >= MIN_PY
    checks.append(check("python", py_ok, f"{platform.python_version()} ({osname})", fix=f"instale Python >= {MIN_PY[0]}.{MIN_PY[1]}"))
    # os hooks e o .mcp.json chamam `python3`: no Windows isso so existe se o alias estiver no PATH
    p3 = shutil.which("python3")
    checks.append(check("comando python3 no PATH", p3, p3 or "ausente",
                        fix="Windows: instale o Python pela Microsoft Store (traz python3.exe) ou crie um alias/copia python3.exe; "
                            "sem isso hooks e MCP nao iniciam" if is_win else "instale python3"))
    checks.append(git_check())
    bash = shutil.which("bash")
    checks.append(check("bash (hooks, wt.sh)", bash, bash or "ausente",
                        fix="Windows: instale o Git for Windows (traz o Git Bash) e deixe `bash` no PATH" if is_win else "instale bash"))
    checks.append(check("gh (GitHub CLI)", shutil.which("gh"), "", required=False, fix="instale o gh e rode `gh auth login` (so para abrir PR/ler CI)"))
    if shutil.which("gh"):
        rc, _ = _run(["gh", "auth", "status"])
        checks.append(check("gh autenticado", rc == 0, "", required=False, fix="gh auth login"))
    checks.append(check("claude (CLI)", shutil.which("claude"), "", required=False,
                        fix="a extensao do VS Code nao poe `claude` no PATH; instale o CLI para `claude --agent chief-of-staff`"))
    node = shutil.which("node")
    checks.append(check("node (OpenWiki)", node, "", required=False, fix="opcional: Node 22+ para o agente de docs (OpenWiki); sem ele o docs registra NOT_RUN"))
    checks.append(check("openwiki", shutil.which("openwiki"), "", required=False, fix="opcional: npm install -g openwiki"))
    backend, err = lock_backend()
    checks.append(check("lock do estado", backend, backend or err or "nenhum", fix="Windows precisa de msvcrt (Python oficial); nao rode a Factory sem lock"))
    ok, detail = lock_roundtrip()
    checks.append(check("lock pega e solta", ok, detail or "ok", fix="veja o erro acima"))
    eol_bad = [p for p in ("factory/wt.sh", ".claude/hooks/bash_guard.py", "factory/factory.py")
               if (ROOT / p).exists() and b"\r\n" in (ROOT / p).read_bytes()]
    checks.append(check("fim de linha LF", not eol_bad, ",".join(eol_bad) or "ok",
                        fix="CRLF quebra shell e hooks: rode `git config core.autocrlf false` e refaca o checkout (o .gitattributes forca LF)"))
    try:
        s = json.loads((ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
        agent = s.get("agent")
        has = bool(agent) and (ROOT / ".claude" / "agents" / f"{agent}.md").exists()
        checks.append(check("agente principal configurado", has, str(agent), fix='defina "agent": "chief-of-staff" em .claude/settings.json'))
    except (OSError, ValueError) as e:
        checks.append(check("settings.json legivel", False, type(e).__name__, fix="restaure .claude/settings.json"))
    return {"os": osname, "python": platform.python_version(), "checks": checks,
            "ok": all(c["ok"] or not c["required"] for c in checks)}


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    r = collect()
    if "--text" in argv:
        for c in r["checks"]:
            mark = "OK " if c["ok"] else ("ERRO" if c["required"] else "aviso")
            print(f"[{mark}] {c['name']}" + (f" - {c['detail']}" if c["detail"] else "") + (f"  -> {c['fix']}" if c["fix"] else ""))
    else:
        print(json.dumps(r, ensure_ascii=False, indent=1))
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
