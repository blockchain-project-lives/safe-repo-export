# 需求审计模板

| 阶段 | 用哪份文档 | 谁来使用 |
|---|---|---|
| 导出前 | [需求说明](requirements.md) | 需求负责人填写实际目标、验收条件和不可改变的行为 |
| 发起审计 | [新会话提示词](review-prompt.md) | 审计发起人复制全文到 Codex 新会话 |
| 整理结果 | [审计报告](review-report.md) | 审计者按需使用，便于逐项跟踪问题与复验 |

## 双版本脱敏审计流程

`safe-repo-export audit` 从两个固定提交读取源码，使用当前工作区的同一份规则和私有盐。工具负责生成审计包，审计由你在隔离环境中另行发起。

```mermaid
%%{init: {"flowchart":{"nodeSpacing":25,"rankSpacing":35,"curve":"linear","wrappingWidth":300,"padding":10},"fontFamily":"PingFang SC, Arial, sans-serif"}}%%
flowchart TB
    subgraph INPUT["01 · 选择审计范围"]
        direction LR
        ARGS["指定 Base、Head 和输出目录<br/>可附需求文档"]
        PIN["校验路径并加锁<br/>固定两个完整提交 ID"]
        CHECK["校验祖先关系<br/>允许两端为同一提交"]
        ARGS --> PIN --> CHECK
    end

    subgraph SHARED["02 · 可信源环境 · 两端共用"]
        direction LR
        RULES["冻结工作区规则与模板<br/>.safe-repo-export/"]
        SALT["创建或复用同一份私有盐<br/>仅保存在审计包外"]
        RULES ~~~ SALT
    end

    subgraph PAIR["03 · 私有临时目录 · 分别处理完整快照"]
        direction LR
        BASE["Base · 变更前<br/>过滤、方法替换、脱敏与扫描"]
        HEAD["Head · 变更后<br/>过滤、方法替换、脱敏与扫描"]
        BASE ~~~ HEAD
    end

    subgraph BUILD["04 · 组装并核验审计包"]
        direction LR
        COVER["对比脱敏前后的差异<br/>标记隐藏区域"]
        REPO["合成并核验两次提交<br/>audit-base → audit-head"]
        DOCS["处理需求、上下文与报告<br/>生成提示词并扫描文档"]
        COVER --> REPO --> DOCS
    end

    subgraph RESULT["05 · 发布与隔离审计"]
        direction LR
        PASS["必要检查通过<br/>发布 repo/ 和随包文档"]
        REVIEW["人工复核告警与豁免项<br/>仅交付审计包"]
        CODEX["隔离环境 · Codex 新会话<br/>核对需求并审查差异"]
        PASS --> REVIEW --> CODEX
    end

    INPUT --> SHARED --> PAIR --> BUILD --> RESULT

    classDef user fill:#64748b15,stroke:#64748b,color:#64748b,stroke-width:1.5px
    classDef access fill:#2563eb15,stroke:#2563eb,color:#2563eb,stroke-width:1.5px
    classDef application fill:#0d948815,stroke:#0d9488,color:#0d9488,stroke-width:1.5px
    classDef identity fill:#7c3aed15,stroke:#7c3aed,color:#7c3aed,stroke-width:1.5px
    classDef security fill:#d9770615,stroke:#d97706,color:#d97706,stroke-width:1.5px
    class ARGS,REVIEW,CODEX user
    class PIN,CHECK access
    class BASE,HEAD,REPO,PASS application
    class SALT identity
    class RULES,COVER,DOCS security
    style INPUT fill:none,stroke:#94a3b8,stroke-dasharray:5 5
    style SHARED fill:none,stroke:#94a3b8,stroke-dasharray:5 5
    style PAIR fill:none,stroke:#0d9488,stroke-dasharray:5 5
    style BUILD fill:none,stroke:#0d9488,stroke-dasharray:5 5
    style RESULT fill:none,stroke:#94a3b8,stroke-dasharray:5 5
```

**任一步骤被阻断时，流程立即停止。** 工具清理私有临时内容，保留已有输出。替换旧包时若发布失败，工具会尝试回滚。

**扫描放行仍可能有告警。** 内置扫描命中残留敏感信息会阻止导出。Gitleaks 默认仅告警，`--gitleaks-strict` 会在工具缺失、扫描出错或存在未豁免的发现时阻止导出。

## 1. 准备需求并导出

在本工具源码根目录执行以下命令，将模板复制到本地私有目录。每个任务使用独立目录。

```sh
mkdir -p "$HOME/private-reviews/task-123"
cp -i docs/audit/requirements.md "$HOME/private-reviews/task-123/requirements.md"
```

编辑副本，删除填写说明，替换占位符。保留需求原意、编号及数值边界。用合成样例替代真实数据，不填写凭证或内部访问地址。

在业务仓库内运行下列命令。将分支名替换为本次任务的实际起止版本，确保 Base 是 Head 的祖先或与其相同。

```sh
task="$HOME/private-reviews/task-123"
safe-repo-export audit \
  --base main --head feature/task-123 \
  --requirements "$task/requirements.md" \
  --output "$task/review-package" \
  --gitleaks-strict
```

严格模式需要安装 Gitleaks。没有需求依据时省略 `--requirements`，不要提交空模板。已有审计包缺少需求时，优先使用原包 `review-context.json` 中的两个源提交 ID 重新导出到新目录，避免分支移动改变范围。需要稳定代号时，用 `--salt-file` 指向原包外的私有盐。

## 2. 分享前核对

- 查看 `EXPORT-REPORT.md`，确认两端和文档扫描结果，人工核查告警和扫描豁免项。
- 对照原需求检查包内 `requirements.md`，尤其是数字、单位、条件和示例是否仍准确。
- 查看 `coverage.md`，确认被过滤、替换或遮蔽的变更由谁在可信环境复核。
- 仅向隔离审计环境提供整个 `review-package/`，保留 `repo/.git`。不要开放上级目录、源仓库、原始需求或盐文件。提示词不能代替访问隔离。

## 3. 发起新会话

打开审计包根目录，将[新会话提示词](review-prompt.md)全文粘贴到 Codex。它可以独立使用。需要固定报告版式时，再附上[审计报告模板](review-report.md)并要求按该格式回复。

本目录是手工复用的模板库。导出器仍会独立生成包内的 `review-prompt.md`，不会自动读取本目录，也不会自动调用模型。
