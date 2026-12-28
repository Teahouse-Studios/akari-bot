"""``docs.toml`` 的读取与默认值解析。

配置以只读方式加载，站点标题、语言、部署基础路径与输出目录均由实例维护者在配置文件中指定。
"""

from __future__ import annotations

import json
import os
import re
import tomllib
from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import Path
from typing import Any, Mapping

from akaribot.cli import i18n

from .model import DocsError

CONFIG_FILENAME = "docs.toml"
DEFAULTS_FILENAME = "defaults.toml"
CORE_CONFIG_FILENAME = "config/config.toml"
_DEFAULTS_PATH = Path(__file__).with_name(DEFAULTS_FILENAME)
_CLI_LOCALES_DIR = Path(__file__).resolve().parents[1] / "locales"
DEFAULT_ASSETS_DIR = Path(__file__).with_name("assets")
DEFAULT_THEME_SOURCE = "auto"
BASE_ENV = "AKARIBOT_DOCS_BASE"
PYODIDE_URL_ENV = "AKARIBOT_DOCS_PYODIDE_URL"
_URL_PATTERN = re.compile(r"^(?:[A-Za-z][A-Za-z0-9+.-]+:|//)")
_COLOR_PATTERN = re.compile(r"^#[0-9a-fA-F]{6}$")
LOCALE_PATTERN = re.compile(r"^[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})*$")
_SHORT_LOCALE_MAP = {
    "zh": "zh_cn",
    "en": "en_us",
    "ja": "ja_jp",
    "ko": "ko_kr",
}
_LABEL_I18N_PREFIX = "cli.docs.label."
_GROUP_TITLE_I18N_PREFIX = "cli.docs.group_title."
_SITE_TITLE_I18N_KEY = "cli.docs.site.title"
_FOOTER_TITLE_I18N_KEY = "cli.docs.footer.title"
_FOOTER_TEXT_I18N_KEYS = ("cli.docs.footer.text_1", "cli.docs.footer.text_2")
_FOOTER_LINK_I18N_PREFIX = "cli.docs.footer.link_"
_GEN_CONFIG_I18N_KEYS: Mapping[str, str] = {
    "gen_config_location": "cli.docs.gen_config.location",
    "gen_config_public": "cli.docs.gen_config.public",
    "gen_config_public_no_global": "cli.docs.gen_config.public_no_global",
    "gen_config_secret": "cli.docs.gen_config.secret",
    "gen_config_instance": "cli.docs.gen_config.instance",
}


@dataclass(frozen=True)
class DocsFooterLink:
    """页脚关于区块的按钮。

    :param text: 按钮文字，同时作为无障碍名称。
    :param link: 按钮指向的地址，可以是 URL 或站内路径。
    :param icon: 内置图标名称（``afdian``、``github``）或图片路径。相对路径相对实例根目录解析。
    """

    text: str
    link: str
    icon: str = ""


@dataclass(frozen=True)
class DocsFooterConfig:
    """页脚关于区块。

    :param enabled: 是否显示该区块。
    :param title: 标题，为空时使用 ``defaults.toml`` 的 ``[footer] title``。
    :param text: 正文段落，为 ``None`` 时使用默认段落，为空元组时不显示正文。
    :param image: 配图，相对路径相对实例根目录解析，也可填写 URL 或站点路径，为空时使用角色立绘。
    :param links: 按钮，为 ``None`` 时使用默认按钮，为空元组时不显示按钮。
    :param copyright: 版权行，为空时使用 ``defaults.toml`` 的 ``[footer] copyright``。
    """

    enabled: bool = True
    title: str = ""
    text: tuple[str, ...] | None = None
    image: str = ""
    links: tuple[DocsFooterLink, ...] | None = None
    copyright: str = ""


