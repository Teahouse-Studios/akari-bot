"""`doc_facts` 采集的单元测试。

每个用例仅在 `tmp_path` 下构造最小包目录，以纯文件系统扫描方式运行，与仓库已安装包完全隔离。
"""

import json
from pathlib import Path
from unittest.mock import patch

from akaribot.core.entrypoints import doc_facts, docs
from akaribot.core.entrypoints.doc_facts import collect_package_facts


class _Spec:
    def __init__(self, location: Path):
        self.submodule_search_locations = [str(location)]


def _write(package_dir: Path, name: str, text: str) -> None:
    path = package_dir / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _write_comments(package_dir: Path, comments: dict[str, str]) -> None:
    _write(package_dir, "locales/zh_cn.json", json.dumps(comments, ensure_ascii=False))


def test_collect_config_tables(tmp_path: Path):
    """core.entrypoints.doc_facts 配置表与敏感表采集测试。"""
    package_dir = tmp_path / "modules" / "demo"
    _write(
        package_dir,
        "config.py",
        "from akaribot.core.api import on_module_config\n"
        "\n"
        "\n"
        '@on_module_config("demo")\n'
        "class DemoConfig:\n"
        "    enable: bool = True\n"
        '    demo_names: list = ["alpha", "beta"]\n'
        "    demo_ratio: float = 0.5\n"
        '    demo_label = "演示"\n'
        "\n"
        "\n"
        '@on_module_config("demo", secret=True)\n'
        "class DemoSecretConfig:\n"
        '    demo_token: str = ""\n',
    )
    _write_comments(
        package_dir,
        {
            "config.comments.module_demo.enable": "是否启用演示模块。",
            "config.comments.module_demo.demo_names": "演示名单。",
            "config.comments.module_demo.demo_ratio": "演示比例。",
            "config.comments.module_demo.demo_label": "演示标签。",
            "config.comments.module_demo_secret.demo_token": "演示令牌。",
            "config.comments.module_demo.note": "未声明的字段。",
        },
    )

    facts = collect_package_facts(package_dir, [])

    assert facts["config"] == [
        {
            "table": "module_demo",
            "file": "config/module_demo.toml",
            "secret": False,
            "fields": [
                {
                    "name": "enable",
                    "type": "bool",
                    "default": True,
                    "secret": False,
                    "comment": "是否启用演示模块。",
                    "required": False,
                },
                {
                    "name": "demo_names",
                    "type": "list",
                    "default": ["alpha", "beta"],
                    "secret": False,
                    "comment": "演示名单。",
                    "required": False,
                },
                {
                    "name": "demo_ratio",
                    "type": "float",
                    "default": 0.5,
                    "secret": False,
                    "comment": "演示比例。",
                    "required": False,
                },
                {
                    "name": "demo_label",
                    "type": "",
                    "default": "演示",
                    "secret": False,
                    "comment": "演示标签。",
                    "required": False,
                },
            ],
        },
        {
            "table": "module_demo_secret",
            "file": "config/module_demo.toml",
            "secret": True,
            "fields": [
                {
                    "name": "demo_token",
                    "type": "str",
                    "default": "",
                    "secret": True,
                    "comment": "演示令牌。",
                    "required": False,
                }
            ],
        },
    ]
    assert facts["features"] == {}


def test_collect_config_fallback_and_required(tmp_path: Path):
    """core.entrypoints.doc_facts 表名回退、必填字段与无效能力文件测试。"""
    package_dir = tmp_path / "demo"
    _write(
        package_dir,
        "config.py",
        "from akaribot.core.api import on_module_config\n"
        "\n"
        "\n"
        "class PlainConfig:\n"
        "    plain_value = 1\n"
        "\n"
        "\n"
        '@on_module_config("demo")\n'
        "class DemoConfig:\n"
        "    required_value: str\n"
        "    counter: int = 1\n",
    )
    _write(package_dir, "features.py", "features = object()\n")

    warnings: list[str] = []
    facts = collect_package_facts(package_dir, warnings)

    assert warnings == []
    assert [item["table"] for item in facts["config"]] == ["module_demo"]
    assert facts["config"][0]["file"] == "config/module_demo.toml"
    assert facts["config"][0]["fields"] == [
        {
            "name": "required_value",
            "type": "str",
            "default": None,
            "secret": False,
            "comment": "",
            "required": True,
        },
        {"name": "counter", "type": "int", "default": 1, "secret": False, "comment": "", "required": False},
    ]
    assert facts["features"] == {}


