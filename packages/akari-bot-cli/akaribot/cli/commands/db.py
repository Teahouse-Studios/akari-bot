"""数据库浏览、迁移状态查看与按主键写入。

数据读取与写入一律通过子进程调用 ``python -m akaribot.core.entrypoints.data`` 完成，表名与列名仅由 core
中已注册的模型判定。迁移状态查询通过子进程调用 ``python -m akaribot.core.entrypoints.db`` 完成。

终端删除前会提示确认，传入 ``--yes`` 可跳过确认。TUI 完成弹窗确认后同样传入 ``--yes`` 调用此命令。
"""

from __future__ import annotations

import json
from typing import Annotated, Any

import typer
from rich.table import Table

from akaribot.cli import i18n
from akaribot.cli.instance import CliError, CoreInvocationError, Instance, extract_json
from akaribot.cli.ui import InstancePathOption, console, emit_json, fail, ok, require_instance

app = typer.Typer(help=i18n.t("cli.db.help"))

JsonOption = Annotated[bool, typer.Option("--json", help=i18n.t("cli.common.json_option"))]
YesOption = Annotated[bool, typer.Option("--yes", "-y", help=i18n.t("cli.common.yes_option"))]
TableArgument = Annotated[str, typer.Argument(metavar="TABLE", help=i18n.t("cli.db.table_argument"))]

# 单次查询默认返回条数，与 core 入口的默认值保持一致，上限由 core 控制。
DEFAULT_LIMIT = 20


def _call_entrypoint(instance: Instance, entrypoint: str, *args: str) -> Any:
    # core 也会将失败原因写入 stdout 的 JSON，因此先解析输出再按退出码判定，无法解析时将原始输出作为错误信息。
    completed = instance.run_core_capture(entrypoint, *args, "--json")
    payload = _parse(completed.stdout)
    if completed.returncode == 0:
        if payload is None:
            raise CliError(i18n.t("cli.db.entry_not_json", output=_tail(completed.stdout)))
        return payload
    reason = ""
    if isinstance(payload, dict):
        reason = str(payload.get("error") or "")
    raise CoreInvocationError(
        reason or i18n.t("cli.db.entry_failed", code=completed.returncode, detail=_tail(completed.stderr)),
        returncode=completed.returncode,
        stderr=completed.stderr or "",
    )


def _call(instance: Instance, *args: str) -> Any:
    return _call_entrypoint(instance, "data", *args)


def _parse(stdout: str | None) -> Any:
    text = (stdout or "").strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        try:
            return extract_json(text)
        except CoreInvocationError:
            return None


def _tail(text: str | None, limit: int = 400) -> str:
    return (text or "").strip()[-limit:]


def _guard(action) -> Any:
    # 参数错误在 core 中的退出码为 2，CLI 保持相同的退出码，以便调用脚本区分用法错误与运行失败。
    try:
        return action()
    except CliError as exc:
        fail(str(exc), code=getattr(exc, "returncode", None) or 1)


def _emit_json(payload: Any) -> None:
    emit_json(payload)


def _cell(value: Any) -> str:
    if value is None:
        return i18n.t("cli.db.cell_null")
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


@app.command("tables", help=i18n.t("cli.db.tables.help"))
def list_tables(
    instance_path: InstancePathOption = None,
    as_json: JsonOption = False,
) -> None:
    """列出实例数据库中已注册模型对应的数据表。"""
    instance = require_instance(instance_path)
    payload = _guard(lambda: _call(instance, "tables"))
    if as_json:
        _emit_json(payload)
        return
    table = Table(title=i18n.t("cli.db.tables.table_title", count=len(payload)))
    table.add_column(i18n.t("cli.db.tables.column_table"))
    table.add_column(i18n.t("cli.db.tables.column_model"))
    table.add_column(i18n.t("cli.db.tables.column_rows"))
    table.add_column(i18n.t("cli.db.tables.column_columns"))
    table.add_column(i18n.t("cli.db.tables.column_package"))
    for item in payload:
        table.add_row(
            str(item.get("table") or ""),
            str(item.get("model") or ""),
            "-" if item.get("rows") is None else str(item.get("rows")),
            str(len(item.get("columns") or ())),
            str(item.get("package") or i18n.t("cli.db.unknown_package")),
        )
    console.print(table)


@app.command("status", help=i18n.t("cli.db.status.help"))
def migration_status(
    instance_path: InstancePathOption = None,
    as_json: JsonOption = False,
) -> None:
    """查看各成员包的数据库迁移进度与待应用迁移记录。"""
    instance = require_instance(instance_path)
    payload = _guard(lambda: _call_entrypoint(instance, "db", "status"))
    if as_json:
        _emit_json(payload)
        return
    packages = payload.get("packages") if isinstance(payload, dict) else None
    if not isinstance(packages, dict) or not packages:
        console.print(i18n.t("cli.db.status.empty"))
        return
    pending_total = sum(len(info.get("pending") or ()) for info in packages.values() if isinstance(info, dict))
    table = Table(title=i18n.t("cli.db.status.table_title", count=len(packages), pending=pending_total))
    table.add_column(i18n.t("cli.db.status.column_package"))
    table.add_column(i18n.t("cli.db.status.column_applied"))
    table.add_column(i18n.t("cli.db.status.column_pending"))
    separator = i18n.t("cli.common.list_separator")
    for package in sorted(packages):
        info = packages[package] if isinstance(packages[package], dict) else {}
        applied = info.get("applied", 0)
        discovered = info.get("discovered", 0)
        pending = info.get("pending") or ()
        pending_text = separator.join(str(item) for item in pending) if pending else "-"
        table.add_row(package, f"{applied}/{discovered}", pending_text)
    console.print(table)


