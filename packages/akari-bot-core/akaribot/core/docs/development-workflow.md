---
title: 开发流程
order: 120
tab_group: development-workflow
tab_label: 基础
---

# 开发流程

首次参与仓库开发时，按本页完成环境准备，并了解常用测试命令与代码、文档风格约定。阅读前建议先通过[核心运行时](index.md)了解整体包划分。

## 环境准备

仓库采用 uv workspace 结构，根目录的 `pyproject.toml` 仅声明工作区成员包与工具配置。

首次搭建开发环境时，在仓库根目录执行：

```sh
export UV_CACHE_DIR="$PWD/.uvcache"
uv sync --all-extras --dev
```

说明：

- 依赖缓存与虚拟环境 `.venv` 均保留在工作区目录内。
- 新增依赖必须通过 `--package` 指定具体成员包，例如 `uv add --package akari-bot-core <包名>`。 <DocHint label="锁文件校验" kind="rule" text="CI 使用 `--locked` 安装，`uv.lock` 不一致时会直接失败。" />

## 常用测试命令

日常开发最常用这 2 条测试命令：

| 用途 | 命令 |
| --- | --- |
| 全量测试 | `CI=1 MPLCONFIGDIR=/tmp/mplconfig PYTHONIOENCODING=UTF-8 .venv/bin/python -m akaribot.testing` |
| 单个测试文件 | `.venv/bin/python -m akaribot.testing.run_one packages/akari-bot-core/tests/test_registry.py` |

## 代码风格

- **格式化配置**：Ruff 行宽 120、双引号、目标版本 `py312`，忽略规则以根目录 `pyproject.toml` 为准。导入按标准库、第三方库、项目内部分组。
- **分层导入**：模块与适配器仅从 `akaribot.core.api` 或 `akaribot.core.api.adapters` 导入公开接口。核心内部遇到循环依赖时，在函数内延迟导入或通过专用访问器获取。
- **注释规范**：注释用于解释设计意图与边界约束，连续行注释不超过 3 行，单条不超过 120 个字符。逻辑清晰的代码无需额外注释，非公开 API 无需添加 docstring。

## 文档风格

- **书面中文**：注释、文档与配置说明一律使用书面中文，中英文之间保留空格，标点采用全角符号。
- **人称约定**：面向用户的文案称呼读者为“你”，机器人自称为“机器人”。
- **以当前状态为准**：文档、注释与配置说明仅描述当前行为与约束，历史演进交由 git 记录。因迁移历史数据保留的兼容逻辑需要写明适用范围。

## 下一步

并发测试、已知失败清单核对、质量检查、分支规范、提交规范与文档构建工具链参见[开发流程（进阶）](development-workflow-advanced.md)。
