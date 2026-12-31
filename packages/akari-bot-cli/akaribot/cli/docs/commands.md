# 命令参考

本文整理了 `akaribot` 全部子命令的参数、行为与环境变量，供编写自动化脚本、配置 CI 流程或维护无界面服务器时查阅。

日常交互式操作可直接使用[终端界面](tui.md)，首次部署参见[自搭建指南](self-hosting.md)。

## 全局约定

全局选项必须置于子命令之前。示例如下：

```sh
akaribot --lang en_us init ./bot
akaribot --version
```

- **界面语言**：`--lang zh_cn|en_us` 仅用于切换本次调用的提示文案语言。 <DocHint label="位置限制" kind="rule" text="将该选项置于子命令之后会被视为未知选项。" />
- **实例定位**：操作实例的命令均接受 `--instance` / `-I`。 <DocHint label="解析顺序" kind="detail" text="依次采用明确指定的路径、`AKARI_INSTANCE_DIR` 与向上查找的 `akaribot.toml`。" />
- **机器可读输出**：指定 `--json` 时，命令向标准输出（stdout）输出 JSON，日志统一写入标准错误（stderr）。 <DocHint label="流式命令" kind="detail" text="常规命令输出单行 JSON，`docs dev` 与 `docs serve` 逐行输出事件。\n进度与警告统一写入 stderr。" />
- **跳过确认**：删除、卸载等破坏性操作支持通过 `--yes` / `-y` 跳过交互确认。
- **试运行**：指定 `--dry-run` 时仅输出执行计划。

## 子命令导航

<CliCommandList anchor />

## 常见操作组合

### 创建并启动实例

```sh
akaribot init /srv/akaribot --adapter telegram --adapter web --locale zh_cn
akaribot run --status -I /srv/akaribot
akaribot run -d -I /srv/akaribot
```

`init` 完成后会自动将实例写入注册表，后续在目录外可通过注册名称或 `-I` 指定实例。

### 安装模块

```sh
akaribot module available --kind module -I /srv/akaribot
akaribot module add dice -I /srv/akaribot
```

`add` 将包安装至实例环境。

### 加载模块

```sh
akaribot module load dice -I /srv/akaribot
```

`load` 使模块参与全局命令匹配。在具体群聊或频道中使用前，还需要在对应会话中发送 <CommandInline command="module enable dice" />。

### 配置检查

```sh
akaribot config placeholders -I /srv/akaribot
akaribot config schema --table bot_telegram -I /srv/akaribot
akaribot config set enable true --table bot_telegram -I /srv/akaribot
```

### 冲突排查

```sh
akaribot doctor --strict
```

### 构建文档站点

```sh
akaribot docs list -I /srv/akaribot
akaribot docs build --force -I /srv/akaribot
```

### 预览文档站点

```sh
akaribot docs serve -I /srv/akaribot
```

日常编写文档时优先使用 `akaribot docs dev`，支持文件监听与热更新。

## init

创建实例目录、写入 `akaribot.toml`、安装 core 与适配器并生成最小配置。示例如下：

```sh
akaribot init ./bot --locale zh_cn --adapter telegram --adapter discord
```

<CliCommandOptions command="init" />

<DocHint label="默认适配器" kind="detail" text="未指定 `--adapter` 时默认安装 `telegram`。" /> <DocHint label="互斥选项" kind="rule" text="`--minimal` 与 `--extra` 互斥。" />

## run

启动、停止、重启实例或查看运行状态。未识别的参数会原样传递至 core 的 `run` 入口。

<CliCommandOptions command="run" />

<DocHint label="互斥选项" kind="rule" text="`--foreground` 与 `-d` / `--detach` 互斥，`--stop`、`--restart` 与 `--status` 两两互斥。" /> <DocHint label="日志位置" kind="detail" text="输出写入 `logs/RunConsole_<日期>.log`，进程号写入 `.bot.lock`。" />

## service

将 CLI 安装为系统常驻服务，依据注册表中的开机自动启动与崩溃重启策略监控实例。 <DocHint label="启动策略" kind="rule" text="服务启动时会同时核对自动启动策略与上次运行状态。仅启用崩溃重启的实例在系统启动后保持停止。" />

