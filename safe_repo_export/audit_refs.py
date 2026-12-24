"""Pin audit endpoints without accepting Git's general revision language."""
from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .exporter import ExportError, git


@dataclass(frozen=True)
class Endpoint:
    input: str
    kind: str
    commit: str
    resolved_at: str


def git_env() -> dict[str, str]:
    """Keep Git local, ignoring inherited repository, config and identity overrides."""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_") and k.upper() != "EMAIL"}
    env.update(
        GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_ATTR_NOSYSTEM="1",
        GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="", GIT_TERMINAL_PROMPT="0",
        GIT_NO_REPLACE_OBJECTS="1", GIT_GRAFT_FILE=os.devnull, GIT_OPTIONAL_LOCKS="0",
        GIT_CONFIG_COUNT="2", GIT_CONFIG_KEY_0="core.hooksPath", GIT_CONFIG_VALUE_0=os.devnull,
        GIT_CONFIG_KEY_1="core.fsmonitor", GIT_CONFIG_VALUE_1="false",
    )
    return env


def source_root(repo: Path) -> Path:
    root = git(repo.expanduser(), "rev-parse", "--show-toplevel", env=git_env())
    return Path(os.fsdecode(root.removesuffix(b"\n"))).resolve()


def _short_name(repo: Path, refs: dict[str, str], value: str, length: int, label: str) -> tuple[str, str]:
    local = f"refs/heads/{value}"
    remote = f"refs/remotes/{value}"
    # Also count competing short names (tags, other refs and remote HEAD),
    # even when they point to the same commit. Never resolve through them.
    names = (local, remote, f"refs/{value}", f"refs/tags/{value}", f"{remote}/HEAD")
    matches = sum(name in refs for name in names)
    if matches and re.fullmatch("[A-Z_]+", value):
        # Root refs such as ORIG_HEAD are outside refs/ on older Git versions.
        root_ref = subprocess.run(
            ["git", "-C", str(repo), "show-ref", "--verify", "--quiet", "--", value],
            stderr=subprocess.DEVNULL, env=git_env(), check=False,
        )
        matches += root_ref.returncode == 0
    objects = []
    abbreviated = 4 <= len(value) < length and re.fullmatch("[0-9a-fA-F]+", value)
    if abbreviated:
        # Count all object types, before checking whether a unique match is a commit.
        objects = git(repo, "rev-parse", f"--disambiguate={value.lower()}", env=git_env()).decode().splitlines()
    if matches + len(objects) > 1:
        raise ExportError(f"{label} is ambiguous. Use a full commit ID or a full branch ref.")
    if objects:
        return objects[0], "abbreviated_commit"
    if local in refs:
        return refs[local], "local_branch"
    if "/" in value and remote in refs:
        return refs[remote], "remote_tracking_branch"
    if abbreviated and not matches:
        raise ExportError(f"{label} abbreviation has no local match. Check for incomplete shallow or partial clones.")
    raise ExportError(f"{label} does not exist or is unsupported. Use a commit ID, branch or HEAD. Tags are unsupported.")


def _resolve(repo: Path, refs: dict[str, str], value: str, length: int, label: str) -> Endpoint:
    if not value or value == "@" or value.startswith("-"):
        raise ExportError(f"Invalid {label} input. Use a commit ID, branch or HEAD.")
    if value == "HEAD":
        try:
            commit = git(repo, "show-ref", "--verify", "--hash", "--", "HEAD", env=git_env()).decode().strip()
        except ExportError:
            raise ExportError("HEAD is unborn or its commit object is missing") from None
        kind = "HEAD"
    elif len(value) == length and re.fullmatch("[0-9a-fA-F]+", value):
        commit, kind = value.lower(), "commit"
    elif value.startswith("refs/"):
        if value.startswith("refs/heads/"):
            kind = "local_branch"
        elif value.startswith("refs/remotes/") and "/" in value.removeprefix("refs/remotes/"):
            kind = "remote_tracking_branch"
        else:
            raise ExportError(f"Unsupported {label} ref. Use refs/heads/... or refs/remotes/REMOTE/...")
        if value not in refs:
            raise ExportError(f"{label} branch ref does not exist")
        commit = refs[value]
    else:
        commit, kind = _short_name(repo, refs, value, length, label)
    if len(commit) != length or not re.fullmatch("[0-9a-f]+", commit):
        raise ExportError(f"{label} failed to resolve to a full object ID")
    try:
        object_type = git(repo, "cat-file", "-t", "--", commit, env=git_env()).strip()
    except ExportError:
        raise ExportError(
            f"{label} object is missing or unreadable. Check local history, especially in shallow or partial clones."
        ) from None
    if object_type != b"commit":
        raise ExportError(f"{label} object is not a commit")
    return Endpoint(value, kind, commit, datetime.now(timezone.utc).isoformat())


def resolve_endpoints(repo: Path, base: str, head: str) -> tuple[Endpoint, Endpoint, str]:
    fmt = git(repo, "rev-parse", "--show-object-format", env=git_env()).decode().strip()
    if fmt not in ("sha1", "sha256"):
        raise ExportError("Unsupported Git object format")
    length = 40 if fmt == "sha1" else 64
    # Read the branch tips once. The enumeration is not a cross-ref transaction.
    lines = git(repo, "for-each-ref", "--format=%(objectname) %(refname)", env=git_env())
    refs = {}
    for line in lines.splitlines():
        oid, name = line.split(b" ", 1)
        refs[os.fsdecode(name)] = oid.decode("ascii")
    first = _resolve(repo, refs, base, length, "Base")
    last = first if base == head else _resolve(repo, refs, head, length, "Head")
    return first, last, fmt


def check_ancestry(repo: Path, base: str, head: str) -> None:
    """Compare pinned commit IDs, never substitute a merge base or a parent."""
    # A stale commit-graph can otherwise hide missing intermediate commit objects.
    result = subprocess.run(
        ["git", "-C", str(repo), "-c", "core.commitGraph=false", "merge-base", "--is-ancestor", "--", base, head],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=git_env(), check=False,
    )
    if result.returncode == 0:
        return
    if git(repo, "rev-parse", "--is-shallow-repository", env=git_env()).strip() == b"true":
        raise ExportError("Cannot establish Base ancestry in a shallow repository. Provide complete local history.")
    if result.returncode != 1:
        raise ExportError("Cannot check ancestry. Required commit history may be missing or unreadable.")
    raise ExportError("Base is not an ancestor of Head. Specify the actual start commit. Audit never substitutes a merge base.")
