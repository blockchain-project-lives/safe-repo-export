import argparse
from collections import Counter
import json
from pathlib import Path
import re
import tempfile
import unittest

from safe_repo_export import engine


class SkipRulesTests(unittest.TestCase):
    def test_line_exemptions_keep_other_values_and_residual_scan_active(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            policy = root / "skip.list"
            policy.write_text('legacy/**\npath:explicit/**\nline: secret: label\n'
                              'regex:"secret": "label",\n'
                              'line:String privateKey = "fixture-label";\n')
            paths, lines, regexes = engine.read_skip_rules(policy)
            self.assertEqual(paths, ["legacy/**", "explicit/**"])
            fixtures = {
                "settings.yaml": 'secret: label\npassword: fixture-secret\n',
                "settings.json": '{\n  "secret": "label",\n  "password": "fixture-secret"\n}\n',
                "Example.java": 'String privateKey = "fixture-label";\nString password = "fixture-secret";\n',
            }
            pseudo = engine.Pseudonymizer(b"test", set())
            for name, original in fixtures.items():
                path = root / name
                path.write_text(original)
                engine.redact_file(path, [re.compile("password|secret")], pseudo, Counter(),
                                   skip_lines=lines, skip_regexes=regexes)
                result = path.read_text()
                self.assertIn("label", result)
                self.assertIn("REDACTED_SECRET", result)
                self.assertNotIn("fixture-secret", result)
            (root / "check.yaml").write_text('password: "fixture-residual"\n')
            self.assertTrue(any(item["file"] == "check.yaml" for item in engine.scan_residuals(root, paths)))

    def test_gitleaks_accepts_bare_and_explicit_lines_and_path_skip(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            root = base / "candidate"
            root.mkdir()
            (root / "report.txt").write_text("explicit marker\nlegacy marker\n")
            (root / "private.txt").write_text("private fixture\n")
            skip = base / "skip.list"
            skip.write_text("path:private.txt\nline:fixture\n")
            ignores = base / "ignores.list"
            ignores.write_text("line:explicit marker\nlegacy marker\n")
            for name, value in {"include": "**\n", "exclude": "", "keys": "", "hosts": "", "salt": "01" * 32}.items():
                (base / name).write_text(value)
            state = base / "ignore.json"
            args = argparse.Namespace(root=str(root), skip_list=str(skip), include=str(base / "include"),
                                      exclude=str(base / "exclude"), redact_keys=str(base / "keys"),
                                      public_hosts=str(base / "hosts"), salt_file=str(base / "salt"),
                                      state=str(base / "state.json"), ignore_state=str(state),
                                      gitleaks_ignore=str(ignores))
            self.assertEqual(engine.command_sanitize(args), 0)
            report = base / "gitleaks.json"
            report.write_text(json.dumps([{"File": "report.txt", "StartLine": 1, "EndLine": 2},
                                          {"File": "private.txt", "StartLine": 1}]))
            self.assertEqual(engine.command_summarize_gitleaks(argparse.Namespace(
                input=str(report), root=str(root), skip_list=str(skip), ignore_state=str(state))), 0)
