import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from safe_repo_export import audit_git
from safe_repo_export.audit_refs import git_env
from safe_repo_export.exporter import ExportError, git


@unittest.skipUnless(shutil.which("git"), "Git is required")
class AuditGitTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="audit git 中文 ")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.repo = self.root / "repo"
        self.base = self.root / "base"
        self.head = self.root / "head"
        self.base.mkdir()
        self.head.mkdir()

    def test_extract_raw_blobs_without_attributes_or_index(self):
        self.repo.mkdir()
        env = git_env()
        git(self.repo, "init", "-q", "--template=", env=env)
        git(self.repo, "config", "user.name", "Source User", env=env)
        git(self.repo, "config", "user.email", "source@example.invalid", env=env)
        files = {
            ".gitattributes": b"run export-ignore\nsource export-subst\n",
            "source": b"original $Format:%H$\r\n",
            "run": b"#!/bin/sh\n" + b"x" * (1024 * 1024 + 1),
            "empty": b"",
        }
        records = []
        for name, data in {**files, "link": b"../outside"}.items():
            oid = git(self.repo, "hash-object", "-w", "--stdin", env=env, input=data).strip()
            mode = {"link": "120000", "run": "100755"}.get(name, "100644")
            records.append(f"{mode} {oid.decode()}\t{name}\0".encode())
        records.append(b"160000 " + b"a" * len(oid) + b"\tsubmodule\0")
        git(self.repo, "update-index", "-z", "--index-info", env=env, input=b"".join(records))
        git(self.repo, "commit", "-q", "-m", "private source message", env=env)
        commit = git(self.repo, "rev-parse", "HEAD", env=env).decode().strip()
        index = self.repo / ".git/index"
        original_index = index.read_bytes()
        (self.repo / "source").write_bytes(b"dirty")
        with patch.dict(os.environ, GIT_DIR=str(self.head), GIT_INDEX_FILE=str(self.root / "fake")):
            raw = audit_git.extract(self.repo, commit, self.base)
        self.assertEqual(raw["submodule"][0], "160000")
        self.assertEqual(raw["link"][0], "120000")
        self.assertEqual(raw["run"][0], "100755")
        self.assertEqual({p.name: p.read_bytes() for p in self.base.iterdir()}, files)
        self.assertEqual(index.read_bytes(), original_index)
        oid = raw["source"][1]
        missing = self.repo / ".git/objects" / oid[:2] / oid[2:]
        missing.chmod(0o600)
        missing.unlink()
        with self.assertRaisesRegex(ExportError, "Git blob"):
            audit_git.extract(self.repo, commit, self.head)

    def test_reproducible_history_and_exact_trees_under_hostile_git_settings(self):
        common = {
            ".gitignore": b"*\n",
            ".gitattributes": b"* text eol=lf ident filter=trap diff=trap working-tree-encoding=UTF-16\n",
            "nested/ignored.txt": b"$Id$\r\nraw bytes\n",
            "mode": b"mode change\n",
        }
        base = {**common, "old": b"move", "delete": b"deleted", "edit": b"before"}
        head = {**common, "dir/new path": b"move", "add": b"", "edit": b"after"}
        for folder, content in [(self.base, base), (self.head, head)]:
            for name, data in content.items():
                (folder / name).parent.mkdir(exist_ok=True)
                (folder / name).write_bytes(data)
        (self.head / "mode").chmod(0o755)
        shutil.copytree(self.head, self.root / "second head")

        home = self.root / "home"
        hooks = home / "hooks"
        hooks.mkdir(parents=True)
        for name in ["pre-commit", "post-checkout", "reference-transaction"]:
            hook = hooks / name
            hook.write_bytes(b"#!/bin/sh\necho hook >> triggered\nexit 1\n")
            hook.chmod(0o755)
        config = home / ".gitconfig"
        config.write_text(
            '[core]\n autocrlf = true\n hooksPath = "' + hooks.as_posix() + '"\n'
            '[filter "trap"]\n clean = echo clean >> triggered && exit 1\n'
            ' smudge = echo smudge >> triggered && exit 1\n required = true\n'
            '[diff "trap"]\n command = echo diff >> triggered && exit 1\n', encoding="utf-8",
        )
        with patch.dict(os.environ, GIT_CONFIG_GLOBAL=str(config), GIT_TEMPLATE_DIR=str(home),
                        GIT_AUTHOR_NAME="Private Author", GIT_COMMITTER_EMAIL="private@example.invalid",
                        GIT_DIR=str(self.root / "outside"), GIT_INDEX_FILE=str(self.root / "fake"),
                        GIT_OBJECT_DIRECTORY=str(self.root / "other"), GIT_DEFAULT_HASH="sha256"):
            result = audit_git.build_repository(self.repo, self.base, self.head, set(), {"mode"})
        self.assertEqual(result, audit_git.build_repository(
            self.root / "another", self.base, self.root / "second head", set(), {"mode"}))
        first, second, fmt = result
        self.assertEqual(fmt, "sha1")
        self.assertFalse((self.root / "outside").exists())
        self.assertFalse((self.root / "other").exists())
        self.assertFalse((self.root / "fake").exists())
        self.assertFalse((self.repo / ".git/objects/info/alternates").exists())
        self.assertFalse((self.repo / ".git/hooks").exists())
        self.assertNotIn(str(self.root).encode(), (self.repo / ".git/config").read_bytes())

        # Test the exported repository as a reviewer with the same global config.
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(GIT_CONFIG_GLOBAL=str(config), GIT_CONFIG_NOSYSTEM="1")

        def review(*args):
            return subprocess.check_output(["git", "-C", str(self.repo), *args], env=env)

        self.assertEqual(review("rev-list", "--parents", "--all"), f"{second} {first}\n{first}\n".encode())
        self.assertEqual(review("symbolic-ref", "HEAD"), b"refs/heads/audit-head\n")
        self.assertEqual(review("remote"), b"")
        self.assertEqual(review("status", "--porcelain"), b"")
        self.assertIn(b"-before", review("diff", "audit-base", "audit-head"))
        for ref, expected in [("audit-base", base), ("audit-head", head)]:
            self.assertEqual(review("log", "-1", "--format=%an %ae %s", ref),
                             f"Sanitized Audit audit@example.invalid {ref}\n".encode())
            names = review("ls-tree", "-rz", "--name-only", ref).decode().strip("\0").split("\0")
            self.assertEqual(set(names), set(expected))
            for name in names:
                self.assertEqual(review("cat-file", "blob", f"{ref}:{name}"), expected[name])
            mode = b"100755" if ref == "audit-head" else b"100644"
            self.assertTrue(review("ls-tree", ref, "--", "mode").startswith(mode))
            review("checkout", "-q", ref)
            self.assertEqual((self.repo / "nested/ignored.txt").read_bytes(), common["nested/ignored.txt"])
        self.assertFalse((self.repo / "triggered").exists())

    def test_empty_snapshots_still_have_two_commits(self):
        first, second, _ = audit_git.build_repository(self.repo, self.base, self.head, set(), set())
        self.assertNotEqual(first, second)
        self.assertEqual(git(self.repo, "ls-tree", "-r", first, env=git_env()), b"")
        self.assertEqual(git(self.repo, "diff", first, second, env=git_env()), b"")

    def test_tree_verification_rejects_wrong_mode_with_same_file_count(self):
        (self.base / "example").write_bytes(b"body")

        def wrong_mode(repo, *args, **kwargs):
            data = git(repo, *args, **kwargs)
            return data.replace(b"100644", b"100755") if args[0] == "ls-tree" else data

        with patch.object(audit_git, "git", side_effect=wrong_mode), self.assertRaisesRegex(ExportError, "modes"):
            audit_git.build_repository(self.repo, self.base, self.head, set(), set())

    def test_unsafe_snapshot_paths_are_rejected_before_extraction(self):
        for name in ["../escape", "/absolute", "nested/.Git/config", "win\\path", "C:/escape", "line\nbreak"]:
            record = b"100644 blob " + b"0" * 40 + b"\t" + name.encode() + b"\0"
            with self.subTest(name=name), patch.object(audit_git, "git", return_value=record):
                with self.assertRaisesRegex(ExportError, "unsafe"):
                    audit_git.extract(self.repo, "deadbeef", self.base)