### `service install`

写入并注册服务单元。 <DocHint label="平台支持" kind="limit" text="macOS 使用 launchd，Linux 使用 systemd 用户单元，Windows 缺少该命令的后端支持。" />

<CliCommandOptions command="service install" />

### `service uninstall`

注销并删除服务单元。

<CliCommandOptions command="service uninstall" />

### `service status`

检查服务单元的安装与注册状态。

<CliCommandOptions command="service status" />

### `service supervise`

由服务单元调用的守护循环。 <DocHint label="退避参数" kind="detail" text="默认每 5 秒检查一次，单个实例最多连续重启 5 次，退避间隔从 2 秒起逐次翻倍。" />

<CliCommandOptions command="service supervise" />

## test

在实例环境中运行 `akaribot.testing`（需要先安装 `akari-bot-testing`，缺失时会输出安装提示）。

<CliCommandOptions command="test" />

<DocHint label="运行环境" kind="detail" text="使用临时配置与内存 SQLite。单个测试可传入包内测试路径。" />

## module

管理模块与适配器的安装、卸载、更新与全局加载。模块从安装到在会话中响应命令依次经过 3 个层级：

1. **安装**：将包写入实例环境。
2. **全局加载**：将模块纳入全局命令匹配。
3. **场景启用**：在目标会话中执行 <CommandInline command="module enable" />。

### `module list`

列出已安装的模块与适配器。

<CliCommandOptions command="module list" />

### `module available`

列出可安装包并标注已安装项。

<CliCommandOptions command="module available" />

### `module add`

解析并安装包，自动补充配置文件并执行数据库迁移。

<CliCommandOptions command="module add" />

### `module remove`

卸载包，默认保留配置与数据。

<CliCommandOptions command="module remove" />

### `module update`

更新指定包，或传入 `--all` 更新全部已安装包。

<CliCommandOptions command="module update" />

### `module status`

查看模块的全局加载状态。

<CliCommandOptions command="module status" />

### `module load`

启用模块的全局加载（保留代码与配置），仅在实例运行期间可用。

<CliCommandOptions command="module load" />

### `module unload`

停用模块的全局加载（保留代码与配置），仅在实例运行期间可用。

<CliCommandOptions command="module unload" />

## config

配置表名以 `config list` 与 `config schema` 输出为准，操作适配器实例表时必须传入带 `-<实例 ID>` 后缀的完整表名。

### `config list`

列出实例已有的配置表。

<CliCommandOptions command="config list" />

### `config schema`

查看指定配置表的字段类型、默认值、配置注释与占位状态。

<CliCommandOptions command="config schema" />

### `config placeholders`

仅统计待填写的占位符，实例仍可正常启动。

<CliCommandOptions command="config placeholders" />

### `config get`

读取单个配置项的值。

<CliCommandOptions command="config get" />

### `config set`

写入单个配置项的值，按模板自动转换类型，并将敏感字段写入对应的 `_secret` 配置表。

<CliCommandOptions command="config set" />

### `config open`

使用环境变量 `VISUAL` 或 `EDITOR` 指定的外部编辑器打开配置文件。

<CliCommandOptions command="config open" />

### `config edit`

输出配置文件路径，并说明 TUI 表单与原始文本模式、外部编辑器以及命令行修改单个配置项 3 种方式。

<CliCommandOptions command="config edit" />

## registry

管理实例软件源索引配置。配置按 CLI 包内 `defaults.toml`、实例 `config/global/registry.global.toml` 与 `config/global/registry.global.json`、旧版 `akaribot.toml` 中保留的 `[registry].sources` 以及实例 `config/registry.toml` 的顺序分层合并。此命令组仅修改用户覆盖层 `config/registry.toml`。

### `registry show`

显示当前实例合并后的软件源索引地址、缓存时长、各字段生效层级与配置文件路径。

<CliCommandOptions command="registry show" />

### `registry set`

设置软件源索引地址列表或本机缓存时长。

<CliCommandOptions command="registry set" />

### `registry add`

向实例软件源索引列表追加或前置一个地址。

