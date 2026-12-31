import copy
import hashlib
import importlib.util
import io
import json
import sys
import tempfile
import zipfile
from pathlib import Path
from urllib.error import HTTPError
from unittest.mock import patch

from akaribot.testing import Tester, func_case

REPO_ROOT = Path(__file__).resolve().parents[3]
TOOL_PATH = REPO_ROOT / ".github" / "scripts" / "publish_registry.py"
TESTPYPI_TOOL_PATH = REPO_ROOT / ".github" / "scripts" / "testpypi_publish.py"


def _load_tool(name=None, path=None):
    module_name = name or "publish_registry_under_test"
    spec = importlib.util.spec_from_file_location(module_name, path or TOOL_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


tool = _load_tool()
testpypi_tool = _load_tool("testpypi_publish_under_test", TESTPYPI_TOOL_PATH)


def _wheel(dist="akari-bot-module-sample", version="0.1.0", *, console=False, extra_metadata="", extra_files=None):
    stream = io.BytesIO()
    prefix = dist.replace("-", "_") + "-" + version + ".dist-info/"
    with zipfile.ZipFile(stream, "w") as archive:
        archive.writestr(prefix + "METADATA", f"Name: {dist}\nVersion: {version}\nSummary: 示例\n{extra_metadata}")
        archive.writestr(
            prefix + "entry_points.txt",
            "[console_scripts]\nexample = example:main\n"
            if console
            else "[akaribot.modules]\nsample = akaribot.modules.sample\n",
        )
        archive.writestr(
            "akaribot/modules/sample/manifest.toml",
            'schema = 1\nrequires_core_api = ">=1,<2"\nprovides_modules = ["sample"]\n',
        )
        archive.writestr("akaribot/modules/sample/locales/zh_cn.json", '{"sample.help.desc":"示例模块"}')
        for arcname, data in (extra_files or {}).items():
            archive.writestr(arcname, data)
    return stream.getvalue()


def _record(dist="akari-bot-module-sample", version="0.1.0"):
    return {
        "dist": dist,
        "version": version,
        "published_at": "2026-01-01T00:00:00Z",
        "files": {"sample.whl": "abc"},
        "wheel_url": "https://files.pythonhosted.org/sample.whl",
        "wheel_sha256": "abc",
        "section": "modules",
        "entry": {"dist": dist, "latest": version, "requires_core_api": ">=1,<2"},
    }


def _ledger():
    core = _record("akari-bot-core")
    core.update(section="core", entry={"dist": "akari-bot-core", "latest": "0.1.0", "api_version": 1})
    return {"schema": 1, "channels": {"stable": {"akari-bot-core": core}}}


def _remote(contents):
    wheel = "akari_bot_module_sample-0.1.0-py3-none-any.whl"
    sdist = "akari_bot_module_sample-0.1.0.tar.gz"
    payload = {
        "info": {"name": "akari-bot-module-sample", "version": "0.1.0"},
        "urls": [
            {
                "filename": name,
                "packagetype": kind,
                "url": "https://files.pythonhosted.org/" + name,
                "digests": {"sha256": hashlib.sha256(data).hexdigest()},
                "upload_time_iso_8601": "2026-01-01T00:00:00Z",
                "yanked": False,
            }
            for name, kind, data in ((wheel, "bdist_wheel", contents), (sdist, "sdist", b"sdist"))
        ],
    }
    expected = {
        "dist": "akari-bot-module-sample",
        "version": "0.1.0",
        "files": {item["filename"]: item["digests"]["sha256"] for item in payload["urls"]},
    }
    responses = {
        "https://pypi.org/pypi/akari-bot-module-sample/0.1.0/json": json.dumps(payload).encode(),
        "https://files.pythonhosted.org/" + wheel: contents,
        "https://files.pythonhosted.org/" + sdist: b"sdist",
    }
    return payload, expected, responses


def _test_verified_artifacts_provide_metadata():
    contents = _wheel()
    _, expected, responses = _remote(contents)
    with patch.object(tool, "_download", side_effect=responses.__getitem__):
        record, wheel = tool._published("akari-bot-module-sample", "0.1.0", expected)
    section, entry = tool._entry(record, wheel)
    return (
        section == "modules"
        and entry["summary"] == {"zh_cn": "示例模块"}
        and entry["sha256"] == hashlib.sha256(contents).hexdigest()
    )


def _test_partial_upload_is_rejected():
    contents = _wheel()
    payload, expected, responses = _remote(contents)
    payload["urls"].pop()
    responses[next(iter(responses))] = json.dumps(payload).encode()
    with patch.object(tool, "_download", side_effect=responses.__getitem__):
        try:
            tool._published("akari-bot-module-sample", "0.1.0", expected)
        except tool.ReleaseError:
            return True
    return False


def _test_corrupt_download_is_rejected():
    contents = _wheel()
    _, expected, responses = _remote(contents)
    responses["https://files.pythonhosted.org/akari_bot_module_sample-0.1.0-py3-none-any.whl"] = b"corrupt"
    with patch.object(tool, "_download", side_effect=responses.__getitem__):
        try:
            tool._published("akari-bot-module-sample", "0.1.0", expected)
        except tool.ReleaseError:
            return True
    return False


def _test_non_registry_distribution_is_recorded():
    record = _record("akari-bot-cli")
    record["section"], record["entry"] = tool._entry(record, _wheel("akari-bot-cli", console=True))
    ledger = tool._merge(_ledger(), record)
    return "akari-bot-cli" in ledger["channels"]["stable"] and not tool._registry(ledger, "stable")["modules"]


def _test_neighbor_release_is_preserved():
    ledger = tool._merge(_ledger(), _record("akari-bot-module-neighbor", "0.2.0"))
    original = copy.deepcopy(ledger["channels"]["stable"]["akari-bot-module-neighbor"])
    ledger = tool._merge(ledger, _record())
    return ledger["channels"]["stable"]["akari-bot-module-neighbor"] == original


def _test_old_version_and_changed_hash_are_rejected():
    ledger = tool._merge(_ledger(), _record(version="0.2.0"))
    errors = 0
    altered = _record(version="0.2.0")
    altered["files"] = {"sample.whl": "different"}
    for candidate in (_record(), altered):
        try:
            tool._merge(copy.deepcopy(ledger), candidate)
        except tool.ReleaseError:
            errors += 1
    return errors == 2


def _test_same_release_is_idempotent():
    ledger = tool._merge(_ledger(), _record())
    original = copy.deepcopy(ledger)
    return tool._merge(ledger, _record()) == original


def _test_prerelease_keeps_stable_index():
    ledger = tool._merge(_ledger(), _record())
    stable = tool._registry(ledger, "stable")
    tool._merge(ledger, _record(version="0.2.0rc1"))
    prerelease = tool._registry(ledger, "prerelease")
    return tool._registry(ledger, "stable") == stable and prerelease["modules"][0]["latest"] == "0.2.0rc1"


def _test_index_requires_published_compatible_core():
    empty = tool._merge({"schema": 1, "channels": {}}, _record())
    incompatible = _ledger()
    incompatible["channels"]["stable"]["akari-bot-core"]["entry"]["api_version"] = 2
    tool._merge(incompatible, _record())
    return not tool._registry(empty, "stable")["modules"] and not tool._registry(incompatible, "stable")["modules"]


def _test_build_manifest_rejects_mixed_packages():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "akari_bot_module_sample-0.1.0-py3-none-any.whl").write_bytes(_wheel())
        (root / "akari_bot_module_other-0.1.0.tar.gz").write_bytes(b"sdist")
        try:
            tool._manifest(root, "akari-bot-module-sample", "0.1.0")
        except tool.ReleaseError:
            return True
    return False


