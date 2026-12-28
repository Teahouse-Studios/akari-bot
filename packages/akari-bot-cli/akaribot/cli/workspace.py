"""实例工作区位置与可编辑安装指针的读取、改写。

实例迁移至新克隆的仓库后，``akaribot.toml`` 的 ``[dev] workspace_root`` 与 venv 中
``_editable_impl_*.pth`` 仍保留原有克隆路径。该模块比对 2 处路径，将指针更新至新工作区中的同名包，
并同步 ``direct_url.json`` 与 ``RECORD`` 中记录的位置。
"""

from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
from dataclasses import dataclass
from pathlib import Path

from packaging.utils import canonicalize_name

from akaribot.cli.instance import Instance
from akaribot.cli.venv import find_workspace_root, workspace_index

# setuptools 为可编辑安装写入的指针文件名前缀，完整文件名为 `_editable_impl_<分发名>.pth`。
EDITABLE_PTH_PREFIX = "_editable_impl_"
DIRECT_URL_FILENAME = "direct_url.json"
RECORD_FILENAME = "RECORD"


@dataclass(frozen=True)
class LinkPlan:
    """一个可编辑安装指针的当前指向与目标指向。

    :param dist: 规范化分发名。
    :param pth: 指针文件路径。
    :param target: 指针当前写入的目录，文件为空时为 ``None``。
    :param wanted: 新工作区中同名包的目录，工作区缺少该包时为 ``None``。
    """

    dist: str
    pth: Path
    target: Path | None
    wanted: Path | None

    @property
    def kind(self) -> str:
        """指针状态，``ok`` 表示已指向目标，``moved`` 表示可以改写，``unknown`` 表示工作区缺少该包。"""
        if self.wanted is None:
            return "unknown"
        return "ok" if _same(self.target, self.wanted) else "moved"


@dataclass(frozen=True)
class LinkScan:
    """可编辑安装指针的扫描结果。

    :param site_packages: venv 的 site-packages 路径，无法定位时为 ``None``。
    :param plans: 按分发名排序的指针。
    :param reason: 无法扫描的原因，扫描成功时为空字符串。
    """

    site_packages: Path | None
    plans: tuple[LinkPlan, ...] = ()
    reason: str = ""

    @property
    def stale(self) -> tuple[LinkPlan, ...]:
        """需要改写的指针。"""
        return tuple(plan for plan in self.plans if plan.kind == "moved")

    @property
    def unknown(self) -> tuple[LinkPlan, ...]:
        """工作区缺少同名包时未改写的指针。"""
        return tuple(plan for plan in self.plans if plan.kind == "unknown")


@dataclass(frozen=True)
class WorkspaceStatus:
    """实例的工作区设置状态。

    :param root: ``[dev] workspace_root`` 解析所得的目录，未配置时为 ``None``。
    :param exists: ``root`` 是否为现存目录。
    :param detected: 从实例目录向上找到的工作区根目录，未找到时为 ``None``。
    :param scan: 当前工作区下的指针扫描结果。
    """

    root: Path | None
    exists: bool
    detected: Path | None
    scan: LinkScan


@dataclass(frozen=True)
class SyncResult:
    """一次工作区同步的结果。

    :param previous: 同步前的工作区根目录。
    :param root: 本次采用的工作区根目录。
    :param saved: 是否写入 ``akaribot.toml``。
    :param scan: 指针扫描结果。
    :param rewritten: 实际改写的指针，试运行时为空。
    :param dry_run: 是否为试运行。
    """

    previous: Path | None
    root: Path
    saved: bool
    scan: LinkScan
    rewritten: tuple[LinkPlan, ...]
    dry_run: bool

    @property
    def changed(self) -> bool:
        """工作区根目录是否与同步前不同。"""
        return self.previous != self.root


def site_packages(instance: Instance) -> Path | None:
    """返回实例 venv 的 site-packages 目录。

    POSIX 布局按解释器次版本分层，Windows 布局位于 ``Lib`` 下，2 种布局均按目录是否存在判定。

    :param instance: 目标实例。
    :return: 现存目录，未找到时为 ``None``。
    """
    venv_dir = instance.venv_dir
    candidates = sorted(venv_dir.glob("lib/python*/site-packages"), reverse=True)
    candidates.append(venv_dir / "Lib" / "site-packages")
    for path in candidates:
        if path.is_dir():
            return path
    return None


def detect_workspace(instance: Instance) -> Path | None:
    """从实例目录向上查找工作区根目录。

    :param instance: 目标实例。
    :return: 工作区根目录，未找到时为 ``None``。
    """
    return find_workspace_root(instance.root)


def scan_links(instance: Instance, workspace_root: Path) -> LinkScan:
    """比对 venv 中的可编辑安装指针与新工作区的同名包。

    :param instance: 目标实例。
    :param workspace_root: 新工作区根目录。
    :return: 扫描结果。非托管实例与缺少 site-packages 的实例在 ``reason`` 中说明原因。
    """
    if not instance.managed:
        return LinkScan(None, reason="unmanaged")
    site = site_packages(instance)
    if site is None:
        return LinkScan(None, reason="no_site_packages")
    try:
        index = workspace_index(workspace_root)
    except Exception:  # noqa: BLE001 - 工作区解析失败按缺少同名包处理，继续同步其余指针。
        index = {}
    plans: list[LinkPlan] = []
    for pth in sorted(site.glob(f"{EDITABLE_PTH_PREFIX}*.pth")):
        dist = canonicalize_name(pth.stem[len(EDITABLE_PTH_PREFIX) :])
        if not dist:
            continue
        member = index.get(dist)
        plans.append(
            LinkPlan(
                dist=dist,
                pth=pth,
                target=_pth_target(pth),
                wanted=member.path if member is not None else None,
            )
        )
    return LinkScan(site, tuple(plans))