<CliCommandOptions command="registry add" />

### `registry remove`

从实例软件源索引列表中移除指定地址，列表中必须至少保留 1 个地址。

<CliCommandOptions command="registry remove" />

### `registry reset`

清除用户覆盖层中的软件源配置并恢复下层默认值。

<CliCommandOptions command="registry reset" />

## db

读写 core 注册的数据表记录。

### `db tables`

列出 core 注册的数据表。

<CliCommandOptions command="db tables" />

### `db status`

查看各成员包的数据库迁移进度与待应用迁移记录。

<CliCommandOptions command="db status" />

### `db rows`

分页读取记录，每页最多 200 条。指定 `-f` 时按 `<列><运算符><值>` 格式过滤记录，`null` 表示空值，支持以下运算符：

- 等值与大小比较：`=`、`!=`、`>`、`>=`、`<`、`<=`
- 包含匹配：`~`、`!~`
- 前后缀匹配：`^`、`$`

命令选项如下：

<CliCommandOptions command="db rows" />

### `db set`

按主键在单次 UPDATE 中更新多列。

<CliCommandOptions command="db set" />

### `db insert`

向指定数据表插入一条记录。

<CliCommandOptions command="db insert" />

### `db delete`

按主键删除记录。

<CliCommandOptions command="db delete" />

## instance

实例注册表默认位于 `~/.akaribot/instances.toml`，可通过环境变量 `AKARIBOT_HOME` 修改所在目录。

### `instance list`

列出本机实例、运行状态与服务策略。

<CliCommandOptions command="instance list" />

### `instance add`

将已存在的实例目录记录至实例注册表。

<CliCommandOptions command="instance add" />

### `instance remove`

从注册表移除记录，保留实例目录。

<CliCommandOptions command="instance remove" />

### `instance use`

将指定实例设为默认实例。

<CliCommandOptions command="instance use" />

### `instance policy`

配置实例的开机自动启动与崩溃重启策略。

<CliCommandOptions command="instance policy" />

## adapter

管理平台适配器实例。 <DocHint label="实例 ID 规则" kind="rule" text="仅限小写字母、数字与下划线，长度 1–24 个字符，创建后不可修改。" />

### `adapter list`

按平台分组列出适配器实例。JSON 输出中的 `installed_platforms` 包含 core 清单中全部已安装平台。

<CliCommandOptions command="adapter list" />

### `adapter peers`

查询运行中实例的 JobQueue 节点连接状态快照。实例不可用或查询失败时仍输出结构化回退说明。

<CliCommandOptions command="adapter peers" />

### `adapter instance add`

生成 `config/bot_<平台>[-<实例 ID>].toml` 并将 `enable` 设为 `false`，供填写登录信息或密钥后再启用。

<CliCommandOptions command="adapter instance add" />

### `adapter instance remove`

仅删除实例配置文件，保留场景与用户数据。

<CliCommandOptions command="adapter instance remove" />

## venv

管理实例虚拟环境的依赖清单与托管模式。

### `venv status`

查看解释器路径、托管模式、已安装包与清单记录。

<CliCommandOptions command="venv status" />

### `venv add`

安装运行库并默认写入实例清单，供重建环境时恢复。

<CliCommandOptions command="venv add" />

### `venv remove`

卸载运行库并默认移出实例清单。

<CliCommandOptions command="venv remove" />

### `venv adopt`

切换为 CLI 托管虚拟环境，复制并校验完成后再移除源环境中的包。

<CliCommandOptions command="venv adopt" />

### `venv release`

解除 CLI 托管，将已安装包迁移回当前环境。

<CliCommandOptions command="venv release" />

### `venv recreate`

按清单重建虚拟环境，用于 Python 次版本升级后修复环境。

<CliCommandOptions command="venv recreate" />

## workspace

移动克隆的源码仓库目录后，同步实例记录的工作区根目录，并将虚拟环境中的可编辑安装指针更新至新路径。 <DocHint label="改写范围" kind="detail" text="更新 `[dev] workspace_root` 与可编辑安装元数据，缺少同名包则标记为 `unknown`。" />

### `workspace show`

