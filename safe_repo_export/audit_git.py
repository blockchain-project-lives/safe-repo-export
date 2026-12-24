"""Byte-exact source trees and a two-commit repository built only from sanitized files."""
from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path, PureWindowsPath

from .audit_refs import git_env
from .exporter import ExportError, git

Tree = dict[str, tuple[str, str]]  # repository-relative path -> (Git mode, object ID)


def _check_path(name: str) -> None:
    parts = name.split("/")
    if (any(part.casefold() in {"", ".", "..", ".git"} for part in parts)
            or any(char in name for char in "\\:\r\n")
            or (os.name == "nt" and any(part.endswith((" ", ".")) or PureWindowsPath(part).is_reserved()
                                        for part in parts))):
        raise ExportError("Snapshot contains an unsafe or non-portable path")


def _tree(repo: Path, commit: str) -> Tree:
    try:
        entries = git(repo, "ls-tree", "-rz", "--full-tree", "--end-of-options", commit, env=git_env())
    except ExportError:
        raise ExportError("Cannot read commit tree. Check for missing Git objects") from None
    tree = {}
    for record in entries.split(b"\0"):
        if not record:
            continue
        metadata, path = record.split(b"\t", 1)
        mode, kind, oid = metadata.decode("ascii").split()
        try:
            name = path.decode("utf-8")
        except UnicodeDecodeError:
            raise ExportError("Audit snapshot filenames must be UTF-8") from None
        _check_path(name)
        if name in tree or (mode, kind) not in {
            ("100644", "blob"), ("100755", "blob"), ("120000", "blob"), ("160000", "commit")
        }:
            raise ExportError("Invalid or unsupported Git tree entry")
        tree[name] = mode, oid
    return tree


def _files(root: Path) -> list[str]:
    names = []
    directories = [root]
    while directories:
        for path in directories.pop().iterdir():
            name = path.relative_to(root).as_posix()
            _check_path(name)
            mode = path.lstat().st_mode
            if stat.S_ISREG(mode):
                names.append(name)
            elif stat.S_ISDIR(mode):
                directories.append(path)
            else:
                raise ExportError("Unexpected file type in audit snapshot")
    return sorted(names)


def extract(repo: Path, commit: str, root: Path) -> Tree:
    """Read raw blobs, bypassing export-ignore, export-subst, filters and the source index."""
    tree = _tree(repo, commit)
    paths = {name for name, (mode, _) in tree.items() if mode in {"100644", "100755"}}
    with subprocess.Popen(
        ["git", "-C", str(repo), "cat-file", "--batch"], env=git_env(),
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    ) as batch:
        for name, (mode, oid) in tree.items():
            if name not in paths:
                continue  # Keep link and submodule metadata for coverage without materializing them.
            batch.stdin.write(oid.encode("ascii") + b"\n")
            batch.stdin.flush()
            header = batch.stdout.readline().split()
            if len(header) != 3 or header[:2] != [oid.encode("ascii"), b"blob"]:
                raise ExportError("Missing or invalid Git blob. Ensure all source objects are available locally")
            remaining = int(header[2])
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as output:
                while remaining:
                    chunk = batch.stdout.read(min(remaining, 1024 * 1024))
                    if not chunk:
                        raise ExportError("Incomplete Git blob")
                    output.write(chunk)
                    remaining -= len(chunk)
            if batch.stdout.read(1) != b"\n":
                raise ExportError("Invalid Git blob terminator")
            path.chmod(0o755 if mode == "100755" else 0o644)
        batch.stdin.close()
    if batch.returncode or set(_files(root)) != paths:
        raise ExportError("Cannot extract the complete Git snapshot with its original paths")
    return tree


def _commit(repo: Path, root: Path, executables: set[str], branch: str, parent: str | None) -> str:
    env = git_env()
    for role in ("AUTHOR", "COMMITTER"):
        env[f"GIT_{role}_NAME"] = "Sanitized Audit"
        env[f"GIT_{role}_EMAIL"] = "audit@example.invalid"
        env[f"GIT_{role}_DATE"] = "@946684801 +0000" if parent else "@946684800 +0000"

    # Feed raw blob IDs to an empty index. No add/checkout, pathspec expansion or
    # ignore logic can remove files, re-encode bytes or run configured filters.
    names = _files(root)
    paths = [(root / name).absolute().as_posix() for name in names]
    if any("\n" in path or "\r" in path for path in paths):
        raise ExportError("Audit paths cannot contain line breaks")
    blobs = git(repo, "hash-object", "--no-filters", "-w", "--stdin-paths", env=env,
                input=b"".join(path.encode("utf-8") + b"\n" for path in paths)).decode("ascii").splitlines()
    expected = {
        name: ("100755" if name in executables else "100644", oid)
        for name, oid in zip(names, blobs, strict=True)
    }
    records = b"".join(f"{mode} {oid}\t{name}\0".encode("utf-8") for name, (mode, oid) in expected.items())
    git(repo, "read-tree", "--empty", env=env)
    git(repo, "update-index", "-z", "--index-info", env=env, input=records)
    tree = git(repo, "write-tree", env=env).decode("ascii").strip()
    parents = ["-p", parent] if parent else []
    commit = git(repo, "commit-tree", tree, *parents, "-m", branch, env=env).decode("ascii").strip()
    if _tree(repo, commit) != expected:
        raise ExportError("Audit commit paths, bytes or modes differ from the sanitized snapshot")
    git(repo, "update-ref", f"refs/heads/{branch}", commit, env=env)
    return commit


def build_repository(repo: Path, base: Path, head: Path, base_executables: set[str],
                     head_executables: set[str]) -> tuple[str, str, str]:
    """Use the already sanitized Head as the worktree and populate its index from raw blobs."""
    env = git_env()
    if (head / ".git").exists() or (head / ".git").is_symlink():
        raise ExportError("Unexpected Git metadata in audit snapshot")
    repo.mkdir()
    git(repo, "init", "-q", "--template=", "--object-format=sha1", "--initial-branch=audit-base", env=env)
    for key, value in (("autocrlf", "false"), ("attributesFile", ""), ("excludesFile", ""),
                       ("hooksPath", ".git/hooks"), ("logAllRefUpdates", "false")):
        git(repo, "config", "--local", "core." + key, value, env=env)
    # Higher precedence than any tracked .gitattributes, including when a reviewer
    # later switches branches or inspects a diff with global Git settings enabled.
    info = repo / ".git/info"
    info.mkdir(exist_ok=True)
    (info / "attributes").write_bytes(b"* -text -crlf !eol -filter -ident !working-tree-encoding !diff\n")
    first = _commit(repo, base, base_executables, "audit-base", None)
    second = _commit(repo, head, head_executables, "audit-head", first)
    git(repo, "symbolic-ref", "HEAD", "refs/heads/audit-head", env=env)
    for child in list(head.iterdir()):
        child.rename(repo / child.name)
    history = git(repo, "rev-list", "--parents", "--all", env=env).decode("ascii").splitlines()
    if (history != [f"{second} {first}", first] or git(repo, "remote", env=env)
            or (repo / ".git/objects/info/alternates").exists()):
        raise ExportError("Expected an isolated audit repository with exactly two commits")
    return first, second, git(repo, "rev-parse", "--show-object-format", env=env).decode("ascii").strip()
