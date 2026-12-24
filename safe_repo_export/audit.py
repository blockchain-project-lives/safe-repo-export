"""Build a two-commit audit package without checking out either source commit."""
from __future__ import annotations

import argparse
import codecs
import contextlib
import hashlib
import json
import logging
import os
import re
import shutil
import tempfile
from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path

from . import audit_git, audit_reports, engine, exporter, replacements
from .audit_refs import check_ancestry, git_env, resolve_endpoints, source_root
from .exporter import ExportError, file_lock, git, resolve_path, within

LOG = logging.getLogger(__name__)


@dataclass
class Policies:
    files: dict[str, Path]
    rules: list[replacements.Rule]
    skip_paths: list[str]
    summary: dict


def freeze_policies(repo: Path, directory: Path) -> Policies:
    """Materialize all six effective lists and parse private templates exactly once."""
    folder = repo / ".safe-repo-export"
    if folder.is_symlink() or (folder.exists() and not folder.is_dir()):
        raise ExportError("Policy directory must be an ordinary directory")

    @lru_cache(maxsize=None)
    def read(name: str) -> bytes | None:
        return replacements.read_worktree(repo, name)

    files = {}
    defaults = []
    effective = {}
    for option, filename in exporter.POLICIES.items():
        data = read(f".safe-repo-export/{filename}")
        if data is None:
            defaults.append(filename)
            data = (exporter.DEFAULT_POLICIES / filename).read_bytes()
        path = directory / filename
        path.write_bytes(data)
        files[option] = path
        effective[filename] = engine.read_list(path)
    rules = replacements.load_rules(read)
    if read(replacements.CONFIG) is None:
        defaults.append("replacements.yaml")
    skip_paths = engine.read_skip_rules(files["skip_list"])[0]
    if any(engine.matches_any(rule.file, skip_paths) for rule in rules):
        raise ExportError("Replacement targets cannot be exempt from redaction and scanning")
    effective["replacements"] = [asdict(rule) for rule in rules]
    digest = hashlib.sha256(json.dumps(effective, sort_keys=True).encode()).hexdigest()
    return Policies(files, rules, skip_paths, {
        "source": "source_worktree", "directory": ".safe-repo-export",
        "directory_present": folder.is_dir(), "defaults": defaults,
        "effective_sha256": digest, "replacement_count": len(rules),
    })


def _file_limitation(path: Path) -> str | None:
    # Inspect even files with source extensions. Avoid loading entire binary
    # archives before the normal include/exclude filters have run.
    decoder = codecs.getincrementaldecoder("utf-8")()
    try:
        with path.open("rb") as stream:
            chunk = stream.read(65536)
            pointer = chunk.startswith(b"version https://git-lfs.github.com/spec/v1")
            while chunk:
                if b"\0" in chunk:
                    return "binary"
                decoder.decode(chunk)
                chunk = stream.read(65536)
            decoder.decode(b"", final=True)
    except UnicodeDecodeError:
        return "non_utf8"
    return "lfs_pointer" if pointer else None


def _unsupported(root: Path, entries: dict[str, tuple[str, str]]) -> dict[str, str]:
    """Classify non-source entries before filters erase evidence of their presence."""
    limitations = {}
    for name, (mode, _) in entries.items():
        if mode in {"120000", "160000"}:
            limitations[name] = "symlink" if mode == "120000" else "submodule"
            continue
        path = root / name
        limitation = _file_limitation(path)
        if limitation:
            limitations[name] = limitation
        if limitation in {"binary", "non_utf8"}:
            path.unlink()
    return limitations


def sanitize(args, work: Path, entries: dict[str, tuple[str, str]], policies: Policies,
             salt: bytes) -> audit_reports.Snapshot:
    root = work / "source"
    limitations = _unsupported(root, entries)
    replacements.remove_private_inputs(root)
    records = []
    redacted = set()

    def replace_methods(directory: Path) -> int:
        if any(rule.file not in entries for rule in policies.rules):
            raise ExportError(f"Replacement target is missing in {work.name}")
        records.extend(replacements.apply_rules(directory, policies.rules))
        return len(records)

    files = policies.files
    state = work / "sanitize-state.json"
    result = engine.command_sanitize(argparse.Namespace(
        root=str(root), include=files["include_list"], exclude=files["exclude_list"],
        skip_list=files["skip_list"], redact_keys=files["redact_keys"],
        public_hosts=files["public_hosts"], salt_bytes=salt, state=state,
        gitleaks_ignore=files["gitleaks_ignore"], ignore_state=work / "gitleaks-ignore-state.json",
        before_redaction=replace_methods, redacted_paths=redacted, quiet=True, strict_io=True,
    ))
    if result:
        raise ExportError(f"Built-in residual-secret scan blocked {work.name}")
    try:
        status = exporter.run_gitleaks(args, root, work, files, audit=True)
    except ExportError as exc:
        raise ExportError(f"{work.name} scan failed. {exc}") from None
    # Compare retained files using the original Git modes, even on Windows.
    # Check the private salt independently of any source scanning exemptions.
    sanitized = {}
    private = salt.hex().encode()
    for name, (mode, _) in entries.items():
        path = root / name
        if mode in {"100644", "100755"} and path.is_file():
            content = path.read_bytes()
            if private in content.lower():
                raise ExportError("Private salt found in sanitized source")
            sanitized[name] = (mode, hashlib.sha256(content).hexdigest())
    exempt = {name for name in sanitized if engine.matches_any(name, policies.skip_paths)}
    return audit_reports.Snapshot(root, entries, sanitized, limitations, redacted, exempt, records, status)


def _inside(path: Path, parent: Path) -> bool:
    # On case-insensitive macOS volumes resolve() preserves the spelling used
    # by the caller. Compare existing ancestors by identity before any writes.
    return within(path, parent) or (
        parent.exists() and any(p.exists() and p.samefile(parent) for p in (path, *path.parents))
    )


