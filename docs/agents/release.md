# 提交与版本

本文记录改动进入仓库前必须满足的提交与版本约束。命令、分支与检查项参见 `packages/akari-bot-core/akaribot/core/docs/development-workflow.md`。

## 授权

- 禁止擅自提交。所有改动保留在未提交的工作区，交由用户自行检视与提交。
- 仅在用户明确授权自动提交时才执行 `git commit`。`git add`、`git push`、`git reset`、`git checkout -- <文件>` 等会修改暂存区、历史或丢弃工作区内容的操作同样需要用户授权。
- 新功能分支使用 `dev/` 前缀，修复分支使用 `fix/` 前缀，分支名称使用英文。

## 版本

- 版本检查（`.agents/scripts/check_versions.py`）要求包内有源码改动即升级 `version`，或在提交信息最后一段添加独立的提交尾注（trailer）。
- 提交尾注 `Skip-Version: true` 跳过全部成员包的版本检查，`Skip-Version: <包名>[, <包名>]` 仅跳过列出的成员包。提交尾注必须位于提交信息末尾的独立段落且顶格书写，出现在正文中间或缩进处时无效。
- 版本检查在 tester 工作流中以目标分支为对比起点并附带 `--warn-only` 运行，仅输出报告并返回退出码 0，因为版本号属于发布元数据，tester 的结论仅取决于代码与测试。
- 重复版本由 PyPI 在发布时拒绝。发布前按输出的待更新清单逐包升级 `version` 或添加提交尾注。
- 各成员包在 `pyproject.toml` 中声明的内部依赖版本约束必须彼此一致。官方模块包之间不得互相依赖。
- 包内模块级 `__version__` 常量必须与 `pyproject.toml` 的 `version` 一致（`.agents/scripts/lint_versions.py` 的 V5）。用 Nuitka 打包后的产物不包含 `.dist-info`，版本查询会回退至该常量。

## 移动与重命名

- 移动文件使用 `git mv` 以保留历史追溯记录（blame）。根目录同时保留同名兼容实现时 git 不会记录为重命名，需要拆分为 2 次提交，先移动文件，再修改内容。

## 提交前检查

提交前依次执行 `ruff check .`、`ruff format --check .`、`.agents/scripts/lint_comments.py`、`.agents/scripts/lint_boundaries.py`、`.agents/scripts/lint_versions.py`，每一项均覆盖整个仓库，命令参见 `AGENTS.md` 的“六、提交前验证”。

全量测试的失败清单必须与 `.agents/scripts/test_baseline.txt` 按名称一一对应。
