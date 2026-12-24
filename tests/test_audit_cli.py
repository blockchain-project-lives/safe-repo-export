import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch

from safe_repo_export import cli
from safe_repo_export.audit_refs import check_ancestry, git_env


@unittest.skipUnless(shutil.which("git"), "Git is required")
class AuditCliTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="audit CLI ")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.repo = self.root / "source"
        self.output = self.root / "review"
        self.source = self.repo / "src/app.py"
        self.source.parent.mkdir(parents=True)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Test Author")
        self.git("config", "user.email", "test@example.invalid")
        self.base = self.commit(1)
        self.git("checkout", "-qb", "feature/task")
        self.head = self.commit(2)
        self.git("update-ref", "refs/remotes/origin/task", self.head)
        scanner = patch("safe_repo_export.exporter.run_gitleaks", return_value="not installed (built-in scan passed)")
        scanner.start()
        self.addCleanup(scanner.stop)

    def git(self, *args, repo=None):
        command = ["git", "-C", str(repo or self.repo), *args]
        return subprocess.check_output(command, env=git_env(), stderr=subprocess.PIPE).decode().strip()

    def commit(self, number):
        self.source.write_bytes(f"value = {number}\n".encode())
        self.git("add", "src/app.py")
        self.git("commit", "-qm", "fixture")
        return self.git("rev-parse", "HEAD")

    def export(self, base, head, output, *options, discover=False, error=None):
        args = ["audit", "--base", base, "--head", head, "--output", str(output), *options]
        if not discover:
            args.extend(["--repo", str(self.repo)])
        with redirect_stderr(io.StringIO()) as errors:
            result = cli.main(args)
        self.assertEqual(result, 2 if error else 0, errors.getvalue())
        if error:
            self.assertIn(error, errors.getvalue())
            return
        context = json.loads((output / "review-context.json").read_text(encoding="utf-8"))
        for side, commit, value in (("base", self.base, 1), ("head", self.head, 2)):
            self.assertEqual(context[side]["commit"], commit)
            content = self.git("show", f"audit-{side}:src/app.py", repo=output / "repo")
            self.assertEqual(content, f"value = {value}")

    def test_commit_branch_combinations_and_missing_requirements(self):
        for index, (base, head) in enumerate([
            (self.base, self.head), ("main", "feature/task"),
            (self.base[:12], "origin/task"), ("refs/heads/main", self.head),
        ]):
            with self.subTest(base=base, head=head), patch("subprocess.Popen", wraps=subprocess.Popen) as processes:
                output = self.root / f"review-{index}"
                self.export(base, head, output)
                for call in processes.call_args_list:
                    self.assertTrue({"fetch", "pull"}.isdisjoint(call.args[0]))
                requirements = (output / "requirements.md").read_text(encoding="utf-8")
                self.assertIn("未提供需求依据，无法确认需求符合性。", requirements)

    def test_branch_move_after_resolution(self):
        def advance(repo, base, head):
            self.commit(3)
            check_ancestry(repo, base, head)

        with patch("safe_repo_export.audit.check_ancestry", side_effect=advance) as ancestry:
            self.export("main", "feature/task", self.output)
        ancestry.assert_called_once_with(self.repo, self.base, self.head)
        self.assertNotEqual(self.git("rev-parse", "feature/task"), self.head)

    def test_discover_from_dirty_subdirectory_and_preserve_source(self):
        self.source.write_bytes(b"staged = True\n")
        self.git("add", "src/app.py")
        self.source.write_bytes(b"unstaged = True\n")
        (self.repo / "untracked.py").write_bytes(b"untracked = True\n")

        def snapshot():
            # Include index, config, refs and reflogs without refreshing the index.
            return {p: p.read_bytes() for p in self.repo.rglob("*") if p.is_file()}

        before = snapshot()
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(self.source.parent)
        self.export("main", "HEAD", self.output, discover=True)
        self.assertEqual(snapshot(), before)
        self.assertEqual(self.git("ls-files", repo=self.output / "repo"), "src/app.py")

    def test_reject_unsupported_options(self):
        for args in [("--archive", "zip"), ("--archive=none",), ("--worktree",), ("--policy-dir", ".")]:
            with self.subTest(args=args):
                self.export("main", "HEAD", self.output, *args,
                            error="--archive" if args[0].startswith("--archive") else "Unsupported")
                self.assertFalse(self.output.exists())

    def test_protect_source_and_salt(self):
        for output in (self.repo / "review", self.root):
            self.export("main", "HEAD", output, error="outside")
        for salt in (self.repo / "salt", self.output / "salt"):
            self.export("main", "HEAD", self.output, "--salt-file", str(salt), error="outside")
            self.assertFalse(salt.exists())
        self.assertFalse(self.output.exists())

    def test_case_aliases_cannot_write_into_source(self):
        alias = self.root / "SOURCE"
        if not alias.exists() or not alias.samefile(self.repo):
            self.skipTest("Case-sensitive volume")
        self.export("main", "HEAD", alias / "review", error="outside")
        self.export("main", "HEAD", self.output, "--salt-file", str(alias / "salt"), error="outside")
        self.assertFalse((self.repo / "review").exists())
        self.assertFalse((self.repo / "salt").exists())

    @unittest.skipIf(os.name == "nt", "Symlink privileges may be unavailable")
    def test_resolve_symlink_parents_before_path_checks(self):
        alias = self.root / "alias"
        alias.symlink_to(self.repo, target_is_directory=True)
        self.export("main", "HEAD", alias / "review", error="outside")
        self.export("main", "HEAD", self.output, "--salt-file", str(alias / "salt"), error="outside")
        self.assertFalse((self.repo / "review").exists())
        self.assertFalse((self.repo / "salt").exists())
