# 变更记录

该包是 `html2text` 的 AkariBot 维护分支，基于上游 `html2text` 2020.1.16 版本，包内 `__version__` 同为 `(2020, 1, 16)`。以下按类别记录相对该原始版本的改动。

## 0.1.0

首个独立发布的版本。该分支基于上游 2020.1.16 版本，未包含上游后续版本的变更，同步上游代码时可参考以下记录。

### 行为改动

以下行为与上游 2020.1.16 版本不同，使用该包时需要留意：

- **省略行内链接的 `title`**：`link_url(self, link)` 仅接收 `link` 参数，输出结果不包含 `](url "标题")` 中的 `title` 部分，调用处计算的 `title` 为无效代码。此差异仅影响 `ignore_links=False` 且启用行内链接的场景。
- **`</script>` 结束标签处理**：`feed()` 会将 `</script>` 替换为 `</ignore>`（上游待替换字面量为 `"</' + 'script>"`）。此后 `HTMLParser` 无法退出 `script` 的字符数据（CDATA）模式，第一个 `<script>` 之后的正文会丢失。

### 接口扩展

- **新增 `url_formatter` 参数**：`HTML2Text.__init__` 与模块级 `html2text()` 新增 `url_formatter: Callable[[str], str] = str` 参数，默认值 `str` 表示保持 URL 原样。
- **URL 格式化调用位置**：共 4 处，分别为行内链接、`<img>` 的 `alt` 文本、`<img>` 的 URL 与引用式链接定义，实际调用次数取决于选项组合。

### `assert` 检查与类型标注

- 移除了 `__init__.py` 中的 6 处与 `utils.py` 中的 3 处 `assert ... is not None` 检查。正常输入下输出一致，遇到异常输入时抛出 `TypeError` 或 `AttributeError` 而非 `AssertionError`。
- `typing.py` 中 `OutCallback.__call__` 的方法体为 `raise NotImplementedError`（上游为 `...`），仅用于类型标注。
- `utils.py` 中字体判断写作 `font_family in ("courier new", "consolas")`，与上游的逐项相等判断效果一致。

### 格式与代码风格

以下调整保持正常路径输出与上游一致：

- `config.py` 中的 `RE_MD_BACKSLASH_MATCHER` 使用 `rf` 字符串写法，并将注释移至模式外部，`re.VERBOSE` 标志与字符集内容与上游一致。
- `cli.py` 中 1 处帮助文本内的 3 对引号使用双引号而非单引号，其余代码按 Ruff 规则重新排版。
- `elements.py` 移除 `typing` 导入并使用 Python 内置泛型，其余文件同步使用内置泛型类型标注并按 Ruff 规则格式化。
- `__main__.py` 和 `py.typed` 与上游完全一致。

### 许可证

- `LICENCE` 与上游 `COPYING` 完全一致，采用 **GPL-3.0** 许可证（区别于当前仓库主体的 AGPL-3.0）。发布的 wheel 包必须遵循 GPL-3.0 许可证，并原样携带该文件。
