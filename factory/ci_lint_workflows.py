#!/usr/bin/env python3
"""Lint de seguranca dos workflows (somente biblioteca padrao; sem dependencia de PyYAML).

Regras (cada uma nasceu de um risco real de workflow como porta para furar os gates):
  W1  toda `uses:` externa fixada em SHA de 40 hex (versao so como comentario);
  W2  `permissions:` declarado no topo (minimo por padrao) - nada de herdar o padrao do repositorio;
  W3  nunca `pull_request_target` (roda codigo do PR com segredos);
  W4  nenhuma expressao `${{ ... }}` NAO CONFIAVEL dentro de `run:` (injecao de script): titulo, corpo, branch
      e nome do PR/commit devem entrar por `env:` e ser lidos como "$VAR";
  W5  sem auto-merge nem aprovacao automatica de PR (`gh pr merge`, `--auto`, `enable-auto-merge`, `--approve`);
  W6  PR aberto por workflow sempre como rascunho (`draft: true`) e `add-paths` restrito (sem `.github`).
As mesmas regras valem para as acoes locais (.github/actions/**/action.y*ml), menos a W2: acao composta nao tem
`permissions:`.
Saida: JSON com os problemas; exit 1 se houver algum.
"""
import json
import re
import sys
from pathlib import Path

USES_RE = re.compile(r"^\s*-?\s*uses:\s*([^\s#]+)")
SHA_RE = re.compile(r"@[0-9a-f]{40}$")
UNTRUSTED_RE = re.compile(
    r"\$\{\{\s*[^}]*\b(github\.event\.(pull_request|issue|comment|review|head_commit|commits|pages|discussion)[^}]*"
    r"(title|body|label|ref|name|message|email|description)|github\.head_ref|github\.event\.workflow_run\.[^}]*(head_branch|message))[^}]*\}\}",
    re.I)
FORBIDDEN_RUN_RE = re.compile(r"gh\s+pr\s+(merge|review[^\n]*--approve)|--auto\b|enable-auto-merge|enablePullRequestAutoMerge|--approve\b")


BLOCK_KEY_RE = re.compile(r"^(\s*(?:-\s+)*)([\w.\-]+)\s*:\s*[|>][-+0-9]*\s*$")
RUN_RE = re.compile(r"^(\s*(?:-\s+)*)run:\s*(.*)$")


def _cut_comment(line):
    """Corta `# ...` fora de aspas (um '#' dentro de string nao e comentario)."""
    quote = None
    for i, ch in enumerate(line):
        if quote:
            if ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
        elif ch == "#" and (i == 0 or line[i - 1].isspace()):
            return line[:i]
    return line


def strip_comments(text):
    """Remove comentarios YAML, mas preserva escalares de bloco (`run: |`): ali `#` e shell/texto e a expressao
    `${{ ... }}` e interpolada pelo Actions ANTES do shell, entao precisa continuar visivel ao lint."""
    out, block_col = [], None
    for line in text.splitlines():
        indent = len(line) - len(line.lstrip())
        if block_col is not None:
            if not line.strip() or indent > block_col:
                out.append(line)
                continue
            block_col = None
        line = _cut_comment(line)
        out.append(line)
        m = BLOCK_KEY_RE.match(line)
        if m:
            block_col = len(m.group(1))
    return "\n".join(out)


def _block_after(lines, i, key_col):
    """Linhas seguintes (em branco ou mais indentadas que a chave) = corpo do escalar."""
    body, j = [], i + 1
    while j < len(lines) and (not lines[j].strip() or len(lines[j]) - len(lines[j].lstrip()) > key_col):
        body.append(lines[j])
        j += 1
    return body, j