@dataclass(frozen=True)
class DocsDefaults:
    """内置的默认文案与图标。

    :param labels: 界面文案，例如 ``home``、``overview``、``usage``、``development`` 与 ``gen_*``。
    :param group_titles: 侧边栏分组标题，键为包分组名称。
    :param icons: 分组与 ``home`` 的图标名称。
    :param category_icons: 分类图标名称，键为 ``docs.toml`` 的 ``category``。
    :param assets: 内置站点素材，键为用途，值为 ``assets/`` 下的文件名。
    :param site: 站点展示默认值，键对应 ``[site]`` 配置段。
    :param build: 构建开关默认值，包含 ``webp`` 与 ``webp_keep_original``。
    :param locales: 默认语言清单，键为语言标签，值为显示名称。
    """

    labels: Mapping[str, str] = field(default_factory=dict)
    group_titles: Mapping[str, str] = field(default_factory=dict)
    icons: Mapping[str, str] = field(default_factory=dict)
    category_icons: Mapping[str, str] = field(default_factory=dict)
    assets: Mapping[str, str] = field(default_factory=dict)
    site: Mapping[str, str] = field(default_factory=dict)
    build: Mapping[str, bool] = field(default_factory=dict)
    locales: Mapping[str, str] = field(default_factory=dict)
    footer: DocsFooterConfig = field(default_factory=DocsFooterConfig)


def _normalize_locale_tag(tag: str) -> str:
    cleaned = (tag or "").strip().replace("-", "_").lower()
    if not cleaned:
        return "zh_cn"
    return _SHORT_LOCALE_MAP.get(cleaned, cleaned)


@lru_cache(maxsize=16)
def _read_cli_locale(locale_code: str) -> Mapping[str, str]:
    path = _CLI_LOCALES_DIR / f"{locale_code}.json"
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}
    if not isinstance(payload, Mapping):
        return {}
    return {key: value for key, value in payload.items() if isinstance(key, str) and isinstance(value, str)}


def _locale_pair(locale_tag: str = "zh-CN") -> tuple[Mapping[str, str], Mapping[str, str]]:
    code = _normalize_locale_tag(locale_tag)
    fallback = _read_cli_locale("zh_cn")
    localized = fallback if code == "zh_cn" else _read_cli_locale(code)
    return localized, fallback


def _i18n_value(localized: Mapping[str, str], fallback: Mapping[str, str], key: str) -> str:
    return localized.get(key) or fallback.get(key) or ""


def _i18n_labels(locale_tag: str = "zh-CN") -> dict[str, str]:
    localized, fallback = _locale_pair(locale_tag)
    labels: dict[str, str] = {}
    for i18n_key in fallback:
        if i18n_key.startswith(_LABEL_I18N_PREFIX):
            value = _i18n_value(localized, fallback, i18n_key)
            if value:
                labels[i18n_key.removeprefix(_LABEL_I18N_PREFIX)] = value
    for label_key, i18n_key in _GEN_CONFIG_I18N_KEYS.items():
        value = _i18n_value(localized, fallback, i18n_key)
        if value:
            labels[label_key] = value
    return labels


def _i18n_group_titles(locale_tag: str = "zh-CN") -> dict[str, str]:
    localized, fallback = _locale_pair(locale_tag)
    titles: dict[str, str] = {}
    for i18n_key in fallback:
        if i18n_key.startswith(_GROUP_TITLE_I18N_PREFIX):
            value = _i18n_value(localized, fallback, i18n_key)
            if value:
                titles[i18n_key.removeprefix(_GROUP_TITLE_I18N_PREFIX)] = value
    return titles


def _i18n_site_title(locale_tag: str = "zh-CN") -> str:
    localized, fallback = _locale_pair(locale_tag)
    return _i18n_value(localized, fallback, _SITE_TITLE_I18N_KEY)


def _i18n_footer(locale_tag: str, base: DocsFooterConfig) -> DocsFooterConfig:
    localized, fallback = _locale_pair(locale_tag)
    title = _i18n_value(localized, fallback, _FOOTER_TITLE_I18N_KEY) or base.title
    paragraphs = tuple(value for key in _FOOTER_TEXT_I18N_KEYS if (value := _i18n_value(localized, fallback, key)))
    text = paragraphs if paragraphs else base.text
    links: tuple[DocsFooterLink, ...] | None = None
    if base.links is not None:
        resolved_links: list[DocsFooterLink] = []
        for item in base.links:
            label = _i18n_value(localized, fallback, f"{_FOOTER_LINK_I18N_PREFIX}{item.icon}") if item.icon else ""
            resolved_links.append(replace(item, text=label or item.text or item.link))
        links = tuple(resolved_links)
    return DocsFooterConfig(
        enabled=base.enabled,
        title=title,
        text=text,
        image=base.image,
        links=links,
        copyright=base.copyright,
    )