def _test_missing_full_assets_delay_core_index():
    ledger = _ledger()
    ledger["channels"]["stable"]["akari-bot-core"]["dependencies"] = [
        'akari-bot-assets-brand>=0.1.0,<1.0; extra == "full"',
        'akari-bot-assets-emotes>=0.1.0,<1.0; extra == "full"',
    ]
    tool._merge(ledger, _record())
    before = tool._registry(ledger, "stable")
    for name in ("akari-bot-assets-brand", "akari-bot-assets-emotes"):
        record = _record(name)
        record.update(section=None, entry=None)
        tool._merge(ledger, record)
    after = tool._registry(ledger, "stable")
    return not before["core"] and not before["modules"] and after["core"]["latest"] == "0.1.0" and after["modules"]


def _test_dependency_version_mismatch_delays_module():
    ledger = _ledger()
    record = _record()
    record["dependencies"] = ["akari-bot-html2text>=0.2.0,<1.0"]
    tool._merge(ledger, record)
    dependency = _record("akari-bot-html2text", "0.1.0")
    dependency.update(section=None, entry=None)
    tool._merge(ledger, dependency)
    unavailable = tool._registry(ledger, "stable")
    dependency = copy.deepcopy(dependency)
    dependency["version"] = "0.2.0"
    tool._merge(ledger, dependency)
    return not unavailable["modules"] and len(tool._registry(ledger, "stable")["modules"]) == 1


