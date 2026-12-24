"""Endurecimento do patch protegido (FF-001/FF-002/FF-003): guard do ocr e parser/derivacao do diff."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOOK = ROOT / ".claude" / "hooks" / "bash_guard.py"
sys.path.insert(0, str(ROOT / "factory"))
import factory as F  # noqa: E402


def guard(cmd, role="pr-review", strict=True):
    env = {**os.environ, "FACTORY_HOME": str(ROOT / "factory"), "CLAUDE_PROJECT_DIR": str(ROOT)}
    env.pop("FACTORY_BASH_MODE", None)
    payload = {"tool_input": {"command": cmd}, "cwd": str(ROOT)}
    if strict:
        payload.update(agent_id="a", agent_type=role)
    return subprocess.run([sys.executable, str(HOOK)], input=json.dumps(payload), capture_output=True,
                          text=True, env=env, timeout=60).returncode


class OcrGuard(unittest.TestCase):
    def test_allowed(self):
        for c in ("ocr delegate preview", "ocr delegate rule src/a.py docs/specs/x.md"):
            self.assertEqual(guard(c), 0, c)

    def test_denied_executable_path(self):
        for c in ("./ocr delegate preview", "src/ocr delegate preview", "/usr/bin/ocr delegate preview",
                  "node_modules/.bin/ocr delegate rule src/a.py"):
            self.assertEqual(guard(c), 2, c)

    def test_denied_rule_arguments(self):
        for c in ("ocr delegate rule .en?", "ocr delegate rule .e*", "ocr delegate rule {.env,x}",
                  "ocr delegate rule ~/x", "ocr delegate rule -x", "ocr delegate rule /etc/passwd",
                  "ocr delegate rule ../x", "ocr delegate rule .env", "ocr delegate preview --output x",
                  "ocr delegate rule src/[a].py"):
            self.assertEqual(guard(c), 2, c)

    def test_denied_symlink_out_of_project(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as d:
            link = Path(d) / "ln"
            try:
                link.symlink_to(os.path.realpath(sys.executable))
            except (OSError, NotImplementedError):
                self.skipTest("sem symlink")
            rel = os.path.relpath(link, ROOT).replace(os.sep, "/")
            self.assertEqual(guard("ocr delegate rule " + rel), 2)

    def test_denied_process_substitution_both_modes(self):
        for c in ("cat <(git push --force)", "echo >(cat)", "ocr delegate rule <(python3 evil.py)",
                  "cat <(gh pr merge 1)"):
            for strict in (True, False):
                self.assertEqual(guard(c, role="qa", strict=strict), 2, f"{strict}: {c}")

    def test_process_substitution_denied_even_quoted_or_escaped(self):
        # a remocao de trechos entre aspas era contornavel; agora o texto inteiro conta
        for c in ("echo '<(literal)'", 'echo "<(literal)"', "echo \\' <(git push --force); echo \\'",
                  "echo $'\\'' <(git push --force); echo $'\\''"):
            for strict in (True, False):
                self.assertEqual(guard(c, role="qa", strict=strict), 2, f"{strict}: {c}")

    def test_strict_cd_must_be_literal(self):
        for c in ("cd; ocr delegate rule .config/gh/hosts.yml", "cd ~; cat x", "cd $HOME; cat x", "cd -; cat x",
                  "cd src docs; cat x", "cd *; cat x", "cd -P; cat x", "cd -L; cat x", "cd --; cat x"):
            self.assertEqual(guard(c), 2, c)
        self.assertEqual(guard("cd src; cat x", role="qa"), 0)

    def test_ocr_never_together_with_cd_or_subshell(self):
        for c in ("cd src; ocr delegate rule a.py", "cd naoexiste; ocr delegate rule link/x",
                  "( cd src ); ocr delegate rule a.py", "pushd src; ocr delegate rule a.py",
                  "cd src && ocr delegate preview"):
            self.assertEqual(guard(c), 2, c)
        self.assertEqual(guard("ocr delegate rule a.py"), 0)

    def test_fake_heredoc_does_not_hide_real_lines(self):
        for c in ("echo '<<EOF'\ngit push --force origin main\nEOF", 'echo "<<EOF"\ngit push -f\nEOF',
                  "echo \\<<EOF\ngit push -f\nEOF"):
            for strict in (True, False):
                self.assertEqual(guard(c, role="pr-review", strict=strict), 2, f"{strict}: {c!r}")

    def test_heredoc_command_substitution_denied_but_quoted_delimiter_ok(self):
        for strict in (True, False):
            self.assertEqual(guard("cat <<EOF\n$(git push --force)\nEOF", role="pr-review", strict=strict), 2)
            self.assertEqual(guard("cat <<'EOF'\nliteral $(texto)\nEOF", role="pr-review", strict=strict), 0)

    def test_obfuscated_cd_with_ocr_denied(self):
        for c in ('c""d naoexiste; ocr delegate rule link/x', "c\\d src | true; ocr delegate rule link/x",
                  "'c'd src || ocr delegate rule a.py"):
            self.assertEqual(guard(c), 2, c)

    def test_file_readers_limited_to_work_roots(self):
        for c in ("grep -r oauth_token /root", "cat /etc/shadow", "cat ~/.config/gcloud/credentials.db",
                  "cat /proc/self/environ", "cat ../../../../../../../../../../../../etc/passwd", "ls /home", "find / -name x"):
            self.assertEqual(guard(c, role="qa"), 2, c)
        for c in ("cat README.md", "grep -rn foo src", "ls docs/specs", "cat /tmp/x.json", "jq .a /tmp/x.json"):
            self.assertEqual(guard(c, role="qa"), 0, c)

    def test_more_credential_paths_are_sensitive(self):
        for p in (".config/gh/hosts.yml", ".git/config", ".docker/config.json", ".kube/config", ".gnupg/x",
                  ".claude/.credentials.json"):
            self.assertEqual(guard("cat " + p, role="qa"), 2, p)

    def test_main_mode_denies_native(self):
        for c in ("ocr review", "ocr scan", "ocr config provider", "src/ocr review"):
            self.assertEqual(guard(c, strict=False), 2, c)
        self.assertEqual(guard("ocr delegate preview", strict=False), 0)


DIFF_FORGED = """diff --git a/src/a.py b/src/a.py
--- a/src/a.py
+++ b/src/a.py
@@ -1,1 +1,3 @@
 keep