@lru_cache(maxsize=1)
def load_defaults() -> DocsDefaults:
    """读取内置的 ``defaults.toml``。

    :return: 默认文案与图标。
    :raises DocsError: 文件无法解析，或配置段中的取值不符合类型要求。
    """
    path = _DEFAULTS_PATH
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise DocsError("cli.docs.error.bad_config", path=str(path), reason=str(exc)) from exc
    site = _string_map(data, path, "site")
    default_lang = site.get("lang", "zh-CN")
    if not site.get("title"):
        site_title = _i18n_site_title(default_lang)
        if site_title:
            site["title"] = site_title
    labels = {**_i18n_labels(default_lang), **_string_map(data, path, "labels")}
    group_titles = {**_i18n_group_titles(default_lang), **_string_map(data, path, "group_titles")}
    raw_footer = _footer_config(data, path, default_text_to_link=False)
    return DocsDefaults(
        labels=labels,
        group_titles=group_titles,
        icons=_string_map(data, path, "icons"),
        category_icons=_string_map(data, path, "category_icons"),
        assets=_string_map(data, path, "assets"),
        site=site,
        build=_bool_map(data, path, "build"),
        locales=_locale_labels(data, path),
        footer=_i18n_footer(default_lang, raw_footer),
    )


def default_labels() -> dict[str, str]:
    """返回默认界面文案的副本，供目录层在未持有实例配置时使用。"""
    return dict(load_defaults().labels)


@dataclass(frozen=True)
class DocsLocaleConfig:
    """一种语言的站点设置。

    :param tag: 语言标签，同时作为非默认语言的目录名与 URL 前缀。
    :param label: 语言选择器中的显示名称。
    :param title: 该语言的站点标题，为空时使用默认语言的标题。
    :param labels: 该语言的界面文案，逐键覆盖默认值。
    :param group_titles: 该语言的侧边栏分组标题，逐键覆盖默认值。
    """

    tag: str
    label: str = ""
    title: str = ""
    labels: Mapping[str, str] = field(default_factory=dict)
    group_titles: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class DocsThemeConfig:
    """站点主题设置。

    :param source: 主题来源，可选 ``auto``、``bundled``、``file:<路径>`` 或实例内的相对路径。
    :param color: Material 3 Expressive（M3E）主题色，格式为 ``#rrggbb``。空字符串表示使用主题默认值。
    """

    source: str = DEFAULT_THEME_SOURCE
    color: str = ""


@dataclass(frozen=True)
class DocsSiteConfig:
    """站点展示设置。

    :param title: 站点标题，为空时使用 ``defaults.toml`` 的 ``[site] title``。
    :param lang: 页面语言标签，为空时使用 ``defaults.toml`` 的 ``[site] lang``。
    :param base: 部署基础路径，为空时使用 ``defaults.toml`` 的 ``[site] base``。
    :param logo: 日间标志，相对路径相对实例根目录解析，也可填写 URL 或站点路径。
    :param logo_dark: 夜间标志，为空时使用品牌包或内置资源。
    :param avatar: 对话示例的机器人头像，相对路径相对实例根目录解析，也可填写 URL 或站点路径。
    :param character: 角色立绘，为空时使用品牌包或内置资源。
    :param credits: 制作人员名单文件，为空时使用品牌包资源。
    :param favicon: 站点图标，相对路径相对实例根目录解析，也可填写 URL 或站点路径。
    :param command_prefix: 命令用法行使用的前缀，为空时使用实例核心配置的首个前缀。
    :param pyodide_url: 像素动画预览使用的 Pyodide 镜像基础地址，为空时使用内置公共镜像列表。
    """

    title: str = ""
    lang: str = ""
    base: str = ""
    logo: str = ""
    logo_dark: str = ""
    avatar: str = ""
    character: str = ""
    credits: str = ""
    favicon: str = ""
    command_prefix: str = ""
    pyodide_url: str = ""


