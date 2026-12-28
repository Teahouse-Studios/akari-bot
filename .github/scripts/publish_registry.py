"""根据 PyPI 已发布产物维护发布账本，并生成稳定与预发布索引。"""

from __future__ import annotations

import argparse
import configparser
import hashlib
import io
import json
import shutil
import sys
import tempfile
import time
import tomllib
import zipfile
from email.message import Message
from email.parser import BytesParser
from email.utils import getaddresses
from functools import lru_cache
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlparse
from urllib.request import urlopen

from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.utils import canonicalize_name, parse_sdist_filename, parse_wheel_filename
from packaging.version import Version

_TOOLS_DIR = str(Path(__file__).resolve().parents[2] / "tools")
if _TOOLS_DIR not in sys.path:
    sys.path.insert(0, _TOOLS_DIR)
import build_registry


DEFAULT_INDEX = "https://pypi.org"
"""默认索引基础地址。TestPyPI 试运行时传入 `https://test.pypi.org`。"""


@lru_cache(maxsize=1)
def _workspace_distributions() -> frozenset[str]:
    names: set[str] = set()
    for pyproject in build_registry.workspace_pyprojects():
        name = tomllib.loads(pyproject.read_text(encoding="utf-8")).get("project", {}).get("name")
        if name:
            names.add(canonicalize_name(name))
    return frozenset(names)


class ReleaseError(RuntimeError):
    pass


def _api_url(index_url: str, name: str, version: str | None = None) -> str:
    # 根据索引基础地址、包名与可选版本构造 JSON API 地址，省略版本时指向该包的最新版本接口。
    base = f"{index_url.rstrip('/')}/pypi/{canonicalize_name(name)}"
    return f"{base}/{Version(version)}/json" if version else f"{base}/json"


