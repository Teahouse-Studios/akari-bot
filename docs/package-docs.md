# 包文档编写指南

本文说明成员包文档的目录结构、元数据配置、主题组件与编写规范。

仓库内每个可安装包都在各自的导入包目录下包含 `docs/` 目录。文档引擎收集各成员包文档目录并合并构建为 VitePress 站点，同一文档入口配置同时供 `akaribot docs list` 与站点构建使用。

为成员包接入文档站点通常仅需 4 步：

1. 在导入包根目录下新建 `docs/index.md`（模块包可按需补充 `development.md`）。模块包存在该文件时，`module()` 会在运行时自动标记该模块有在线文档，供 `~help` 展示文档链接。
2. 在 `docs/config/global/docs.global.toml` 中声明标题、简介与侧边栏分类。
3. 在 `pyproject.toml` 的 `[project.entry-points."akaribot.docs"]` 中注册文档入口。
4. 运行 `akaribot docs list` 检查收录与告警，再通过 `akaribot docs dev` 实时预览效果。

## 目录位置

文档引擎仅收集位于**导入包根目录**下的 `docs/` 目录。发现过程按 `akaribot.docs` entry point 的导入路径静态定位包目录，直接读取静态文件，因此 `docs/` 必须随 wheel 分发。

模块包的标准目录结构如下：

```text
packages/akari-bot-module-my/
├── pyproject.toml
└── akaribot/modules/my_module/
    ├── __init__.py
    └── docs/
        ├── config/
        │   ├── global/docs.global.toml
        │   └── docs.toml
        └── index.md
```

`akaribot/`、`akaribot/modules/` 是 PEP 420 命名空间目录，禁止放置 `__init__.py`。`docs/` 下仅存放 Markdown、图片、`.txt` 与 `.pdf` 附件以及 `docs/config/` 中的元数据文件，避免提交构建产物或缓存。

## `docs/config/global/docs.global.toml`

该文件是包文档元数据的默认层。包内可以再放置 `docs/config/docs.toml`，按同名键覆盖默认值。2 个位置都接受 JSON 文件，文件名分别为 `docs.global.json` 与 `docs.json`。若缺少 `docs/config/` 则回退读取兼容路径 `docs/doc.toml`。

| 字段 | 说明 |
| --- | --- |
| `schema` | 固定为 `1`。默认按 `1` 处理，其他值会导致整个文件被忽略 |
| `title` | 站点标题与侧边栏名称。默认使用导入路径的最后一段。模块文档使用模块名称，避免描述性标题 |
| `summary` | 一句话简介。默认读取包元数据的 `Summary` |
| `order` | 排序权重，从小到大。默认 500，非整数按 500 处理并触发告警 |
| `hidden` | 为 `true` 时在目录中隐藏该包 |
| `overview` | 为 `false` 时不生成包级概览页。导航与分组链接指向第一页，侧边栏直接列出页面。默认 `true` |
| `kind` | 覆盖分组，可选 `core`、`builtin`、`cli`、`testing`、`module`、`adapter`、`asset` 等 |
| `category` | 侧边栏分类，仅接受单个字符串。默认不分类 |
| `category_order` | 分类在侧边栏中的排序权重，从小到大。同一分类的文档以各自声明为准 |
| `logo` | 相对包目录的图片文件，作为站点顶栏标志的候选。多个包声明时优先采用目录顺序靠前的项 |
| `avatar` | 相对包目录的图片文件，作为命令对话示例中的机器人头像。多个包声明时优先采用目录顺序靠前的项 |
| `[locales.<标签>]` | 该语言的 `title` 与 `summary`。未列出的语言沿用默认值 |

若 `logo` 或 `avatar` 指向包目录之外，或对应文件不存在，生成器会忽略该项并触发告警。若 `category` 配置为数组或其他非字符串类型，生成器同样会忽略该项并触发告警。

同一分类的包在侧边栏放入同一 2 级分组。`category_order` 仅控制分类之间的顺序，包在分类内仍按 `order`、标题与 key 排序。

`overview = false` 适用于直接以多页面形式呈现的包。生成器会跳过 `index.md` 与包根目录链接。

