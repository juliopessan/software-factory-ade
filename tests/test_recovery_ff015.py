"""FF-015: git minimo, caminho do worktree nos comandos sugeridos, commit verificado ausente, saidas que nao
descartam trabalho e PR so do repositorio do origin. Git real em repositorio temporario."""
import contextlib
import importlib.util
import io
import os
import shlex
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "factory"))
sys.path.insert(0, str(ROOT / "tests"))
import doctor as D  # noqa: E402
import factory as F  # noqa: E402
import openwiki_driver  # noqa: E402
from test_factory_ff009 import PR, RUN, Review  # noqa: E402
from test_factory_unblock import Blocked  # noqa: E402
from test_merged_content_ff014 import Scenario  # noqa: E402

OTHER = "https://github.com/outro/r/pull/9"
MARK = "<pasta do worktree>"
SECRET = "abc12345"


def done(*args, rc=0, out=b""):
    return subprocess.CompletedProcess(args, rc, out, b"")


class TestMinimumGit(unittest.TestCase):
    VERSIONS = (("git version 2.30.1", (2, 30)), ("git version 2.37.9", (2, 37)), ("git version 2.38.0", (2, 38)),
                ("git version 2.54.0 (Apple Git-157)", (2, 54)), ("git version 2.45.1.windows.1", (2, 45)),
                ("git version 3.0.0", (3, 0)), ("FileNotFoundError", None), ("", None))

    def test_version_table(self):
        for text, version in self.VERSIONS:
            with self.subTest(text=text):
                self.assertEqual(F.parse_git_version(text), version)

    def old(self, version, fail=("worktree",)):
        def fake(*args, **kwargs):
            if args[0] == "--version":
                return done(*args, out=version)
            return done(*args, rc=129 if args[0] in fail else 0)

        return mock.patch.object(F, "_git", fake)

    def test_worktree_refusals_cite_the_version(self):
        for call in (F.card_worktree, F.off_branch_worktree):
            for version, part in ((b"git version 2.30.0", "2.38 ou mais novo (aqui: 2.30)"),
                                  (b"???", "2.38 ou mais novo (versao ilegivel)")):
                with self.subTest(call=call.__name__, version=version), self.old(version):
                    with self.assertRaisesRegex(F.FactoryError, "git falhou") as ctx:
                        call("FF-900")
                    self.assertIn(part, str(ctx.exception))
            with self.subTest(call=call.__name__, recent=True), self.old(b"git version 2.45.0"):
                with self.assertRaises(F.FactoryError) as ctx:
                    call("FF-900")
                self.assertEqual(str(ctx.exception), "git falhou")

    def test_version_of_a_git_that_does_not_run(self):
        with mock.patch.object(F, "_git", side_effect=F.FactoryError("git falhou (OSError)")):
            self.assertIn("versao ilegivel", F.git_hint())

    def test_readme_asks_for_the_minimum(self):
        lines = (ROOT / "README.md").read_text(encoding="utf-8").splitlines()
        line = next(x for x in lines if x.startswith("| Git |"))
        self.assertIn("{}.{}+".format(*F.MIN_GIT), line)

    def test_doctor_requires_the_minimum(self):
        for text, version in self.VERSIONS:
            with self.subTest(text=text), mock.patch.object(D.shutil, "which", return_value="/usr/bin/git"), \
                    mock.patch.object(D, "_run", return_value=(0, [text])):
                c = D.git_check()
                ok = version is not None and version >= (2, 38)
                self.assertEqual((c["name"], c["ok"], c["required"], c["detail"]), ("git", ok, True, text))
                self.assertEqual("2.38" in c["fix"], not ok)
        with mock.patch.object(D.shutil, "which", return_value=None), \
                mock.patch.object(D, "_run", return_value=(1, ["FileNotFoundError"])):
            self.assertFalse(D.git_check()["ok"])
        self.assertIn(D.git_check(), D.collect()["checks"])

    @unittest.skipIf(os.name == "nt", "o git falso e um script de shell no PATH")
    def test_wt_sh_refuses_an_old_git_without_creating_anything(self):
        import tempfile
        for body in ('echo "--path-format=absolute"\necho .git\n', "exit 129\n"):
            with self.subTest(body=body), tempfile.TemporaryDirectory() as tmp:
                repo, bin_dir = Path(tmp, "repo"), Path(tmp, "bin")
                (repo / "factory").mkdir(parents=True)
                bin_dir.mkdir()
                shutil.copy(ROOT / "factory" / "wt.sh", repo / "factory" / "wt.sh")
                (bin_dir / "git").write_text(f"#!/bin/sh\n{body}", encoding="utf-8")
                (bin_dir / "git").chmod(0o755)
                env = dict(os.environ, PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
                r = subprocess.run(["bash", str(repo / "factory" / "wt.sh"), "add", "FF-900"], cwd=repo, env=env,
                                   capture_output=True, text=True, timeout=60)
                self.assertNotEqual(r.returncode, 0)
                self.assertIn("2.38", r.stderr)
                self.assertEqual(sorted(p.name for p in Path(tmp).iterdir()), ["bin", "repo"])


class Trees(Scenario):
    """Branch do card em `self.wt`; `refused()` devolve a recusa do worktree."""

    def refused(self, stage=None):
        with self.assertRaises(F.FactoryError) as ctx:
            F.require_clean_worktree(self.cid, stage)
        return str(ctx.exception)

    def extra(self, name=None):
        """Pasta extra com o id no nome, HEAD destacado na ponta da branch."""
        path = self.tmp / (name or f"copia de {self.cid}")
        self.git(self.repo, "worktree", "add", "-q", "--detach", str(path), self.branch_name)
        return path

    def own_commit(self, tree):
        return self.commit(tree, {"so_aqui.py": "so neste worktree\n"}, "so aqui")

    def assert_safe(self, message):
        self.assertNotIn(SECRET, message)
        self.assertNotIn("--force", message)
        self.assertEqual([c for c in message if not c.isprintable()], [])


class TestTreePath(Trees):
    def test_common_path_is_ready_to_copy(self):
        for path in ("/tmp/wt/FF-900", "/tmp/com espaco/FF-900", "C:/w t/FF-900"):
            with self.subTest(path=path):
                command = F.tree_command("git -C {} stash push -u", path)
                self.assertTrue(command.startswith("`") and command.endswith("`"), command)
                self.assertEqual(shlex.split(command.strip("`"))[2], path)

    def check_hidden_path(self, name):
        self.start()
        odd = self.tmp / name
        self.git(self.repo, "worktree", "move", str(self.wt), str(odd))
        (odd / "solto.py").write_bytes(b"pendente\n")
        messages = [self.refused(), self.refused("qa"), self.refused("blocked"), F.align_steps(self.cid, "1")]
        with mock.patch.object(F, "_git", self.failing("status")):
            messages.append(self.refused())
        error = openwiki_driver.DriverError(f"falhou em {odd}")
        with mock.patch.object(openwiki_driver, "git_status", side_effect=error):
            with self.assertRaises(F.FactoryError) as ctx:
                F.wiki_clean({"id": self.cid, "slices": []})
        messages.append(str(ctx.exception))
        (odd / "solto.py").unlink()
        self.git(odd, "switch", "-q", "--detach")
        messages.append(self.refused())
        for message in messages:
            with self.subTest(message=message):
                self.assert_safe(message)
        for message in (messages[2], messages[3], messages[-1]):
            self.assertIn(MARK, message)
            self.assertIn("`git worktree list`", message)
        # trocado o marcador pela pasta que o git mostra, o comando funciona
        command = next(p for p in messages[-1].split("`") if p.startswith("git -C"))
        parts = [str(odd) if p == MARK else p for p in shlex.split(command)]
        self.git(self.repo, *parts[1:])
        F.require_clean_worktree(self.cid)

    def failing(self, command):
        real = F._git

        def fake(*args, **kwargs):
            if command in args:
                return done(*args, rc=128)
            return real(*args, **kwargs)

        return fake

    def test_credential_in_the_folder_name(self):
        self.check_hidden_path(f"token={SECRET}")

    @unittest.skipIf(os.name == "nt", "Windows nao aceita quebra de linha em nome de pasta")
    def test_newline_and_control_character_in_the_folder_name(self):
        self.check_hidden_path("com\nquebra\x1b[2J")


class TestScopeGuardDeny(Trees):
    def deny(self):
        hooks = ROOT / ".claude" / "hooks"
        sys.path.insert(0, str(hooks))
        self.addCleanup(sys.path.remove, str(hooks))
        spec = importlib.util.spec_from_file_location("scope_guard_ff015", hooks / "scope_guard.py")
        guard = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(guard)
        inp = {"tool_name": "Write", "cwd": str(self.folder),
               "tool_input": {"file_path": str(self.tmp / f"token={SECRET}.txt")}}
        err = io.StringIO()
        with mock.patch.object(guard, "read_input", return_value=inp), contextlib.redirect_stderr(err), \
                self.assertRaises(SystemExit) as ctx:
            guard.main()
        self.assertEqual(ctx.exception.code, 2)
        self.assertNotIn(SECRET, err.getvalue())
        self.assertIn("fora do worktree do card", err.getvalue())
        return err.getvalue()

    def setUp(self):
        super().setUp()
        self.start()
        self.folder = self.tmp / f"senha={SECRET}"
        self.git(self.repo, "worktree", "move", str(self.wt), str(self.folder))

    def test_paths_go_out_without_the_secret(self):
        self.assertIn("[removido]", self.deny())

    def test_blocks_the_same_without_factory_or_pending_name(self):
        self.deny()  # carrega o _common antes: com o factory quebrado, so o import de dentro do deny falha
        for broken in (mock.patch.dict(sys.modules, {"factory": None}),
                       mock.patch.object(F, "pending_name", side_effect=ValueError("x"))):
            with broken:
                self.assertIn("destino recusado", self.deny())


class TestWorktreeExits(Trees):
    def test_extra_worktree_keeps_its_own_commits_before_removal(self):
        self.start()
        extra = self.extra()
        sha = self.own_commit(extra)
        (extra / "solto.py").write_bytes(b"sem commit\n")
        message = self.refused()
        self.assert_safe(message)
        self.assertNotIn("stash", message)  # o move leva o pendente junto
        self.assertLess(message.index(f"backup/{self.cid}-{sha[:12]}"), message.index("worktree move"))
        self.run_message(message)
        self.assertEqual(self.rev(f"backup/{self.cid}-{sha[:12]}"), sha)
        self.assertFalse(extra.exists())
        self.assertEqual((Path(f"{extra}-extra") / "solto.py").read_bytes(), b"sem commit\n")
        F.require_clean_worktree(self.cid)

    def test_nothing_of_its_own_asks_for_no_backup_or_stash(self):
        self.start()
        self.extra()
        message = self.refused()
        self.assertNotIn("backup/", message)
        self.assertNotIn("stash", message)

    def test_switch_keeps_the_commits_left_behind(self):
        self.start()
        self.git(self.repo, "worktree", "remove", str(self.wt))
        extra = self.extra()
        sha = self.own_commit(extra)
        (extra / "solto.py").write_bytes(b"sem commit\n")
        message = self.refused()
        self.assertLess(message.index("stash push -u"), message.index(" switch "))
        self.run_message(message)
        self.assertEqual(self.rev(f"backup/{self.cid}-{sha[:12]}"), sha)
        self.assertIn("so aqui", self.git(self.repo, "stash", "list"))
        F.require_clean_worktree(self.cid)
        self.assertEqual(Path(F.card_worktree(self.cid)).resolve(), extra.resolve())

    def test_locked_extra_worktree(self):
        self.start()
        extra = self.extra()
        self.git(self.repo, "worktree", "lock", str(extra))
        self.run_message(self.refused())
        self.assertFalse(extra.exists())

    def gone(self, locked=False):
        self.start()
        if locked:
            self.git(self.repo, "worktree", "lock", str(self.wt))
        shutil.rmtree(self.wt)
        extra = self.extra()
        message = self.refused()
        self.assertIn("`git worktree remove ", message)
        self.assertNotIn("prune", message)
        self.assertEqual("git worktree unlock" in message, locked)
        self.run_message(message)
        self.assertEqual(Path(F.card_worktree(self.cid)).resolve(), extra.resolve())
        F.require_clean_worktree(self.cid)

    def test_deleted_folder(self):
        self.gone()

    def test_deleted_locked_folder(self):
        self.gone(locked=True)

    def test_align_steps_with_a_deleted_folder(self):
        self.start()
        self.publish(extra={"d.py": "no PR\n"})
        shutil.rmtree(self.wt)
        message = F.align_steps(self.cid, "1")
        self.assertIn("`git worktree remove ", message)
        self.assertNotIn("prune", message)
        self.assertNotIn("switch", message)
        self.run_message(message)
        self.assertEqual(self.rev(self.branch_name), self.head)

    def test_deleted_folder_keeps_the_record_of_another_deleted_worktree(self):
        self.start()
        other = self.tmp / "outro"
        self.git(self.repo, "worktree", "add", "-q", "--detach", str(other), self.branch_name)
        sha = self.own_commit(other)
        shutil.rmtree(other)
        shutil.rmtree(self.wt)
        extra = self.extra()
        self.run_message(self.refused())
        self.assertEqual(self.git(extra, "symbolic-ref", "--short", "HEAD").strip(), self.branch_name)
        self.assertIn(f"HEAD {sha}", self.git(self.repo, "worktree", "list", "--porcelain"))

    def test_exact_divergence_fetches_the_merged_head_before_comparing(self):
        self.start()
        self.publish(extra={"d.py": "so no PR\n"})
        self.merge()
        self.assertFalse(F.has_commit(self.head))
        message = self.refusal(exact=True)
        commands = self.run_message(message)
        self.assertEqual(commands[0], "git fetch origin pull/1/head")
        self.assertTrue(commands[1].startswith("git diff "), commands)
        self.assertEqual(self.rev(self.branch_name), self.head)
        self.assertEqual(self.rev(f"backup/{self.cid}-{self.local[:12]}"), self.local)

    def test_wiki_clean_with_a_deleted_folder(self):
        self.start()
        shutil.rmtree(self.wt)
        with self.assertRaisesRegex(F.FactoryError, "foi apagada") as ctx:
            F.wiki_clean({"id": self.cid, "slices": []})
        self.run_message(str(ctx.exception))
        self.assertIsNone(F.card_worktree(self.cid))

    def test_rebase_in_progress_suggests_nothing_that_would_fail(self):
        self.start()
        self.move_main({"a.py": "conflito\n"})
        self.git(self.gh, "push", "-q", "origin", "main")
        self.git(self.wt, "fetch", "-q", "origin")
        self.assertNotEqual(self.run_git(self.wt, "rebase", "origin/main").returncode, 0)
        message = self.refused()
        self.assertIn("e repita", message)
        self.assertNotIn("stash", message)
        self.assertNotIn("backup/", message)


class TestVerifiedCommitMissing(Scenario, Blocked):
    def setUp(self):
        Blocked.setUp(self)
        Scenario.setUp(self)

    def test_gate_and_done_refuse_even_when_it_is_the_merged_head(self):
        cid = self.reviewed()
        for check in ("ci-pr", "cross-platform"):
            self.run_cli("evidence", cid, "--check", check, "--status", "PASS", "--kind", "ci", "--ref", RUN)
        self.assertEqual(self.run_cli("delivery", cid, "--kind", "pr", "--url", PR), 0)
        self.run_cli("gate", cid, "merge", "suspend")
        self.publish(extra={"d.py": "verificado em outro clone\n"})
        self.merge()
        self.git(self.repo, "worktree", "remove", str(self.wt))
        self.git(self.repo, "branch", "-q", "-D", self.branch_name)
        F.save(dict(F.load(cid), verified=self.head))  # o clone daqui nao tem esse commit
        before = self.stored(cid)
        message = self.err("gate", cid, "merge", "approve", "--by", "joana")
        self.assertIn("nao esta neste clone", message)
        self.assertEqual(self.stored(cid), before)

        # prova ja gravada (commit presente na aprovacao): o done tambem confere
        card = F.load(cid)
        card["gates"].update(merge="approved", release="approved")
        card["merge_proof"] = {"url": PR, "commit": self.head, "by": "joana", "merged_at": "2999-01-01T00:00:00Z"}
        F.save(card)
        before = self.stored(cid)
        self.assertIn("nao esta neste clone", self.err("move", cid, "done"))
        self.assertEqual(self.stored(cid), before)

        self.run_message(message.split("se o commit se perdeu")[0])
        self.assertEqual(self.run_cli("move", cid, "done"), 0)


class TestOnlyOriginPr(Review):
    def test_delivery_refuses_pr_of_another_repo(self):
        cid = self.in_review()
        for kind in ("pr", "draft-pr"):
            for url, part in ((OTHER, "repositorio do origin"), (PR + "/files", "nao e uma URL"),
                              ("https://dev.azure.com/o/p/_git/r/pullrequest/1", "nao e uma URL")):
                with self.subTest(kind=kind, url=url):
                    self.assertIn(part, self.err("delivery", cid, "--kind", kind, "--url", url))
        missing = F.FactoryError("remote origin ausente")
        with mock.patch.object(F, "origin_repo", side_effect=missing):
            self.assertIn("origin ausente", self.err("delivery", cid, "--kind", "draft-pr", "--url", PR))
            self.assertEqual(F.load(cid)["delivery"], [])
            self.assertEqual(self.run_cli("delivery", cid, "--kind", "issue", "--url", OTHER), 0)
        self.assertEqual(self.run_cli("delivery", cid, "--kind", "draft-pr", "--url", PR), 0)


class TestMissingBranchHint(Scenario):
    def message(self, *urls):
        card = {"id": "FF-901", "delivery": [{"kind": "pr", "url": u} for u in urls]}
        with self.assertRaises(F.FactoryError) as ctx:
            F.enter_qa(card)
        return str(ctx.exception)

    def test_only_a_pr_of_the_origin_is_suggested(self):
        self.assertNotIn("pull/", self.message(OTHER))
        self.assertIn("pull/1/head:factory/FF-901", self.message(PR, OTHER))

    def test_without_origin_the_refusal_stays_readable(self):
        self.patch("origin_repo", mock.Mock(side_effect=F.FactoryError("remote origin ausente")))
        message = self.message(PR)
        self.assertIn("sem a branch factory/FF-901", message)
        self.assertNotIn("pull/", message)
        self.assertNotIn("remote origin ausente", message)


if __name__ == "__main__":
    unittest.main()
