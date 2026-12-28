# 品牌资源

本文介绍品牌资源包的内容、安装方式、文档站点插槽与维护要求。

`akari-bot-assets-brand` 提供 AkariBot 的角色立绘、像素动画、标志与制作人员名单。立绘与标志由画师提供，请保留原件。

## 包内文件

| 文件 | 用途 |
| --- | --- |
| `character_marked.png` | 角色立绘，用于 <CommandInline command="about" /> 等展示场景 |
| `character_dress_detail.png` | 角色服装正面参考图 |
| `pixel/` | 小可的正面像素图、静态一览图、渲染脚本与预览工具 |
| `akaribot_logo.png` | 日间标志，用于邮件报告、界面配图与文档站点 |
| `akaribot_logo_dark.png` | 夜间标志，用于深色模式的文档站点 |
| `akaribot_avatar.jpg` | 机器人头像，用于文档站点的命令对话示例 |
| `credits.txt` | 制作人员名单，包含主开发者、功能协助、画师与标志设计 |
| `LICENSE` | 品牌资产许可证 |
| `manifest.toml` | 包说明清单，声明清单结构版本与兼容的 core API 版本范围 |

## 安装方式

在实例虚拟环境中执行以下命令可单独安装该包：

```sh
uv pip install akari-bot-assets-brand
```

`akari-bot-core[full]` 已包含该包。 <DocHint label="精简安装" kind="detail" text="`akaribot init` 默认安装该可选依赖组（extra），指定 `--minimal` 时跳过安装。" />

## 资源定位

调用方通过 `brand_dir()` 获取品牌资源根目录。以下示例展示如何定位角色立绘文件：

```python
from akaribot.assets.brand import brand_dir

path = brand_dir() / "character_marked.png"
```

core 的 `find_brand_asset(name)` 按先资源包、后实例 `assets/` 目录的顺序查找，均缺失时返回 `None`。 <DocHint label="回退行为" kind="detail">调用方会对缺失资源自动回退。例如 <CommandInline command="about" /> 缺少图片时仍正常回复文字，SMTP 报告缺少标志时也正常发送。</DocHint>

## 像素人物

请通过 `brand_dir() / "pixel"` 定位像素人物资源。正面图的文件名为 `akaribot_25.png`、`akaribot_50.png` 和 `akaribot_100.png`，数字表示画布边长，单位为像素。

`pixel/review/` 中包含八向对照、<DocMetric name="brand.expressions" /> 种表情、大动作关键帧、相邻尺寸与终端配色 5 张静态一览图。

正面待机时，除 `smile` 外的表情均配有手臂姿态，并结合缩放、倾角、歪头与挤压拉伸呈现动态表现。

完整表情列表：

<FactList source="brand.expressions" />

大动作共包含 <DocMetric name="brand.scenes" /> 组场景：

<FactList source="brand.scenes" />

`pixel/review/` 支持静态托管。浏览器可通过 Pyodide 与 Pillow 实时渲染，并导出动态 PNG（APNG）、动态 WebP 或 GIF 动画。

你可以在站点内直接打开[像素动画预览](pixel-preview.md)查看，也可以在安装 Pillow 后运行 `pixel/preview.py` 实时预览。静态导出命令与终端播放示例参见 `pixel/README.md`。

### TUI 装饰插槽

该包在 `pyproject.toml` 的 `[project.entry-points."akaribot.tui.slots"]` 中声明 `mascot` 入口，指向 `akaribot.assets.brand.tui_slot:create_mascot_slot`。元数据与动作响应配置保存在同目录的 `tui_slot.toml` 中。

TUI 通过该入口发现小可像素形象提供方，用于呈现入场演出、待机动画、点击互动、页面状态反应与退场演出。 <DocHint label="入场与退场演出" kind="detail" text="入场演出在跃出魔镜、墙后探头、魔书传送降临、花瓣化形登场、发条齿轮显现、洋伞花雨荡入与泡泡飘落入场之间随机选择。关闭角色或退出界面时在进入魔镜、跃入魔书退场与水珠消散退场之间随机选择。" /> <DocHint label="画布规格" kind="detail" text="边长 25–100 px（默认 28 px）。缺失 Pillow 时 TUI 自动隐藏装饰区域。" />

## 文档站点的品牌插槽

文档引擎将品牌资源拆分为 <DocMetric name="brand.slots" /> 个插槽。插槽可由品牌包提供，也可以由实例配置覆盖。