`nav`、分组页与包入口指向该包按 `order` 与路径排序后的第一页，侧边栏仅列出页面。分组内仅包含 1 个无概览页的包时，侧边栏省略重复的包标题。

未填写 `kind` 时，生成器按包 key 推断分组：

- `core`、`builtin`、`cli`、`testing`：保持原样。
- `module-*`、`adapter-*`、`assets-*`：分别归入模块、适配器与资源分组。
- 其他 key：归入 `library`。

分组控制导航入口与所在分组页的位置，因此第三方模块包与适配器包建议使用 `module-` 与 `adapter-` 前缀。

## 模块属性卡

`docs/config/global/docs.global.toml` 支持使用 `[[meta.modules]]` 声明页首属性卡，生成器会将其渲染为 `ModuleMeta` 组件，无需在 Markdown 中手写标签。

当前仓库的模块文档省略该表，因为模块名称、别名与权限已配置在每条命令的 `CommandUsage` 上，页首无需重复展示。第三方包需要概览表时仍可按以下格式声明：

```toml
[[meta.modules]]
name = "maimai"
aliases = ["mai"]
type = ["command"]
permission = "public"

[[meta.modules]]
name = "maimai-regex"
aliases = ["maimai_regex", "mai_regex"]
type = ["regex"]
permission = "public"
```

| 字段 | 说明 |
| --- | --- |
| `name` | 模块名称，必填 |
| `aliases` | 模块别名 |
| `type` | 能力类型，可选 `command`、`regex`、`rss`、`event` |
| `permission` | 模块级权限，可选 `public`、`admin`、`superuser`、`base_superuser` |
| `platforms` | 允许使用的平台键，例如 `QQBot|Group` |
| `excluded` | 排除的平台键 |
| `forced` / `hidden` | 强制启用 / 已隐藏 |
| `note` | 卡片上的补充说明 |

属性卡描述模块级信息。命令级权限配置在每条命令的 `CommandUsage` 上。单个包注册多个模块时按声明顺序列出。

## 站点主题

站点主题由实例 `docs.toml` 的 `[theme].source` 选择：

```toml
[theme]
source = "auto"   # auto | bundled | file:<模板路径>
```

- **主题解析**：`auto` 依次查找实例根目录的 `akari-bot-docs-template`、`vendor/akari-bot-docs-template`、`docs-theme` 与仓库内子模块（submodule），均未找到时回退至 CLI 内置的 `bundled` 主题。
- **主题清单**：外部模板通过根目录 `docs-theme.json` 声明主题目录、VitePress 与 Node.js 版本以及依赖，引擎仅静态复制主题目录。
- **更新主题**：主题源码位于 `vendor/akari-bot-docs-template` 子模块，日常更新运行 `akaribot docs sync-theme`。
- **安装依赖**：依赖变化时运行 `akaribot docs install-deps`。

外部模板的组件使用 Material 3 Expressive（M3E）配色变量，外观会随读者的主题色、深色与浅色模式以及对比度设置自动变化。组件仅在构建后的站点中渲染，直接在 Markdown 阅读器中会显示为标签。

## 文档组件

`akari-bot-docs-template` 的主题内置以下组件，所有包文档都可直接使用：