def test_collect_adapter_features(tmp_path: Path):
    """core.entrypoints.doc_facts 适配器平台表与能力采集测试。"""
    package_dir = tmp_path / "adapters" / "demo"
    _write(
        package_dir,
        "config.py",
        "from akaribot.core.api import on_bot_config\n"
        "\n"
        "\n"
        '@on_bot_config("demo")\n'
        "class DemoConfig:\n"
        "    enable: bool = False\n",
    )
    _write(
        package_dir,
        "features.py",
        "from akaribot.core.builtins.session.features import Features\n"
        "from akaribot.core.config.base import CoreConfig\n"
        "\n"
        "features = Features(\n"
        "    support_image=True,\n"
        "    support_audio=False,\n"
        "    use_url_manager=CoreConfig.enable_urlmanager,\n"
        ")\n",
    )

    facts = collect_package_facts(package_dir, [])

    assert facts["config"][0]["table"] == "bot_demo"
    assert facts["config"][0]["file"] == "config/bot_demo.toml"
    assert bool(facts["config"][0]["fields"][0]["comment"])
    assert facts["features"] == {"support_image": True, "support_audio": False}
    assert all(isinstance(value, bool) for value in facts["features"].values())
    assert facts["features_dynamic"] == ["use_url_manager"]


def test_collect_core_config_directory(tmp_path: Path):
    """core.entrypoints.doc_facts 核心配置目录与 on_config 装饰器采集测试。"""
    package_dir = tmp_path / "core"
    _write(
        package_dir,
        "config/core.py",
        "from akaribot.core.builtins.config.decorator import on_config\n"
        "\n"
        "\n"
        '@on_config("config")\n'
        "class CoreConfig:\n"
        "    debug: bool = False\n"
        "\n"
        "\n"
        '@on_config("config", secret=True)\n'
        "class CoreSecretConfig:\n"
        '    proxy: str = ""\n',
    )
    _write(
        package_dir,
        "config/webrender.py",
        "from akaribot.core.builtins.config.decorator import on_config\n"
        "\n"
        "\n"
        '@on_config("webrender")\n'
        "class WebRenderConfig:\n"
        "    enable: bool = False\n",
    )
    _write_comments(
        package_dir,
        {
            "config.comments.config.debug": "是否启用调试模式。",
            "config.comments.secret.proxy": "出站请求代理地址。",
            "config.comments.webrender.enable": "是否开启 WebRender。",
        },
    )

    warnings: list[str] = []
    facts = collect_package_facts(package_dir, warnings)

    assert warnings == []
    assert [(item["table"], item["file"], item["secret"]) for item in facts["config"]] == [
        ("config", "config/config.toml", False),
        ("secret", "config/config.toml", True),
        ("webrender", "config/webrender.toml", False),
    ]
    assert [item["fields"][0]["comment"] for item in facts["config"]] == [
        "是否启用调试模式。",
        "出站请求代理地址。",
        "是否开启 WebRender。",
    ]


def test_collect_config_syntax_error(tmp_path: Path):
    """core.entrypoints.doc_facts 配置语法错误时的告警测试。"""
    package_dir = tmp_path / "demo"
    _write(package_dir, "config.py", "class Broken(:\n    pass\n")

    warnings: list[str] = []
    facts = collect_package_facts(package_dir, warnings)

    assert facts == {"config": [], "features": {}}
    assert len(warnings) == 1
    assert "demo" in warnings[0]
    assert "config.py" in warnings[0]


def test_collect_missing_files(tmp_path: Path):
    """core.entrypoints.doc_facts 缺少配置与能力文件时的空结果测试。"""
    warnings: list[str] = []

    assert collect_package_facts(tmp_path / "empty", warnings) == {"config": [], "features": {}}
    assert warnings == []


def test_build_package_includes_facts(tmp_path: Path):
    """core.entrypoints.docs 包清单包含结构化数据测试。"""
    package_dir = tmp_path / "akaribot" / "modules" / "demo"
    _write(package_dir, "docs/index.md", "# 演示\n")
    _write(
        package_dir,
        "config.py",
        "from akaribot.core.api import on_module_config\n"
        "\n"
        "\n"
        '@on_module_config("demo")\n'
        "class DemoConfig:\n"
        "    enable: bool = True\n",
    )

    warnings: list[str] = []
    item = docs._build_package(
        "module-demo",
        "akaribot.modules.demo",
        dist_name="akari-bot-module-demo",
        version="0.1.0",
        summary="",
        dependencies=[],
        editable=True,
        find_spec=lambda name: _Spec(package_dir),
        warnings=warnings,
    )

    assert item is not None
    assert item["facts"]["config"][0]["table"] == "module_demo"
    assert item["facts"]["features"] == {}
    assert warnings == []


