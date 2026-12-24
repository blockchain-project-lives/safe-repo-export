# 需求审计模板

| 阶段 | 用哪份文档 | 谁来使用 |
|---|---|---|
| 导出前 | [需求说明](requirements.md) | 需求负责人填写实际目标、验收条件和不可改变的行为 |
| 发起审计 | [新会话提示词](review-prompt.md) | 审计发起人复制全文到 Codex 新会话 |
| 整理结果 | [审计报告](review-report.md) | 审计者按需使用，便于逐项跟踪问题与复验 |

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