def _test_merge_uses_verified_record_without_network():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        record = _record("akari-bot-cli")
        record.update(section=None, entry=None)
        source = root / "verified.json"
        source.write_text(json.dumps(record))
        with patch.object(tool, "_download", side_effect=AssertionError("merge 不应重新下载")):
            code = tool.main(
                [
                    "merge",
                    "--dist",
                    "akari-bot-cli",
                    "--version",
                    "0.1.0",
                    "--record",
                    str(source),
                    "--output",
                    str(root / "pages"),
                ]
            )
        ledger = json.loads((root / "pages/releases.json").read_text())
    return code == 0 and "akari-bot-cli" in ledger["channels"]["stable"]


def _test_unready_core_upgrade_keeps_available_version():
    ledger = tool._merge(_ledger(), _record())
    core = _record("akari-bot-core", "0.2.0")
    core.update(
        section="core",
        entry={"dist": "akari-bot-core", "latest": "0.2.0", "api_version": 1},
        dependencies=['akari-bot-assets-brand>=0.2.0,<1.0; extra == "full"'],
    )
    tool._merge(ledger, core)
    unavailable = tool._registry(ledger, "stable")
    brand = _record("akari-bot-assets-brand", "0.2.0")
    brand.update(section=None, entry=None)
    tool._merge(ledger, brand)
    available = tool._registry(ledger, "stable")
    return unavailable["core"]["latest"] == "0.1.0" and available["core"]["latest"] == "0.2.0"


def _test_failed_index_calculation_does_not_write_ledger():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        source = root / "verified.json"
        source.write_text(json.dumps(_record("akari-bot-cli")))
        with patch.object(tool, "_registry", side_effect=tool.ReleaseError("invalid registry")):
            code = tool.main(
                [
                    "merge",
                    "--dist",
                    "akari-bot-cli",
                    "--version",
                    "0.1.0",
                    "--record",
                    str(source),
                    "--output",
                    str(root / "pages"),
                ]
            )
        return code == 2 and not (root / "pages/releases.json").exists()


def _test_module_upgrade_keeps_installable_history():
    ledger = tool._merge(_ledger(), _record())
    upgrade = _record(version="0.2.0")
    upgrade["dependencies"] = ["akari-bot-assets-fonts>=0.2.0,<1.0"]
    tool._merge(ledger, upgrade)
    before = tool._registry(ledger, "stable")
    fonts = _record("akari-bot-assets-fonts", "0.2.0")
    fonts.update(section=None, entry=None)
    tool._merge(ledger, fonts)
    after = tool._registry(ledger, "stable")
    return before["modules"][0]["latest"] == "0.1.0" and after["modules"][0]["latest"] == "0.2.0"


def _test_historical_dependency_keeps_core_installable():
    ledger = _ledger()
    ledger["channels"]["stable"]["akari-bot-core"]["dependencies"] = [
        'akari-bot-assets-brand>=0.1.0,<0.2.0; extra == "full"'
    ]
    for version in ("0.1.0", "0.2.0"):
        brand = _record("akari-bot-assets-brand", version)
        brand.update(section=None, entry=None)
        tool._merge(ledger, brand)
    return tool._registry(ledger, "stable")["core"]["latest"] == "0.1.0"


