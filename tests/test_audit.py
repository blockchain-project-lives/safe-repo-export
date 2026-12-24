import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch

from safe_repo_export import audit, cli, engine, exporter
from safe_repo_export.audit_refs import git_env
from safe_repo_export.exporter import ExportError

RULE = """replacements:
  - file: src/Fee.java
    class: Fee
    method: fee
    parameter-types: []
    body-file: stubs/fee.txt
"""
POLICY = ".safe-repo-export/"
FAKE_TOKEN = "ghp_" + "F9ctUrE" * 5


@unittest.skipUnless(shutil.which("git"), "Git is required")
class AuditTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="audit integration ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.repo = self.root / "source"
        self.output = self.root / "review"
        self.salt = self.root / "review.pseudonym-salt"
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Confidential Author")
        self.git("config", "user.email", "author@example.invalid")
        scanner = patch.object(exporter, "run_gitleaks", return_value="not installed (built-in scan passed)")
        self.scan = scanner.start()
        self.addCleanup(scanner.stop)

    def git(self, *args, exported=False, data=None):
        repo = self.output / "repo" if exported else self.repo
        return exporter.git(repo, *args, env=git_env(), input=data)

    def write(self, name, data):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data.encode() if isinstance(data, str) else data)

    def commit(self):
        self.git("add", "-f", "-A")
        self.git("commit", "-qm", "confidential original message", "--allow-empty")
        return self.git("rev-parse", "HEAD").decode().strip()

    def export(self, base, *options, head="HEAD"):
        args = cli.build_audit_parser().parse_args([
            "--repo", str(self.repo), "--base", base, "--head", head, "--output", str(self.output), *options,
        ])
        audit.audit(args)
        return json.loads((self.output / "coverage.json").read_bytes())

    def context(self):
        return json.loads((self.output / "review-context.json").read_bytes())

    def assert_cleaned(self):
        self.assertFalse(any(p.is_dir() for p in self.root.glob(".safe-repo-export.*")))

    def test_freezes_worktree_lists_templates_and_salt_for_both_snapshots(self):
        include = POLICY + exporter.POLICIES["include_list"]
        config, stub = POLICY + "replacements.yaml", POLICY + "stubs/fee.txt"
        self.write(include, "old/**\n")
        self.write(config, "historical invalid config")
        self.write(stub, "PRIVATE_TEMPLATE")
        self.write("src/Fee.java", "class Fee { int fee() { return hiddenBefore(); } }\n")
        self.write("only-base.py", 'password = "synthetic-deleted"\n')
        self.write("data.yaml", "account_id: fixture-id\npassword: synthetic-a\nn: 1\n")
        self.write(POLICY + "EXPORT-REPORT.md", "real tracked file\n")
        base = self.commit()
        self.write(include, "new/**\n")
        self.write("src/Fee.java", "class Fee { int fee() { return hiddenAfter(); } }\n")
        self.write("data.yaml", "account_id: fixture-id\npassword: synthetic-b\nn: 2\n")
        (self.repo / "only-base.py").unlink()
        self.write(POLICY + "EXPORT-REPORT.md", "tracked change\n")
        self.commit()
        self.write(include, "**\n")
        self.write(config, RULE)
        self.write(stub, "return 42;\n")
        self.write(POLICY + exporter.POLICIES["gitleaks_ignore"], "path:fixture/**\n")
        original = engine.command_sanitize
        salts = []

        def during_run(args):
            self.assertEqual(args.include.read_bytes(), b"**\n")
            self.assertEqual(args.gitleaks_ignore.read_bytes(), b"path:fixture/**\n")
            salts.append(args.salt_bytes)
            self.write(include, "")
            self.write(stub, "bad(")
            self.write(config, "bad yaml")
            self.write(POLICY + exporter.POLICIES["gitleaks_ignore"], "regex:(\n")
            return original(args)

        with patch.object(engine, "command_generate_salt", wraps=engine.command_generate_salt) as generate, \
                patch.object(engine, "command_sanitize", side_effect=during_run):
            report = self.export(base)
        generate.assert_called_once()
        self.assertEqual(salts, [bytes.fromhex(self.salt.read_text())] * 2)
        context = self.context()
        self.assertEqual(context["policies"]["source"], "source_worktree")
        self.assertNotIn(Path(include).name, context["policies"]["defaults"])
        self.assertEqual(context["policies"]["replacement_count"], 1)
        changes = {item["path"]: item for item in report["changes"]}
        self.assertEqual(changes[include]["visibility"], "visible")
        self.assertEqual(changes[POLICY + "EXPORT-REPORT.md"]["visibility"], "visible")
        self.assertEqual(changes["src/Fee.java"]["visibility"], "masked")
        self.assertIn("method_body_replaced", changes["src/Fee.java"]["reasons"])
        self.assertEqual(changes["data.yaml"]["visibility"], "partial")
        self.assertEqual(changes["only-base.py"]["visibility"], "partial")
        self.assertIn(b"REDACTED_SECRET", self.git("show", "audit-base:only-base.py", exported=True))
        tokens = []
        for branch in ("audit-base", "audit-head"):
            self.assertIn(b"return 42;", self.git("show", f"{branch}:src/Fee.java", exported=True))
            tokens.append(self.git("show", f"{branch}:data.yaml", exported=True).splitlines()[0])
        self.assertEqual(tokens[0], tokens[1])
        self.assertIn(b"REDACTED_IDENTIFIER", tokens[0])
        objects = self.git("cat-file", "--batch-all-objects", "--batch", exported=True)
        for value in (b"hiddenBefore", b"hiddenAfter", b"synthetic-", b"PRIVATE_TEMPLATE",
                      b"fixture-id", b"Confidential Author", b"confidential original message",
                      base.encode(), self.salt.read_bytes().strip()):
            self.assertNotIn(value, objects)
        self.assert_cleaned()

    def test_distinguishes_empty_diff_outcomes_and_reproducibility(self):
        self.write("settings.toml", 'password="synthetic-one"\n')
        first = self.commit()
        second = self.commit()
        self.write("settings.toml", 'password="synthetic-two"\n')
        third = self.commit()
        for head, outcome in [(first, "same_commit"), (second, "same_tree"), (third, "masked_changes")]:
            result = self.export(first, "--replace", head=head)
            self.assertEqual(result["outcome"], outcome)
            self.assertEqual(result["original_tree_changed"], head == third)
            self.assertFalse(result["sanitized_tree_changed"])
            self.assertEqual(self.git("diff", "audit-base", "audit-head", exported=True), b"")
            self.assertEqual(self.git("rev-list", "--count", "--all", exported=True).strip(), b"2")
        self.assertEqual(result["changes"][0]["visibility"], "masked")
        previous = self.context()
        self.export(first, head=third)
        self.assertEqual(previous, self.context())
        self.output = self.root / "second review"
        self.export(first, "--salt-file", str(self.salt), head=third)
        for side in ("base", "head"):
            self.assertEqual(self.context()[side]["synthetic_commit"], previous[side]["synthetic_commit"])

    def test_unsupported_filtered_and_partially_hidden_paths(self):
        base = self.commit()
        self.write(".env", "filtered")
        self.write("binary.py", b"ignored\0value")
        self.write("old.txt", b"\xff\xfe")
        self.write("lfs", "version https://git-lfs.github.com/spec/v1\noid sha256:" + "a" * 64 + "\nsize 123\n")
        self.write("file.sql", "SELECT 1;\nINSERT INTO t VALUES (1);\n")
        self.write("src/main/resources/mybatis/one.xml", "<mapper/>\n")
        self.git("add", "-f", "-A")
        blob = self.git("hash-object", "-w", "--stdin", data=b"../outside").decode().strip()
        self.git("update-index", "--add", "--cacheinfo", f"120000,{blob},link")
        self.git("update-index", "--add", "--cacheinfo", f"160000,{base},submodule")
        self.git("commit", "-qm", "links")
        report = self.export(base)
        changes = {item["path"]: item for item in report["changes"]}
        for path, reason in [("link", "symlink"), ("submodule", "submodule"), ("lfs", "lfs_pointer"),
                             ("binary.py", "binary"), ("old.txt", "non_utf8")]:
            self.assertEqual(changes[path]["visibility"], "unsupported")
            self.assertIn(reason, changes[path]["reasons"])
        self.assertEqual(changes[".env"]["visibility"], "filtered")
        self.assertEqual(changes["file.sql"]["visibility"], "partial")
        self.assertEqual(report["exempt_paths"], ["src/main/resources/mybatis/one.xml"])
        self.assertNotIn(blob, json.dumps(report))
        self.assertNotIn(base, json.dumps(report))

    def test_private_paths_requirements_and_documents(self):
        base = self.commit()
        filename = f"folder/{FAKE_TOKEN}.py"
        self.write(filename, "x = 1\n")
        self.commit()
        branch = f"feature/{FAKE_TOKEN}"
        self.git("branch", branch)
        task = self.root / "task.md"
        task.write_bytes((f"# Task\r\nKeep amount <= 100.\r\npassword: sample-value\r\n"
                          f"Example: Authorization: Bearer synthetic-auth\r\n{self.repo}\r\n{FAKE_TOKEN}\r\n"
                          'apiKey="quoted example" and keep precision.\r\n').encode())
        report = self.export(base, "--requirements", str(task), head=branch)
        self.assertTrue(self.context()["requirements_provided"])
        self.assertEqual(self.context()["head"]["input"], "REDACTED_REF")
        self.assertIn("path_redacted", report["changes"][0]["reasons"])
        self.assertTrue((self.output / "repo" / report["changes"][0]["path"]).is_file())
        self.assertEqual({p.name for p in self.output.iterdir()}, {
            "repo", "review-context.json", "coverage.json", "coverage.md", "requirements.md",
            "review-prompt.md", "EXPORT-REPORT.md",
        })
        documents = b"".join(p.read_bytes() for p in self.output.iterdir() if p.is_file())
        self.assertIn(b"Keep amount <= 100.\r\n", documents)
        self.assertIn(b"and keep precision.", documents)
        objects = self.git("cat-file", "--batch-all-objects", "--batch", exported=True)
        for secret in (FAKE_TOKEN, str(self.repo), "synthetic-auth", "sample-value", "quoted example",
                       self.salt.read_text().strip()):
            self.assertNotIn(secret.encode(), documents + objects)

    def test_builtin_scan_blocks_deleted_base_and_metadata_without_leaking_paths(self):
        name = f"{FAKE_TOKEN}.list"
        self.write(name, FAKE_TOKEN)
        base = self.commit()
        (self.repo / name).unlink()
        head = self.commit()
        with redirect_stderr(io.StringIO()) as output, self.assertRaisesRegex(ExportError, "Base"):
            self.export(base)
        self.assertNotIn(FAKE_TOKEN, output.getvalue())
        self.scan.assert_not_called()
        task = self.root / "task.md"
        task.write_bytes(b"-----BEGIN PRIVATE KEY-----\n")
        with self.assertRaisesRegex(ExportError, "documents"):
            self.export(head, "--requirements", str(task))
        self.assertFalse(self.output.exists())
        self.assertFalse(self.salt.exists())
        self.assert_cleaned()

    def test_invalid_rules_and_private_salt_never_reach_audit_git(self):
        value = "f1" * 32
        self.write("fixture.txt", value)
        base = self.commit()
        keys = POLICY + exporter.POLICIES["redact_keys"]
        self.write(keys, "[\n")
        with self.assertRaises(ExportError):
            self.export(base)
        self.assertFalse(self.salt.exists())
        self.write(keys, "password\n")
        self.write(POLICY + exporter.POLICIES["skip_list"], "path:fixture.txt\n")
        self.salt.write_text(value)
        self.salt.chmod(0o600)
        with patch.object(audit.audit_git, "build_repository") as build:
            with self.assertRaisesRegex(ExportError, "Private salt"):
                self.export(base)
            build.assert_not_called()
        self.assertFalse(self.output.exists())
        self.assertEqual(self.salt.read_text(), value)
        self.assert_cleaned()

    def test_inconsistent_advisory_scan_cannot_claim_success(self):
        base = self.commit()
        self.scan.side_effect = ["passed", "passed", "passed", "scan error", "passed"]
        self.export(base)
        self.assertIn("扫描结果不一致", (self.output / "EXPORT-REPORT.md").read_text(encoding="utf-8"))

    def test_incompatible_rule_and_publication_failure_preserve_previous_output(self):
        self.write("src/Fee.java", "class Fee { int fee() { return 1; } }")
        base = self.commit()
        self.export(base)
        before = exporter.tree_fingerprint(self.output, include_git=True)
        salt = self.salt.read_bytes()
        self.write("src/Fee.java", "class Fee { int renamed() { return 2; } }")
        self.commit()
        self.write(POLICY + "replacements.yaml", RULE)
        self.write(POLICY + "stubs/fee.txt", "return 42;")
        with self.assertRaisesRegex(ExportError, "match exactly"):
            self.export(base, "--replace")
        self.write(POLICY + exporter.POLICIES["skip_list"], "path:src/Fee.java\n")
        with self.assertRaisesRegex(ExportError, "exempt"):
            self.export(base, "--replace")
        self.write(POLICY + "replacements.yaml", "replacements: []")
        with self.assertRaisesRegex(ExportError, "--replace"):
            self.export(base)
        original = os.replace

        def fail_move(source, target):
            if Path(source).name == "candidate":
                raise OSError("private-error-data")
            original(source, target)

        with patch("os.replace", side_effect=fail_move), self.assertRaisesRegex(ExportError, "operation"):
            self.export(base, "--replace")
        self.assertEqual(exporter.tree_fingerprint(self.output, include_git=True), before)
        self.assertEqual(self.salt.read_bytes(), salt)
        self.assert_cleaned()
        self.export(base, "--replace")
        self.assertIn(b"renamed", (self.output / "repo/src/Fee.java").read_bytes())