@dataclass(frozen=True)
class DocsBuildConfig:
    """构建输出设置。

    :param out_dir: 输出目录，可为相对实例根目录的路径或绝对路径，为空时使用 ``defaults.toml`` 的 ``[site] out_dir``。
    :param webp: 构建时将页面引用的位图转换为 WebP，为 ``None`` 时使用 ``defaults.toml`` 的 ``[build] webp``。
    :param webp_keep_original: 转换后保留原图，为 ``None`` 时使用 ``defaults.toml`` 的 ``[build] webp_keep_original``。
    """

    out_dir: str = ""
    webp: bool | None = None
    webp_keep_original: bool | None = None


@dataclass(frozen=True)
class DocsConfig:
    """实例的文档配置。

    :param root: 实例根目录。
    :param site: 站点展示设置。
    :param build: 构建输出设置。
    :param theme: 主题来源与清单解析设置。
    :param labels: 界面文案，``defaults.toml`` 提供默认值，实例可逐键覆盖。
    :param group_titles: 侧边栏分组标题，``defaults.toml`` 提供默认值。
    :param icons: 侧边栏顶层项的图标名称，键为分组或 ``home``。
    :param category_icons: 侧边栏分类的图标名称，键为 ``docs.toml`` 的 ``category``。
    :param assets: 内置站点素材，``defaults.toml`` 提供默认值。
    :param locales: 站点语言，首项为默认语言。为空时由 ``site.lang`` 推导。
    :param footer: 页脚关于区块，``defaults.toml`` 提供默认文案与按钮。
    :param deploy: 部署设置，由命令层解释，引擎仅原样传递。
    """

    root: Path
    site: DocsSiteConfig = field(default_factory=DocsSiteConfig)
    build: DocsBuildConfig = field(default_factory=DocsBuildConfig)
    theme: DocsThemeConfig = field(default_factory=DocsThemeConfig)
    labels: Mapping[str, str] = field(default_factory=dict)
    group_titles: Mapping[str, str] = field(default_factory=dict)
    icons: Mapping[str, str] = field(default_factory=lambda: dict(load_defaults().icons))
    category_icons: Mapping[str, str] = field(default_factory=lambda: dict(load_defaults().category_icons))
    assets: Mapping[str, str] = field(default_factory=lambda: dict(load_defaults().assets))
    locales: tuple[DocsLocaleConfig, ...] = ()
    footer: DocsFooterConfig = field(default_factory=DocsFooterConfig)
    deploy: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        explicit_lang = self.site.lang
        explicit_title = self.site.title
        if not self.site.command_prefix:
            object.__setattr__(self, "site", replace(self.site, command_prefix=read_command_prefix(self.root)))
        defaults = load_defaults()
        missing = {
            name: defaults.site[name]
            for name in ("lang", "base")
            if name in defaults.site and not getattr(self.site, name)
        }
        if missing:
            object.__setattr__(self, "site", replace(self.site, **missing))
        build = self.build
        if not build.out_dir and "out_dir" in defaults.site:
            build = replace(build, out_dir=defaults.site["out_dir"])
        if build.webp is None:
            build = replace(build, webp=defaults.build.get("webp", True))
        if build.webp_keep_original is None:
            build = replace(build, webp_keep_original=defaults.build.get("webp_keep_original", True))
        if build != self.build:
            object.__setattr__(self, "build", build)
        object.__setattr__(self, "locales", self._resolved_locales(defaults, explicit_lang, explicit_title))
        object.__setattr__(self, "footer", _merge_footer(self.footer, _i18n_footer(self.site.lang, defaults.footer)))
        default_locale_labels = {**defaults.labels, **_i18n_labels(self.site.lang)}
        default_locale_groups = {**defaults.group_titles, **_i18n_group_titles(self.site.lang)}
        for name, source in (
            ("labels", default_locale_labels),
            ("group_titles", default_locale_groups),
            ("icons", defaults.icons),
            ("category_icons", defaults.category_icons),
            ("assets", defaults.assets),
        ):
            object.__setattr__(self, name, {**source, **dict(getattr(self, name))})

    def _resolved_locales(
        self, defaults: DocsDefaults, explicit_lang: str, explicit_title: str
    ) -> tuple[DocsLocaleConfig, ...]:
        configured = self.locales
        if not configured:
            tag = self.site.lang or next(iter(defaults.locales), "zh-CN")
            configured = (DocsLocaleConfig(tag=tag, label=defaults.locales.get(tag, tag)),)
        if explicit_lang and explicit_lang != configured[0].tag:
            raise DocsError(
                "cli.docs.error.bad_config",
                path=str(self.root / CONFIG_FILENAME),
                reason=i18n.t("cli.docs.reason.lang_mismatch"),
            )
        resolved: list[DocsLocaleConfig] = []
        for locale in configured:
            tag = locale.tag.strip()
            if not LOCALE_PATTERN.match(tag):
                raise DocsError(
                    "cli.docs.error.bad_config",
                    path=str(self.root / CONFIG_FILENAME),
                    reason=i18n.t("cli.docs.reason.invalid_locale_tag", tag=locale.tag),
                )
            locale_i18n_labels = _i18n_labels(tag)
            locale_i18n_groups = _i18n_group_titles(tag)
            locale_title = locale.title or explicit_title or _i18n_site_title(tag) or defaults.site.get("title", "")
            resolved.append(
                replace(
                    locale,
                    tag=tag,
                    label=locale.label or defaults.locales.get(tag, tag),
                    title=locale_title,
                    labels={**defaults.labels, **locale_i18n_labels, **dict(self.labels), **dict(locale.labels)},
                    group_titles={
                        **defaults.group_titles,
                        **locale_i18n_groups,
                        **dict(self.group_titles),
                        **dict(locale.group_titles),
                    },
                )
            )
        tags = [locale.tag for locale in resolved]
        if len(set(tags)) != len(tags):
            raise DocsError(
                "cli.docs.error.bad_config",
                path=str(self.root / CONFIG_FILENAME),
                reason=i18n.t("cli.docs.reason.duplicate_locale_tag"),
            )
        object.__setattr__(
            self, "site", replace(self.site, lang=resolved[0].tag, title=explicit_title or resolved[0].title)
        )
        return tuple(resolved)

    @property
    def default_locale(self) -> DocsLocaleConfig:
        """默认语言。"""
        return self.locales[0]

    @property
    def cache_docs_dir(self) -> Path:
        """生成器与工具链共用的缓存目录 ``<实例根目录>/cache/docs``。"""
        return self.root / "cache" / "docs"

    @property
    def out_dir(self) -> Path:
        """输出目录的绝对路径。配置为相对路径时相对实例根目录解析。"""
        configured = Path(self.build.out_dir).expanduser()
        return configured if configured.is_absolute() else self.root / configured

    @property
    def base(self) -> str:
        """当前生效的基础路径，环境变量优先于配置文件。"""
        return normalize_base(os.environ.get(BASE_ENV) or self.site.base)

    @property
    def pyodide_url(self) -> str:
        """当前生效的 Pyodide 镜像基础地址，环境变量优先于配置文件。"""
        return (os.environ.get(PYODIDE_URL_ENV) or self.site.pyodide_url).strip()


