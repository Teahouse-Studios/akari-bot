# 小可像素人物

本文介绍小可像素图的预览、生成与播放方式，涵盖网页、Python 和 TUI。

正面图有 [100 × 100](akaribot_100.png)、[50 × 50](akaribot_50.png) 和 [25 × 25](akaribot_25.png) 3 种尺寸。[尺寸对照图](preview.png)展示每张图的放大效果和原始大小。资源授权参见[品牌资源许可证](../LICENSE)。

## 预览

`review/` 目录保存 5 张静态一览图、动态预览页面与浏览器端运行时源码包（`pixel_runtime.zip`）。动态预览支持 2 种运行方式，页面加载时会自动探测并切换：

- **静态托管无后端模式（Pyodide）**：将 `review/` 部署至 GitHub Pages、Cloudflare Pages、Vercel 或本机静态 HTTP 服务（例如 `python -m http.server -d "$actor/review"`）。
  - 浏览器在 Web Worker 中加载 Pyodide 与 Pillow，支持全部动作、47 种表情以及 25 到 100 像素的画布边长。
  - 支持导出动态 PNG（APNG）、动态 WebP 与 GIF 动画。
- **本机 Python 服务模式**：本机开发时运行 `preview.py`，页面自动连接本机服务以实时反映源码修改。

