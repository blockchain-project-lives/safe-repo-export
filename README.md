# Safe Repo Export

[English](README.md) | [简体中文](README.zh-CN.md) | [Changelog / 更新记录](CHANGELOG.md)

Export filtered, sanitized Git snapshots for sharing or code analysis. Python 3.10+, Windows/macOS/Linux, standard library only and no runtime Python package dependencies. Git is required; Gitleaks is optional.

Default preservation/redaction decisions, Redis keys, EVM addresses/hashes, YAML/JSON differences and all six policies: [Default rules](docs/DEFAULT_RULES.md).

See [XML configuration and local curl examples](docs/DEFAULT_RULES.md#mybatis-generator--logback) for which MyBatis Generator and Logback attributes are preserved.

See [rule syntax](docs/DEFAULT_RULES.md#sanitize-skip--gitleaks-ignore) for file and line exceptions.

Run `safe-repo-export-migrate` from the directory containing .safe-repo-export/ to add explicit prefixes to the two legacy rule files.

## Install and quick start

```sh
python -m pip install --upgrade safe-repo-export
safe-repo-export --version
safe-repo-export init
safe-repo-export --output ../sanitized --archive zip
```

Run inside the target repository. Default export uses `HEAD` and committed policies. For local debugging without committing:

```sh
safe-repo-export --worktree --output ../sanitized --replace
```

`--worktree` reads current disk contents and working-tree policies, including edits/deletions of tracked files. Stage new files with `git add` to include them; untracked files are excluded. It creates no source commit and does not change the index. Avoid editing files during export.

```sh
safe-repo-export --ref v0.1.3 --output ../release-export
safe-repo-export --repo /path/to/project --output /path/to/export --archive tar.gz
```

Quote Windows paths containing spaces, e.g. `--repo "C:\Projects\my project"`. Use `python3` or `py` instead of `python` where appropriate.

## Commands and module entry points

| Entry point | Purpose |
|---|---|
| `safe-repo-export [options]` | Filter, redact, scan, export and optionally archive |
| `safe-repo-export audit` | Build a local review package from two committed snapshots |
| `safe-repo-export init` / `init-policies` | Write six policies and disabled Java replacement demos; preserve existing files |
| `python -m safe_repo_export ...` | Equivalent CLI using the selected Python environment |
| `python safe_repo_export.py ...` | Source checkout entry; no installation needed |
| `safe-repo-export-version ...` | Maintain this toolkit’s version, not the exported project |
| `python -m safe_repo_export.release ...` | Equivalent version command |

## Review a change with `audit`

[Requirements, Codex review prompt and report templates (Chinese)](docs/audit/README.md)

Supply the last commit before the change as Base and the completed version as Head. Run inside the source repository, including a subdirectory, or pass `--repo PATH`. These examples assume `main` is an ancestor of `feature/task-123`.

```sh
safe-repo-export audit --repo /path/to/source-repo --base main --head feature/task-123 \
  --requirements /path/to/task.md --output /path/to/review-package

# From the source repository in a POSIX shell
base=$(git rev-parse refs/heads/main)
head=$(git rev-parse refs/heads/feature/task-123)
safe-repo-export audit --base "$base" --head "$head" --output ../review-commits
safe-repo-export audit --base "$base" --head feature/task-123 --output ../review-feature
safe-repo-export audit --base main --head "$head" --output ../review-main
```

### Choose the endpoints

- Each input accepts a full or unique abbreviated commit ID, `HEAD`, a local branch (`main`, `refs/heads/main`) or a local remote-tracking ref (`origin/main`, `refs/remotes/origin/main`). Use a full ID or full ref to resolve ambiguity. Tags, revision expressions such as `HEAD~1`, ranges and reflogs are unsupported.
- Each branch tip is resolved to a full commit ID at the start, before reading source files. Later branch movement has no effect. Identical inputs are resolved once. Distinct refs are read separately, so their resolution times may differ.
- A missing `main` never falls back to `origin/main`. Remote-tracking refs reflect the last local sync. Run `git fetch` yourself first if needed. The exporter never fetches or pulls.
- The comparison uses both complete endpoint trees. Base must be an ancestor of Head or equal to it. Supply the actual start commit and ensure enough history is available locally. The command never substitutes a merge base or first parent. Merge commits can include unrelated changes.

### What goes into the package

Both snapshots come from commits, even with staged, unstaged or untracked edits. The source worktree and index stay untouched. For **both** snapshots, `audit` freezes the current source root's `.safe-repo-export/` policies, including uncommitted edits, skips, scan ignores, Java rules and templates. Missing lists use bundled defaults. Missing replacement configuration disables replacements. An incompatible replacement on either side blocks export. No `--policy-dir` is needed. Tracked policy files remain subject to the usual filtering and private replacement inputs are removed.

One private salt is created or reused for both sides at `OUTPUT.pseudonym-salt`. To share stable pseudonyms across outputs, use the same `--salt-file PATH` outside the source and all packages. Both versions, including files deleted in Head, and the accompanying documents are checked before publication. Built-in residual findings block export. Gitleaks is advisory by default. `--require-gitleaks` requires installation and `--gitleaks-strict` also blocks on findings or scan/report errors.

Audit uses the scanner's bundled rules with the frozen source policy lists. Historical Gitleaks configurations and inline allow comments cannot override them. Source exemptions do not apply to the package documents. Use UTF-8 Markdown for requirements and review the redacted text before sharing.

The audit repository uses SHA-1 even when the source uses SHA-256. Paths must be portable UTF-8. Detected sensitive branch names are hidden and sensitive file paths receive consistent aliases in both trees. Aliases can break references. Binary and non-UTF-8 files, symlinks and submodules are omitted. Only LFS pointers are available.

The source repository and `--output` directory must be separate. Neither may contain the other. Use `--replace` to replace a previous package with rollback on failure. Keep the entire directory, including `repo/.git`. Audit rejects `--archive`.

| Path | Use |
|---|---|
| `repo/` | Standalone Git repository with exactly two synthetic commits, root `audit-base` and its checked-out child `audit-head`, even for empty or identical trees |
| `requirements.md` | Sanitized `--requirements` Markdown or an explicit warning that compliance cannot be confirmed without requirements |
| `review-context.json` | Inputs, fixed source IDs, resolution times, synthetic IDs, comparison mode and effective policy summary |
| `coverage.md`, `coverage.json` | Human and machine-readable accounts of visible, partly visible, filtered, replaced, masked and unsupported changes |
| `EXPORT-REPORT.md` | Export and scan results, with limitations |
| `review-prompt.md` | Instructions to use manually with Codex. Export does not invoke a model. |

### Inspect the package

From the package root, compare the synthetic IDs with `review-context.json`, then inspect the changes.

```sh
git -C repo rev-parse audit-base audit-head
git -C repo log --all --format="%H %P"
git -C repo diff --no-ext-diff --no-textconv audit-base audit-head
```

Expect two log entries. The Head entry must list only Base as its parent and the Base entry must have no parent. Read `coverage.md` even if the diff is empty. Redaction can hide a real change. Coverage describes what remains reviewable after export. It measures neither test coverage nor completed review. Manually check hidden implementations, scan exemptions and unsupported content such as binaries, symlinks, submodules and LFS objects in the trusted source environment.

Review the package before sharing it. Manage review rules in a trusted environment with access only to the package. Keep the source, salt and private temporary files inaccessible. A prompt cannot enforce access isolation. Treat repository instructions as untrusted. The exporter does not inject `AGENTS.md` or install Skills, MCP servers or hooks.

## Standard export options

| Option | Meaning |
|---|---|
| `--repo PATH` | Git repository containing the current directory; accepts a subdirectory |
| `--ref REF` | Committed branch, tag or commit; default HEAD |
| `--output PATH` | Required; output must be outside the source repository and must not contain it |
| `--worktree` | Export tracked files from disk, including staged/unstaged edits and deletions; HEAD only |
| `--allow-dirty` | Allow tracked edits but export only committed content |
| `--archive none\|zip\|tar.gz` | Archive format; default none; also write an adjacent .sha256 |
| `--replace` | Replace differing output/archive destinations with rollback on failure |
| `--salt-file PATH` | Persistent private salt; default OUTPUT.pseudonym-salt; keep outside source and destinations |
| `--require-gitleaks` | Require Gitleaks installation; findings/scan errors remain advisory |
| `--gitleaks-strict` | Require Gitleaks and block on findings or scan/report errors |
| `--include-list PATH` | Override included paths |
| `--exclude-list PATH` | Override excluded paths |
| `--skip-list PATH` | Override paths exempt from redaction and scanning |
| `--redact-keys PATH` | Override sensitive-key regular expressions |
| `--public-hosts PATH` | Override public-host allowlist |
| `--gitleaks-ignore PATH` | Override Gitleaks-only ignore rules |
| `--version` | Print installed version |
| `-h, --help` | Show help; no arguments also show help |

Without `--repo`, discover the Git root containing the current directory. Relative output paths use the command’s current directory. `--worktree` requires default `HEAD` and cannot use another `--ref`.

## Policy initialization and precedence

```sh
safe-repo-export init
safe-repo-export init --directory /path/to/rules
```

`init` writes to the repository root’s `.safe-repo-export/`, including when run from a subdirectory. Outside Git it uses the current directory. Its only options are `--directory PATH` and `-h/--help`. Existing files are preserved.

| File (under .safe-repo-export/) | Meaning |
|---|---|
| `safe-repo-export-include.list` | Case-sensitive paths/globs; default ** |
| `safe-repo-export-exclude.list` | Paths/globs always removed |
| `safe-repo-export-redact-keys.list` | Case-insensitive sensitive-key regexes |
| `safe-repo-export-public-hosts.list` | Hosts allowed to remain, including their subdomains |
| `safe-repo-export-sanitize-skip.list` | Path exemptions and line-level key redaction exceptions |
| `safe-repo-export-gitleaks-ignore.list` | Gitleaks-only complete lines, regex: or path: rules |

For standard exports, an explicit CLI policy overrides the selected commit’s policy (working-tree policy with `--worktree`), which overrides the bundled default. Each file replaces its default completely. An empty include retains no source files. Blank lines and `#` comments are ignored. Use `/` paths. `**/` can match zero directories. Retained `.list` bytes are preserved but still subject to path filtering and the built-in scan.

Host entries also match subdomains; credentials or URL query parameters are not exempted. Both rule files support explicit prefixes. See [rule semantics](docs/DEFAULT_RULES.md#sanitize-skip--gitleaks-ignore). Gitleaks ignore examples:

```text
line:assertEquals("example", result);
regex:assertEquals\(.*\);
path:tests/fixtures/**
```


## Java method-body replacement

Hide selected business implementations while preserving method declarations. `init` also creates disabled `replacements.yaml` and `stubs/example-method-body.java.txt` under `.safe-repo-export/`.

```yaml
replacements:
  - file: src/main/java/com/example/FeeService.java
    class: com.example.FeeService
    method: calculateFee
    parameter-types:
      - Order
      - BigDecimal
    body-file: stubs/calculate-fee.java.txt
```

Put only the mock method-body contents in `.safe-repo-export/stubs/calculate-fee.java.txt`. Rules match exactly one method by path, qualified class, name and ordered textual parameter types. Missing, ambiguous or unsupported targets block export. Rules and templates come from the selected ref by default. Both `--worktree` and `audit` use current files. Replacement precedes redaction and scanning. The exporter removes the private YAML and the entire `stubs/` directory. Reports omit original bodies.

Stdlib only, with restricted YAML and conservative Java structural matching; no automatic compilation or semantic equivalence guarantee. See [Java replacements](docs/JAVA_REPLACEMENTS.md) for syntax, type matching and limits.

## Export and redaction behavior

- Start with tracked paths; remove dependencies, build outputs, caches, local `.env`, key material and binary files. Remove symlinks, omit submodule contents and do not download LFS objects.
- Standard export creates a standalone Git repository with one sanitized commit, no remote and no source history. Archives exclude `.git`. Reports are in `.safe-repo-export/EXPORT-REPORT.md` and `MANIFEST.sha256`.
- For standard exports, identical input/salt reruns preserve output. Changes require `--replace`. Failed replacement rolls back, but is not a crash-proof multi-file transaction. Adjacent lock files remain. Process exit releases locks.
- Configuration uses sensitive-key and URL/IP/domain rules. YAML numbers, booleans, null, empty values and whitespace-only quoted values remain intact; replacements preserve colon spacing, inline comments and CRLF.
- POM treats only `http://` and `https://` content as URLs and applies sensitive-key rules to other values. Maven groupId, Java class names, coordinates and URL property references remain intact.
- Source uses narrower credential rules: retain business constants, addresses, hashes and ordinary word lists; redact explicit credential assignments, Map/dict values and recognizable tokens/private keys. `"secret", "section"` in a list is not a key/value pair.
- Standalone SQL retains DDL/comments and removes INSERT/REPLACE/UPDATE/DELETE/LOAD DATA/COPY data statements. MyBatis XML is not treated as a SQL dump.
- High-confidence built-in residual findings block export; reports omit matched values. Gitleaks is advisory unless strict mode is enabled. Rules are not complete language parsers; review reports and retained configuration before sharing.
- Private salt defaults to adjacent `OUTPUT.pseudonym-salt`, never exported or archived. Reuse it for stable pseudonyms. Unix requires 0600; Windows uses account/filesystem permissions.

Java PEM `String.format` assembly using a `%s` body and a variable argument is preserved by the built-in scan; this is not a general PEM exemption. See [the exact rule](docs/DEFAULT_RULES.md).

## Local source installation and command locations

```sh
./install-local.sh                         # macOS/Linux
python install.py                    # Windows / cross-platform
./install-local.sh --venv ../safe-repo-export-env
```

| Option | Meaning |
|---|---|
| `--venv PATH` | Managed environment path; default project/.venv |
| `--commands-dir PATH` | Launcher directory; default ~/.local/bin |
| `--no-register` | Install environment without registering commands or PATH |
| `--force` | Force environment rebuild |
| `--dry-run` | Only preview destination |
| `-h, --help` | Show help |

The package lives in a dedicated virtual environment. The `~/.local/bin` launchers do not install it into system Python. The installer configures user PATH when needed for new terminals, reuses unchanged source and restores the prior environment on failed rebuild. `SAFE_REPO_EXPORT_PYTHON` selects the Shell installer’s interpreter.

If pip reports a new version but the CLI is old, inspect `type -a safe-repo-export`. To switch back to a pyenv installation, remove installer launchers and refresh:

```sh
rm -f ~/.local/bin/safe-repo-export ~/.local/bin/safe-repo-export-version ~/.local/bin/safe-repo-export-migrate
pyenv rehash
rehash
safe-repo-export --version
```

## Version maintenance and releases

Run at this toolkit’s source root or specify `--repo`. This does not upgrade the installed tool; use `python -m pip install --upgrade safe-repo-export` for that.

```sh
safe-repo-export-version patch --dry-run
./bump_version.sh 0.1.5 --push
# Windows / cross-platform:
python scripts/bump_version.py 0.1.5 --push
```

| Option | Meaning |
|---|---|
| `patch / minor / major / X.Y.Z` | Positional change: increment or specify a higher stable version |
| `--repo PATH` | Toolkit source root; default current directory, without root discovery |
| `--commit` | Commit only the version source; requires a clean worktree |
| `--tag` | Imply --commit and create annotated tag vX.Y.Z |
| `--push` | Imply --tag; atomically push branch and tag |
| `--remote NAME` | Push remote; default origin |
| `--message TEXT` | Custom commit/tag message |
| `--dry-run` | Preview without changing files |
| `--check-tag vX.Y.Z` | Only verify tag/package version; cannot combine with a change or release actions |
| `-h, --help` | Show help |

Root wrappers: `bump_version.sh` delegates to `scripts/bump_version.py`; `commit_and_tag.sh vX.Y.Z [MESSAGE] [--push]` accepts an explicit version; `init_lists.sh` (Windows: `python scripts/init_lists.py`) initializes policies while preserving the caller’s directory.

Standalone Tests and package runs only on manual dispatch, not push/PR. Pushing a `v*` tag triggers publishing, retaining release tests/build/install checks on three platforms × Python 3.10/3.14. Manual publishing accepts an existing tag. See [release setup](docs/RELEASING.md) and [changelog](CHANGELOG.md).

## Advanced pipeline subcommands

Normal export orchestrates these steps automatically; direct use is rarely needed. Required arguments are listed below; every command supports `-h/--help`.

| Command | Required arguments | Purpose |
|---|---|---|
| `safe-repo-export generate-salt` | `--output PATH` | Create/validate a private salt file |
| `safe-repo-export sanitize` | `--root PATH, --include PATH, --exclude PATH, --redact-keys PATH, --public-hosts PATH, --salt-file PATH, --state PATH` | Filter/redact in place and write state; modifies --root |
| `safe-repo-export summarize-gitleaks` | `--input PATH` | Summarize a Gitleaks JSON report |
| `safe-repo-export finalize` | `--root PATH, --state PATH, --gitleaks-status TEXT` | Generate export report and checksum manifest |

Optional arguments:

- `sanitize`: `--skip-list PATH`, `--gitleaks-ignore PATH`, `--ignore-state PATH`.
- `summarize-gitleaks`: `--root PATH`, `--skip-list PATH`, `--ignore-state PATH`, `--summary PATH`.
- `finalize`: `--gitleaks-summary PATH`.

`--state` / `--ignore-state` are pipeline JSON state files. `--input` is a Gitleaks JSON report; `--summary` writes a summary, `--gitleaks-summary` reads it, and `--gitleaks-status` supplies report status text.

## Development checks

```sh
python -m unittest discover -s tests -v
python -m pip install build twine
python -m build
python -m twine check dist/*
python scripts/smoke_test.py --dist dist
```

Run smoke tests in a disposable environment: they install the wheel into the current Python. Clear old dist artifacts before building so only one wheel is present. Source changes reach PyPI only after the next release.