def normalize_base(value: str) -> str:
    """将基础路径规范化为以 ``/`` 开头并结尾的形式。"""
    text = (value or "").strip()
    if not text or text == "/":
        return "/"
    if not text.startswith("/"):
        text = "/" + text
    if not text.endswith("/"):
        text += "/"
    return text


def load_config(instance: Any) -> DocsConfig:
    """读取实例的 ``docs.toml``，缺失时使用默认值。

    :param instance: 包含 ``root`` 属性的实例。
    :return: 解析后的配置。
    :raises DocsError: 文件不是有效的 TOML，或站点与构建配置段不是表结构。
    """
    root = Path(instance.root)
    path = root / CONFIG_FILENAME
    if not path.is_file():
        return DocsConfig(root=root)
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise DocsError("cli.docs.error.bad_config", path=str(path), reason=str(exc)) from exc

    site = _table(data, "site", path)
    build = _table(data, "build", path)
    locales = _locale_config(data, path)
    theme = _table(data, "theme", path)
    deploy = _table(data, "deploy", path)
    return DocsConfig(
        root=root,
        site=DocsSiteConfig(
            title=_text(site, "title", ""),
            lang=_text(site, "lang", ""),
            base=_text(site, "base", ""),
            logo=_text(site, "logo", ""),
            logo_dark=_text(site, "logo_dark", ""),
            avatar=_text(site, "avatar", ""),
            character=_text(site, "character", ""),
            credits=_text(site, "credits", ""),
            favicon=_text(site, "favicon", ""),
            command_prefix=_text(site, "command_prefix", "").strip() or read_command_prefix(root),
            pyodide_url=_text(site, "pyodide_url", "").strip(),
        ),
        build=DocsBuildConfig(
            out_dir=_text(build, "out_dir", ""),
            webp=_build_flag(build, "webp", path),
            webp_keep_original=_build_flag(build, "webp_keep_original", path),
        ),
        theme=DocsThemeConfig(
            source=_text(theme, "source", DEFAULT_THEME_SOURCE),
            color=_theme_color(theme, path),
        ),
        labels=_string_map(data, path, "labels"),
        group_titles=_string_map(data, path, "group_titles"),
        icons=_string_map(data, path, "icons"),
        category_icons=_string_map(data, path, "category_icons"),
        assets=_string_map(data, path, "assets"),
        locales=locales,
        footer=_footer_config(data, path),
        deploy=dict(deploy),
    )