+++ b/x
+real
"""
DIFF_QUOTED = """diff --git "a/x y.py" "b/x y.py"
--- "a/x y.py"
+++ "b/x y.py"
@@ -1 +1,2 @@
 a
+b
"""


class DiffParser(unittest.TestCase):
    def test_forged_header_inside_hunk_ignored(self):
        r = F.diff_new_ranges(DIFF_FORGED)
        self.assertEqual(set(r), {"src/a.py"})
        self.assertEqual(r["src/a.py"], [(1, 3)])

    def test_quoted_path(self):
        self.assertEqual(F.diff_new_ranges(DIFF_QUOTED), {"x y.py": [(1, 2)]})

    def test_deleted_and_binary_files_count_as_covered(self):
        d = ("diff --git a/gone.py b/gone.py\ndeleted file mode 100644\n--- a/gone.py\n+++ /dev/null\n"
             "@@ -1,2 +0,0 @@\n-a\n-b\n"
             "diff --git a/img.png b/img.png\nBinary files a/img.png and b/img.png differ\n")
        self.assertEqual(F.diff_new_ranges(d), {"gone.py": [], "img.png": []})

    def test_empty_or_unrecognized_diff_refused(self):
        rep = {"role": "pr-review", "files_reviewed": []}
        for d in ("", "   \n", "diff --git x y\n"):
            with self.assertRaises(F.FactoryError):
                F.check_review_against_diff(rep, d)

    def test_where_must_be_file_line_or_empty(self):
        ok = {"role": "pr-review", "files_reviewed": ["x y.py"], "findings": [{"where": "", "text": "geral"}]}
        F.check_review_against_diff(ok, DIFF_QUOTED)
        for w in ("x y.py", "x y.py L2", "x y.py:2 (nota)"):
            bad = {"role": "pr-review", "files_reviewed": ["x y.py"], "findings": [{"where": w, "text": "t"}]}
            with self.assertRaises(F.FactoryError, msg=w):
                F.check_review_against_diff(bad, DIFF_QUOTED)
        F.check_review_against_diff({"role": "pr-review", "files_reviewed": ["x y.py"],
                                     "findings": [{"where": "x y.py:2", "text": "t"}]}, DIFF_QUOTED)


class DeriveDiff(unittest.TestCase):
    def git(self, *a):
        subprocess.run(["git", "-C", str(self.repo), "-c", "user.email=a@b", "-c", "user.name=t", *a],
                       check=True, capture_output=True)

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        (self.repo / "a.py").write_text("x\n")
        self.git("add", ".")
        self.git("commit", "-q", "-m", "base")
        self.git("checkout", "-q", "-b", "factory/FF-001")
        (self.repo / "a.py").write_text("x\ny\n")
        self.git("commit", "-qam", "change")
        st = self.tmp / "state"
        st.mkdir()
        (st / "config.json").write_text(json.dumps({"review_diff_from_branch": True, "base_branch": "main"}))
        F.ROOT, F.LOCK, F.DISPATCH = st, st / ".lock", st / "dispatch.jsonl"
        F.CARDS, F.SPECS, F.REPORTS, F.TRAIL = st / "cards", st / "specs", st / "reports", st / "trail.jsonl"
        F.REPO = self.repo
        F.main(["open", "--title", "t", "--request", "r", "--criterion", "c"])

    def report(self, files):
        return {"role": "pr-review", "card": "FF-001", "files_reviewed": files,
                "checks": [{"check": "revisao", "status": "NOT_RUN", "kind": "read"}]}

    def test_diff_is_derived_from_branch(self):
        d, names = F.review_diff_for("FF-001")
        self.assertIn("a.py", d)
        self.assertEqual(names, {"a.py"})

    def test_base_branch_and_card_id_are_validated(self):
        for bad in ("--output=/tmp/x", "-x", "a..b", "", "a b"):
            (F.ROOT / "config.json").write_text(json.dumps({"review_diff_from_branch": True, "base_branch": bad}))
            with self.assertRaises(F.FactoryError, msg=bad):
                F.review_diff_for("FF-001")
        (F.ROOT / "config.json").write_text(json.dumps({"review_diff_from_branch": True, "base_branch": "main"}))
        for bad in ("--foo", "FF-1", "factory/FF-001", "FF-001; x"):
            with self.assertRaises(F.FactoryError, msg=bad):
                F.review_diff_for(bad)

    def test_flag_off_keeps_pr_review_ingest_light(self):
        (F.ROOT / "config.json").write_text(json.dumps({"review_diff_from_branch": False}))
        F.ingest("FF-001", self.report(["a.py"]))  # sem diff e sem derivacao: segue como antes

    def test_caller_diff_is_ignored(self):
        forged = "diff --git a/zzz b/zzz\n+++ b/zzz\n@@ -0,0 +1 @@\n+z\n"
        with self.assertRaises(F.FactoryError):  # cobre zzz (forjado) mas nao a.py (real)
            F.ingest("FF-001", self.report(["zzz"]), diff=forged)
        F.ingest("FF-001", self.report(["a.py"]), diff="")  # diff do chamador vazio e irrelevante

    def test_missing_branch_refused(self):
        self.git("checkout", "-q", "main")
        self.git("branch", "-D", "factory/FF-001")
        with self.assertRaises(F.FactoryError):
            F.ingest("FF-001", self.report(["a.py"]))


SENS = """diff --git a/docs/specs/review-rules.json b/docs/specs/review-rules.json
--- a/docs/specs/review-rules.json
+++ b/docs/specs/review-rules.json
@@ -1,1 +1,2 @@
 a
