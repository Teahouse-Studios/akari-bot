# html2text

本文介绍 `akari-bot-html2text` 的用法与使用边界。该包是 AkariBot 维护的 `html2text` 分支，用于将 HTML 转换为 Markdown 纯文本，供模块离线处理网页正文时调用。代码基于上游 `html2text` 2020.1.16 版本，包内 `__version__` 同为 `(2020, 1, 16)`。

## Python 接口

该库接收 HTML 字符串并输出 Markdown 风格的纯文本，仅依赖 Python 标准库，可完全离线运行。

基本调用示例：

```python
from html2text import HTML2Text, html2text

text = html2text("<h1>标题</h1><p>正文</p>")

parser = HTML2Text(bodywidth=0)
parser.ignore_links = True
text = parser.handle("<p><a href=\"https://example.com\">链接</a></p>")
```

说明：

- `html2text(html, baseurl="", bodywidth=None, url_formatter=str)`：一次完成转换的快捷函数。
- `HTML2Text(out=None, baseurl="", bodywidth=..., url_formatter=str)`：核心转换类。你可以先设置 `ignore_links`、`ignore_images`、`pad_tables` 等属性，再调用 `handle()`。也可以分次调用 `feed()` 传入片段，最后调用 `finish()` 获取结果。
- `url_formatter`：处理每个链接和图片 URL 的函数，默认值 `str` 表示保持 URL 原样。

## 命令行调用

命令行调用示例：

```sh
python -m html2text page.html
python -m html2text --ignore-links --body-width 0 page.html
```

说明：

- 未指定文件名或传入 `-` 时，命令从标准输入读取内容。
- 第二个位置参数用于指定文本编码，默认值为 `utf-8`。
- `--ignore-links`、`--reference-links`、`--ignore-images`、`--body-width`、`--pad-tables`、`--no-wrap-links` 等选项与上游保持一致。

## 与上游的差异

该分支基于上游 2020.1.16 版本，调用方需要留意以下 3 点差异：

- **省略行内链接的 `title`**：`link_url()` 仅输出 `](url)`，不包含 `title` 属性。
- **需要预先移除 `<script>`**：包含 `<script>` 的 HTML 必须先移除脚本块，否则后续正文可能丢失。
- **新增 `url_formatter` 参数**：`HTML2Text` 与 `html2text()` 支持自定义 URL 处理函数，默认保持原样。

需要上游新版行为（例如保留链接 `title`）时，请直接使用上游 `html2text` 包。

## 使用边界

- 该库仅负责将网页正文转换为便于阅读的 Markdown 文本。输入不可信时，请先按允许列表过滤 HTML 内容。
- 页面包含 `<script>` 标签，或需要保留链接 `title` 时，请先预处理 HTML 或使用其他转换库。
- 需要改写 URL 时，请通过 `url_formatter` 参数传入自定义函数，避免修改该库内部实现。未传入该参数时，URL 处理行为与上游一致。
- 编写测试时，预期结果应以该库的实际输出为准。

## 许可证

该包采用上游的 GPL-3.0 许可证，与当前仓库主体的 AGPL-3.0 不同。许可证文件位于包根目录的 `LICENCE`，与上游 `COPYING` 完全一致。发布的 wheel 包必须遵循 GPL-3.0 许可证，并原样携带该文件。