| 用法 | 说明 |
| --- | --- |
| `<ModuleMeta :modules="[{ name: 'my' }]" />` | 模块属性卡。声明了 `[[meta.modules]]` 时由生成器自动注入，无需在 Markdown 中手写 |
| `<NoticeBox type="tip">提示内容</NoticeBox>` | 提示框，`type` 可选 `info`、`tip`、`warning`、`danger`、`example`、`help`、`deprecated` |
| `<ModuleAlias names="wiki_start_site,wks" />` | 模块级命令别名列表，支持省略 `names` 并在构建阶段从源码自动补齐。单命令别名在 `CommandUsage` 上声明，避免在此处重复 |
| `<ModuleConfigFields table="module_my" />` | 渲染配置表标题栏（含表名、密钥表标识与文件位置角标）及字段说明表，自动推断只读默认层 `config/global/<基础名>.global.toml` 与用户覆盖层 `config/<基础名>.toml` |
| `<ModuleConfigFields table="bot_discord" instance="discord" />` | `instance` 在表头追加适配器多实例角标，说明多实例新增命令与实例配置文件路径 |
| `<ModuleConfigFields table="module_my_secret" />` | 自动去除 `_secret` 后缀推断密钥表文件路径，也可通过 `file` 或 `global-file` 覆盖路径 |
| `<ModuleData tables="module_a,module_b" />` | 模块数据表列表，支持省略 `tables` 并在构建阶段从 `manifest.toml` 自动补齐 |
| `<ModuleData tables="module_a,module_b" :list="false" />` | 渲染模块数据表列表，正文随后用表格列出表结构时仅显示数量 |
| `<PackageDependencies package="akari-bot-module-my" />` | 运行依赖列表。构建时读取包元数据的 `Requires-Dist`，跳过 `extra` 可选依赖，按包 key 与分发名索引 |
| `<ModuleConfigFields table="module_my" />` | 配置字段表。构建时解析包内 `config.py`（或核心包的 `config/*.py`）与 `locales/zh_cn.json` 的 `config.comments`，渲染字段、类型、默认值与说明，正文无需手写字段副本。表名不存在时显示提示 |
| `<AdapterCapabilities adapter="satori" />` | 适配器能力表，省略 `adapter` 时渲染全部适配器的矩阵。数据来自包内 `features.py` |
| `<CliCommandOptions command="module add" />` | CLI 子命令的用法行与选项表，数据由命令树在构建阶段自省获取。组件文字取自 `generated.labels` |
| `<CliCommandList group="docs" />` | CLI 命令组或全部顶级子命令速查，支持 `format="table|list|inline"` |
| `<PackageCatalog group="module" categorized />` | 渲染模块、适配器、内置模块或资源包清单。传入 `package` 时自动列出该多模块包提供的子模块 |
| `<DocMetric name="modules" />` | 内联实时统计数字，支持全局计数与点分源码指标（清单参见 `docs/agents/generated-content.md`） |
| `<FactList source="core.hook_points" />` | 渲染从源码静态采集的结构化数据表或列表（固定 `source_id` 清单参见 `docs/agents/generated-content.md`） |
| `<CommandUsage usage="wiki set <wikiurl>" :params="['wikiurl=站点地址，会解析为 API 地址']" permission="admin" :aliases="['wiki_start_site']" :options="[{flag: '-l', desc: '只列未完成项'}]" />` | 命令权限、别名、用法与选项说明。`params` 解释参数并渲染悬浮提示，按括号区分必填（尖括号）与可选（方括号）。前缀取自 `command_prefix` 首项，可由 `prefix` 覆盖。`type` 仅用于正则、订阅等非前缀触发方式。`platforms` 与 `excluded` 标注可用与排除平台，填写平台键（例如 `QQBot`、`QQ|Group`、`Web`）或展示文案（`excluded` 渲染为“Web 不可用”） |
| `<CommandInline command="module enable <模块名称>" />` | 行内会话命令。构建阶段按实例 `site.command_prefix` 或核心配置 `[config].command_prefix` 首项展开为标准 Markdown 行内代码（无可用前缀时回退至 `~`），可通过 `prefix` 属性覆盖单个命令的前缀 |
| `<ChatExample scope="qq.group" :messages="[{ role: 'user', text: '~module enable dice' }, { role: 'bot', key: 'core.message.module.enable.success', params: { module: 'dice' } }]" />` | 构建阶段 i18n 对话示例（推荐用于机器人固定文案回复）。机器人消息支持单个键（`key` 与 `params`，值支持标量或嵌套 `{ key, params?, scope? }`）、行内拼接 `parts` 与多行拼接 `lines`（可混排图片与纯文本），并按 `scope` 解析 `{TERM:...}` 术语。参数值应贴近真实使用情景 |
| `<ChatExample :log="['用户：~wiki 词条', '机器人：查询结果…']" />` | 纯文本对话示例，适用于纯动态计算结果、百科正文、纯图片与教学虚构示例。`log` 每行以“用户：”或“机器人：”开头，无前缀的行续接上一条气泡。`〰〰〰` 渲染为波浪分隔线，`--- 文字 ---` 或 `〰〰〰 文字 〰〰〰` 渲染为带居中文字的分隔线 |
| `<ChatExample :messages="[{ role: 'bot', text: '**成功**', markdown: true }]" />` | 需要明确指定角色或 Markdown 渲染时使用，优先于 `log`。`role` 支持 `user`、`bot` 与 `divider`（`text` 非空时居中显示文字），`markdown` 为 `true` 时气泡内按 Markdown 渲染 |
| `<ChatExample caption="群聊示例" bot-avatar="./avatar.png" :image-width="240" />` | 气泡上方的说明（支持 `:caption="{ key, params? }"`）、机器人头像与示例内图片宽度。未设置头像时使用站点配置的头像 |
| `<ChatExample :messages="[{ role: 'bot', text: '已启用', hint: '仅对当前会话生效' }, { role: 'divider', text: '10 分钟后', hints: [{ label: '规则', kind: 'rule', text: '超时后需要重新触发' }] }]" />` | 气泡级说明角标。`:messages` 与 `:buttons[].messages` 中的 `user`、`bot`、`divider` 项均支持 `hint`（字符串或 `{ label?, title?, text, kind? }`）或 `hints` 数组，并在构建阶段展开其中的 i18n 键 |
| `<DocHint label="细节" title="默认路径" kind="detail" text="默认读取 `docs.toml`" />` | 行内渐进展开角标，`kind` 可选 `detail`、`tip`、`rule` 与 `limit`（默认标签分别为“细节”“提示”“规则”“限制”）。`text` 支持行内反引号代码、Markdown 链接 `[标签](地址)`（引擎自动改写相对 `.md` 链接）以及 `\n` 或直接换行实现多段换行（`<ChatExample>` JS 字符串同样使用 `\n`），避免原始 HTML 标签，`position` 可选 `above`、`below`、`above-after`、`below-after`（默认 `above`）。浮层无关闭按钮，桌面端悬停或单击展开并支持点击外部或按 `Esc` 关闭，移动端（`<= 640px`）弹出底部模态抽屉，点击遮罩或下滑关闭。需要嵌套 `CommandInline` 时使用插槽形式 `<DocHint label="提示" kind="tip">...</DocHint>`，插槽内的占位符必须用反引号包裹，表格单元格内仅使用自闭合形式且避免未转义竖线 |
| `<ChatExample :buttons="[{ label: { key: 'my.btn.detail' }, reply: '用户：~wiki 词条' }]" />` | 消息下方的操作按钮，`label`、`loading`、`reply` 均支持字符串或 `{ key, params?, scope? }`，点击后将 `reply` 或 `messages` 追加至对话末尾。`oneShot` 为 `true` 时点击后禁用同组其余按钮。`:buttons` 仅用于命令实际返回的交互按钮，多场景分支或后续操作步骤应使用带文字的 `divider` 分隔行 |
| `<ChatExample :card="{ title: '歌曲名', description: '歌手', url: 'https://example.com' }" />` | 机器人回复末尾的卡片消息 |