@app.command("rows", help=i18n.t("cli.db.rows.help"))
def list_rows(
    table_name: TableArgument,
    limit: Annotated[int, typer.Option("--limit", help=i18n.t("cli.db.rows.option_limit"))] = DEFAULT_LIMIT,
    offset: Annotated[int, typer.Option("--offset", help=i18n.t("cli.db.rows.option_offset"))] = 0,
    filter_: Annotated[
        list[str] | None, typer.Option("--filter", "-f", help=i18n.t("cli.db.rows.option_filter"))
    ] = None,
    search: Annotated[str, typer.Option("--search", "-q", help=i18n.t("cli.db.rows.option_search"))] = "",
    order_by: Annotated[str | None, typer.Option("--order-by", help=i18n.t("cli.db.rows.option_order_by"))] = None,
    no_count: Annotated[bool, typer.Option("--no-count", help=i18n.t("cli.db.rows.option_no_count"))] = False,
    as_json: JsonOption = False,
    instance_path: InstancePathOption = None,
) -> None:
    """按筛选条件与排序规则分页读取指定数据表的数据项。"""
    instance = require_instance(instance_path)
    args = ["rows", table_name, "--limit", str(limit), "--offset", str(offset)]
    for condition in filter_ or []:
        args += ["--filter", condition]
    if search:
        args += ["--search", search]
    if order_by:
        args += ["--order-by", order_by]
    if no_count:
        args += ["--no-count"]
    payload = _guard(lambda: _call(instance, *args))
    if as_json:
        _emit_json(payload)
        return
    rows = payload.get("rows") or []
    columns = list(rows[0]) if rows else []
    # 总条数为筛选后的记录总数，页码据此计算，即使偏移量超出末页仍按该偏移量计算当前页。
    counted = payload.get("total")
    total = int(counted or 0)
    offset_now = int(payload.get("offset") or 0)
    console.print(
        i18n.t(
            "cli.db.rows.table_title" if counted is not None else "cli.db.rows.table_title_uncounted",
            table=table_name,
            total=total,
            count=len(rows),
            page=offset_now // max(int(payload.get("limit") or limit), 1) + 1,
            pages=max(1, -(-total // max(int(payload.get("limit") or limit), 1))),
            offset=offset_now,
        )
    )
    conditions = list(payload.get("filters") or ())
    if payload.get("search"):
        conditions.append(i18n.t("cli.db.rows.search_term", keyword=payload.get("search")))
    if conditions:
        console.print(
            i18n.t(
                "cli.db.rows.conditions",
                conditions=i18n.t("cli.common.list_separator").join(str(item) for item in conditions),
            )
        )
    if not columns:
        console.print(i18n.t("cli.db.rows.empty"))
        return
    table = Table()
    for column in columns:
        table.add_column(column)
    for row in rows:
        table.add_row(*[_cell(row.get(column)) for column in columns])
    console.print(table)


@app.command("set", help=i18n.t("cli.db.set.help"))
def set_values(
    table_name: TableArgument,
    key: Annotated[str, typer.Option("--key", help=i18n.t("cli.db.option_key"))],
    assignments: Annotated[list[str], typer.Option("--set", help=i18n.t("cli.db.set.option_set"))] = [],
    as_json: JsonOption = False,
    instance_path: InstancePathOption = None,
) -> None:
    """按主键修改单条记录的指定列，各列在同一次 UPDATE 中提交，主键列不可修改。"""
    instance = require_instance(instance_path)
    args = ["set", table_name, "--key", key]
    for assignment in assignments:
        args += ["--set", assignment]
    payload = _guard(lambda: _call(instance, *args))
    if as_json:
        _emit_json(payload)
        return
    ok(
        i18n.t(
            "cli.db.set.done",
            table=table_name,
            pk=key,
            columns=i18n.t("cli.common.list_separator").join(str(name) for name in payload.get("columns") or ()),
            count=payload.get("updated") or 0,
        )
    )


@app.command("insert", help=i18n.t("cli.db.insert.help"))
def insert_row(
    table_name: TableArgument,
    assignment: Annotated[list[str] | None, typer.Option("--set", help=i18n.t("cli.db.insert.option_set"))] = None,
    as_json: JsonOption = False,
    instance_path: InstancePathOption = None,
) -> None:
    """新建一条数据项。必填字段由 core 的模型声明判定。"""
    instance = require_instance(instance_path)
    args = ["insert", table_name]
    for item in assignment or []:
        args.extend(["--set", item])
    payload = _guard(lambda: _call(instance, *args))
    if as_json:
        _emit_json(payload)
        return
    ok(i18n.t("cli.db.insert.done", table=table_name, pk=_cell(payload.get("key"))))


@app.command("delete", help=i18n.t("cli.db.delete.help"))
def delete_row(
    table_name: TableArgument,
    key: Annotated[str, typer.Option("--key", help=i18n.t("cli.db.option_key"))],
    yes: YesOption = False,
    as_json: JsonOption = False,
    instance_path: InstancePathOption = None,
) -> None:
    """按主键删除一条数据项。"""
    instance = require_instance(instance_path)
    if not yes:
        typer.confirm(i18n.t("cli.db.delete.confirm", table=table_name, pk=key), abort=True)
    payload = _guard(lambda: _call(instance, "delete", table_name, "--key", key))
    if as_json:
        _emit_json(payload)
        return
    ok(i18n.t("cli.db.delete.done", table=table_name, pk=key, count=payload.get("deleted") or 0))