def _destinations(args, repo: Path) -> tuple[Path, Path, Path | None]:
    if not args.output or args.salt_file == "":
        raise ExportError("Output and salt paths cannot be empty")
    output = resolve_path(args.output, "Output")
    salt = resolve_path(args.salt_file or f"{output}.pseudonym-salt", "Salt file")
    # A linked worktree's Git database can be outside its working directory.
    protected = {repo}
    for option in ("--absolute-git-dir", "--git-common-dir"):
        location = git(repo, "rev-parse", option, env=git_env()).removesuffix(b"\n")
        protected.add((repo / os.fsdecode(location)).resolve())
    if any(_inside(output, path) or _inside(path, output) for path in protected):
        raise ExportError("Output must be outside the source repository and cannot contain it")
    if output.exists() and not output.is_dir():
        raise ExportError("Output must be a directory")
    if any(_inside(salt, path) for path in protected) or _inside(salt, output) or _inside(output, salt):
        raise ExportError("Salt must be outside the source and output")
    if salt.exists() and (not salt.is_file() or salt.stat().st_nlink != 1):
        raise ExportError("Salt must be a private regular file without hard links")
    requirements = None
    if args.requirements is not None:
        requirements = resolve_path(args.requirements, "Requirements")
        if not requirements.is_file() or (salt.exists() and requirements.samefile(salt)):
            raise ExportError("Requirements must be a separate regular Markdown file")
    return output, salt, requirements


def _same_package(candidate: Path, output: Path) -> bool:
    """Ignore only the pin times. Never run Git inside a pre-existing destination."""
    previous = exporter.tree_fingerprint(output, include_git=True)
    current = exporter.tree_fingerprint(candidate, include_git=True)
    context = "review-context.json"
    if context not in previous or previous.keys() != current.keys():
        return False
    timestamp = rb'(?<="resolved_at": ")\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{6})?\+00:00(?=")'
    for tree, root in ((previous, output), (current, candidate)):
        content = re.sub(timestamp, b"", (root / context).read_bytes())
        tree[context] = (hashlib.sha256(content).hexdigest(), tree[context][1])
    return previous == current


def _build(args, repo: Path, output: Path, salt_file: Path, requirements: Path | None, work: Path) -> None:
    base, head, source_format = resolve_endpoints(repo, args.base, args.head)
    check_ancestry(repo, base.commit, head.commit)
    policy = freeze_policies(repo, work)
    engine.command_generate_salt(argparse.Namespace(output=str(salt_file), quiet=True))
    try:
        salt = bytes.fromhex(salt_file.read_text(encoding="ascii").strip())
    except ValueError:
        raise ExportError("Private salt must contain hexadecimal bytes") from None
    if len(salt) < 32:
        raise ExportError("Pseudonymization salt must contain at least 32 bytes")
    if any(salt.hex() in endpoint.input.lower() for endpoint in (base, head)):
        raise ExportError("Private salt found in audit input")

    entries = []
    for label, endpoint in (("Base", base), ("Head", head)):
        root = work / label / "source"
        root.mkdir(parents=True)
        tree = audit_git.extract(repo, endpoint.commit, root)
        if any(salt.hex() in name.lower() for name in tree):
            raise ExportError("Private salt found in a source path")
        entries.append(tree)
    first = sanitize(args, work / "Base", entries[0], policy, salt)
    last = sanitize(args, work / "Head", entries[1], policy, salt)
    names = audit_reports.safe_paths(first, last)
    coverage = audit_reports.coverage(first, last, names, base.commit == head.commit)
    candidate = work / "candidate"
    candidate.mkdir()
    synthetic = audit_git.build_repository(
        candidate / "repo", first.root, last.root, first.executables(names), last.executables(names),
    )
    docs = work / "documents"
    docs.mkdir()
    audit_reports.write_documents(
        docs, repo, requirements, policy.files, policy.summary, salt, coverage,
        base, head, source_format, synthetic,
    )
    audit_reports.scan_documents(args, docs, first, last)
    for path in list(docs.iterdir()):
        path.rename(candidate / path.name)
    exporter.publish_candidates([(candidate, output)], work, args.replace, same_directory=_same_package)


def audit(args) -> Path:
    if not shutil.which("git"):
        raise ExportError("Git is required and must be on PATH")
    try:
        repo = source_root(Path(args.repo))
        output, salt, requirements = _destinations(args, repo)
        output.parent.mkdir(parents=True, exist_ok=True)
        salt.parent.mkdir(parents=True, exist_ok=True)
        if _inside(salt, output):
            raise ExportError("Salt must be outside the output")
        with contextlib.ExitStack() as stack:
            for target in sorted((output, salt)):
                stack.enter_context(file_lock(target))
            new_salt = not salt.exists()
            published = False
            try:
                with tempfile.TemporaryDirectory(prefix=".safe-repo-export.", dir=output.parent) as temporary:
                    _build(args, repo, output, salt, requirements, Path(temporary))
                    published = True
            finally:
                if new_salt and not published and salt.is_file():
                    salt.unlink()
    except ExportError as exc:
        # Shared path/lock/publication errors may append a private pathname.
        raise ExportError(str(exc).partition(": ")[0]) from None
    except replacements.ReplacementError as exc:
        raise ExportError(str(exc)) from None
    except (ValueError, re.error, SystemExit, OverflowError):
        raise ExportError("Invalid audit input. Check policies, UTF-8 requirements and private salt.") from None
    except OSError as exc:
        raise ExportError(f"Audit file operation failed (errno {exc.errno})") from None
    LOG.info("Audit package published. Keep the shared salt private.")
    return output