内置 `bundled` 主题提供简化呈现，与外部模板的主要差异如下：

- **同名基础组件**：提供 `ModuleMeta`、`ModuleAlias`、`ModuleData`、`NoticeBox`、`CommandUsage`、`ChatExample`、`DocHint`、`PackageDependencies`、`ModuleConfigFields`、`AdapterCapabilities`、`CliCommandOptions`、`CliCommandList`、`PackageCatalog`、`DocMetric` 与 `FactList` 的基础实现。
- **仅外部模板支持**：`CommandUsage` 的 `params` 悬浮提示与 `platforms` / `excluded` 平台徽章。
- **`DocHint` 实现差异**：外部模板基于 `@m3e/web` 的 `m3e-rich-tooltip` 渲染。内置主题使用 VitePress CSS 变量与 `Teleport` 浮层渲染，无 `@m3e/web` 依赖。2 套主题均省略关闭按钮，桌面端支持悬停、单击固定、点击外部与按 `Esc` 关闭，移动端（`<= 640px`）使用底部模态抽屉并支持点击遮罩或下滑关闭，同时支持 `ChatExample` 的气泡级 `hint` / `hints` 角标。
- **`ChatExample` 差异**：内置主题按纯文本渲染气泡并隐藏头像，图片点击后在新标签页打开。