def test_collect_manifest_and_aliases(tmp_path: Path):
    """core.entrypoints.doc_facts 包清单与模块别名采集测试。"""
    package_dir = tmp_path / "modules" / "demo"
    _write(
        package_dir,
        "manifest.toml",
        "schema = 1\n"
        'requires_core_api = ">=1,<2"\n'
        'config_table = "module_demo"\n'
        'provides_modules = ["demo", "demo-extra"]\n'
        'owned_tables = ["module_demo_records"]\n',
    )
    _write(
        package_dir,
        "__init__.py",
        "from akaribot.core.api import module\n"
        'm = module("demo", alias="dm")\n'
        'm2 = module("demo-extra", alias=["dx", "dm"])\n',
    )
    _write(
        package_dir,
        "sub.py",
        'from akaribot.core.api import module\nm3 = module("demo-sub", alias={"subcmd": "demo sub", "dx": "demo x"})\n',
    )

    warnings: list[str] = []
    facts = collect_package_facts(package_dir, warnings)

    assert warnings == []
    assert facts["manifest"] == {
        "owned_tables": ["module_demo_records"],
        "provides_modules": ["demo", "demo-extra"],
        "config_table": "module_demo",
        "requires_core_api": ">=1,<2",
    }
    assert facts["aliases"] == ["dm", "dx", "subcmd"]


def test_collect_manifest_invalid_toml_warns(tmp_path: Path):
    """core.entrypoints.doc_facts 无效 manifest.toml 告警测试。"""
    package_dir = tmp_path / "modules" / "broken"
    _write(package_dir, "manifest.toml", "owned_tables = [\n")

    warnings: list[str] = []
    facts = collect_package_facts(package_dir, warnings)

    assert "manifest" not in facts
    assert len(warnings) == 1
    assert "manifest.toml" in warnings[0]


def test_collect_brand_and_color_catalogs_synthetic(tmp_path: Path):
    """core.entrypoints.doc_facts 品牌与颜色目录静态采集测试。"""
    brand_dir = tmp_path / "assets" / "brand"
    _write(
        brand_dir,
        "pixel/characters/akaribot/expressions_extra.py",
        'EXPRESSIONS_COMEDY = {"sneeze": object()}\nDURATIONS_COMEDY = {"sneeze": 900}\n',
    )
    _write(
        brand_dir,
        "pixel/characters/akaribot/features.py",
        "from .expressions_extra import DURATIONS_COMEDY, EXPRESSIONS_COMEDY\n"
        'EXPRESSIONS = {"smile": object(), **EXPRESSIONS_COMEDY}\n'
        'FACE_DURATIONS = {"smile": 400, **DURATIONS_COMEDY}\n',
    )
    _write(
        brand_dir,
        "pixel/characters/akaribot/stories_entrances.py",
        'ENTRANCE_STORIES = {"book_portal_in": object()}\n',
    )
    _write(
        brand_dir,
        "pixel/characters/akaribot/stories.py",
        'from .stories_entrances import ENTRANCE_STORIES\nSTORIES = {"water": object(), **ENTRANCE_STORIES}\n',
    )
    _write(
        brand_dir,
        "docs/config/global/docs.global.toml",
        'brand = true\nlogo = "logo.png"\ncredits = "credits.txt"\n',
    )

    warnings: list[str] = []
    brand_facts = collect_package_facts(brand_dir, warnings)

    assert warnings == []
    catalog = brand_facts["brand_catalog"]
    assert [row["name"] for row in catalog["expressions"]["rows"]] == ["smile", "sneeze"]
    assert [row["name"] for row in catalog["scenes"]["rows"]] == ["water", "book_portal_in"]
    assert [row["slot"] for row in catalog["slots"]["rows"]] == ["logo", "credits"]

    color_dir = tmp_path / "modules" / "color"
    _write(color_dir, "assets/material_colors.json", json.dumps({"red-500": "#f44336", "blue-500": "#2196f3"}))
    _write(color_dir, "__init__.py", 'css_names_to_hex = {"rebeccapurple": "#663399"}\n')

    color_facts = collect_package_facts(color_dir, warnings)

    assert warnings == []
    colors = color_facts["color_catalog"]
    assert len(colors["material"]["rows"]) == 2
    assert colors["css"]["rows"] == [{"name": "rebeccapurple", "hex": "#663399", "preview": "#663399"}]
    assert any(col.get("swatch") is True for col in colors["css"]["columns"])