def _upload_case(existing, *, bad_hash=False):
    contents = _wheel()
    payload, expected, _ = _remote(contents)
    if bad_hash:
        payload["urls"][0]["digests"]["sha256"] = "different"
    payload["urls"] = payload["urls"][:existing]
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        dist = root / "dist"
        dist.mkdir()
        (dist / "akari_bot_module_sample-0.1.0-py3-none-any.whl").write_bytes(contents)
        (dist / "akari_bot_module_sample-0.1.0.tar.gz").write_bytes(b"sdist")
        with patch.object(tool, "_download", return_value=json.dumps(payload).encode()):
            try:
                count = tool._prepare_upload(dist, expected, root / "upload")
            except tool.ReleaseError:
                return bad_hash and not (root / "upload").exists()
        names = {p.name for p in (root / "upload").iterdir()}
        return count == 2 - existing and names == set(expected["files"]) - {
            item["filename"] for item in payload["urls"]
        }


def _test_partial_upload_selects_only_missing():
    return _upload_case(1)


def _test_existing_changed_hash_blocks_upload():
    return _upload_case(1, bad_hash=True)


def _test_complete_existing_upload_is_noop():
    return _upload_case(2)


def _test_new_release_requires_404_for_empty_remote():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        dist = root / "dist"
        dist.mkdir()
        (dist / "akari_bot_module_sample-0.1.0-py3-none-any.whl").write_bytes(_wheel())
        (dist / "akari_bot_module_sample-0.1.0.tar.gz").write_bytes(b"sdist")
        expected = tool._manifest(dist, "akari-bot-module-sample", "0.1.0")
        with patch.object(tool, "_download", side_effect=HTTPError("url", 404, "missing", {}, None)):
            new = tool._prepare_upload(dist, expected, root / "new")
        with patch.object(tool, "_download", side_effect=HTTPError("url", 403, "forbidden", {}, None)):
            try:
                tool._prepare_upload(dist, expected, root / "forbidden")
            except HTTPError:
                return new == 2 and not (root / "forbidden").exists()
    return False


def _test_missing_full_s3_smtp_delays_core_index():
    ledger = _ledger()
    ledger["channels"]["stable"]["akari-bot-core"]["dependencies"] = [
        'akari-bot-s3>=0.1.0,<1.0; extra == "full"',
        'akari-bot-smtp>=0.1.0,<1.0; extra == "full"',
    ]
    tool._merge(ledger, _record())
    before = tool._registry(ledger, "stable")
    s3 = _record("akari-bot-s3")
    s3.update(section=None, entry=None)
    tool._merge(ledger, s3)
    partial = tool._registry(ledger, "stable")
    smtp = _record("akari-bot-smtp")
    smtp.update(section=None, entry=None)
    tool._merge(ledger, smtp)
    after = tool._registry(ledger, "stable")
    return (
        not before["core"] and not partial["core"] and after["core"]["latest"] == "0.1.0" and len(after["modules"]) == 1
    )


def _test_internal_distributions_match_workspace():
    import tomllib
    from packaging.utils import canonicalize_name

    members = {
        canonicalize_name(tomllib.loads(path.read_text(encoding="utf-8"))["project"]["name"])
        for path in tool.build_registry.workspace_pyprojects()
    }
    internal = tool._workspace_distributions()
    missing = members - internal
    external = {"akari-bot-i18n", "akari-bot-webrender", "akari-bot-webui"}
    leaked = external & internal

    ledger = _ledger()
    ledger["channels"]["stable"]["akari-bot-core"]["dependencies"] = ["akari-bot-extra-internal>=0.1.0,<1.0"]
    extra = _record("akari-bot-extra-internal", "0.0.9")
    extra.update(section=None, entry=None)
    tool._merge(ledger, extra)
    blocked = tool._registry(ledger, "stable")
    return (
        not missing
        and not leaked
        and "akari-bot-s3" in internal
        and "akari-bot-smtp" in internal
        and not blocked["core"]
    )