<FactList source="brand.slots" />

### 由品牌包提供

品牌包在包内 `docs/config/global/docs.global.toml` 中声明 `brand = true`、各品牌插槽字段以及可选的像素预览运行时字段，字段值为相对包根目录的文件路径。配置示例：

```toml
brand = true

logo = "akaribot_logo.png"
logo_dark = "akaribot_logo_dark.png"
avatar = "akaribot_avatar.jpg"
character = "character_marked.png"
credits = "credits.txt"
pixel_runtime = "pixel/review/pixel_runtime.zip"
pixel_worker = "pixel/review/pyodide-worker.js"
```

当 `pixel_runtime` 与 `pixel_worker` 均有效时，文档引擎会将对应文件发布至站点 `public/pixel-preview/`，并将访问路径写入 `themeConfig.akari.pixelPreview`。外部主题与内置默认主题中的 `<PixelPreview />` 组件均可读取该配置。

文档引擎在已安装的文档包中寻找首个 `brand = true` 的提供方。路径必须位于包目录内，指向包目录之外的路径会被拒绝并发出警告。 <DocHint label="旧包兼容" kind="detail" text="旧包未声明 `brand` 字段时，引擎仍兼容首个声明 `logo` 或 `avatar` 的包。明确声明 `brand = true` 的包始终优先。" />

### 由实例覆盖

实例可以在 `docs.toml` 的 `[site]` 中逐项覆盖插槽，相对路径按实例根目录解析。覆盖配置示例：

```toml
[site]
logo = "assets/logo.png"
logo_dark = "assets/logo-dark.png"
avatar = "assets/avatar.jpg"
character = "assets/character.png"
credits = "assets/credits.txt"
```

覆盖顺序固定为：

1. `docs.toml` 的 `[site]` 字段
2. 品牌包声明的字段
3. 内置资源

任意一层缺失时继续向后查找。即使未安装品牌包或未声明特定字段，文档构建仍会正常完成。

### 主题接口

生成器将最终结果写入 `themeConfig.akari.brand`，自定义主题与页面组件可以直接读取该对象。生成的对象结构示例：

```json
{
  "akari": {
    "brand": {
      "logo": "/brand-logo.png",
      "logoDark": "/brand-logo-dark.png",
      "avatar": "/brand-avatar.jpg",
      "character": "/brand-character.png",
      "credits": "/brand-credits.txt"
    }
  }
}
```

内置顶栏、侧边栏、页脚与首页通过 `useBrandAsset()` 读取插槽，外部组件直接读取 `themeConfig.akari.brand` 即可。 <DocHint label="兼容字段" kind="detail" text="`akari.appBar.logo`、`logoDark` 与 `akari.chatAvatar` 为映射兼容字段。" /> <DocHint label="明暗配色" kind="detail" text="切换明暗模式时，首页、顶栏、侧边栏与页脚会重新选择 `logo` 或 `logoDark`，主题配色也会从当前标志重新采样。" />

### 内置回退

未安装品牌包时，生成器将 CLI 内置默认资源复制至站点：

| 插槽 | 回退文件 |
| --- | --- |
| `logo` | `/brand-logo.png` |
| `logo_dark` | `/brand-logo-dark.png` |
| `avatar` | `/brand-avatar.png` |
| `character` | `/brand-character.png` |
| `credits` | 空字符串 |

未安装 `akari-bot-assets-brand` 时，文档站点使用内置资源正常显示。需要品牌立绘或完整制作人员名单时再安装品牌包。

## 许可证

立绘由 OasisAkari 提供，标志由 SAWARATSUKI 提供，二者保留全部权利，许可证保存在同目录下的 `LICENSE` 文件中。

该包许可证与仓库主体的 AGPL-3.0 协议不同。分发时必须原样携带 `LICENSE`，禁止套用仓库根目录许可证或单独重新分发资产。

## 不得重新编码

立绘与标志必须保持画师提供的原件：

- 禁止为压缩体积重新压缩、降采样或转换格式。降采样或转换调色板会导致画面明显模糊。
- 需要控制体积或显示尺寸时，请在使用方调整展示宽度或缩放比例。
- 包内测试会核对资产与许可证是否齐全、立绘是否保持原件规格、标志是否可解码且非空。替换文件前请先确认满足这些要求。

新增品牌资产时，将原件放入该目录，并在 `LICENSE` 或 `credits.txt` 中补充来源与授权说明。