def test_collect_real_core_brand_color_facts():
    """core.entrypoints.doc_facts 真实核心、品牌与颜色包采集测试。"""
    core_dir = Path(docs.__file__).resolve().parents[1]
    warnings: list[str] = []
    core_facts = collect_package_facts(core_dir, warnings)

    assert warnings == []
    assert "manifest" in core_facts
    assert len(core_facts["manifest"]["owned_tables"]) >= 10
    enums = core_facts["core_enums"]
    assert set(enums) == {
        "hook_points",
        "exit_codes",
        "message_elements",
        "permission_levels",
        "platform_permissions",
        "ke_codes",
        "parser_errors",
    }
    assert len(enums["hook_points"]["rows"]) == 19
    assert len(enums["exit_codes"]["rows"]) == 4
    assert len(enums["permission_levels"]["rows"]) == 4
    assert len(enums["platform_permissions"]["rows"]) >= 13
    assert len(enums["message_elements"]["rows"]) >= 14
    assert len(enums["ke_codes"]["rows"]) >= 11
    assert len(enums["parser_errors"]["rows"]) >= 5

    repo_packages = core_dir.parents[2]
    brand_dir = repo_packages / "akari-bot-assets-brand" / "akaribot" / "assets" / "brand"
    if brand_dir.is_dir():
        brand_facts = collect_package_facts(brand_dir, warnings)
        assert warnings == []
        assert len(brand_facts["brand_catalog"]["expressions"]["rows"]) == 47
        assert len(brand_facts["brand_catalog"]["scenes"]["rows"]) == 29
        assert len(brand_facts["brand_catalog"]["slots"]["rows"]) == 5

    color_dir = repo_packages / "modules" / "akari-bot-module-color" / "akaribot" / "modules" / "color"
    if color_dir.is_dir():
        color_facts = collect_package_facts(color_dir, warnings)
        assert warnings == []
        assert len(color_facts["color_catalog"]["css"]["rows"]) == 148
        assert len(color_facts["color_catalog"]["material"]["rows"]) == 256
        assert color_facts["aliases"] == ["colour"]


def test_disk_cache_hit_invalidation_and_corrupt_fallback(tmp_path: Path, monkeypatch):
    """core.entrypoints.doc_facts 磁盘缓存命中、变更失效与损坏回退测试。"""
    cache_dir = tmp_path / "facts_cache"
    monkeypatch.setenv("AKARI_DOC_FACTS_CACHE_DIR", str(cache_dir))

    package_dir = tmp_path / "modules" / "cached_demo"
    _write(
        package_dir,
        "config.py",
        "from akaribot.core.api import on_module_config\n"
        '\n@on_module_config("cached_demo")\n'
        "class CachedDemoConfig:\n"
        "    enable: bool = True\n",
    )
    _write(
        package_dir,
        "__init__.py",
        'from akaribot.core.api import module\nm = module("cached_demo", alias="cd")\n',
    )

    w1: list[str] = []
    first = collect_package_facts(package_dir, w1)
    cache_files = list(cache_dir.glob("*.json"))
    assert len(cache_files) == 1
    assert first["aliases"] == ["cd"]
    assert [f["name"] for f in first["config"][0]["fields"]] == ["enable"]

    # 再次读取直接命中磁盘缓存，无需重新全量计算。
    w2: list[str] = []
    with patch.object(doc_facts, "_collect_package_facts_uncached", side_effect=AssertionError("should hit cache")):
        second = collect_package_facts(package_dir, w2)
    assert second == first and w2 == w1

    # 修改已有文件后缓存自动失效并重新采集。
    _write(
        package_dir,
        "config.py",
        "from akaribot.core.api import on_module_config\n"
        '\n@on_module_config("cached_demo")\n'
        "class CachedDemoConfig:\n"
        "    enable: bool = True\n"
        "    timeout: int = 30\n",
    )
    third = collect_package_facts(package_dir, [])
    assert [f["name"] for f in third["config"][0]["fields"]] == ["enable", "timeout"]

    # 新增与删除源码文件后目录校验信息变化并触发重新计算。
    extra = package_dir / "extra.py"
    _write(package_dir, "extra.py", 'from akaribot.core.api import module\nm2 = module("extra", alias="ex")\n')
    fourth = collect_package_facts(package_dir, [])
    assert fourth["aliases"] == ["cd", "ex"]

    extra.unlink()
    fifth = collect_package_facts(package_dir, [])
    assert fifth["aliases"] == ["cd"]

    # 缓存文件损坏时静默回退至全量计算并重写有效缓存。
    cache_files[0].write_text("{corrupt-json", encoding="utf-8")
    sixth = collect_package_facts(package_dir, [])
    assert sixth == fifth
    assert json.loads(cache_files[0].read_text(encoding="utf-8"))["schema"] == doc_facts._CACHE_SCHEMA

    # 缓存路径不可写时静默回退并保持正常采集结果。
    blocker = tmp_path / "not_a_dir"
    blocker.write_text("file", encoding="utf-8")
    monkeypatch.setenv("AKARI_DOC_FACTS_CACHE_DIR", str(blocker / "nested"))
    seventh = collect_package_facts(package_dir, [])
    assert seventh == fifth