def _test_metadata_authors_and_homepage_extracted():
    contents_source = _wheel(
        extra_metadata=(
            "Author: Alice, Bob\n"
            "Author-email: Bob <bob@example.com>, Carol <carol@example.com>\n"
            "Project-URL: Documentation, https://example.com/docs\n"
            "Project-URL: Source, https://example.com/repo\n"
        )
    )
    contents_home = _wheel(
        extra_metadata=("Home-page: https://example.com/home\nProject-URL: Source, https://example.com/repo\n")
    )
    _, entry_source = tool._entry(_record(), contents_source)
    _, entry_home = tool._entry(_record(), contents_home)
    return (
        entry_source["authors"] == ["Alice", "Bob", "Carol"]
        and entry_source["homepage"] == "https://example.com/repo"
        and entry_home["homepage"] == "https://example.com/home"
    )


def _test_batch_verify_and_merge():
    contents = _wheel()
    _, expected, responses = _remote(contents)
    core_contents = _wheel("akari-bot-core", extra_files={"akaribot/core/registry.py": "CORE_API_VERSION = 1\n"})
    core_wheel = "akari_bot_core-0.1.0-py3-none-any.whl"
    core_sdist = "akari_bot_core-0.1.0.tar.gz"
    core_payload = {
        "info": {"name": "akari-bot-core", "version": "0.1.0"},
        "urls": [
            {
                "filename": name,
                "packagetype": kind,
                "url": "https://files.pythonhosted.org/" + name,
                "digests": {"sha256": hashlib.sha256(data).hexdigest()},
                "upload_time_iso_8601": "2026-01-01T00:00:00Z",
                "yanked": False,
            }
            for name, kind, data in ((core_wheel, "bdist_wheel", core_contents), (core_sdist, "sdist", b"sdist"))
        ],
    }
    responses["https://pypi.org/pypi/akari-bot-core/0.1.0/json"] = json.dumps(core_payload).encode()
    responses["https://files.pythonhosted.org/" + core_wheel] = core_contents
    responses["https://files.pythonhosted.org/" + core_sdist] = b"sdist"

    def _fake_download(url):
        if url in responses:
            return responses[url]
        raise HTTPError(url, 404, "missing", {}, None)

    targets = {
        "akari-bot-core": {
            "version": "0.1.0",
            "files": {item["filename"]: item["digests"]["sha256"] for item in core_payload["urls"]},
        },
        "akari-bot-module-sample": {"version": "0.1.0", "files": expected["files"]},
        "akari-bot-module-absent": {"version": "0.1.0", "files": {"absent.whl": "0"}},
    }
    # 批量校验跳过 404 项并保留部分上传的拒绝逻辑。
    with patch.object(tool, "_download", side_effect=_fake_download):
        verified = tool._batch_verify(targets, expected_files=True, allow_missing=True, index_url=tool.DEFAULT_INDEX)
    bad_payload = json.loads(responses["https://pypi.org/pypi/akari-bot-module-sample/0.1.0/json"])
    bad_payload["urls"].pop()
    bad_responses = {
        **responses,
        "https://pypi.org/pypi/akari-bot-module-sample/0.1.0/json": json.dumps(bad_payload).encode(),
    }
    rejected_partial = False
    with patch.object(tool, "_download", side_effect=bad_responses.__getitem__):
        try:
            tool._batch_verify(
                {"akari-bot-module-sample": targets["akari-bot-module-sample"]},
                expected_files=True,
                allow_missing=True,
                index_url=tool.DEFAULT_INDEX,
            )
        except tool.ReleaseError:
            rejected_partial = True

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        empty_count = tool._batch_merge(root / "empty", [])
        merged_count = tool._batch_merge(root / "pages", verified["records"])
        ledger = json.loads((root / "pages/releases.json").read_text(encoding="utf-8"))
        stable = json.loads((root / "pages/registry.json").read_text(encoding="utf-8"))
        prerelease = json.loads((root / "pages/registry-prerelease.json").read_text(encoding="utf-8"))
    return (
        verified["missing"] == ["akari-bot-module-absent"]
        and rejected_partial
        and empty_count == 0
        and not (root / "empty/releases.json").exists()
        and merged_count == 2
        and "akari-bot-module-sample" in ledger["channels"]["stable"]
        and len(stable["modules"]) == 1
        and len(prerelease["modules"]) == 1
    )