跨多个页面重复出现的固定说明段落（例如开发者提示、适配器出站代理规则、开放平台公共参考链接）统一存放在 `packages/akari-bot-cli/akaribot/cli/docs_engine/snippets/` 下。生成站点时这些片段会复制至 `_snippets/`，页面通过单独成行的 `<!-- @include: @/_snippets/<文件名>.md -->` 引入。

属性卡由生成器注入，其他组件按需使用，正文仍以 Markdown 为主。数据流向、进程内状态这类补充说明放在卡片之后的正文段落中。

## 模块页面结构

模块文档通常分为“使用方法”和“安装与开发”2 部分，按读者划分内容。

内置模块省略包级概览页，每个模块各自独立成页。页面文件名使用模块名称，其中 `update&restart` 命名为 `update-restart.md`。

导航默认进入第一页。侧边栏直接列出命令模块与配置、工具页面，非命令钩子页面归入“钩子”子菜单。

- `index.md` 是使用说明，面向使用者。仅说明模块用途、触发方式、返回内容及用户可见的限制与提示（安装命令、配置字段、数据表、依赖与内部实现均归入开发页）。
- 模块有多个子命令组时使用 `##` 分组，命令仍使用 `###`，独立成节并保留在同一页面内。
- 对话示例使用默认前缀 `~`，仅展示仓库默认配置下可直接使用的结果。需要图片结果时使用 `![说明](相对路径)` 引用包内图片，图片存放在包内 `docs/` 目录下。
- 配置项有表时使用 `ModuleConfigFields` 展示字段与文件位置角标，无配置项时直接写“模块没有配置项。”。数据表使用 `ModuleData`，模块级别名使用 `ModuleAlias`。每项仅说明 1 次，避免在每条命令上重复。
- 仓库内置模块的 `docs/config/global/docs.global.toml` 默认省略 `[[meta.modules]]`，页面顶部无需展示模块清单表。第三方包仍可声明该表以渲染页首属性卡。

生成器会将同一模块目录下的页面视为同级页面。使用 `akari-bot-docs-template` 时，侧边栏仅显示 1 个模块条目，条目名称使用模块名称。

有概览页时默认打开“使用方法”页，无概览页时默认打开第一页。`development.md` 的标签默认为“安装与开发”，可由实例 `docs.toml` 的 `[labels]` 覆盖，并通过标签栏切换访问。

内置回退主题省略标签栏，开发页作为常规页面在侧边栏直接列出。

## 页面文件

文档目录中的每个 Markdown 文件对应 1 个页面，文件名小写、使用连字符分词。

页面标题默认提取正文中的第一个一级标题（跳过代码块），无一级标题时使用文件名。

包有概览页时 `index.md` 始终排在最前，无概览页的包按 `order` 与路径排序。

文档目录允许收录的文件后缀包括 `.md`、`.png`、`.jpg`、`.jpeg`、`.gif`、`.svg`、`.webp`、`.avif`、`.txt`、`.pdf`，其他后缀的文件会被忽略。文档目录中的符号链接不得指向目录之外。

## front matter

页面可按以下格式添加 front matter：

```markdown
---
title: 命令
order: 20
description: 常用命令与参数。
submenu: 钩子
---

# 命令
```

引擎解析 `title`、`order`、`description`、`submenu`、`tab_group` 与 `tab_label` 6 个单行键值对（仅接受标量，跳过列表或嵌套结构），分别用于标题、排序、简介、侧边栏分组、页内标签组与标签名称。其余键原样保留并交由主题读取，例如首页的 `hero`。

`submenu` 将同一包内取值相同的页面归入同一无链接的 2 级分组，分组名称即字段值。未设置该字段的页面仍在包下直接列出，2 级分组排在未分组页面之后。

`tab_group` 将同一包内取值相同且至少包含 2 个页面的同级文档合并为页内标签组（例如“基础”与“进阶”），按 `order` 与路径排序。`tab_label` 指定该页在标签栏中的名称，省略时使用 `title`。外部 M3E 主题在侧边栏展示单个条目并渲染页首标签栏，内置 `bundled` 主题在侧边栏嵌套列出并在页首渲染回退标签栏。

## 声明 entry point

在包的 `pyproject.toml` 中声明 `akaribot.docs`，名称为 key，值为导入路径：

```toml
[project.entry-points."akaribot.docs"]
module-my-module = "akaribot.modules.my_module"
```

