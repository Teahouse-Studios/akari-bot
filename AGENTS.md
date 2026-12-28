# AGENTS.md

本文是开发流程大纲，写明工作顺序与每一步参考的文档。仓库约定按主题分列在 `docs/agents/`，领域手册是各成员包的 `docs/` 页面，路由表在 `.agents/skills/akaribot-dev/SKILL.md`。

## 工作流程

### 一、读技能

先阅读 `.agents/skills/akaribot-dev/SKILL.md`。路由表将任务映射至对应文档页，强制规则列出必须遵守的约束。任务涉及多个领域时逐个查阅，避免凭记忆编写接口。

### 二、确定作用范围

明确列出本次需要改动的成员包、源码文件、文档页、测试用例与 Fixture，并确认是否需要新增本地化条目与配置注释。范围中存在不确定的文件时应先搜索确认。

跨包改动前先确认依赖方向。模块与适配器仅导入 `akaribot.core.api`，CLI 与 core 仅通过子进程通信（参见 `docs/agents/architecture.md`）。

### 三、规划内容方案

- 行为改动：先使用 `grep` 查找现有用例，已覆盖则扩展原用例，未覆盖再新增（参见 `docs/agents/testing.md`）。
- 文档改动：确认内容应写入的页面。包内 `docs/` 与 `docs/agents/` 分工不同，均仅描述当前状态。
- 执行方案：细化至可直接执行的程度，写明需要改动的文件、修改步骤与验证命令。涉及多个成员包或多种文件类型时，先明确各步骤的先后顺序，避免中途返工。

### 四、编写内容

编写前先阅读同目录的既有写法，保持术语与结构一致，并遵守 `docs/agents/conventions.md` 中的以下约定：

- 注释解释为什么，含义清楚的代码省略注释。docstring 仅用于公开接口。
- 文档、注释与配置说明仅描述当前状态，避免“原本是 X，现在改为 Y”这类对照表述。
- 面向用户的固定文案使用 `I18NContext`，条目仅写入所属包的 `locales/zh_cn.json`。
- 中文排版要求中英文之间留空格，使用全角标点，称呼用户为“你”，机器人自称“机器人”，第三人称使用“它”。

编写注释与 docstring 时按“注释书写提示词”一节执行。

### 五、文风审核

正文修改完成后，派发子代理专门审查文风。子代理读取文风卡压缩版，对本次改动的语句逐句核对，仅输出报告并保持文件原样。

派发时使用以下提示词：

```text
任务：审核本次改动的中文文风，只报告，不修改文件。

先读 docs/style-cards/akaribot-stylecard.compact.md，按其中的 S1 至 S18 与词表逐句核对。

审核范围：
- git diff --name-only 列出的已跟踪文件；
- 未跟踪的新文件，即 git status --short 中以 ?? 开头的路径；
- 只看本次改动的行及其上下文，不审全文。

审核对象：文档正文、代码注释、docstring、locales/zh_cn.json 中的文案、提交信息草稿。

不评价冻结区：代码块、字符串字面量、表格结构与行列、front matter、组件标签与属性、示例对话、
上游副本与数据文件。

输出每条一行：
文件:行  原句 ⇒ 建议句  [命中：S 编号或词表分节]

同一处问题只报一次，按文件分组。末尾一行写结论：无问题，或需改 N 处。
```

收到报告后逐条判断。采纳的修改项完成后，仅对已修改的行再次核对。未采纳的修改项需要写明理由。

### 六、提交前验证

提交前依次运行以下 5 道检查：

```bash
.venv/bin/ruff check . && .venv/bin/ruff format --check .
.venv/bin/python .agents/scripts/lint_comments.py
.venv/bin/python .agents/scripts/lint_boundaries.py
.venv/bin/python .agents/scripts/lint_versions.py
```

说明：

- 5 道检查均覆盖整个仓库，任何一项未通过均不得提交。
- 全量用例的失败清单应与 `.agents/scripts/test_baseline.txt` 按名称一一对应。
- 包内存在源码改动时，需要升级该包的 `version`，或在提交信息最后一段添加 `Skip-Version: true`、`Skip-Version: <包名>[, <包名>]`。
- 修改 `pyproject.toml` 中的 `version` 后必须执行 `uv lock`，使 `uv.lock` 记录的成员包版本保持同步。
- 禁止擅自提交，改动保留在工作区，等待用户检视（参见 `docs/agents/release.md`）。

## 注释书写提示词

提示词按 `docs/style-cards/akaribot-stylecard.compact.md` 的 S2、S3、S8、S8.1、S9、S11、S13、S17 与词表整理，细节以该文件为准，其余注释约定参见 `docs/agents/conventions.md`。编写行注释、docstring 与配置注释时，默认按以下提示词约束草稿：

