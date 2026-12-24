"""Regressao dos achados do red team dos HOOKS (bash_guard por tokens, scope_guard). Payloads reais do revisor."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
from cli_repo import cli_repo  # noqa: E402

HOOKS = ROOT / ".claude" / "hooks"
FACTORY_PY = ROOT / "factory" / "factory.py"


def git_repo(branch="main"):
    d = Path(tempfile.mkdtemp())
    subprocess.run(["git", "init", "-q", "-b", branch, str(d)], check=True)
    return d


class HookCase(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp()) / "factory"
        self.env = {**os.environ, "FACTORY_HOME": str(ROOT / "factory"), "CLAUDE_PROJECT_DIR": str(ROOT)}
        self.env.pop("FACTORY_BASH_MODE", None)

    def run_hook(self, name, payload, env=None):
        r = subprocess.run([sys.executable, str(HOOKS / name)], input=json.dumps(payload), capture_output=True,
                           text=True, env=env or self.env, timeout=60)
        return r.returncode, r.stdout, r.stderr

    def bash(self, cmd, cwd=None, **extra):
        return self.run_hook("bash_guard.py", {"tool_input": {"command": cmd}, "cwd": str(cwd or ROOT), **extra})[0]


class TestBashGuardMain(HookCase):
    DENY = [
        # draft / push
        "gh pr create --draft=false --title x", "gh pr create --draft=0 --title x", "gh pr create --fill",
        "git push -fv origin x", "git push -vf origin x", "git push -nf origin x", "git push -qf origin x",
        "git push -uf origin x", "git push -ud origin x", "git push origin x -fu",
        "git push --del origin x", "git push --dele origin x", "git push --mirr origin", "git push --force-w origin x",
        "git push origin :x", "git push origin :factory/FF-001", "git push origin ':x'", "git push origin :refs/heads/x",
        "git push origin +x", "git push origin HEAD:main", "git push origin refs/heads/*:refs/heads/*",
        "git push --force origin x", "git push -f origin x", "git push origin main", "git push origin master",
        # quoting / escapes
        'git "merge" foo', 'git mer""ge foo', "git 'merge' foo", "git push origin 'main'", 'git push origin "main"',
        "git push origin 'HEAD:main'", 'git push origin HEAD:"main"', 'gh pr "merge" 1', 'gh "pr" create --fill',
        'gh pr review 1 "--approve"', "git push origin main\\", "git m\\erge x", "g\\it merge foo", "git\\\n merge x",
        # execucao indireta
        "echo 'git merge x' | sh", "echo 'gh pr merge 1' | bash", "printf 'git merge x' | sh",
        "bash <<'EOF'\ngh pr merge 1\nEOF", "cat <<EOF | sh\ngit merge x\nEOF", "sh -s <<EOF\ngit push --force\nEOF",
        "echo Z2l0IG1lcmdlIGZvbw== | base64 -d | bash", "bash script.sh", "./script.sh", "source x.sh", ". ./x.sh",
        "sh -c 'git merge x'", "bash -c \"gh pr merge 1\"", "eval 'git merge x'", "xargs git merge", "env git merge x",
        "timeout 5 gh pr merge 1", "time git merge x", "sudo git merge x", "nohup git merge x",
        "find . -name x -exec git merge {} \\;",
        # aliases / variaveis
        "git -c alias.m=merge m x", "git config alias.m merge", "git -c alias.m='!gh pr merge 1' m",
        "gh alias set m 'pr merge'", "alias gm='git merge'; gm x", "export X=merge; git $X y", "G=git; $G merge foo",
        "GH=gh; $GH pr merge 1", "git $(echo merge) y", "git `echo merge` y", "git ${X:-merge} y",
        "$(which git) merge x", "$(echo git) merge x",
        # .git e arvore
        "rm -rf .git; echo", "rm -rf .git&&true", 'rm -rf "$PWD/.git"', 'rm -rf .g""it', "rm -rf .git*", "rm -rf .gi?",
        "rm -rf .[g]it", "rm -rf *", "rm -rf .", "find . -name .git -exec rm -rf {} +", "find .git -delete", "mv .git /tmp/g",
        "rm -rf ./.git",
        # segredos
        "echo sk-ant-api03-abcdefghijklmnopqrstuvwxyz", "echo sk-proj-abcdefghijklmnopqrstuvwxyz", "echo sk_live_abcdefghijklmnopqrstu",
        "echo ghs_" + "a" * 36, "echo ghu_" + "a" * 36, "echo ghr_" + "a" * 36, "echo ASIA" + "A" * 16, "echo AIza" + "a" * 35,
        "echo glpat-" + "a" * 20, "echo npm_" + "a" * 36, "echo -----BEGIN PGP PRIVATE KEY BLOCK-----",
        "echo eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcdefghijklmnop", 'echo "ghp_""' + "a" * 36 + '"',
        # estado da Factory
        "cd factory && echo x > cards/a", "cd factory; echo x > trail.jsonl", "cd factory/cards && sed -i s/a/b/ FF-001.json",
        "echo x | tee /tmp/a factory/cards/a", "echo x | tee -- factory/cards/a", "sed --in-place s/a/b/ factory/cards/FF-001.json",
        "sed -e s/a/b/ -i factory/cards/FF-001.json", "sed -i -e s/a/b/ factory/cards/FF-001.json",
        "perl -pi -e s/a/b/ factory/cards/FF-001.json", "rm -rf factory", "rm -rf factory/", "mv factory/cards /tmp/c",
        "mv factory/cards/FF-001.json /tmp/", "mv -f /tmp/x factory/cards/FF-001.json", "cp -f /tmp/x factory/cards/y",
        "cp -r /tmp/x factory/cards/y", "install /tmp/x factory/cards/y", "dd if=/tmp/x of=factory/cards/y",
        "dd of=factory/trail.jsonl if=/dev/null", "truncate -s 0 factory/trail.jsonl", "echo hi >| factory/cards/a",
        "echo hi >& factory/cards/a", "echo hi > factory/.lock", "echo x > factory//cards/a", "echo x > factory/./cards/a",
        "echo x > factory/c*/a", 'echo x > factory/car""ds/a', "D=factory/cards; echo x > $D/a", "export D=factory; echo x > $D/trail.jsonl",
        "ln -s factory/cards /tmp/c", "git checkout HEAD -- factory/cards", "git restore factory/cards", "git clean -fdx factory",
        "curl -o factory/trail.jsonl http://x.io/t", "wget -O factory/trail.jsonl http://x.io/t", "tar -C factory/cards -xf x.tar",
        "rsync x factory/cards/", "shred factory/trail.jsonl", "unlink factory/trail.jsonl", "find factory/cards -delete",
        "find factory -exec rm {} \\;", "chmod 000 factory/cards", "touch factory/cards/x", "echo x >> factory/trail.jsonl",
        # endpoints / graphql
        "gh api repos/o/r/pulls/1/ready_for_review -X POST", "gh api repos/o/r/pulls/1/auto-merge -X PUT",
        "gh api repos/o/r/merge-upstream -f branch=main", "gh api repos/o/r/pulls/1/update-branch -X PUT",
        "gh api repos/o/r/contents/x -X PUT -f branch=main -f message=m", "gh api repos/o/r/git/refs -f ref=refs/heads/main -f sha=x",
        "gh api repos/o/r/git/refs/heads/main -X DELETE", "gh api repos/o/r/git/refs/heads/x -X PATCH -F force=true",
        "gh api repos/o/r/branches/main/protection -X DELETE", "gh api repos/o/r/rulesets/1 -X DELETE",
        "gh api graphql -f query=@q.graphql", "gh api graphql --input q.json", 'gh api graphql -f query="$Q"',
        "gh api graphql -f query='mutation { approvePullRequest(input:{}) { clientMutationId } }'",
        "gh api repos/o/r/pulls -F draft=0 -f title=x -f head=a -f base=b", "gh api repos/o/r/pulls -f 'draft=fal''se'",
        "gh api repos/o/r/pulls -f draft=false -f title=x", "gh api repos/o/r/pulls -f title=x -f head=a -f base=b",
        "gh api repos/o/r/pulls/1/'merge' -X PUT", "gh api repos/o/r/pulls/1/%6Derge -X PUT",
        "gh api repos/o/r/pulls/2/merge -X PUT", "gh api repos/o/r/pulls/2/reviews -f event=APPROVE",
        "gh api repos/o/r/pulls/2/reviews -f 'event=APPROVE'", "gh api repos/o/r/pulls -f title=x -f head=main -F draft=true",
        "gh api -X DELETE repos/o/r/git/refs/heads/main", "curl -X POST -d '{}' https://api.github.com/repos/o/r/pulls/1/merge",
        # git perigoso e gh
        "git branch -f main HEAD", "git update-ref refs/heads/main HEAD", "git symbolic-ref HEAD refs/heads/main",
        "git checkout -B main origin/main", "git reset --hard", "git pull origin main", "git pull --no-rebase origin main",
        "git merge main", "git -C /w merge feature", "gh release create v1", "gh repo delete x", "gh pr close 1",
        "gh workflow run x", "gh pr merge 2 --squash", "gh pr review 2 --approve", "gh pr review 1 -ab",
        "git -c user.name=x -c core.hooksPath=/tmp/h commit -m x", "az repos pr update --id 1 --status completed",
    ]
    ALLOW = [
        "git push -u origin factory/FF-001", "git push origin factory/main-fix", "git status", "git merge-base a b",
        "git diff main...HEAD", "git log --oneline -5", "git checkout -b feat/merge-x", "git checkout -q -b factory/x main",
        "git branch -d factory/old", "git rebase main", "git cherry-pick abc", "git fetch origin", "git pull --ff-only origin main",
        "git commit -m \"nao usar git push --force nem gh pr merge\"", "git commit -m 'docs: nota sobre mergePullRequest e draft=false'",
        "git commit -m \"$(cat <<'EOF'\nfix: texto cita git push --force e gh pr merge; rm -rf .git\nEOF\n)\"",
        "gh pr create --draft --title x --body y", "gh pr create -d --title x", "gh pr create --draft=true --title x",
        "gh pr ready 2",
        "gh pr view 2 --json mergeStateStatus", "gh pr checks 2", "gh pr list --state merged", "gh pr comment 2 --body-file /tmp/c.md",
        "gh issue create --title x --body y", "gh issue close 3",
        "gh api repos/o/r/issues -f title=x -F body=@/tmp/b.md", "gh api repos/o/r/issues/2/comments -F body=@/tmp/c.md",
        "gh api repos/o/r/issues/2/comments -f body='nao use draft=false nem pulls/1/merge'",
        "gh api repos/o/r/pulls -f title=x -f head=factory/FF-001 -f base=main -F draft=true",
        "gh api repos/o/r/pulls/1/reviews", "gh api repos/o/r/pulls/1/merge --silent", "gh api repos/o/r/pulls/2/files --jq '.[].filename'",
        "python3 factory/factory.py report FF-001 >/dev/null; cat factory/reports/FF-001.md",
        "python3 factory/factory.py --actor julio gate FF-001 merge approve --by julio", "python3 -m unittest tests.test_orders",
        "python3 -c \"print('git merge')\"", "sed -n '1,45p' factory/reports/FF-001.md", "cat factory/trail.jsonl",
        "grep -rn x factory/cards", "ls -la factory/cards", "rm foo.git", "rm -f /tmp/x.git", "rm -rf /tmp/build",
        "cp -r /tmp/a . ", "mkdir -p docs/specs", "chmod +x factory/wt.sh", "bash factory/wt.sh add FF-002", "bash -n factory/wt.sh",
        "curl https://example.com/merge", "echo hi > /tmp/x.txt", "printf 'a' > .gitignore", "git worktree add -b factory/FF-2 ../wt/FF-2 main",
        "cd /tmp && ls", "X=1 python3 factory/factory.py board", "env FOO=1 python3 factory/factory.py board",
    ]

    def test_denied(self):
        failures = [c for c in self.DENY if self.bash(c, cwd=ROOT) != 2]
        why = ""
        if failures:  # diagnostico: mostra rc/stderr do primeiro que passou (ajuda a depurar por plataforma)
            rc, out, err = self.run_hook("bash_guard.py", {"tool_input": {"command": failures[0]}, "cwd": str(ROOT)})
            why = f" | primeiro: {failures[0]!r} rc={rc} out={out[:200]!r} err={err[-400:]!r}"
        self.assertEqual(failures, [], f"{len(failures)} comandos deveriam ser bloqueados{why}")

    def test_allowed(self):
        failures = []
        for c in self.ALLOW:
            rc, _, err = self.run_hook("bash_guard.py", {"tool_input": {"command": c}, "cwd": str(ROOT)})
            if rc != 0:
                failures.append((c, err.strip()[:120]))
        self.assertEqual(failures, [], f"{len(failures)} falsos positivos")

    def test_push_resolves_head_and_cd(self):
        on_main, on_feat = git_repo("main"), git_repo("factory/FF-001")
        for cmd in ("git push origin HEAD", "git push -u origin HEAD", "git push origin @", "git push", "git push origin"):
            self.assertEqual(self.bash(cmd, cwd=on_main), 2, cmd)
            self.assertEqual(self.bash(cmd, cwd=on_feat), 0, cmd)
        # caminho POSIX no texto do comando: no bash (inclusive Git Bash) "C:\x" sem aspas perde as barras
        m, f = on_main.as_posix(), on_feat.as_posix()
        self.assertEqual(self.bash(f"cd {m} && git push origin HEAD", cwd=on_feat), 2)
        self.assertEqual(self.bash(f"git -C {m} push origin HEAD", cwd=on_feat), 2)
        self.assertEqual(self.bash(f"cd {f} && git push origin HEAD", cwd=on_main), 0)

    def test_fails_closed(self):
        for cmd in ("git commit -m 'aspas abertas", 'echo "x'):
            self.assertEqual(self.bash(cmd), 2, cmd)
        rc, _, err = self.run_hook("bash_guard.py", {"tool_input": {"command": ["nao-texto"]}})
        self.assertEqual(rc, 0)  # payload sem comando valido: nada a analisar
        env = {**self.env, "PYTHONPATH": "/nonexistent"}
        # erro interno forcado: cwd invalido nao pode abrir brecha
        self.assertEqual(self.run_hook("bash_guard.py", {"tool_input": {"command": "git push origin main"}, "cwd": "/nonexistent"})[0], 2)


class TestBashGuardStrict(HookCase):
    def sub(self, cmd, role="qa", cwd=None):
        return self.bash(cmd, cwd=cwd, agent_id="a1", agent_type=role)

    READER_DENY = [
        "python3 -c 'print(1)'", "python3 factory/factory.py gate FF-001 implementation approve --by x", "curl https://x.io",
        "git push origin factory/x", "git commit -m x", "git add -A", "git checkout main", "git diff --output=/tmp/x",
        "git -c core.pager=x diff", "git branch -D x", "git branch newbranch", "git tag v1", "git remote add o x",
        "git config user.name x", "git worktree add ../x", "git stash", "sed -i s/a/b/ x", "sed s/a/b/ x", "find . -delete",
        "find . -exec rm {} ;", "jq env x", "echo $(whoami)", "echo `id`", "bash -c 'ls'", "env ls", "FOO=1 ls", "rm x",
        "cat .env", "cat .env.local", "cat ~/.ssh/id_rsa", "cat id_rsa", "cat /root/.ccr/ca-bundle.crt", "cat x.pem",
        "cat x > /tmp/y", "echo hi >> /tmp/y", "tee /tmp/y", "cp a b", "mv a b", "mkdir x", "touch x", "chmod +x x", "xargs ls",
        "gh pr create --draft --title x", "gh issue create --title x", "gh pr comment 2 --body x", "gh pr merge 2",
        "gh api repos/o/r/issues -f title=x", "gh api repos/o/r/issues/2/comments -F body=@/tmp/c.md",
        "gh api graphql -f query=x", "gh api repos/o/r/pulls/2 --input x.json", "gh pr view 2 --web", "az boards work-item create",
        "python3 factory/factory.py move FF-001 done", "python3 factory/factory.py ingest FF-001 --json {}",
        "python3 -m unittest tests.test_orders", "npm test", "make", "docker ps", "ssh host", "nc x 1", "sh x.sh", "./run.sh",
        "git log; rm x", "git log && curl x", "git log | sh", "cat <<EOF\nx\nEOF",
    ]
    READER_ALLOW = [
        "git diff main...HEAD", "git log --oneline -5", "git show HEAD:src/api/orders.py", "git status --short",
        "git -C /tmp ls-files", "git --no-pager log -3", "git rev-parse --show-toplevel", "git branch --list", "git branch -a",
        "git tag -l", "git remote -v", "git remote show origin", "git config --get remote.origin.url", "git worktree list",
        "git merge-base main HEAD", "git grep -n x", "git blame src/api/orders.py", "git symbolic-ref --short HEAD",
        "gh pr view 2 --json title", "gh pr diff 2", "gh pr checks 2", "gh pr list", "gh issue view 1", "gh run list",
        "gh api repos/o/r/pulls/2/files --jq '.[].filename'", "gh api repos/o/r/commits/abc/check-runs --jq .total_count",
        "gh api repos/o/r/branches/main/protection", "gh api repos/o/r/contents/src/a.py?ref=x --jq .content | base64 -d",
        "cat src/api/orders.py", "grep -rn x src", "rg -n x src", "ls -la", "head -5 f", "tail -5 f", "wc -l f", "sed -n '1,45p' f",
        "diff a b", "find src -name '*.py'", "jq .a f.json", "echo ok", "pwd", "cd src && ls", "python3 factory/factory.py show FF-001",
        "python3 factory/factory.py --actor qa board", "python3 factory/factory.py scope-check FF-001 src/api/a.py",
        "git diff main...HEAD | head -20", "grep x f 2>/dev/null", "cat f 2>&1", "git log >/dev/null",
    ]

    def test_reader_denied(self):
        for role in ("qa", "security"):
            failures = [c for c in self.READER_DENY if self.sub(c, role) != 2]
            self.assertEqual(failures, [], f"{role}: deveria bloquear")

    def test_reader_allowed(self):
        for role in ("qa", "security", "docs"):
            failures = []
            for c in self.READER_ALLOW:
                rc, _, err = self.run_hook("bash_guard.py", {"tool_input": {"command": c}, "cwd": str(ROOT), "agent_id": "a", "agent_type": role})
                if rc != 0:
                    failures.append((c, err.strip()[:110]))
            self.assertEqual(failures, [], f"{role}: falsos positivos")

    def test_pr_review_can_only_comment(self):
        ok = ["gh api repos/o/r/issues/2/comments -F body=@/tmp/c.md", "gh pr comment 2 --body-file /tmp/c.md",
              "cat > /tmp/c.md <<'EOF'\nRevisao automatica\nEOF", "gh pr diff 2"]
        no = ["gh api repos/o/r/issues -f title=x", "gh api repos/o/r/pulls/2/reviews -f event=COMMENT", "gh pr create --draft --title x",
              "gh issue create --title x", "cat > /home/user/x <<'EOF'\nx\nEOF", "gh api repos/o/r/issues/2/comments -f body=$(cat x)"]
        for c in ok:
            self.assertEqual(self.sub(c, "pr-review"), 0, c)
        for c in no:
            self.assertEqual(self.sub(c, "pr-review"), 2, c)

    def test_integrations_can_open_issue_draft_pr_and_mark_ready(self):
        ok = ["gh issue create --title x --body y", "gh issue comment 1 --body y", "gh pr create --draft --title x --head factory/FF-001",
              "gh pr ready 2",
              "gh api repos/o/r/issues -f title=x -F body=@/tmp/b.md",
              "gh api repos/o/r/pulls -f title=x -f head=factory/FF-001 -f base=main -F draft=true", "az boards work-item create --title x",
              "az boards work-item show --id 1"]
        no = ["gh pr merge 1", "gh pr create --title x", "gh pr create --draft=false --title x", "gh api repos/o/r/pulls -f head=main -F draft=true -f title=x",
              "gh api repos/o/r/pulls -f head=a -f base=b -f title=x", "gh api repos/o/r/git/refs -f ref=x", "git push origin factory/x",
              "az repos pr update --id 1", "az boards work-item delete --id 1", "gh pr review 1 --approve"]
        for c in ok:
            self.assertEqual(self.sub(c, "integrations"), 0, c)
        for c in no:
            self.assertEqual(self.sub(c, "integrations"), 2, c)

    def test_chief_of_staff_and_main_session_are_not_strict(self):
        self.assertEqual(self.bash("git commit -m x", agent_id="a", agent_type="chief-of-staff"), 0)
        self.assertEqual(self.bash("git commit -m x"), 0)  # sem agent_id: sessao principal
        self.assertEqual(self.bash("git merge x", agent_id="a", agent_type="chief-of-staff"), 2)  # mas a lista negra continua

    def test_env_forces_strict(self):
        env = {**self.env, "FACTORY_BASH_MODE": "strict"}
        self.assertEqual(self.run_hook("bash_guard.py", {"tool_input": {"command": "git commit -m x"}, "cwd": str(ROOT)}, env)[0], 2)
        self.assertEqual(self.run_hook("bash_guard.py", {"tool_input": {"command": "git status"}, "cwd": str(ROOT)}, env)[0], 0)


class TestScopeGuardHardened(HookCase):
    def setUp(self):
        super().setUp()
        self.fh = Path(tempfile.mkdtemp()) / "factory"
        self.env = {**os.environ, "FACTORY_HOME": str(self.fh), "CLAUDE_PROJECT_DIR": str(ROOT)}
        self.factory_py = FACTORY_PY  # quem faz move qa usa cli_repo (precisa da branch do card)
        self.cli("open", "--title", "t", "--request", "r", "--criterion", "c")
        self.cli("triage", "FF-001")
        self.cli("gate", "FF-001", "implementation", "suspend")
        self.cli("gate", "FF-001", "implementation", "approve", "--by", "joana")
        self.cli("plan", "FF-001", "--slice", "backend:src/api/", "--slice", "docs:openwiki/")
        self.cli("move", "FF-001", "build")
        self.work = git_repo("factory/FF-001")

    def cli(self, *a):
        r = subprocess.run([sys.executable, str(self.factory_py), *a], capture_output=True, text=True, env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)

    def write(self, rel, tool="Write", cwd=None, payload=None):
        p = payload if payload is not None else {"tool_name": tool, "tool_input": {"file_path": str(self.work / rel)}, "cwd": str(cwd or self.work)}
        return self.run_hook("scope_guard.py", p)

    def test_build_allows_code_slices_but_not_docs_slice(self):
        self.assertEqual(self.write("src/api/a.py")[0], 0)
        self.assertEqual(self.write("openwiki/index.md")[0], 2)  # docs so apos o QA
        self.assertEqual(self.write("src/ui/a.js")[0], 2)

    def test_qa_column_allows_only_docs_slice(self):
        self.factory_py = cli_repo(self)
        self.cli("move", "FF-001", "qa")
        self.assertEqual(self.write("openwiki/architecture/orders.md")[0], 0)
        self.assertEqual(self.write("src/api/a.py")[0], 2)  # builder nao escreve mais
        self.assertEqual(self.write("openwiki/../src/api/a.py")[0], 2)
        self.assertEqual(self.write("OpenWiki/x.md")[0], 0)  # canonico (casefold)
        self.assertEqual(self.write(".claude/settings.json")[0], 2)

    def test_s1_detached_head_is_denied(self):
        subprocess.run(["git", "-C", str(self.work), "commit", "-q", "--allow-empty", "-m", "x", "-c", "user.name=a", "-c", "user.email=a@b"],
                       check=False, capture_output=True)
        subprocess.run(["git", "-C", str(self.work), "-c", "user.name=a", "-c", "user.email=a@b", "commit", "-q", "--allow-empty", "-m", "x"], check=True)
        subprocess.run(["git", "-C", str(self.work), "checkout", "-q", "--detach"], check=True)
        self.assertEqual(self.write("src/api/a.py")[0], 2)

    def test_s2_lookalike_branches_are_denied(self):
        for name in ("factory/FF-001-x", "factory/ff-001", "factory/FF-001/sub", "factory/FF-"):
            subprocess.run(["git", "-C", str(self.work), "checkout", "-q", "-B", name], check=True)
            self.assertEqual(self.write("src/api/a.py")[0], 2, name)
        subprocess.run(["git", "-C", str(self.work), "checkout", "-q", "-B", "feature/x"], check=True)
        self.assertEqual(self.write("src/api/a.py")[0], 0)  # branch comum: sem escopo de card

    def test_s3_fails_closed_on_broken_card_or_payload(self):
        (self.fh / "cards" / "FF-001.json").write_text("{lixo")
        self.assertEqual(self.write("src/api/a.py")[0], 2)
        (self.fh / "cards" / "FF-001.json").write_text('{"id": "FF-001"}')  # sem 'column'
        self.assertEqual(self.write("src/api/a.py")[0], 2)

    def test_s4_missing_path_is_denied_for_write_tools(self):
        for payload in ({"tool_name": "Write", "tool_input": {}}, {"tool_name": "Edit", "tool_input": {"path": "x"}},
                        {"tool_name": "Write", "tool_input": {"file_path": ""}}, {"tool_name": "Write"}):
            self.assertEqual(self.write("x", payload=payload)[0], 2, payload)
        self.assertEqual(self.write("x", payload={"tool_name": "Read", "tool_input": {}})[0], 0)

    def test_s5_state_protected_in_every_checkout(self):
        for p in (self.fh / "cards" / "FF-001.json", self.fh / "trail.jsonl", self.fh / "specs" / "x.md", ROOT / "factory" / "cards" / "FF-001.json",
                  ROOT / "factory" / "trail.jsonl"):
            self.assertEqual(self.write("x", payload={"tool_name": "Write", "tool_input": {"file_path": str(p)}, "cwd": str(self.work)})[0], 2, str(p))

    def test_s6_self_protection_allows_until_merge(self):
        other = git_repo("factory/hardening")
        for rel in (".claude/hooks/bash_guard.py", ".claude/settings.json", ".mcp.json", "factory/factory.py", ".claude/agents/qa.md",
                    ".github/workflows/ci.yml", ".github/workflows/openwiki-update.yml", "factory/ci_identify.py", "factory/openwiki_driver.py",
                    ".cursor/hooks.json", ".cursor/hooks/adapt.py"):
            rc, out, _ = self.run_hook("scope_guard.py", {"tool_name": "Write", "tool_input": {"file_path": str(other / rel)}, "cwd": str(other)})
            self.assertEqual((rc, out.strip()), (0, ""), rel)
        rc, out, _ = self.run_hook("scope_guard.py", {"tool_name": "Write", "tool_input": {"file_path": str(other / "README.md")}, "cwd": str(other)})
        self.assertEqual((rc, out.strip()), (0, ""))

    def test_symlink_and_relative_paths(self):
        (self.work / "src" / "api").mkdir(parents=True)
        (self.work / "evil").symlink_to(self.fh / "cards")
        self.assertEqual(self.write("evil/FF-001.json")[0], 2)
        self.assertEqual(self.write("x", payload={"tool_name": "Write", "tool_input": {"file_path": "src/api/ok.py"}, "cwd": str(self.work)})[0], 0)
        self.assertEqual(self.write("x", payload={"tool_name": "Write", "tool_input": {"file_path": "../x.py"}, "cwd": str(self.work / "src")})[0], 2)


if __name__ == "__main__":
    unittest.main()
