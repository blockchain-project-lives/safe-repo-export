"""Make legacy policy prefixes explicit in the current directory."""
from __future__ import annotations

import argparse
import codecs
import os
import stat
import sys
import tempfile
from pathlib import Path

POLICIES = {
    "safe-repo-export-gitleaks-ignore.list": b"line:",
    "safe-repo-export-sanitize-skip.list": b"path:",
}
PREFIXES = (b"line:", b"path:", b"regex:")


def add_prefixes(original: bytes, prefix: bytes) -> bytes:
    bom = codecs.BOM_UTF8 if original.startswith(codecs.BOM_UTF8) else b""
    lines = []
    for line in original[len(bom):].splitlines(keepends=True):
        content = line.lstrip(b" \t")
        if content.strip() and not content.startswith((b"#", *PREFIXES)):
            indent = len(line) - len(content)
            line = line[:indent] + prefix + content
        lines.append(line)
    return bom + b"".join(lines)


def replace_file(path: Path, content: bytes, mode: int) -> None:
    fd, name = tempfile.mkstemp(prefix=".migrate-", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
        temporary.chmod(stat.S_IMODE(mode))
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="safe-repo-export-migrate",
        description="Add explicit prefixes to two policies in the current directory's .safe-repo-export/.",
    )
    parser.parse_args(argv)
    directory = Path.cwd() / ".safe-repo-export"
    try:
        if directory.is_symlink() or not directory.is_dir():
            raise ValueError(f"Expected a regular policy directory: {directory}")
        updates = []
        for filename, prefix in POLICIES.items():
            path = directory / filename
            if path.is_symlink():
                raise ValueError(f"Policy must not be a symlink: {path}")
            if not path.exists():
                print(f"Missing: {filename}")
                continue
            mode = path.stat().st_mode
            if not stat.S_ISREG(mode):
                raise ValueError(f"Policy must be a regular file: {path}")
            original = path.read_bytes()
            migrated = add_prefixes(original, prefix)
            if migrated == original:
                print(f"Unchanged: {filename}")
            else:
                updates.append((path, migrated, mode))
        for path, content, mode in updates:
            replace_file(path, content, mode)
            print(f"Migrated: {path.name}")
    except (OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
