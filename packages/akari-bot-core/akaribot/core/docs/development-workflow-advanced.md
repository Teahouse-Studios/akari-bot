---
title: 开发流程（进阶）
order: 121
tab_group: development-workflow
tab_label: 进阶
---

# 开发流程（进阶）

本文说明并发测试、已知失败清单核对、提交前质量检查、分支规范、提交规范与文档构建工具链。环境准备与风格规范参见[开发流程（基础）](development-workflow.md)。

## 并发测试

`python -m akaribot.testing` 与 `akaribot test` 均支持 `-j` / `--workers <N|auto>` 参数，按 `@func_case` 入口为单位在多个独立工作进程间并行调度测试。具体规则如下：

- **默认策略**：非交互终端或 `CI=1` 且任务数超过 1 时默认启用 `auto`。 <DocHint label="并发上限" kind="detail" text="进程数取 CPU 核数与任务数较小值，交互模式或单任务回退为 `1`。" />
- **手动控制**：传入正整数可指定工作进程数，传入 `-j 1` 可强制单进程串行执行。
- **环境隔离**：每个工作进程均独立隔离实例、配置、缓存与覆盖率目录。
- **报告汇总**：全部进程结束后，主进程按原始收集顺序汇总标准 `junit.xml`。

## 核对已知失败清单

全量测试完成后，失败用例清单必须与 `.agents/scripts/test_baseline.txt` 按名称一一对应。可以使用以下命令校验：

```sh
.venv/bin/python .agents/scripts/check_test_baseline.py --junit junit.xml --baseline .agents/scripts/test_baseline.txt
```

只读测试使用 `.agents/scripts/test_baseline_readonly.txt`，需要更新已知失败清单时通过 `--update` 参数重新生成。

## 质量检查

### 提交前检查

推送代码前必须对整个仓库运行以下 5 项检查：

| 用途 | 命令 |
| --- | --- |
| 静态检查 | `.venv/bin/ruff check .` |
| 格式检查 | `.venv/bin/ruff format --check .` |
| 注释检查 | `.venv/bin/python .agents/scripts/lint_comments.py` |
| 边界检查 | `.venv/bin/python .agents/scripts/lint_boundaries.py` |
| 版本检查 | `.venv/bin/python .agents/scripts/lint_versions.py` |

### Git 钩子

通过 `pre-commit install` 安装的本机钩子包含 `uv-export`、`ruff-check --fix`、`ruff-format`，以及附带 `--diff HEAD` 参数的 `comment-lint` 和 `boundary-lint`。 <DocHint label="检查范围" kind="limit" text="本机钩子仅校验本次改动行，推送前仍需要对整个仓库执行上述 5 项完整检查。" />

## 分支规范

新功能分支以 `dev/` 为前缀，修复分支以 `fix/` 为前缀，分支名称使用英文。

## 提交规范

- 提交信息使用英文书面语，正文附带实际运行的测试结果、失败用例对比或检查输出。
- 移动文件必须使用 `git mv`。 <DocHint label="兼容入口拆分" kind="tip" text="当根目录保留同名兼容入口导致 git 无法识别重命名时，请拆分为 2 次提交，先仅移动文件，再修改内容。" />
- 修改成员包源码时，必须递增该包 `pyproject.toml` 中的 `version`。 <DocHint label="跳过版本检查" kind="rule" text="无需递增版本号时，在提交末尾添加 `Skip-Version: true` 或 `Skip-Version: <包名>`。" />

## 文档构建工具链

各成员包在导入包目录下维护 `docs/` 目录，通过 `docs/config/global/docs.global.toml` 声明标题、简介与排序权重。入口路径注册在 `pyproject.toml` 的 `[project.entry-points."akaribot.docs"]` 节下。

常用文档管理命令为 `akaribot docs list|build|sync-theme|install-deps|serve|dev|deploy|status|clean`。站点配置位于实例根目录 `docs.toml`，构建产物输出至 `cache/docs/`。

## 相关文档

- 功能模块编写方法，参见[模块开发](module-development.md)。
- 核心公开接口清单，参见[公开 API](public-api.md)。
- 测试框架运行方式，参见[测试框架运行入口](../../../../akari-bot-testing/akaribot/testing/docs/index.md)。
- 包文档元数据字段规范，参见仓库根目录 `docs/package-docs.md`。
