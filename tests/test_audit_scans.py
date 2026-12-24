import argparse
import io
import json
import logging
import shutil
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from safe_repo_export import cli, exporter
from safe_repo_export.audit_refs import git_env


class AuditScanTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.output = self.root / "review"

    def test_missing_tool_and_advisory_vs_strict_errors(self):
        skip = self.root / "skip.list"
        skip.write_bytes(b"")
        (self.root / "gitleaks-ignore-state.json").write_bytes(b"{}")

        def scan(required=False, strict=False):
            args = argparse.Namespace(require_gitleaks=required, gitleaks_strict=strict)
            return exporter.run_gitleaks(args, self.root, self.root, {"skip_list": skip}, audit=True)

        with patch("shutil.which", return_value=None):
            self.assertIn("not installed", scan())
            for options in ({"required": True}, {"strict": True}):
                with self.assertRaisesRegex(exporter.ExportError, "not installed"):
                    scan(**options)

        for code, report, expected in (
            (None, b"", "scan error"), (2, b"", "scan error"),
            (0, b"invalid JSON", "report error"), (7, b"[]", "report error"),
        ):
            (self.root / "gitleaks.json").write_bytes(report)
            with self.subTest(code=code), patch("shutil.which", return_value="fake-gitleaks"), patch(
                "subprocess.run", return_value=subprocess.CompletedProcess([], code),
                side_effect=OSError("fixture") if code is None else None,
            ), redirect_stderr(io.StringIO()), self.assertLogs(exporter.LOG, level="WARNING"):
                self.assertIn(expected, scan())
                self.assertIn(expected, scan(required=True))
                with self.assertRaises(exporter.ExportError):
                    scan(strict=True)

    def audit_with_finding(self, filename, option):
        repo = self.root / "source"
        repo.mkdir()

        def git(*args):
            return exporter.git(repo, "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                                *args, env=git_env())

        git("init", "-q", "-b", "main")
        removed = repo / "secret-fixture.py"
        removed.write_bytes(b'api_key = "SYNTHETIC_VALUE"\n')
        git("add", ".")
        git("commit", "-qm", "base")
        git("checkout", "-qb", "feature")
        removed.unlink()
        (repo / "new.py").write_bytes(b"value = 1\n")
        git("add", "-A")
        git("commit", "-qm", "head")
        policies = repo / ".safe-repo-export"
        policies.mkdir()
        for option_name in ("skip_list", "gitleaks_ignore"):
            (policies / exporter.POLICIES[option_name]).write_bytes(b"path:requirements.md\n")

        scans = []
        run, which = subprocess.run, shutil.which

        def intercept(command, **kwargs):
            if command[0] != "fake-gitleaks":
                return run(command, **kwargs)
            self.assertEqual(command[1], "dir")
            self.assertIn("--redact=100", command)
            for channel in ("stdout", "stderr"):
                self.assertEqual(kwargs[channel], subprocess.DEVNULL)
            root = Path(command[2])
            scans.append({p.name: p.read_bytes() for p in root.iterdir() if p.is_file()})
            issues = []
            if (root / filename).is_file():
                issues.append({"RuleID": "PRIVATE_RULE", "Secret": "PRIVATE_MATCH",
                               "File": str(root / filename), "StartLine": 1})
            report = Path(command[command.index("--report-path") + 1])
            report.write_bytes(json.dumps(issues).encode())
            return subprocess.CompletedProcess(command, 7 if issues else 0)

        logs = io.StringIO()
        with (
            patch("shutil.which", side_effect=lambda name: "fake-gitleaks" if name == "gitleaks" else which(name)),
            patch("subprocess.run", side_effect=intercept), redirect_stderr(logs), redirect_stdout(logs),
            patch.object(logging.getLogger(), "handlers", [logging.StreamHandler(logs)]),
        ):
            code = cli.main(["audit", "--repo", str(repo), "--base", "main", "--head", "HEAD",
                             "--output", str(self.output), option])
        for sensitive in (str(self.root), removed.name, "SYNTHETIC_VALUE", "PRIVATE_RULE", "PRIVATE_MATCH"):
            self.assertNotIn(sensitive, logs.getvalue())
        if option == "--gitleaks-strict":
            self.assertEqual(code, 2, logs.getvalue())
            self.assertIn("findings blocked", logs.getvalue())
            self.assertFalse(self.output.exists())
        else:
            self.assertEqual(code, 0, logs.getvalue())
        return scans

    @unittest.skipUnless(shutil.which("git"), "Git is required")
    def test_required_tool_allows_findings_and_checks_final_documents(self):
        scans = self.audit_with_finding("secret-fixture.py", "--require-gitleaks")
        self.assertNotIn(b"SYNTHETIC_VALUE", scans[0]["secret-fixture.py"])
        self.assertEqual(set(scans[1]), {"new.py"})
        documents = {p.name: p.read_bytes() for p in self.output.iterdir() if p.is_file()}
        self.assertEqual(set(documents), {"requirements.md", "review-context.json", "coverage.md",
                                         "coverage.json", "review-prompt.md", "EXPORT-REPORT.md"})
        self.assertEqual(scans[-1], documents)
        self.assertRegex(documents["EXPORT-REPORT.md"], rb"Base\s+warnings")
        self.assertRegex(documents["EXPORT-REPORT.md"], rb"Head\s+passed")
        for content in documents.values():
            self.assertNotIn(b"PRIVATE_", content)
            self.assertNotIn(b"secret-fixture.py", content)

    @unittest.skipUnless(shutil.which("git"), "Git is required")
    def test_strict_scan_blocks_deleted_file_in_base(self):
        scans = self.audit_with_finding("secret-fixture.py", "--gitleaks-strict")
        self.assertIn("secret-fixture.py", scans[0])

    @unittest.skipUnless(shutil.which("git"), "Git is required")
    def test_document_findings_survive_source_skip_and_ignore_rules(self):
        scans = self.audit_with_finding("requirements.md", "--gitleaks-strict")
        self.assertIn("requirements.md", scans[-1])
