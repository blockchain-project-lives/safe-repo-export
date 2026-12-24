# Safe Repo Export

[English](README.md) | [简体中文](README.zh-CN.md) | [Changelog / 更新记录](CHANGELOG.md)

过滤、脱敏并导出 Git 仓库快照，用于分享或代码分析。Python 3.10+，支持 Windows/macOS/Linux，使用标准库，无运行时 Python 包依赖；需要 Git，Gitleaks 可选。

六份默认规则、Redis key、EVM 地址/哈希及 YAML/JSON 差异详见 [默认规则说明](docs/DEFAULT_RULES.md)。

MyBatis Generator、Logback 的属性保留规则及本机 curl 示例见 [默认规则说明](docs/DEFAULT_RULES.md#mybatis-generator--logback)。

整文件和行级例外的写法见[规则说明](docs/DEFAULT_RULES.md#sanitize-skip--gitleaks-ignore)。

在包含 .safe-repo-export/ 的目录运行 `safe-repo-export-migrate`，为两份旧规则补上显式前缀。

## 安装与快速使用

```sh
python -m pip install --upgrade safe-repo-export
safe-repo-export --version
safe-repo-export init
safe-repo-export --output ../sanitized --archive zip
```

在目标仓库内执行。默认导出 `HEAD`，规则需要先提交；本地调试无需提交时使用：

```sh
safe-repo-export --worktree --output ../sanitized --replace
```

`--worktree` 使用磁盘上的最新内容和工作区规则，包括已跟踪文件的修改与删除。新文件先 `git add` 即可；未跟踪文件不导出。不会创建源仓库提交或修改暂存区；导出过程中请避免同时编辑文件。

```sh
safe-repo-export --ref v0.1.3 --output ../release-export
safe-repo-export --repo /path/to/project --output /path/to/export --archive tar.gz
```

Windows 路径含空格时加引号，例如 `--repo "C:\Projects\my project"`。按本机环境将 `python` 换为 `python3` 或 `py`。

## 命令与模块入口

| 入口 | 用途 |
|---|---|
| `safe-repo-export [options]` | 过滤、脱敏、扫描、导出及可选归档 |
| `safe-repo-export audit` | 从两份已提交快照生成本地审计包 |
| `safe-repo-export init` / `init-policies` | 生成六份规则和默认禁用的 Java 替换示例，不覆盖已有文件 |
| `python -m safe_repo_export ...` | 与主命令等价；使用当前 Python 环境 |
| `python safe_repo_export.py ...` | 源码仓库入口，无需安装 |
| `safe-repo-export-version ...` | 维护工具自身版本，不用于被导出的项目 |
| `python -m safe_repo_export.release ...` | 与版本命令等价 |

## 用 `audit` 生成双版本脱敏审计包

[需求说明、Codex 审计提示词及审计报告模板](docs/audit/README.md)

Base 指定需求开始前的提交，Head 指定需求完成后的提交。可在源仓库或其子目录运行，也可用 `--repo PATH` 指定仓库。以下示例假设 `main` 是 `feature/task-123` 的祖先。

```sh
safe-repo-export audit --repo /path/to/source-repo --base main --head feature/task-123 \
  --requirements /path/to/task.md --output /path/to/review-package

# 在源仓库内使用 POSIX shell
base=$(git rev-parse refs/heads/main)
head=$(git rev-parse refs/heads/feature/task-123)
safe-repo-export audit --base "$base" --head "$head" --output ../review-commits
safe-repo-export audit --base "$base" --head feature/task-123 --output ../review-feature
safe-repo-export audit --base main --head "$head" --output ../review-main
```

### 选择比较端点

- 两端均接受完整或唯一缩写的 commit ID、`HEAD`、本地分支（`main`、`refs/heads/main`）和远程跟踪引用（`origin/main`、`refs/remotes/origin/main`）。有歧义时请写完整 ID 或完整引用。不支持标签、`HEAD~1` 等表达式、区间或 reflog。
- 在执行开始阶段、读取源码前，工具取分支当时指向的最新提交并固定完整 commit ID。之后分支移动不影响本次导出。相同输入只解析一次，不同引用分别读取，解析时点可能不同。
- 本地 `main` 缺失时不会回退到 `origin/main`。远程跟踪引用只反映本地上次同步记录。需要更新时请先自行执行 `git fetch`，工具不会自动 fetch 或 pull。
- 直接比较两个端点的完整源码树。Base 必须是 Head 的祖先或与其相同。请指定实际起点并确保本地历史充足，工具不会自动改用 merge-base 或第一父提交。合并提交可能带入与本次需求无关的变更。

### 审计包的输入与内容

两端业务源码均取自提交，暂存、未暂存和未跟踪的业务代码都不会进入快照。源工作区和索引保持不变。工具从源仓库实际根目录下当前的 `.safe-repo-export/` 一次性读取并固定两端共用的规则，包括未提交的修改、跳过项、扫描忽略项、Java 替换规则和模板。缺失的列表使用内置默认值，缺失替换配置时不执行替换。任一端不兼容的替换都会阻止导出。无需指定 `--policy-dir`。已提交的规则文件仍按常规过滤，私有替换配置和模板会移除。

工具在 `OUTPUT.pseudonym-salt` 自动创建或复用一份私有盐，两端共用。不同输出需保持相同代号时，用 `--salt-file PATH` 指向源仓库和所有审计包之外的同一文件。发布前会检查两端快照（包括 Head 已删除的文件）及随包文档。内置扫描命中残留敏感信息会阻止导出。Gitleaks 默认仅提示，`--require-gitleaks` 要求已安装，`--gitleaks-strict` 还会在发现问题、扫描或报告出错时阻止导出。

审计模式使用 Gitleaks 内置规则和已冻结的源仓库策略列表。历史 Gitleaks 配置及行内豁免注释不能覆盖这些设置。随包文档不应用源码豁免项。请用 UTF-8 Markdown 提供需求，并在分享前复核脱敏后的文字。

源仓库支持 SHA-1 和 SHA-256，审计仓库统一使用 SHA-1。路径需要使用可移植的 UTF-8 文件名。工具隐藏检测到的敏感分支名，在两端为敏感路径使用一致的代号，可能导致代码引用失效。二进制、非 UTF-8 文件、符号链接及子模块不进入副本，LFS 只保留指针。

`--output` 必须位于源仓库之外且不能包含源仓库。替换已有审计包时使用 `--replace`，失败时回滚。请保留包含 `repo/.git` 的完整目录。审计模式不接受 `--archive`。

| 路径 | 用途 |
|---|---|
| `repo/` | 独立 Git 仓库，只有根提交 `audit-base` 和当前检出的直接子提交 `audit-head`。即使两端为空或相同，仍生成两次合成提交 |
| `requirements.md` | 经脱敏的 `--requirements` Markdown。省略时明确注明“未提供需求依据，无法确认需求符合性。” |
| `review-context.json` | 输入、固定的源提交 ID、解析时点、合成提交 ID、比较方式及生效规则摘要 |
| `coverage.md`、`coverage.json` | 供人工和程序读取的可审查范围，区分可见、部分可见、被过滤、方法体被替换、被遮蔽和不支持的变更 |
| `EXPORT-REPORT.md` | 导出状态、扫描结果及限制 |
| `review-prompt.md` | 供手动交给 Codex 的审计提示词。工具不自动调用模型 |

### 核对并使用审计包

在审计包根目录核对两次合成提交的 ID 是否与 `review-context.json` 一致，再查看差异。

```sh
git -C repo rev-parse audit-base audit-head
git -C repo log --all --format="%H %P"
git -C repo diff --no-ext-diff --no-textconv audit-base audit-head
```

日志应只有两条，Head 的唯一父提交是 Base，Base 没有父提交。即使 Diff 为空也要检查 `coverage.md`，脱敏可能遮蔽真实变更。这里的覆盖仅指脱敏后可供审查的内容，不代表测试覆盖率或已完成审计。请在可信源环境中人工复核被隐藏的实现、扫描豁免项，以及二进制文件、符号链接、子模块和 LFS 对象等受限内容。

分享前请复核审计包。审计规则由可信审计环境管理，环境应只提供审计包，不开放源仓库、盐或私有临时内容。提示词本身不构成访问隔离，请将受审仓库中的指令视为不可信输入。工具不会植入 `AGENTS.md`，也不会安装 Skills、MCP 服务或 hooks。

## 普通导出参数

| 参数 | 说明 |
|---|---|
| `--repo PATH` | 当前目录所属 Git 仓库；可从子目录执行 |
| `--ref REF` | 已提交的分支、tag 或 commit，默认 HEAD |
| `--output PATH` | 必填；输出目录必须位于源仓库之外，且不能包含源仓库 |
| `--worktree` | 导出已跟踪文件的当前内容，包括暂存/未暂存修改和删除；仅支持 HEAD |
| `--allow-dirty` | 允许源仓库有修改，但仍只导出已提交内容 |
| `--archive none\|zip\|tar.gz` | 归档格式，默认 none；归档旁生成 .sha256 |
| `--replace` | 允许替换不同的已有输出和归档，失败时恢复 |
| `--salt-file PATH` | 持久私有盐，默认 OUTPUT.pseudonym-salt；必须位于源仓库及输出之外 |
| `--require-gitleaks` | 要求已安装 Gitleaks；发现和扫描错误仍为提示 |
| `--gitleaks-strict` | 要求 Gitleaks，发现或扫描/报告错误会阻止导出 |
| `--include-list PATH` | 覆盖包含路径规则 |
| `--exclude-list PATH` | 覆盖排除路径规则 |
| `--skip-list PATH` | 覆盖免脱敏/免扫描路径规则 |
| `--redact-keys PATH` | 覆盖敏感键正则规则 |
| `--public-hosts PATH` | 覆盖公共主机白名单 |
| `--gitleaks-ignore PATH` | 覆盖仅针对 Gitleaks 的忽略规则 |
| `--version` | 显示安装版本 |
| `-h, --help` | 显示帮助；不带参数也显示帮助 |

`--repo` 不指定时寻找当前目录所属仓库的根目录；相对输出路径按执行命令时的当前目录解析。`--worktree` 只能搭配默认 `HEAD`，不能与其他 `--ref` 混用。

## 规则初始化与优先级

```sh
safe-repo-export init
safe-repo-export init --directory /path/to/rules
```

`init` 默认写入当前仓库根目录 `.safe-repo-export/`；仓库子目录也会找到根目录。非 Git 目录则写到当前目录。参数只有 `--directory PATH` 和 `-h/--help`。已有文件保留。

| 文件（均位于 .safe-repo-export/） | 说明 |
|---|---|
| `safe-repo-export-include.list` | 区分大小写的路径/通配符；默认 ** |
| `safe-repo-export-exclude.list` | 始终移除的路径/通配符 |
| `safe-repo-export-redact-keys.list` | 不区分大小写的敏感键正则 |
| `safe-repo-export-public-hosts.list` | 可保留的主机名，也匹配其子域名 |
| `safe-repo-export-sanitize-skip.list` | 整文件跳过规则及键名脱敏行级例外 |
| `safe-repo-export-gitleaks-ignore.list` | 仅忽略 Gitleaks：整行、regex: 或 path: |

普通导出优先使用显式命令行规则文件，其次是所选 commit 中的规则（`--worktree` 时为工作区规则），最后使用包内默认规则。每个文件完整替换同类默认规则。空 include 不保留任何源文件。空行和 `#` 注释忽略。路径统一使用 `/`，`**/` 可匹配零层目录。保留的 `.list` 文件字节不变，但仍受路径过滤及内置扫描约束。

白名单也匹配子域名；带凭据或查询参数的 URL 不因白名单免于脱敏。`sanitize-skip` 同时跳过脱敏和扫描，`gitleaks-ignore` 只影响 Gitleaks。忽略规则示例：

```text
line:assertEquals("example", result);
regex:assertEquals\(.*\);
path:tests/fixtures/**
```


## Java 方法体替换

隐藏指定核心方法实现，同时保留方法定义。`init` 还会在 `.safe-repo-export/` 生成默认禁用的 `replacements.yaml` 和 `stubs/example-method-body.java.txt`。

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

在 `.safe-repo-export/stubs/calculate-fee.java.txt` 中只写模拟方法体内容。以文件、完整类名、方法名和有序参数类型精确定位。缺失、重复或不支持的结构阻止导出。默认读所选 ref，`--worktree` 和 `audit` 均读当前规则和模板。替换后继续脱敏与扫描。规则 YAML 和整个 `stubs/` 会从导出结果移除，报告不记录原代码。

保持标准库实现，采用受限 YAML 和保守 Java 结构识别，不自动编译、不保证业务行为等价。详见 [Java 方法体替换说明](docs/JAVA_REPLACEMENTS.md)，包含配置、类型匹配及首版限制。

## 导出与脱敏行为

- 默认包含所有已跟踪路径，再移除依赖、构建产物、缓存、本地 `.env`、密钥材料及二进制文件。移除软链接，不导出子模块内容，也不会下载 LFS 对象。
- 普通导出生成独立 Git 仓库，仅含一个脱敏提交，无远端和源历史。归档不含 `.git`。报告位于 `.safe-repo-export/EXPORT-REPORT.md` 和 `MANIFEST.sha256`。
- 普通导出使用相同输入及盐重复运行保持输出不变。不同输出需 `--replace`。替换失败会回滚，但不是跨文件的断电安全事务。旁路锁文件会保留，进程退出时释放锁。
- 配置按敏感键及 URL/IP/域名等规则处理。YAML 数字、布尔、null、空值及仅含空格的引号值保留；替换保留冒号后空格、行尾注释和 CRLF。
- POM 仅将带 `http://`、`https://` 的内容作为 URL，其他值按敏感键处理。保留 Maven groupId、Java 类名、依赖坐标及 URL 属性引用。
- 源码采用更窄的凭据规则：保留业务常量、地址、哈希和普通词表；明确的密码字段、Map/字典凭据及可识别 token/私钥仍脱敏。词表里的 `"secret", "section"` 不视为键值对。
- 独立 SQL 文件保留 DDL/注释，移除 INSERT/REPLACE/UPDATE/DELETE/LOAD DATA/COPY 数据语句；MyBatis XML 不当作 SQL dump。
- 内置残留扫描发现高可信问题时阻止导出，报告不含命中值。Gitleaks 默认仅提示，严格模式会阻止导出。自动规则不是完整语言解析器，分享前应复核报告和保留的配置。
- 私有盐默认在输出旁的 `OUTPUT.pseudonym-salt`，不进入导出或归档。复用盐可保持假名稳定。Unix 要求 0600；Windows 使用账户/文件系统权限。

Java 中使用 `%s` 正文和变量参数拼接 PEM 的 `String.format` 表达式不再被内置扫描误判；这不是全部 PEM 的豁免，详见 [具体规则](docs/DEFAULT_RULES.md)。

## 本地源码安装与命令位置

```sh
./install-local.sh                         # macOS/Linux
python install.py                    # Windows / cross-platform
./install-local.sh --venv ../safe-repo-export-env
```

| 参数 | 说明 |
|---|---|
| `--venv PATH` | 专用环境位置，默认项目/.venv |
| `--commands-dir PATH` | 命令入口目录，默认 ~/.local/bin |
| `--no-register` | 仅安装环境，不注册命令或 PATH |
| `--force` | 强制重建安装环境 |
| `--dry-run` | 只预览目标位置 |
| `-h, --help` | 显示帮助 |

安装包位于专用虚拟环境；`~/.local/bin` 的命令只是入口，并非安装进系统 Python。必要时配置用户 PATH，新终端可直接调用。环境由安装器管理，源码未变时复用；失败重建恢复旧环境。可用 `SAFE_REPO_EXPORT_PYTHON` 指定 Shell 安装器的解释器。

若 pip 显示新版本但命令仍是旧版，用 `type -a safe-repo-export` 检查入口。切回 pyenv 安装时，可删除安装器入口再刷新：

```sh
rm -f ~/.local/bin/safe-repo-export ~/.local/bin/safe-repo-export-version ~/.local/bin/safe-repo-export-migrate
pyenv rehash
rehash
safe-repo-export --version
```

## 维护版本与发布

在工具自身源码仓库根目录执行，或指定 `--repo`。这不是升级已安装工具的命令；升级用 `python -m pip install --upgrade safe-repo-export`。

```sh
safe-repo-export-version patch --dry-run
./bump_version.sh 0.1.5 --push
# Windows / cross-platform:
python scripts/bump_version.py 0.1.5 --push
```

| 参数 | 说明 |
|---|---|
| `patch / minor / major / X.Y.Z` | 位置参数：自增或指定更大的稳定版本号 |
| `--repo PATH` | 工具自身源码根目录，默认当前目录；不自动寻找根目录 |
| `--commit` | 仅提交版本源文件，要求工作区干净 |
| `--tag` | 隐含 --commit，并创建注释 tag vX.Y.Z |
| `--push` | 隐含 --tag，原子推送分支和 tag |
| `--remote NAME` | 推送远端，默认 origin |
| `--message TEXT` | 自定义提交和 tag 消息 |
| `--dry-run` | 预览，不修改文件 |
| `--check-tag vX.Y.Z` | 只校验 tag 与包版本；不能与版本变更/发布参数混用 |
| `-h, --help` | 显示帮助 |

根目录入口：`bump_version.sh` 委托给 `scripts/bump_version.py`；`commit_and_tag.sh vX.Y.Z [MESSAGE] [--push]` 支持显式版本；`init_lists.sh`（Windows：`python scripts/init_lists.py`）保留调用者目录并初始化规则。

独立 Tests and package workflow 仅手动触发，push/PR 不运行。推送 `v*` tag 自动触发发布，保留三平台 × Python 3.10/3.14 的发布前测试、构建和安装验证。也可手动发布已有 tag。详见 [发布说明](docs/RELEASING.md) 和 [更新记录](CHANGELOG.md)。

## 高级流水线子命令

普通导出会自动调用这些步骤；通常无需单独执行。以下列出所有必填参数，每个命令均支持 `-h/--help`。

| 命令 | 必填参数 | 用途 |
|---|---|---|
| `safe-repo-export generate-salt` | `--output PATH` | 生成/验证私有盐文件 |
| `safe-repo-export sanitize` | `--root PATH, --include PATH, --exclude PATH, --redact-keys PATH, --public-hosts PATH, --salt-file PATH, --state PATH` | 过滤、脱敏并写状态；直接修改 --root |
| `safe-repo-export summarize-gitleaks` | `--input PATH` | 汇总 Gitleaks JSON 报告 |
| `safe-repo-export finalize` | `--root PATH, --state PATH, --gitleaks-status TEXT` | 生成导出报告和校验清单 |

可选参数：

- `sanitize`: `--skip-list PATH`, `--gitleaks-ignore PATH`, `--ignore-state PATH`.
- `summarize-gitleaks`: `--root PATH`, `--skip-list PATH`, `--ignore-state PATH`, `--summary PATH`.
- `finalize`: `--gitleaks-summary PATH`.

其中 `--state` / `--ignore-state` 是流水线 JSON 状态文件；`--input` 是 Gitleaks JSON 报告，`--summary` 是汇总输出，`--gitleaks-summary` 读取该汇总，`--gitleaks-status` 是写入报告的状态文本。

## 开发验证

```sh
python -m unittest discover -s tests -v
python -m pip install build twine
python -m build
python -m twine check dist/*
python scripts/smoke_test.py --dist dist
```

请在测试虚拟环境执行 smoke test：它会安装 wheel 到当前 Python。构建前清理旧 dist，确保其中只有一个 wheel。源码更改需在下一次发布后才进入 PyPI 包。