def _read_config_document(path: Path) -> dict[str, Any]:
    try:
        if path.suffix.lower() == ".json":
            data = json.loads(path.read_text(encoding="utf-8"))
        else:
            data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, tomllib.TOMLDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _merge_config(base: dict[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    for key, value in override.items():
        if isinstance(value, Mapping) and isinstance(base.get(key), Mapping):
            base[key] = _merge_config(dict(base[key]), value)
        else:
            base[key] = value
    return base


def read_command_prefix(root: Path) -> str:
    """读取实例核心配置中的首个命令前缀。

    核心配置缺失、无法解析或无可用前缀时返回空字符串，文档站点正常构建且用法行保持无前缀。
    先读取 ``config/global`` 中的默认层，再由 ``config/config.toml`` 覆盖。

    :param root: 实例根目录。
    :return: 首个命令前缀。
    """
    directory = Path(root) / "config"
    data: dict[str, Any] = {}
    for path in (directory / "global" / "config.global.toml", directory / "global" / "config.global.json"):
        data = _merge_config(data, _read_config_document(path))
    data = _merge_config(data, _read_config_document(Path(root) / CORE_CONFIG_FILENAME))
    core = data.get("config")
    if not isinstance(core, Mapping):
        return ""
    prefixes = core.get("command_prefix")
    if not isinstance(prefixes, list):
        return ""
    for prefix in prefixes:
        if isinstance(prefix, str) and prefix.strip():
            return prefix.strip()
    return ""


def _footer_config(data: Mapping[str, Any], path: Path, *, default_text_to_link: bool = True) -> DocsFooterConfig:
    section = data.get("footer")
    if section is None:
        return DocsFooterConfig()
    if not isinstance(section, Mapping):
        raise DocsError(
            "cli.docs.error.bad_config", path=str(path), reason=i18n.t("cli.docs.reason.not_table", target="[footer]")
        )
    return DocsFooterConfig(
        enabled=_footer_bool(section, "enabled", path),
        title=_text(section, "title", "").strip(),
        text=_footer_text(section, path),
        image=_text(section, "image", "").strip(),
        links=_footer_links(section, path, default_text_to_link=default_text_to_link),
        copyright=_text(section, "copyright", "").strip(),
    )


def _merge_footer(configured: DocsFooterConfig, defaults: DocsFooterConfig) -> DocsFooterConfig:
    # 正文与按钮区分“未配置”和“配置为空”，空元组表示有意不显示该类内容。
    return DocsFooterConfig(
        enabled=configured.enabled,
        title=configured.title or defaults.title,
        text=defaults.text if configured.text is None else configured.text,
        image=configured.image or defaults.image,
        links=defaults.links if configured.links is None else configured.links,
        copyright=configured.copyright or defaults.copyright,
    )


def _footer_bool(data: Mapping[str, Any], name: str, path: Path) -> bool:
    value = data.get(name)
    if value is None:
        return True
    if not isinstance(value, bool):
        raise DocsError(
            "cli.docs.error.bad_config",
            path=str(path),
            reason=i18n.t("cli.docs.reason.not_boolean", target=f"[footer] {name}"),
        )
    return value


def _footer_text(data: Mapping[str, Any], path: Path) -> tuple[str, ...] | None:
    value = data.get("text")
    if value is None:
        return None
    if isinstance(value, str):
        return (value.strip(),) if value.strip() else ()
    if not isinstance(value, list) or not all(isinstance(line, str) for line in value):
        raise DocsError(
            "cli.docs.error.bad_config",
            path=str(path),
            reason=i18n.t("cli.docs.reason.footer_text_invalid"),
        )
    return tuple(line.strip() for line in value if line.strip())


def _footer_links(
    data: Mapping[str, Any], path: Path, *, default_text_to_link: bool = True
) -> tuple[DocsFooterLink, ...] | None:
    value = data.get("links")
    if value is None:
        return None
    if not isinstance(value, list):
        raise DocsError(
            "cli.docs.error.bad_config",
            path=str(path),
            reason=i18n.t("cli.docs.reason.footer_links_invalid"),
        )
    links: list[DocsFooterLink] = []
    for item in value:
        if not isinstance(item, Mapping):
            raise DocsError(
                "cli.docs.error.bad_config",
                path=str(path),
                reason=i18n.t("cli.docs.reason.not_table", target="[[footer.links]]"),
            )
        link = _text(item, "link", "").strip()
        if not link:
            raise DocsError(
                "cli.docs.error.bad_config",
                path=str(path),
                reason=i18n.t("cli.docs.reason.footer_link_missing"),
            )
        raw_text = _text(item, "text", "").strip()
        links.append(
            DocsFooterLink(
                text=raw_text or (link if default_text_to_link else ""),
                link=link,
                icon=_text(item, "icon", "").strip(),
            )
        )
    return tuple(links)


def _theme_color(data: Mapping[str, Any], path: Path) -> str:
    value = _text(data, "color", "").strip()
    if value and not _COLOR_PATTERN.match(value):
        raise DocsError(
            "cli.docs.error.bad_config",
            path=str(path),
            reason=i18n.t("cli.docs.reason.theme_color_hex"),
        )
    return value.lower()


def _locale_labels(data: Mapping[str, Any], path: Path) -> dict[str, str]:
    section = data.get("locales", {})
    if not isinstance(section, Mapping):
        raise DocsError(
            "cli.docs.error.bad_config",
            path=str(path),
            reason=i18n.t("cli.docs.reason.not_table", target="locales"),
        )
    labels: dict[str, str] = {}
    for tag, value in section.items():
        if isinstance(value, str) and value.strip():
            labels[str(tag)] = value.strip()
            continue
        if not isinstance(value, Mapping):
            raise DocsError(
                "cli.docs.error.bad_config",
                path=str(path),
                reason=i18n.t("cli.docs.reason.not_table", target=f"locales.{tag}"),
            )
        label = value.get("label")
        if isinstance(label, str) and label.strip():
            labels[str(tag)] = label.strip()
    return labels


def _locale_config(data: Mapping[str, Any], path: Path) -> tuple[DocsLocaleConfig, ...]:
    site = _table(data, "site", path)
    tags = site.get("locales")
    configured: list[str] = []
    if tags is not None:
        if not isinstance(tags, list) or not all(isinstance(tag, str) and tag.strip() for tag in tags):
            raise DocsError(
                "cli.docs.error.bad_config",
                path=str(path),
                reason=i18n.t("cli.docs.reason.site_locales_invalid"),
            )
        configured = [tag.strip() for tag in tags]
    tables = _table(data, "locales", path)
    known = load_defaults().locales
    missing = [tag for tag in configured if tag not in tables and tag not in known]
    if missing:
        raise DocsError(
            "cli.docs.error.bad_config",
            path=str(path),
            reason=i18n.t("cli.docs.reason.not_defined", target=f"locales.{missing[0]}"),
        )
    entries: list[DocsLocaleConfig] = []
    for tag, value in tables.items():
        if not isinstance(value, Mapping):
            raise DocsError(
                "cli.docs.error.bad_config",
                path=str(path),
                reason=i18n.t("cli.docs.reason.not_table", target=f"locales.{tag}"),
            )
        entries.append(
            DocsLocaleConfig(
                tag=str(tag),
                label=_text(value, "label", "").strip(),
                title=_text(value, "title", "").strip(),
                labels=_string_table(value, path, "labels"),
                group_titles=_string_table(value, path, "group_titles"),
            )
        )
    if not configured:
        return ()
    by_tag = {entry.tag: entry for entry in entries}
    return tuple(by_tag.get(tag) or DocsLocaleConfig(tag=tag, label=known.get(tag, "")) for tag in configured)


def _string_table(data: Mapping[str, Any], path: Path, table: str) -> dict[str, str]:
    section = data.get(table, {})
    if not isinstance(section, Mapping):
        raise DocsError(
            "cli.docs.error.bad_config",
            path=str(path),
            reason=i18n.t("cli.docs.reason.not_table", target=table),
        )
    values: dict[str, str] = {}
    for key, value in section.items():
        if not isinstance(value, str) or not value.strip():
            raise DocsError(
                "cli.docs.error.bad_config",
                path=str(path),
                reason=i18n.t("cli.docs.reason.not_non_empty_string", target=f"{table}.{key}"),
            )
        values[str(key)] = value.strip()
    return values


def _string_map(data: Mapping[str, Any], path: Path, table: str) -> dict[str, str]:
    section = data.get(table, {})
    if not isinstance(section, Mapping):
        raise DocsError(
            "cli.docs.error.bad_config",
            path=str(path),
            reason=i18n.t("cli.docs.reason.not_table", target=table),
        )
    icons: dict[str, str] = {}
    for key, value in section.items():
        if not isinstance(value, str) or not value.strip():
            raise DocsError(
                "cli.docs.error.bad_config",
                path=str(path),
                reason=i18n.t("cli.docs.reason.not_non_empty_string", target=f"{table}.{key}"),
            )
        icons[str(key)] = value.strip()
    return icons


def _bool_map(data: Mapping[str, Any], path: Path, table: str) -> dict[str, bool]:
    section = _table(data, table, path)
    flags: dict[str, bool] = {}
    for key, value in section.items():
        if not isinstance(value, bool):
            raise DocsError(
                "cli.docs.error.bad_config",
                path=str(path),
                reason=i18n.t("cli.docs.reason.not_boolean", target=f"{table}.{key}"),
            )
        flags[str(key)] = value
    return flags


def _build_flag(data: Mapping[str, Any], name: str, path: Path) -> bool | None:
    value = data.get(name)
    if value is None:
        return None
    if not isinstance(value, bool):
        raise DocsError(
            "cli.docs.error.bad_config",
            path=str(path),
            reason=i18n.t("cli.docs.reason.not_boolean", target=f"[build] {name}"),
        )
    return value


def site_asset_path(root: Path, value: str) -> Path | None:
    """将站点或页脚素材配置值（例如 ``site.logo``、``site.favicon``）解析为本机文件路径。

    URL 与站点绝对路径（以 ``/`` 开头）返回 ``None``。相对路径必须位于实例根目录内且文件存在。

    :param root: 实例根目录。
    :param value: 配置值。
    :return: 本机文件路径，或 ``None``。
    :raises DocsError: 相对路径超出实例根目录范围或文件不存在。
    """
    text = (value or "").strip()
    if not text or _URL_PATTERN.match(text) or text.startswith("/"):
        return None
    root = Path(root).expanduser().resolve()
    path = (root / text).expanduser()
    resolved = path.resolve()
    if not resolved.is_relative_to(root):
        raise DocsError("cli.docs.error.unsafe_path", path=str(path))
    if not resolved.is_file():
        raise DocsError("cli.docs.error.site_asset_missing", path=str(resolved))
    return resolved


def _table(data: Mapping[str, Any], name: str, path: Path) -> Mapping[str, Any]:
    value = data.get(name)
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise DocsError(
            "cli.docs.error.bad_config",
            path=str(path),
            reason=i18n.t("cli.docs.reason.not_table", target=f"[{name}]"),
        )
    return value


def _text(data: Mapping[str, Any], name: str, default: str) -> str:
    value = data.get(name)
    return default if value is None else str(value)