- key 确定 URL、生成目录名与默认分组，必须匹配 `[A-Za-z0-9][A-Za-z0-9._-]*`。
- 值仅截取 `:` 之前的导入路径。填写为 `akaribot.modules.my_module:app` 也按包路径处理。
- key 重复时，排序靠后的条目会被忽略并触发告警。包已安装但 `docs/` 不存在或缺少 Markdown 页面时，系统会跳过该包并记录告警。
- entry point 仅在安装时写入包元数据。可编辑安装的包若在安装之后才声明 `akaribot.docs`，发现过程会按源码 `pyproject.toml` 的声明补充收录该包并触发告警。
- 重新安装可刷新元数据，工作区实例可运行 `akaribot module update --all`。按源码补充收录的回退逻辑仅适用于可编辑安装的包。

`akaribot.core` 与 `akaribot.modules.core` 分别以 `core`、`builtin` 提供文档。CLI 的 `cli` 条目由命令行工具自身合并。

## 构建命令

`akaribot docs` 提供文档目录查看、主题同步、依赖安装、本机预览、开发热重载、站点构建、部署、状态查询与清理等子命令。完整子命令列表与选项参见 `packages/akari-bot-cli/akaribot/cli/docs/docs-engine.md`，或直接运行 `akaribot docs --help`。

构建依赖 Node.js 与 `npm`，版本要求和依赖安装方式均由主题清单声明。其中 `install_mode` 为 `ci` 时执行 `npm ci`（内置主题采用此模式），为 `install` 时执行 `npm install`（`akari-bot-docs-template` 采用此模式）。

## 生成产物

生成产物与状态文件默认位于以下路径：

- `cache/docs/src`：生成的站点源码。
- `cache/docs`：Node.js 工具链与 `node_modules`。
- `cache/docs/site`：站点构建输出（可由 `build.out_dir` 覆盖）。
- `.docs/state.json`：构建校验信息与部署记录。

部署目标配置在实例根目录 `docs.toml` 的 `[deploy]` 段。部署密钥仅从环境变量读取，保持配置文件与状态文件无敏感信息。基础路径默认为 `/`，环境变量 `AKARIBOT_DOCS_BASE` 优先。

## 编写规则

- **简体中文**：包内文档仅使用简体中文。面向用户的固定文案仍使用 `I18NContext`。禁止为文档创建或修改 `locales/` 下 `zh_cn.json` 以外的语言文件，翻译由 Weblate 自动提交。
- **仅描述当前行为**：省略历史演进，变更历史由 git 记录。
- **段落不手动折行**：每个段落写在同一行，由渲染器自动换行。中文没有词间空格，源码中的手动换行会在页面上产生多余空格。
- **一级标题开头**：每页以 `# 标题` 开始，标题与 front matter 的 `title` 一致。
- **篇幅**：单页 40 至 120 行，仅覆盖功能概述、基本使用与接口行为。
- **链接**：同包页面使用相对路径。跨包页面按源码目录填写相对路径，生成器会转换为站点 URL，也可直接填写 `/<包 key>/<页面>`。
- **图片资源**：放在 `docs/` 下并使用相对路径引用，会发布至 `/<包 key>/` 路径下，组件内的相对路径同样可用。
- **附件文件**：`.txt` 与 `.pdf` 同样放在 `docs/` 下并使用相对路径引用，发布位置与图片一致。

## 最小示例

在 `pyproject.toml` 中注册文档入口：

```toml
[project]
name = "akari-bot-module-my"
version = "x.y.z"

[project.entry-points."akaribot.docs"]
module-my-module = "akaribot.modules.my_module"

[tool.hatch.build.targets.wheel]
packages = ["akaribot"]
```

在 `akaribot/modules/my_module/docs/config/global/docs.global.toml` 中声明包文档元数据：

```toml
schema = 1
title = "my-module"
category = "实用工具"
category_order = 400
summary = "示例模块的功能与命令。"
order = 100
```

`index.md` 以 `# my-module` 开头，说明模块用途，然后按命令分节。安装、配置、权限、数据表与依赖写入 `development.md`。新增页面后运行 `python -m akaribot.core.entrypoints.docs --json` 核对清单与告警，再构建站点。