def _json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _write(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    contents = json.dumps(value, ensure_ascii=False, indent=2) + "\n"
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        handle.write(contents)
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _identity(filename: str) -> tuple[str, Version]:
    if filename.endswith(".whl"):
        name, version, _, _ = parse_wheel_filename(filename)
    else:
        name, version = parse_sdist_filename(filename)
    return canonicalize_name(name), version


def _manifest(directory: Path, dist: str, version: str) -> dict:
    files = {}
    for path in sorted(directory.iterdir()):
        if path.suffix != ".whl" and not path.name.endswith(".tar.gz"):
            continue
        if _identity(path.name) != (canonicalize_name(dist), Version(version)):
            raise ReleaseError(f"产物不属于本次发布的包：{path.name}")
        files[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
    if not any(name.endswith(".whl") for name in files) or not any(name.endswith(".tar.gz") for name in files):
        raise ReleaseError("本次发布必须同时包含 wheel 与 sdist")
    return {"dist": canonicalize_name(dist), "version": version, "files": files}


RETRY_STATUS = frozenset({429, 500, 502, 503, 504})
"""可重试的 HTTP 状态码。索引与文件服务在频率限制或网络波动时返回这些状态码。"""


def _retry_delay(error: HTTPError, attempt: int) -> float:
    # 优先按 Retry-After 响应标头等待，缺失时采用指数退避（起始 30 秒，上限 300 秒）。
    header = error.headers.get("Retry-After") if error.headers else None
    if header:
        try:
            return max(1.0, float(header))
        except ValueError:
            pass
    return min(300.0, 30.0 * (2**attempt))


def _download(url: str, attempts: int = 6) -> bytes:
    if not url.startswith("https://"):
        raise ReleaseError("发布产物地址必须使用 HTTPS")
    for attempt in range(attempts):
        try:
            with urlopen(url, timeout=60) as response:
                return response.read()
        except HTTPError as error:
            if error.code not in RETRY_STATUS or attempt + 1 >= attempts:
                raise
            delay = _retry_delay(error, attempt)
            print(f"索引返回 {error.code}，{delay:.0f} 秒后重试（第 {attempt + 1} 次）：{url}", file=sys.stderr)
            time.sleep(delay)
    raise ReleaseError(f"已达到最大重试次数：{url}")


def _prepare_upload(directory: Path, expected: dict, output: Path, index_url: str = DEFAULT_INDEX) -> int:
    if _manifest(directory, expected["dist"], expected["version"]) != expected:
        raise ReleaseError("本机产物与保存的构建清单不符")
    url = _api_url(index_url, expected["dist"], expected["version"])
    try:
        payload = json.loads(_download(url))
    except HTTPError as error:
        if error.code != 404:
            raise
        payload = None
    if payload is not None:
        info = payload["info"]
        if canonicalize_name(info.get("name", "")) != expected["dist"] or Version(info.get("version", "")) != Version(
            expected["version"]
        ):
            raise ReleaseError("PyPI 返回的包名或版本与上传目标不符")
    files = payload["urls"] if payload is not None else []
    if any(item.get("yanked") for item in files):
        raise ReleaseError("无法补充上传已撤回的版本")
    existing = {item["filename"]: item["digests"]["sha256"] for item in files}
    if any(expected["files"].get(name) != digest for name, digest in existing.items()):
        raise ReleaseError("PyPI 上已存在的文件与构建清单中的名称或 SHA256 不符，已拒绝补充上传")
    if output.exists():
        raise ReleaseError(f"待上传目录已存在：{output}")
    output.mkdir(parents=True)
    missing = set(expected["files"]) - set(existing)
    for name in sorted(missing):
        shutil.copy2(directory / name, output / name)
    return len(missing)


def _batch_manifest(dist_dir: Path, git_sha: str, batch_id: str) -> dict:
    # 将单次构建的全部产物整理为发行清单。后续上传、下载校验与安装均与该清单核对。
    dists: dict[str, dict] = {}
    for pyproject in sorted(Path("packages").glob("**/pyproject.toml")):
        project = tomllib.loads(pyproject.read_text(encoding="utf-8")).get("project", {})
        name, version = project.get("name"), project.get("version")
        if not name or not version:
            continue
        files = {}
        for path in sorted(dist_dir.iterdir()):
            if path.suffix != ".whl" and not path.name.endswith(".tar.gz"):
                continue
            if _identity(path.name) != (canonicalize_name(name), Version(version)):
                continue
            files[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
        if not any(item.endswith(".whl") for item in files) or not any(item.endswith(".tar.gz") for item in files):
            raise ReleaseError(f"{name} {version} 缺少 wheel 或 sdist")
        dists[canonicalize_name(name)] = {"version": version, "files": files}
    if not dists:
        raise ReleaseError("产物目录中未发现任何 workspace 成员包")
    return {
        "schema": 1,
        "batch_id": batch_id,
        "git_sha": git_sha,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "python": ">=3.12,<4.0",
        "dists": dists,
    }


def _published(
    dist: str, version: str, expected: dict | None = None, index_url: str = DEFAULT_INDEX
) -> tuple[dict, bytes]:
    name = canonicalize_name(dist)
    payload = json.loads(_download(_api_url(index_url, name, version)))
    info = payload.get("info", {})
    if canonicalize_name(info.get("name", "")) != name or Version(info.get("version", "")) != Version(version):
        raise ReleaseError("PyPI 返回的包名或版本与发布目标不符")
    files = payload.get("urls", [])
    if not files or any(item.get("yanked") for item in files):
        raise ReleaseError("发布版本缺少文件或已撤回")
    hashes = {item["filename"]: item["digests"]["sha256"] for item in files}
    if expected is not None:
        if expected.get("dist") != name or Version(expected.get("version", "")) != Version(version):
            raise ReleaseError("构建清单与发布目标不符")
        if hashes != expected.get("files"):
            raise ReleaseError("PyPI 文件列表或 SHA256 与本次构建清单不符")
    wheels = [item for item in files if item.get("packagetype") == "bdist_wheel"]
    if len(wheels) != 1 or not any(item.get("packagetype") == "sdist" for item in files):
        raise ReleaseError("发布版本必须包含唯一的通用 wheel 与 sdist")
    wheel = b""
    for item in files:
        if _identity(item["filename"]) != (name, Version(version)):
            raise ReleaseError("PyPI 文件名与发布目标不符")
        host = urlparse(item["url"]).hostname or ""
        if not host.endswith("pythonhosted.org"):
            raise ReleaseError("索引产物下载地址必须指向官方文件服务")
        contents = _download(item["url"])
        if hashlib.sha256(contents).hexdigest() != hashes[item["filename"]]:
            raise ReleaseError(f"下载产物的 SHA256 不符：{item['filename']}")
        if item is wheels[0]:
            wheel = contents
    record = {
        "dist": name,
        "version": version,
        "published_at": max(item["upload_time_iso_8601"] for item in files),
        "files": hashes,
        "wheel_url": wheels[0]["url"],
        "wheel_sha256": hashes[wheels[0]["filename"]],
    }
    return record, wheel


def _metadata_authors(metadata: Message) -> tuple[str, ...]:
    names: list[str] = []
    for raw in metadata.get_all("Author", []):
        for part in str(raw).split(","):
            name = part.strip()
            if name and name not in names:
                names.append(name)
    for display_name, _ in getaddresses([str(item) for item in metadata.get_all("Author-email", [])]):
        name = display_name.strip()
        if name and name not in names:
            names.append(name)
    return tuple(names)


def _metadata_homepage(metadata: Message) -> str:
    homepage = str(metadata.get("Home-page", "") or "").strip()
    if homepage:
        return homepage
    urls: dict[str, str] = {}
    for raw in metadata.get_all("Project-URL", []):
        label, _, url = str(raw).partition(",")
        key = label.strip().lower()
        value = url.strip()
        if key and value and key not in urls:
            urls[key] = value
    for key in build_registry.HOMEPAGE_URL_KEYS:
        if urls.get(key):
            return urls[key]
    return ""


def _entry(record: dict, contents: bytes) -> tuple[str | None, dict | None]:
    with zipfile.ZipFile(io.BytesIO(contents)) as archive:
        metadata_paths = [name for name in archive.namelist() if name.endswith(".dist-info/METADATA")]
        if len(metadata_paths) != 1:
            raise ReleaseError("wheel 必须包含唯一的 METADATA 文件")
        metadata = BytesParser().parsebytes(archive.read(metadata_paths[0]))
        if canonicalize_name(metadata["Name"]) != record["dist"] or Version(metadata["Version"]) != Version(
            record["version"]
        ):
            raise ReleaseError("wheel 元数据与发布目标不符")
        record["dependencies"] = metadata.get_all("Requires-Dist", [])
        prefix = metadata_paths[0].removesuffix("METADATA")
        if prefix + "entry_points.txt" not in archive.namelist():
            return None, None
        config = configparser.ConfigParser()
        config.optionxform = str
        config.read_string(archive.read(prefix + "entry_points.txt").decode())
        entries = [
            (kind, name, target)
            for kind, group in (("module", "akaribot.modules"), ("adapter", "akaribot.adapters"))
            if config.has_section(group)
            for name, target in config.items(group)
        ]
        if not entries:
            return None, None
        if len(entries) != 1:
            raise ReleaseError("模块或适配器 wheel 必须声明唯一的 entry point")
        kind, name, target = entries[0]
        root = target.replace(".", "/")
        if ":" in root:
            raise ReleaseError("模块或适配器 entry point 必须指向导入包")
        with tempfile.TemporaryDirectory(prefix="akari-release-metadata-") as tmp:
            base = Path(tmp)
            for item in archive.infolist():
                path = base / item.filename
                if not path.resolve().is_relative_to(base.resolve()):
                    raise ReleaseError("wheel 包含越界路径")
                if not item.is_dir() and (item.filename.startswith(root + "/") or record["dist"] == "akari-bot-core"):
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(archive.read(item))
            package_root = base / root
            manifest = build_registry.read_manifest("wheel", package_root)
            package = build_registry.Package(
                kind,
                name,
                record["dist"],
                record["version"],
                metadata.get("Summary", ""),
                target,
                "wheel",
                package_root,
                manifest,
                authors=_metadata_authors(metadata),
                homepage=_metadata_homepage(metadata),
            )
            if record["dist"] == "akari-bot-core":
                return "core", {
                    "dist": record["dist"],
                    "latest": record["version"],
                    "api_version": build_registry.core_api_version([package]),
                }
            entry = build_registry.build_entry(package, {record["dist"]: (record["wheel_url"], record["wheel_sha256"])})
            return "modules" if kind == "module" else "adapters", entry


def _merge(ledger: dict, record: dict) -> dict:
    if ledger.get("schema") != 1:
        raise ReleaseError("不支持该版本的发布账本 schema")
    channel = "prerelease" if Version(record["version"]).is_prerelease else "stable"
    releases = ledger.setdefault("channels", {}).setdefault(channel, {})
    previous = releases.get(record["dist"])
    if previous is not None:
        if Version(previous["version"]) > Version(record["version"]):
            raise ReleaseError("不能使用旧版本回退发布账本")
        if Version(previous["version"]) == Version(record["version"]) and previous["files"] != record["files"]:
            raise ReleaseError("同版本发布产物的 SHA256 与账本不符")
    releases[record["dist"]] = record
    history = ledger.setdefault("history", {}).setdefault(channel, {}).setdefault(record["dist"], {})
    if previous is not None:
        history.setdefault(previous["version"], previous)
    history[record["version"]] = record
    return ledger


def _registry(ledger: dict, channel: str) -> dict:
    releases = dict(ledger.get("channels", {}).get("stable", {}))
    if channel == "prerelease":
        for name, record in ledger.get("channels", {}).get("prerelease", {}).items():
            if name not in releases or Version(record["version"]) > Version(releases[name]["version"]):
                releases[name] = record
    history = {name: dict(versions) for name, versions in ledger.get("history", {}).get("stable", {}).items()}
    if channel == "prerelease":
        for name, versions in ledger.get("history", {}).get("prerelease", {}).items():
            history.setdefault(name, {}).update(versions)
    candidates = dict(ledger.get("history", {}).get("stable", {}).get("akari-bot-core", {}))
    if channel == "prerelease":
        candidates.update(ledger.get("history", {}).get("prerelease", {}).get("akari-bot-core", {}))
    if "akari-bot-core" in releases:
        candidate = releases["akari-bot-core"]
        candidates[candidate["version"]] = candidate
    internal = _workspace_distributions() | set(releases) | set(history)
    core = {}
    for _, candidate in sorted(candidates.items(), key=lambda item: Version(item[0]), reverse=True):
        releases["akari-bot-core"] = candidate
        if _installable("akari-bot-core", releases, extras=("full",), history=history, internal=internal):
            core = candidate.get("entry") or {}
            break
    result = {
        "schema": 1,
        "generated_at": max((record["published_at"] for record in releases.values()), default=""),
        "core": core,
        "modules": [],
        "adapters": [],
    }
    for _, record in sorted(releases.items()):
        entry, section = record.get("entry"), record.get("section")
        if section not in ("modules", "adapters") or not core:
            continue
        versions = {**history.get(record["dist"], {}), record["version"]: record}
        for _, candidate in sorted(versions.items(), key=lambda item: Version(item[0]), reverse=True):
            entry = candidate.get("entry")
            selected = {**releases, record["dist"]: candidate}
            if entry and _installable(record["dist"], selected, history=history, internal=internal):
                if SpecifierSet(entry["requires_core_api"]).contains(str(core["api_version"])):
                    result[section].append(entry)
                    break
    return result


def _installable(
    name: str,
    releases: dict,
    extras: tuple = (),
    seen: frozenset = frozenset(),
    history: dict | None = None,
    internal: frozenset[str] | None = None,
) -> bool:
    record = releases.get(name)
    if record is None:
        return False
    identity = (name, record["version"], extras)
    if identity in seen:
        return True
    seen = seen | {identity}
    known_internal = _workspace_distributions() if internal is None else internal
    for text in record.get("dependencies", []):
        requirement = Requirement(text)
        if requirement.marker is not None and not any(
            requirement.marker.evaluate({"extra": extra}) for extra in ("", *extras)
        ):
            continue
        dependency = canonicalize_name(requirement.name)
        if dependency not in known_internal:
            continue
        target = releases.get(dependency)
        candidates = dict((history or {}).get(dependency, {}))
        if target is not None:
            candidates[target["version"]] = target
        if not any(
            requirement.specifier.contains(candidate["version"], prereleases=True)
            and _installable(
                dependency,
                {**releases, dependency: candidate},
                tuple(sorted(requirement.extras)),
                seen,
                history,
                internal=known_internal,
            )
            for candidate in candidates.values()
        ):
            return False
    return True


def _workspace_targets() -> dict[str, dict]:
    targets: dict[str, dict] = {}
    for pyproject in build_registry.workspace_pyprojects():
        project = tomllib.loads(pyproject.read_text(encoding="utf-8")).get("project", {})
        name, version = project.get("name"), project.get("version")
        if not name or not version:
            raise ReleaseError(f"{pyproject} 缺少 project.name 或 project.version")
        targets[canonicalize_name(name)] = {"version": version}
    return targets


def _batch_verify(
    targets: dict[str, dict],
    *,
    expected_files: bool,
    allow_missing: bool,
    index_url: str,
) -> dict:
    records: list[dict] = []
    missing: list[str] = []
    for dist in sorted(targets):
        entry = targets[dist]
        version = entry["version"]
        expected = (
            {"dist": canonicalize_name(dist), "version": version, "files": entry["files"]} if expected_files else None
        )
        try:
            record, contents = _published(dist, version, expected, index_url=index_url)
        except HTTPError as error:
            if allow_missing and error.code == 404:
                missing.append(canonicalize_name(dist))
                continue
            raise
        record["section"], record["entry"] = _entry(record, contents)
        records.append(record)
    return {"schema": 1, "records": records, "missing": missing}


def _batch_merge(output: Path, records: list[dict]) -> int:
    if not records:
        return 0
    ledger_path = output / "releases.json"
    ledger = _json(ledger_path) if ledger_path.is_file() else {"schema": 1, "channels": {}}
    for record in records:
        ledger = _merge(ledger, record)
    stable = _registry(ledger, "stable")
    prerelease = _registry(ledger, "prerelease")
    _write(ledger_path, ledger)
    _write(output / "registry.json", stable)
    _write(output / "registry-prerelease.json", prerelease)
    return len(records)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="校验索引产物并更新发布账本")
    parser.add_argument(
        "action",
        choices=(
            "manifest",
            "batch-manifest",
            "prepare-upload",
            "verify",
            "merge",
            "record",
            "batch-verify",
            "batch-merge",
        ),
    )
    parser.add_argument("--dist")
    parser.add_argument("--version")
    parser.add_argument("--dist-dir", type=Path, default=Path("dist"))
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--record", type=Path)
    parser.add_argument("--workspace", action="store_true", help="batch-verify 从工作区读取目标包与版本")
    parser.add_argument("--allow-missing", action="store_true", help="batch-verify 跳过索引上返回 404 的包")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--index-url", default=DEFAULT_INDEX, help="索引基础地址，TestPyPI 试运行时使用 https://test.pypi.org"
    )
    parser.add_argument("--git-sha", default="", help="batch-manifest 记录的候选提交 SHA")
    parser.add_argument("--batch-id", default="", help="batch-manifest 的批次标识")
    args = parser.parse_args(argv)
    try:
        if args.action == "batch-manifest":
            _write(args.output, _batch_manifest(args.dist_dir, args.git_sha, args.batch_id))
            print(f"已生成批量清单，包含 {len(_json(args.output)['dists'])} 个包。")
            return 0
        if args.action == "batch-verify":
            if bool(args.manifest) == args.workspace:
                raise ReleaseError("batch-verify 必须指定 --manifest 或 --workspace 其中之一")
            if args.manifest is not None:
                manifest = _json(args.manifest)
                targets = manifest.get("dists")
                if not isinstance(targets, dict) or not targets:
                    raise ReleaseError("发行清单缺少 dists 字段")
                expected_files = True
            else:
                targets = _workspace_targets()
                expected_files = False
            result = _batch_verify(
                targets,
                expected_files=expected_files,
                allow_missing=args.allow_missing,
                index_url=args.index_url,
            )
            _write(args.output, result)
            print(f"批量校验完成，已校验 {len(result['records'])} 个包，缺失 {len(result['missing'])} 个包。")
            return 0
        if args.action == "batch-merge":
            if args.record is None:
                raise ReleaseError("batch-merge 必须提供批量校验记录")
            payload = _json(args.record)
            if payload.get("schema") != 1 or not isinstance(payload.get("records"), list):
                raise ReleaseError("批量校验记录格式无效")
            merged = _batch_merge(args.output, payload["records"])
            print(f"批量合并完成，共更新 {merged} 条发布记录。")
            return 0
        if not args.dist or not args.version:
            raise ReleaseError("该操作必须提供 --dist 与 --version")
        if args.action == "manifest":
            _write(args.output, _manifest(args.dist_dir, args.dist, args.version))
        elif args.action == "prepare-upload":
            if args.manifest is None:
                raise ReleaseError("prepare-upload 必须提供原始构建清单")
            expected = _json(args.manifest)
            if expected["dist"] != canonicalize_name(args.dist) or Version(expected["version"]) != Version(
                args.version
            ):
                raise ReleaseError("原始构建清单与上传目标不符")
            missing = _prepare_upload(args.dist_dir, expected, args.output, index_url=args.index_url)
            print(f"本次待上传 {missing} 个文件")
        elif args.action != "merge":
            record, contents = _published(
                args.dist,
                args.version,
                _json(args.manifest) if args.manifest else None,
                index_url=args.index_url,
            )
            record["section"], record["entry"] = _entry(record, contents)
            if args.action == "verify":
                _write(args.output, record)
        if args.action in ("merge", "record"):
            if args.action == "merge":
                if args.record is None:
                    raise ReleaseError("merge 必须提供校验记录")
                record = _json(args.record)
                if record["dist"] != canonicalize_name(args.dist) or Version(record["version"]) != Version(
                    args.version
                ):
                    raise ReleaseError("校验记录与发布目标不符")
            ledger_path = args.output / "releases.json"
            ledger = _json(ledger_path) if ledger_path.is_file() else {"schema": 1, "channels": {}}
            ledger = _merge(ledger, record)
            stable = _registry(ledger, "stable")
            prerelease = _registry(ledger, "prerelease")
            _write(ledger_path, ledger)
            _write(args.output / "registry.json", stable)
            _write(args.output / "registry-prerelease.json", prerelease)
    except (
        ReleaseError,
        OSError,
        ValueError,
        KeyError,
        TypeError,
        zipfile.BadZipFile,
        configparser.Error,
        build_registry.ConfigError,
    ) as error:
        print(f"发布校验失败：{error}", file=sys.stderr)
        return 2
    print(f"发布校验通过：{args.dist} {args.version}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