def workspace_status(instance: Instance) -> WorkspaceStatus:
    """读取实例的工作区设置与指针状态。

    :param instance: 目标实例。
    :return: 工作区状态快照。
    """
    root = instance.workspace_root
    exists = bool(root) and root.is_dir()
    detected = detect_workspace(instance)
    # 配置的工作区不存在时按检测结果扫描，便于查看需要更新至新工作区的指针。
    target = root if exists else detected
    scan = scan_links(instance, target) if target is not None else LinkScan(None, reason="workspace_missing")
    return WorkspaceStatus(root=root, exists=exists, detected=detected, scan=scan)


def set_workspace(
    instance: Instance,
    workspace_root: Path,
    *,
    relink: bool = True,
    dry_run: bool = False,
) -> SyncResult:
    """写入工作区根目录并同步可编辑安装指针。

    :param instance: 目标实例。
    :param workspace_root: 工作区根目录。
    :param relink: 是否改写 venv 中的可编辑安装指针。
    :param dry_run: 为 ``True`` 时仅计算同步计划。
    :return: 同步结果。
    """
    root = Path(workspace_root).expanduser().resolve()
    previous = instance.workspace_root
    changed = previous != root
    scan = scan_links(instance, root) if relink else LinkScan(None, reason="skipped")
    rewritten = apply_links(scan, dry_run=dry_run) if relink else ()
    if changed and not dry_run:
        instance.meta.set_workspace_root(str(root))
        instance.meta.save()
    return SyncResult(
        previous=previous,
        root=root,
        saved=changed and not dry_run,
        scan=scan,
        rewritten=rewritten,
        dry_run=dry_run,
    )


def apply_links(scan: LinkScan, *, dry_run: bool = False) -> tuple[LinkPlan, ...]:
    """改写扫描结果中需要同步的指针。

    :param scan: :func:`scan_links` 的结果。
    :param dry_run: 为 ``True`` 时保持磁盘文件不变。
    :return: 已改写的指针，试运行时为空。
    """
    if dry_run or scan.site_packages is None:
        return ()
    rewritten: list[LinkPlan] = []
    for plan in scan.stale:
        if plan.wanted is None:
            continue
        _write_pth(plan.pth, plan.wanted)
        _sync_dist_info(scan.site_packages, plan, plan.wanted)
        rewritten.append(plan)
    return tuple(rewritten)


def _same(left: Path | None, right: Path | None) -> bool:
    if left is None or right is None:
        return left is right
    try:
        return left.expanduser().resolve() == right.expanduser().resolve()
    except OSError:
        return False


def _pth_target(pth: Path) -> Path | None:
    try:
        text = pth.read_text(encoding="utf-8")
    except OSError:
        return None
    for line in text.splitlines():
        entry = line.strip()
        if entry and not entry.startswith("#"):
            return Path(entry).expanduser()
    return None


def _write_pth(pth: Path, target: Path) -> None:
    try:
        lines = pth.read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    output: list[str] = []
    replaced = False
    for line in lines:
        entry = line.strip()
        if not replaced and entry and not entry.startswith("#"):
            output.append(str(target))
            replaced = True
        else:
            output.append(line)
    if not replaced:
        output.append(str(target))
    pth.write_text("\n".join(output) + "\n", encoding="utf-8")


def _dist_info(site: Path, dist: str) -> Path | None:
    for entry in site.iterdir():
        if not entry.is_dir() or not entry.name.endswith(".dist-info"):
            continue
        if canonicalize_name(entry.name.split("-", 1)[0]) == dist:
            return entry
    return None


def _sync_dist_info(site: Path, plan: LinkPlan, target: Path) -> None:
    info = _dist_info(site, plan.dist)
    if info is None:
        return
    url_path = info / DIRECT_URL_FILENAME
    if url_path.is_file():
        _write_direct_url(url_path, target)
    record = info / RECORD_FILENAME
    if record.is_file():
        _refresh_record(record, site, (plan.pth, url_path))


def _write_direct_url(path: Path, target: Path) -> None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    url = data.get("url")
    # 仅改写指向本机目录的安装记录（`file:` 协议）。
    if not isinstance(url, str) or not url.startswith("file:"):
        return
    data["url"] = target.as_uri()
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def _refresh_record(record: Path, base: Path, files: tuple[Path, ...]) -> None:
    targets = {path.relative_to(base).as_posix(): path for path in files if path.is_file()}
    try:
        rows = list(csv.reader(io.StringIO(record.read_text(encoding="utf-8"))))
    except OSError:
        return
    updated: list[list[str]] = []
    for row in rows:
        if row and row[0] in targets:
            path = targets[row[0]]
            row = [row[0], f"sha256={_file_hash(path)}", str(path.stat().st_size)]
        updated.append(row)
    buffer = io.StringIO()
    csv.writer(buffer, lineterminator="\n").writerows(updated)
    record.write_text(buffer.getvalue(), encoding="utf-8")


def _file_hash(path: Path) -> str:
    digest = hashlib.sha256(path.read_bytes()).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