```text
任务：为本次改动编写或修改注释。只改注释行，不改代码逻辑、字符串字面量与测试断言。

范围：行注释、docstring、配置注释、常量说明。docstring 仅用于公开接口。

内容
- 解释为什么，不复述代码已写明的动作。含义清楚的代码不写注释。
- 仅描述当前状态，不写“原本是……”“改为……后”“不再……”“暂时”“待补”“后续会”。
- 不解释“不做什么”，也不写“禁止由……推断”“不作为 / 不视为 / 不构成 / 不属于 / 与……无关”等防御性定性句。确有约束时正面写清依据、条件与结果。
- 公开接口的 docstring 只写用途、参数与返回值，不复述签名。
- 配置项注释只描述用途，不写技术细节。
- 常量写清它约束什么，如“单次命令最长等待 5 秒”，不写“超时 5 秒”。
- 不新增未核实的行为、参数或默认值。

句子
- 单条不超过 120 个字符，连续行注释不超过 3 行。写不下就抽取为独立函数，或把说明移到文档页。
- 一句写一件事，不用分号串 2 句，不用“xxxx：yyyy”说明式冒号。
- 完整中文陈述句的行注释必须以中文句号“。”结尾。
- 数值与单位之间留空格，如“50 ms”“1000 s”。

用词
- 书面语，不出现“我们”“你”，直陈对象、条件与结果。
- 不用“做/进行 + 动词”，直接用具体动词。
- 排他限制用“仅”，不用“只允许”“只能”“只会”。判断类型或状态写“是否为”。
- 用“必须”“通过”或“由”，不用单字“须”“经”。
- 不压缩成电报体，“落盘”“落库”“未装”“仓库根”按书面语展开。
- 指代当前函数或方法写“该函数”“该方法”，不写“本函数”“本方法”。
- 注释不展开缩写，AST、RPC、ORM 等维护者语境已清楚。
- 内部逻辑注释不泛化称“用户”，按实际客体写“手动键入”“当前输入操作”“弹窗确认”。

格式
- 不加装饰性分隔线，不写“===== 配置 =====”这类分组注释，分组靠文件与函数结构。
- 测试用例 docstring 不用“模块/类: 测试内容”，写成“core.loader 模块加载器测试”。

不写比喻、拟人、感叹号与表情符号。
```

编写完成后运行 `.venv/bin/python .agents/scripts/lint_comments.py`，该脚本检查新增与修改的行。机械项由脚本拦截，表达与内容项在第五步“文风审核”中按文风卡压缩版复核。

## 常用命令

以下为环境准备与测试运行的常用命令：

```bash
export UV_CACHE_DIR="$PWD/.uvcache"
uv sync --all-extras --dev

.venv/bin/python -m akaribot.testing.run_one packages/akari-bot-core/tests/test_registry.py   # 运行改动相关的用例
.venv/bin/python -m pytest .agents/scripts/tests .github/scripts/tests tools/tests            # 运行仓库级脚本测试
.venv/bin/python -m pytest packages/akari-bot-core/tests                                      # 运行指定包的 pytest 用例
CI=1 MPLCONFIGDIR=/tmp/mplconfig PYTHONIOENCODING=UTF-8 .venv/bin/python -m akaribot.testing       # 运行全量测试，默认启用 -j auto 并发
CI=1 MPLCONFIGDIR=/tmp/mplconfig PYTHONIOENCODING=UTF-8 .venv/bin/python -m akaribot.testing -j 1  # 运行全量测试，单进程串行
```

## 文档索引

| 内容 | 位置 |
| --- | --- |
| 环境搭建、命令、检查项、分支与提交 | `packages/akari-bot-core/akaribot/core/docs/development-workflow.md` |
| 领域路由表与强制规则 | `.agents/skills/akaribot-dev/SKILL.md` |
| 包布局、导入边界、CLI 子命令 | `docs/agents/architecture.md` |
| 文档、注释、i18n、TUI、CLI 分工 | `docs/agents/conventions.md` |
| 可自动生成的文档内容与组件 | `docs/agents/generated-content.md` |
| 用例编写与运行 | `docs/agents/testing.md` |
| 已知陷阱 | `docs/agents/pitfalls.md` |
| 提交授权、版本尾注、重命名 | `docs/agents/release.md` |
| 文风卡压缩版（注入用） | `docs/style-cards/akaribot-stylecard.compact.md` |
| 文风卡原版 | `docs/style-cards/akaribot-stylecard.md` |
| 页面结构卡 | `docs/style-cards/akaribot-structure.md` |
| 包文档规范 | `docs/package-docs.md` |
| 从旧版迁移 | `docs/migrating-to-packages.md` |
| 各成员包领域手册 | `packages/*/akaribot/**/docs/` |