请在仓库根目录运行以下命令，然后打开[动态预览](http://127.0.0.1:8765/)。预览服务仅监听本机地址。若要停止服务，请在终端按 `Ctrl+C`。

```sh
actor=packages/akari-bot-assets-brand/akaribot/assets/brand/pixel
uv run python -B "$actor/preview.py"
```

访问时可通过查询参数控制运行模式：

- `?mode=pyodide`：强制启用浏览器端渲染。
- `?mode=server`：强制连接本机服务。
- `?pyodide=<镜像地址>`：指定自定义 Pyodide 镜像地址。

若需要导出独立的静态部署目录并写入自定义 Pyodide 镜像地址，请执行以下命令：

```sh
actor=packages/akari-bot-assets-brand/akaribot/assets/brand/pixel
uv run python -B "$actor/build.py" --web --output dist/akari-preview --pyodide-url https://cdn.jsdelivr.net/pyodide/v0.29.5/full/
```

浏览器安全策略限制直接以 `file://` 协议启动 Web Worker。双击本机 `review/index.html` 时，页面会进入静态离线视图，可直接查看底部的 5 张静态一览图。

拖动“画布边长”滑块可逐像素调整尺寸，取值范围为 25 到 100 像素。调整尺寸时，预览器保留播放进度和暂停状态。

- 选择“自动放大”时，预览器按站立身高对齐主画面和八向造型，保持脚底线位置固定。
- 选择“原尺寸”或固定倍数可检查实际像素。
- 在右上角选择动态 PNG（APNG）、动态 WebP 或 GIF，即可按所选尺寸导出当前动作和表情。导出的动画保留透明背景，按原速播放。
- 点击“随机动作”后，预览服务按当前播放时间绘制主画面和 25、50、100 像素对照图。

每组随机序列包含全部 44 个动作与 47 种表情。预览服务会重复净位移为 0 的动作，将每组补充至 47 段，确保首尾回到原点。

勾选“连续换组”后，每轮的 47 组动作涵盖全部 2068 种动作与表情组合。取消勾选后，预览器会循环播放当前组，点击分段按钮可跳转至对应动作。

- 输入之前记录的种子可复现对应的动作组。
- 点击“重播”可从头播放当前组。
- 导出随机动作时，预览器会保存当前种子对应的整组动画。

### 动作与尺寸对照

在“动作回放”中选择“右走接跳”，勾选“脚底线”。暂停后，点击两侧的箭头可逐帧查看，每步 40 ms。起跳、最高点和落地分别对应 760、960 和 1160 ms。

请在“逐像素检查”中选择“步长 2 px”。点击箭头可在相邻的 2 个奇数边长或 2 个偶数边长之间切换。点击下方的八向造型可切换视角。

| 预览 | 检查内容 |
| --- | --- |
| [八向对照](review/directions.png) | 8 个朝向在 100、50 和 25 像素下的轮廓与遮挡关系 |
| [表情一览](review/expressions.png) | 47 种表情在 3 种尺寸、深色与浅色背景下的眼位、嘴形、手臂姿态、动态形变与装饰特效 |
| [大动作一览](review/stories.png) | 翻书、墙后探头与 29 组大动作（包含 9 组入场与退场演出及 20 组情景演出）的关键帧 |
| [相邻尺寸](review/adjacent.png) | 轮廓、眼距与配饰在 20 档代表性尺寸下的变化 |
| [终端配色](review/terminal.png) | 深色与浅色背景下的真彩色和 256 色效果 |

## 生成与验证

请先在仓库根目录执行以下命令。默认情况下，`build.py` 会将 5 张静态一览图、`icon.png` 与 `pixel_runtime.zip` 写入 `review/`。3 张正面图与 `preview.png` 由 `draw.py` 单独生成。

```sh
actor=packages/akari-bot-assets-brand/akaribot/assets/brand/pixel
uv run python -B "$actor/build.py"
uv run python -B "$actor/verify.py" --all-sizes
```

运行 `build.py --size 37` 可按需单独生成 `review/37/` 下的图集、索引帧、清单与 APNG。需要变更输出位置时，可通过 `--output` 指定目标目录。

`verify.py` 核对八向静帧、3 张正面图与 5 张静态一览图，检查动作事件、循环接缝和支撑脚的位置。脚本还会在临时目录中导出并验证 4 组预制片段，同时检查动态关键帧和随机配对的覆盖范围。

指定 `--all-sizes` 时，脚本还会在每个尺寸下检查全部动作、各方向的表情与紧凑跳跃。逐帧检查包括躯干与袖口处的空隙、轮廓外的孤立像素、人物尺寸及肩到手的距离。

## 渲染与扩展

`pixel_actor/layout.py` 以 25、50 和 100 像素为基准，在相邻基准之间计算眼位、下巴、腰线和裙摆的位置。

正面对称轴的横坐标为 `(size - 1) / 2`。画布边长为奇数时，对称轴穿过中央像素。边长为偶数时，对称轴位于中间 2 列之间。

角色的绘制代码位于 `characters/akaribot/`。扩展角色时，请按以下分工选择文件。

| 文件 | 用途 |
| --- | --- |
| `front.py`、`views.py`、`costume.py` | 正面图层、侧面与背面造型、服装和步态 |
| `features.py`、`expressions_comedy.py`、`expressions_active.py`、`expressions_kinetic.py`、`expressions_creative.py` | 47 种表情参数、多阶段动态节奏与形变、五官、眼部图案与嘴形 |
| `arms.py` | 表情手臂姿态、展开的魔书与草莓蛋糕道具、共用袖口绘制 |
| `gestures.py`、`stories.py`、`stories_entrances.py`、`stories_playful.py`、`stories_comedy.py`、`stories_poetic.py`、`stories_portals.py` | 手势、特效装饰、入场与退场演出及 29 组大动作场景 |
| `scenes.py` | 动作时长、带时间戳的命令、片段入口与出口 |

### 实时渲染

以下 Python 示例均从 `pixel/` 目录运行。时间以毫秒为单位，动作命令从最近一次调用 `advance_to()` 的时刻生效。多次渲染同一姿势可保持不同尺寸的动作进度一致。

```python
from characters.akaribot import akaribot
from pixel_actor.motion import Animator
from pixel_actor.render import Renderer

actor = Animator(akaribot, seed=7)
renderer = Renderer(akaribot)
actor.move("right")
actor.advance_to(800)
actor.stop()
actor.jump()
actor.express("happy", duration_ms=900)
pose, events = actor.advance_to(1400)
frames = [renderer.render(pose, size) for size in (25, 37, 38, 50, 75, 100)]
```

- 调用 `turn("back")` 可转向背面。调用 `move("left")` 或 `move("right")` 可向左或向右行走。调用 `stop()` 可收步并回正。
- 跳跃期间可更新方向，小可落地后按最近一次输入转身。
- 调用 `express()` 可切换 47 种表情。正面待机时，除 `smile` 外的表情均配有手臂姿态：
  - 例如 `eureka` 托起展开的魔书、`munch` 捧着草莓小蛋糕、`proud` 呈现猫嘴、`stare` 贴近屏幕凝视。
  - 强形变表情还包括 `melt`（融化为粉色液体后凝聚复原）、`knock_glass`（哈气擦屏并轻敲提示）与 `paper_doll`（压薄为书签纸片人）。
- 调用 `express("wink", side="left")` 时，小可眨左眼。创建 `Animator` 时指定 `automatic=False` 可停用随机眨眼。调用 `blink()` 可触发一次眨眼。

正面站立时可通过 `gesture()` 触发以下动作：

- `gesture("read", 3120)`：翻书
- `gesture("peek", 3280)`：从墙后探头
- `gesture("water", 4720)`：浇花
- `gesture("swing", 4720)`：荡秋千
- `gesture("summon", 4720)`：施展魔书传送
- `gesture("sip_tea", 4320)`：端杯喝茶
- `gesture("cheer", 3920)`：花瓣应援
- `gesture("reminisce", 5120)`：翻转记忆沙漏
- `gesture("bag_rummage", 4520)`：翻找菱形小包
- `gesture("butterfly_play", 4720)`：鼻尖停蝴蝶与绕圈追逐
- `gesture("windup_reboot", 4920)`：发条停摆与上弦重启
- `gesture("paper_plane", 4520)`：魔书折纸飞机与回环飞行
- `gesture("book_avalanche", 4800)`：召唤魔书堆叠与雪崩埋身
- `gesture("mirror_prank", 4800)`：镜中身影捉弄与互递小花
- `gesture("fishing_portal", 4920)`：向魔镜光门垂钓并钓起发光齿轮与樱花
- `gesture("snack_summon", 4640)`：召唤草莓布丁落于头顶、保持平衡并接住品尝
- `gesture("magnifier_hunt", 4520)`：手持放大镜寻宝与特写大眼
- `gesture("music_box", 4880)`：站在发条八音盒底座上旋转起舞
- `gesture("starlight_lantern", 4800)`：点亮折纸星愿灯并放飞夜空
- `gesture("flower_crown", 4680)`：编织花环并吸引彩蝶停落
- `gesture("dandelion_wish", 4600)`：吹散蒲公英绒毛许愿
- `gesture("ghost_sheet", 4600)`：披上白布扮小幽灵并掀布大笑

手势可以搭配 `express()` 指定的表情。若要按预览器的时间点自动切换表情和眨眼，可使用 `characters.akaribot.scenes` 中对应的 `SCENES` 片段。

部分片段属于单次入场或退场演出，使用 `Player(library, <片段名称>)` 播放时，播放器会保留末帧：

- 退场片段（从正面站姿开始，末段完全透明）：`SCENES["mirror_in"]`、`SCENES["book_portal_out"]` 与 `SCENES["puddle_melt_out"]`。
- 入场片段（从透明画面开始，小可入场站稳后恢复正面站姿）：`SCENES["mirror_out"]`、`SCENES["book_portal_in"]`、`SCENES["petal_drop_in"]`、`SCENES["clockwork_in"]`、`SCENES["parasol_rain"]` 与 `SCENES["bubble_float_in"]`。

`Frame.image` 是带透明背景的方图。放置图像时，将地面参考点加上 `offset`，再减去 `pivot2 / 2`，最后取整。调用 `pixel_actor.export.stage()` 可在固定舞台上合成单帧。

### 预览服务接口

本机预览服务与浏览器运行时共用以下接口：

| GET 请求示例 | 返回内容 |
| --- | --- |
| `/api/catalog` | 动作名称、表情名称和采样间隔 |
| `/api/frame?size=37&clip=random&seed=7&time_ms=960` | 指定时刻各尺寸的同帧图像、矩形、位移、地面高度和分段标记 |
| `/api/frames?size=37&clip=read&face=sparkle` | 完整片段的 PNG 图集、帧矩形、时间清单和分段标记 |
| `/api/animation.apng?size=37&clip=read&face=sparkle` | 指定动作和表情的 APNG 动画 |
| `/api/animation.webp?size=37&clip=read&face=sparkle` | 指定动作和表情的无损 WebP 动画 |
| `/api/animation.gif?size=37&clip=read&face=sparkle` | 指定动作和表情的 GIF 动画 |
| `/api/angles.png?size=37` | 八向静帧，附加 `&direction=right` 可单独获取右侧视图 |

`time_ms` 从 0 开始，必须小于该组的总时长。`travel_x` 是行走累计的水平位移。原尺寸预览从 `offset` 的横坐标中扣除这段位移，保留秋千的左右摆幅。

## 预制播放

预制播放器仅依赖 Python 标准库。各尺寸的 `manifest.json` 均使用格式版本 1。可通过 `build.py --size 25 --output <目录>` 按需导出指定尺寸的图集、索引帧与清单。

- `rectangles` 按图像编号记录 `atlas.png` 内各帧左上角的坐标与宽高。
- 解压 `frames.idx.zlib` 后，各帧的像素数据按图像编号排列。每帧按行存储 `size × size` 个单字节调色板索引，索引 0 表示透明。
- `stage` 和 `bounds` 分别表示完整舞台和可见范围。2 个范围均包含左边界和上边界，不包含右边界和下边界。

以下示例按待机、跳跃、待机的顺序安排播放，获取第 3520 ms 的画面与截至该时刻的事件。

```python
from pixel_actor.playback import Library, Player

library = Library("review/25")
player = Player(library, "idle")
player.queue("jump")
player.queue("idle")
frame, events = player.advance_to(3520)
```

`Library.at()` 按片段内的时间定位帧。`Player` 在片段出口与下一段入口匹配时依次播放。

`frame.next_ms` 表示下一次画面或片段变化的绝对时刻。若该值为 `None`，播放器会停在末帧。

### 终端预览与布局

终端预览工具独立于 AkariBot CLI。请在仓库根目录运行以下命令，分别查看深色背景下的真彩色效果和浅色背景下的 256 色效果。

```sh
actor=packages/akari-bot-assets-brand/akaribot/assets/brand/pixel
uv run python -B "$actor/terminal_preview.py"
uv run python -B "$actor/terminal_preview.py" --light --256
```

默认目录下未预先导出预制库时，工具会在内存中实时渲染静帧。指定 `--library <目录>` 时，工具会直接读取该目录中的预制库。

`pixel_actor.terminal.blocks()` 使用半块字符 `▀` 和 `▄` 表示上下 2 个像素。舞台高度为奇数时，最后一个像素行的下方填充透明像素。实际字形与行间缝隙取决于终端和字体。

| 画布边长 | 站立占用（列 × 行） | 原地跳跃占用（列 × 行） |
| --- | --- | --- |
| 25 像素 | 25 × 13 | 25 × 14 |
| 32 像素 | 32 × 16 | 32 × 18 |
| 50 像素 | 50 × 25 | 50 × 28 |
| 100 像素 | 100 × 50 | 100 × 56 |

在 TUI 中显示人物时，请先为文字与控件预留空间，再按片段的 `stage` 选择尺寸。若剩余空间不足，可隐藏人物。播放时按 `frame.next_ms` 安排下一次刷新，页面隐藏时暂停刷新。

`jump.apng` 保持人物的原始尺寸，在舞台上方预留起跳空间。需要固定方形画布时，可使用 `compact_jump.apng`。
