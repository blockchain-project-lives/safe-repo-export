import os
import shutil
import subprocess
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from safe_repo_export import audit_refs
from safe_repo_export.audit_refs import check_ancestry, git_env, resolve_endpoints, source_root
from safe_repo_export.exporter import ExportError


@unittest.skipUnless(shutil.which("git"), "Git is required")
class AuditRefTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.repo = self.root / "audit source"
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main", "--object-format=sha1")
        self.git("commit", "-q", "--allow-empty", "-m", "first")
        self.base = self.git("rev-parse", "HEAD")
        self.git("checkout", "-q", "-b", "feature/task")
        self.git("commit", "-q", "--allow-empty", "-m", "second")
        self.head = self.git("rev-parse", "HEAD")
        self.git("update-ref", "refs/remotes/origin/main", self.base)

    def git(self, *args, data=None):
        return subprocess.check_output([
            "git", "-C", str(self.repo), "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args,
        ], env=git_env(), input=data, stderr=subprocess.PIPE).decode().strip()

    def test_commit_and_branch_combinations(self):
        for first, last in (
            (self.base, self.head.upper()), ("main", "feature/task"),
            (self.base[:9], "HEAD"), ("origin/main", self.head[:9]),
            ("refs/remotes/origin/main", "refs/heads/feature/task"),
        ):
            with self.subTest(base=first, head=last):
                base, head, fmt = resolve_endpoints(self.repo, first, last)
                self.assertEqual(fmt, "sha1")
                self.assertEqual((base.commit, head.commit), (self.base, self.head))
                self.assertEqual((base.input, head.input), (first, last))
                self.assertIsNotNone(datetime.fromisoformat(base.resolved_at).tzinfo)
        check_ancestry(self.repo, self.base, self.head)
        check_ancestry(self.repo, self.base, self.base)

    def test_pin_once_before_a_branch_moves(self):
        original = audit_refs.git

        def moving(repo, *args, **kwargs):
            output = original(repo, *args, **kwargs)
            if args[0] == "for-each-ref":
                self.git("update-ref", "refs/heads/main", self.head)
            return output

        with patch.object(audit_refs, "git", side_effect=moving):
            base, head, _ = resolve_endpoints(self.repo, "main", "main")
        self.assertEqual(self.git("rev-parse", "main"), self.head)
        self.assertIs(base, head)
        self.assertEqual(base.commit, self.base)

    def test_reject_revision_language_tags_and_remote_fallback(self):
        self.git("tag", "v1", self.base)
        self.git("update-ref", "refs/remotes/origin/onlyremote", self.head)
        for value in ("", "--help", "@", "HEAD~1", "HEAD^", "main..HEAD", "main...HEAD", "HEAD@{1}",
                      "main@{yesterday}", "HEAD^{commit}", "HEAD:", "v1", "refs/tags/v1",
                      "missing", "onlyremote", "refs/heads/onlyremote", "refs/remotes/unseen/main"):
            with self.subTest(value=value), self.assertRaises(ExportError):
                resolve_endpoints(self.repo, value, "HEAD")

    def test_ambiguous_refs_and_abbreviations(self):
        self.git("tag", "main", self.base)
        self.git("branch", "origin/main", self.head)
        self.git("branch", self.base[:8], self.head)
        self.git("update-ref", "ORIG_HEAD", self.head)
        self.git("update-ref", "refs/heads/ORIG_HEAD", self.head)
        # Two real SHA-1 blobs with the same four-hex abbreviation.
        ids = [self.git("hash-object", "-w", "--stdin", data=data) for data in (b"142", b"784")]
        self.assertEqual(ids[0][:4], ids[1][:4])
        for value in ("main", "origin/main", self.base[:8], "ORIG_HEAD", ids[0][:4]):
            with self.subTest(value=value), self.assertRaisesRegex(ExportError, "ambiguous"):
                resolve_endpoints(self.repo, value, "HEAD")
        base, head, _ = resolve_endpoints(self.repo, "refs/heads/main", f"refs/heads/{self.base[:8]}")
        self.assertEqual((base.commit, head.commit), (self.base, self.head))

    def test_noncommit_and_missing_objects(self):
        self.git("tag", "-a", "-m", "fixture", "v1")
        blob = self.git("hash-object", "-w", "--stdin", data=b"fixture")
        self.git("update-ref", "refs/remotes/origin/broken", blob)
        for value in (blob, blob[:9], self.git("rev-parse", "v1"), self.git("rev-parse", "HEAD^{tree}"),
                      "origin/broken"):
            with self.subTest(value=value), self.assertRaisesRegex(ExportError, "not a commit"):
                resolve_endpoints(self.repo, value, "HEAD")
        with self.assertRaisesRegex(ExportError, "missing"):
            resolve_endpoints(self.repo, "0" * 40, "HEAD")

    def test_ancestry_shallow_boundary_and_replacement_refs(self):
        with self.assertRaisesRegex(ExportError, "not an ancestor"):
            check_ancestry(self.repo, self.head, self.base)
        tree = self.git("rev-parse", "HEAD^{tree}")
        side = self.git("commit-tree", tree, "-m", "side")
        merge = self.git("commit-tree", tree, "-p", side, "-p", self.head, "-m", "merge")
        check_ancestry(self.repo, self.base, merge)
        self.git("replace", self.head, self.base)
        check_ancestry(self.repo, self.base, self.head)
        (self.repo / ".git/shallow").write_bytes((self.head + "\n").encode())
        with self.assertRaisesRegex(ExportError, "shallow"):
            check_ancestry(self.repo, self.base, self.head)

    def test_missing_intermediate_commit_is_not_hidden_by_commit_graph(self):
        self.git("commit", "-q", "--allow-empty", "-m", "third")
        third = self.git("rev-parse", "HEAD")
        self.git("commit-graph", "write", "--reachable")
        missing = self.repo / ".git/objects" / self.head[:2] / self.head[2:]
        missing.chmod(0o600)  # Git stores loose objects read-only, including on Windows.
        missing.unlink()
        with self.assertRaisesRegex(ExportError, "missing"):
            check_ancestry(self.repo, self.base, third)

    def test_promisor_remote_does_not_fill_missing_objects(self):
        source = self.repo
        self.repo = self.root / "origin"
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main", "--object-format=sha1")
        self.git("commit", "-q", "--allow-empty", "-m", "remote only")
        remote_commit = self.git("rev-parse", "HEAD")
        self.repo = source
        self.git("remote", "add", "origin", (self.root / "origin").as_uri())
        self.git("config", "remote.origin.promisor", "true")
        before = self.git("count-objects", "-v")
        with self.assertRaisesRegex(ExportError, "missing"):
            resolve_endpoints(source, remote_commit, "HEAD")
        self.assertEqual(self.git("count-objects", "-v"), before)

    def test_source_discovery_and_ambient_git_overrides(self):
        child = self.repo / "sub"
        child.mkdir()
        with patch.dict(os.environ, GIT_DIR=str(self.root), GIT_WORK_TREE=str(child), GIT_ALLOW_PROTOCOL="file",
                        GIT_NO_LAZY_FETCH="0", GIT_AUTHOR_NAME="Original", GIT_ALTERNATE_OBJECT_DIRECTORIES="bad"):
            env = git_env()
            self.assertEqual(source_root(child), self.repo.resolve())
            self.assertEqual(resolve_endpoints(self.repo, "main", "HEAD")[1].commit, self.head)
            self.assertEqual(env["GIT_ALLOW_PROTOCOL"], "")
            self.assertEqual(env["GIT_NO_LAZY_FETCH"], "1")
            self.assertNotIn("GIT_AUTHOR_NAME", env)
            self.assertNotIn("GIT_ALTERNATE_OBJECT_DIRECTORIES", env)

    def test_sha256_uses_repository_id_length(self):
        self.repo = self.root / "sha256"
        self.repo.mkdir()
        try:
            self.git("init", "-q", "-b", "main", "--object-format=sha256")
        except subprocess.CalledProcessError:
            self.skipTest("Git does not support SHA-256 repositories")
        self.git("commit", "-q", "--allow-empty", "-m", "snapshot")
        oid = self.git("rev-parse", "HEAD")
        base, head, fmt = resolve_endpoints(self.repo, oid[:40], oid)
        self.assertEqual(fmt, "sha256")
        self.assertEqual((base.commit, head.commit), (oid, oid))
        self.assertEqual((base.kind, head.kind), ("abbreviated_commit", "commit"))