+b
"""


class ParserRobustness(unittest.TestCase):
    def test_unicode_line_separators_do_not_desync_hunks(self):
        for sep in ("\u2028", "\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x85", "\r"):
            d = ("diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1,1 +1,2 @@\n keep\n"
                 f"+x{sep}@@ -1,1 +1,999 @@\n"
                 "diff --git a/b.py b/b.py\n--- a/b.py\n+++ b/b.py\n@@ -1,1 +1,2 @@\n k\n+y\n")
            self.assertEqual(set(F.diff_new_ranges(d)), {"a.py", "b.py"}, repr(sep))

    def test_names_cross_check_refuses_divergence(self):
        rep = {"role": "pr-review", "files_reviewed": ["a.py", "b.py"]}
        d = DIFF_FORGED.replace("src/a.py", "a.py")
        with self.assertRaises(F.FactoryError):
            F.check_review_against_diff(rep, d, names={"a.py", "b.py"})
        F.check_review_against_diff({"role": "pr-review", "files_reviewed": ["a.py"]}, d, names={"a.py"})

    def test_sensitive_file_without_hunk_accepts_finding_without_line(self):
        gone = ("diff --git a/tools/review_rules.py b/tools/review_rules.py\ndeleted file mode 100644\n"
                "--- a/tools/review_rules.py\n+++ /dev/null\n@@ -1,2 +0,0 @@\n-a\n-b\n")
        rep = {"role": "pr-review", "files_reviewed": ["tools/review_rules.py"],
               "findings": [{"severity": "medium", "where": "tools/review_rules.py", "text": "o PR apaga as regras"}]}
        F.check_review_against_diff(rep, gone)
        with self.assertRaises(F.FactoryError):
            F.check_review_against_diff({**rep, "findings": []}, gone)

    def test_review_rules_touch_requires_medium_finding(self):
        rep = {"role": "pr-review", "files_reviewed": ["docs/specs/review-rules.json"]}
        with self.assertRaises(F.FactoryError):
            F.check_review_against_diff(rep, SENS)
        low = {**rep, "findings": [{"severity": "low", "where": "docs/specs/review-rules.json:2", "text": "x"}]}
        with self.assertRaises(F.FactoryError):
            F.check_review_against_diff(low, SENS)
        ok = {**rep, "findings": [{"severity": "medium", "where": "docs/specs/review-rules.json:2",
                                   "text": "o PR altera as proprias regras de revisao"}]}
        F.check_review_against_diff(ok, SENS)


if __name__ == "__main__":
    unittest.main()