查看已记录的工作区根目录、检测路径与可编辑安装指针的同步状态。

<CliCommandOptions command="workspace show" />

### `workspace set`

写入工作区根目录并同步可编辑安装指针。明确指定的路径必须为工作区根目录本身。

<CliCommandOptions command="workspace set" />

## doctor

检查多实例间的端口冲突、重复登录信息以及缺少对应适配器的孤立配置。 <DocHint label="检查范围" kind="limit" text="此命令仅覆盖上述 3 项检查，网络、依赖版本与文档工具链分别由运行、安装与文档子命令负责。" />

<CliCommandOptions command="doctor" />

## new

生成模块或适配器脚手架并初始化 Git 仓库。默认直接安装至当前实例并启用全局加载与自动启动，仅生成文件时传入 `--no-add`。

### `new module`

生成功能模块包脚手架。

<CliCommandOptions command="new module" />

### `new adapter`

生成平台适配器包脚手架。

<CliCommandOptions command="new adapter" />

## docs

汇总已安装包的 `docs/` 生成并构建 VitePress 站点，站点配置位于实例根目录 `docs.toml`。完整配置与主题说明参见[文档引擎](docs-engine.md)。

### `docs list`

列出参与构建的包、分类、页面与目录警告。

<CliCommandOptions command="docs list" />

### `docs build`

生成站点源码并调用 VitePress 构建。

<CliCommandOptions command="docs build" />

### `docs sync-theme`

将主题模板子模块（submodule）同步至远程最新提交，父仓库的子模块指针（gitlink）保持未暂存状态。

<CliCommandOptions command="docs sync-theme" />

### `docs install-deps`

仅安装主题所需的 Node 依赖。

<CliCommandOptions command="docs install-deps" />

### `docs serve`

构建站点并启动本机静态预览服务器，按 `Ctrl+C` 键停止。

<CliCommandOptions command="docs serve" />

### `docs dev`

监听文档、片段与主题变动，增量同步变更文件至 `cache/docs/dev` 并运行开发服务器。

<CliCommandOptions command="docs dev" />

### `docs deploy`

将站点发布至 Vercel 或 S3。 <DocHint label="部署密钥" kind="rule" text="部署密钥仅从环境变量读取。" /> <DocHint label="S3 清理" kind="limit" text="指定 `--delete` 时仅在 S3 目标下清理远程多余对象。" />

<CliCommandOptions command="docs deploy" />

### `docs status`

查看工具链状态、构建校验信息与部署记录。

<CliCommandOptions command="docs status" />

### `docs clean`

清空 `cache/docs` 目录。

<CliCommandOptions command="docs clean" />

## tui

启动终端交互界面。详情参见[终端界面](tui.md)。

<CliCommandOptions command="tui" />

<DocHint label="临时覆盖" kind="detail">偏好保存在 `~/.akaribot/tui.toml`，启动选项参见[终端界面](tui.md)或 `akaribot tui --help`。</DocHint>

## logs

读取实例 `logs/` 目录下最新日志（文件名形如 `<进程>[_debug]_<日期>.log`）。

<CliCommandOptions command="logs" />

## migrate

从旧版单仓库项目迁移配置、数据与资源至新实例目录。示例如下：

```sh
akaribot migrate legacy <旧项目> -I <新实例目录> --dry-run
```

<CliCommandOptions command="migrate legacy" />

<DocHint label="目录要求" kind="rule" text="旧项目必须包含 `bot.py`、`core/`、`modules/` 与 `config/config.toml`。" /> <DocHint label="迁移报告" kind="detail" text="迁移过程仅读取旧目录且支持重复执行，迁移报告写入新实例根目录下的 `migration-report.md`。" />

## 环境变量

<FactList source="cli.env_vars" />

`AKARI_CONFIG_PATH` 由 CLI 在启动 core 子进程时自动注入，通常无需手动设置。

## 退出码

<FactList source="cli.exit_codes" />

## 相关文档

- [CLI 与 TUI 概览](index.md)
- [自搭建指南](self-hosting.md)
- [终端界面](tui.md)
- [文档引擎](docs-engine.md)