def _test_publish_order_places_s3_smtp_before_core():
    ordered = testpypi_tool.publish_order(
        ["akari-bot-cli", "akari-bot-core", "akari-bot-module-wiki", "akari-bot-smtp", "akari-bot-s3"]
    )
    return (
        ordered.index("akari-bot-s3") < ordered.index("akari-bot-core")
        and ordered.index("akari-bot-smtp") < ordered.index("akari-bot-core")
        and ordered[-1] == "akari-bot-cli"
    )


def _test_publish_workflows_avoid_same_step_outputs():
    import yaml

    workflows = (
        "publish-packages-batch.yml",
        "publish-testpypi.yml",
        "publish-packages.yml",
    )
    checked = 0
    for filename in workflows:
        data = yaml.safe_load((REPO_ROOT / ".github" / "workflows" / filename).read_text(encoding="utf-8"))
        for job in data.get("jobs", {}).values():
            for step in job.get("steps", []):
                step_id = step.get("id")
                if not step_id:
                    continue
                marker = f"steps.{step_id}.outputs."
                for field in ("if", "run", "env", "with"):
                    value = step.get(field)
                    if value is not None and marker in json.dumps(value, ensure_ascii=False):
                        return False
        checked += 1
    return checked == len(workflows)


@func_case
async def test_publish_registry(tester: Tester):
    """发布产物校验、增量账本与渠道隔离测试。"""
    for function, label in (
        (_test_verified_artifacts_provide_metadata, "索引元数据取自哈希校验后的 wheel"),
        (_test_partial_upload_is_rejected, "拒绝部分上传的产物写入发布账本"),
        (_test_corrupt_download_is_rejected, "下载文件哈希不符时拒绝发布记录"),
        (_test_non_registry_distribution_is_recorded, "CLI 包可以校验并记录"),
        (_test_neighbor_release_is_preserved, "增量发布保留其他包的记录"),
        (_test_old_version_and_changed_hash_are_rejected, "拒绝旧版本及同版本但哈希不同的记录覆盖账本"),
        (_test_same_release_is_idempotent, "同一发布记录重复合并具备幂等性"),
        (_test_prerelease_keeps_stable_index, "合并预发布版本时保持稳定渠道索引不变"),
        (_test_index_requires_published_compatible_core, "索引仅提供与已发布 core 兼容的模块"),
        (_test_build_manifest_rejects_mixed_packages, "上传目录不得混入其他包"),
        (_test_missing_full_assets_delay_core_index, "core 的 full 资源齐备后才启用索引"),
        (_test_missing_full_s3_smtp_delays_core_index, "core 的 s3 与 smtp 依赖齐备后才启用索引"),
        (_test_internal_distributions_match_workspace, "内部包清单覆盖全部成员且排除外部包"),
        (_test_metadata_authors_and_homepage_extracted, "从 wheel 元数据提取作者与主页地址"),
        (_test_batch_verify_and_merge, "批量校验跳过 404 并单次合并全部发布记录"),
        (_test_publish_order_places_s3_smtp_before_core, "批量发布顺序将 s3 与 smtp 排在 core 之前"),
        (_test_publish_workflows_avoid_same_step_outputs, "发布工作流步骤不得引用同一步骤的输出"),
        (_test_dependency_version_mismatch_delays_module, "内部依赖版本满足后才提供模块"),
        (_test_merge_uses_verified_record_without_network, "并发重试复用校验记录并合并当前账本"),
        (_test_unready_core_upgrade_keeps_available_version, "core 升级依赖未齐备时保留可安装版本"),
        (_test_failed_index_calculation_does_not_write_ledger, "索引计算失败时中止写入发布账本"),
        (_test_module_upgrade_keeps_installable_history, "模块升级依赖未齐备时保留可安装版本"),
        (_test_historical_dependency_keeps_core_installable, "内部依赖可以使用符合约束的已发布历史版本"),
        (_test_partial_upload_selects_only_missing, "部分上传仅补充上传缺失文件"),
        (_test_existing_changed_hash_blocks_upload, "已存在哈希不同的产物时拒绝补充上传"),
        (_test_complete_existing_upload_is_noop, "文件全部存在且哈希相同时无需上传"),
        (_test_new_release_requires_404_for_empty_remote, "新版本仅允许明确的 PyPI 404 作为空发布状态"),
    ):
        await tester.test(function, label)
    return tester