def _step_bounds(lines, idx):
    """Passo (`- ...`) que contem a linha idx: de sua linha de hifen ate antes do proximo irmao."""
    key_col = len(lines[idx]) - len(lines[idx].lstrip())
    start = idx
    if lines[idx].lstrip().startswith("- "):
        hy = key_col
    else:
        hy = None
        for k in range(idx, -1, -1):
            m = re.match(r"^(\s*)-\s", lines[k])
            if m and len(m.group(1)) < key_col:
                start, hy = k, len(m.group(1))
                break
        if hy is None:
            return idx, len(lines)
    end = idx + 1
    while end < len(lines) and (not lines[end].strip() or len(lines[end]) - len(lines[end].lstrip()) > hy):
        end += 1
    return start, end


def lint(text, name="workflow", top_permissions=True):
    problems = []
    text = strip_comments(text)
    lines = text.splitlines()
    if re.search(r"\bpull_request_target\b", text):
        problems.append(f"{name}: W3 usa pull_request_target")
    if top_permissions and not re.search(r"^permissions\s*:", text, re.M):
        problems.append(f"{name}: W2 sem `permissions:` no topo")
    for i, line in enumerate(lines, 1):
        m = USES_RE.match(line)
        if m:
            ref = m.group(1)
            if not ref.startswith("./") and not SHA_RE.search(ref):
                problems.append(f"{name}:{i}: W1 `uses: {ref}` nao esta fixada em SHA de 40 hex")
    # W4/W5: o corpo INTEIRO de cada `run:` (bloco ou continuacao), nao linha a linha; o limite do bloco e a coluna
    # da chave `run` (em `- run: |` o hifen esta duas colunas antes, e `env:` irmao fica na coluna da chave).
    for idx, line in enumerate(lines):
        m = RUN_RE.match(line)
        if not m:
            continue
        key_col = len(m.group(1))
        rest = m.group(2)
        body_lines, _ = _block_after(lines, idx, key_col)
        body = ("" if re.match(r"^[|>][-+0-9]*$", rest.strip()) else rest) + "\n" + "\n".join(body_lines)
        if UNTRUSTED_RE.search(body):
            problems.append(f"{name}:{idx + 1}: W4 expressao nao confiavel em `run:` (use env:)")
        if FORBIDDEN_RUN_RE.search(body):
            problems.append(f"{name}:{idx + 1}: W5 merge/aprovacao automatica em `run:`")
    # W6: cada passo create-pull-request precisa de draft: true e add-paths restrito (valor inteiro, inclusive multilinha)
    for idx, line in enumerate(lines):
        if not (USES_RE.match(line) and "create-pull-request" in line):
            continue
        start, end = _step_bounds(lines, idx)
        step = lines[start:end]
        if not any(re.match(r"^\s*draft:\s*true\s*$", l) for l in step):
            problems.append(f"{name}:{idx + 1}: W6 create-pull-request sem `draft: true`")
        ap = [k for k, l in enumerate(step) if re.match(r"^\s*add-paths:", l)]
        if not ap:
            problems.append(f"{name}:{idx + 1}: W6 create-pull-request sem `add-paths` restrito")
            continue
        k = ap[0]
        mm = re.match(r"^(\s*)add-paths:\s*(.*)$", step[k])
        value_lines, _ = _block_after(step, k, len(mm.group(1)))
        value = " ".join([mm.group(2)] + value_lines)
        tokens = [t for t in re.split(r"[\s,]+", value) if t not in ("", "-", "|", ">", "|-", ">-")]
        if ".github" in value or not tokens or any(t.strip("\"'") in ("*", ".", "./", "**") for t in tokens):
            problems.append(f"{name}:{idx + 1}: W6 add-paths inclui .github ou tudo")
    return problems


def lint_dir(root="."):
    problems, files = [], sorted(Path(root, ".github", "workflows").glob("*.y*ml"))
    actions = sorted(Path(root, ".github", "actions").rglob("action.y*ml"))
    for f in files + actions:
        problems += lint(f.read_text(encoding="utf-8"), str(f.relative_to(root)), top_permissions=f in files)
    return {"ok": not problems, "files": [str(f.relative_to(root)) for f in files + actions], "problems": problems}


def main(argv=None):
    root = (argv or sys.argv[1:] or ["."])[0]
    r = lint_dir(root)
    print(json.dumps(r, ensure_ascii=False, indent=1))
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
