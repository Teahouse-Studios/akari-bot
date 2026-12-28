"""模块依赖图扫描、语言包指纹与数据表结构指纹计算。"""

from __future__ import annotations

import ast
import hashlib
import importlib
import importlib.util
import inspect
from pathlib import Path
import sys
from typing import Any

from akaribot.core.database.base import DBModel
from akaribot.core.logger import Logger
from akaribot.core.registry import PackageRegistry


def locale_fingerprint(py_module: str) -> tuple[tuple[str, str], ...]:
    """计算模块包语言文件目录的内容指纹，用于判定热重载后是否需要重建语言快照。"""
    module = sys.modules.get(py_module)
    module_file = getattr(module, "__file__", None)
    if not module_file:
        return ()
    locale_path = Path(module_file).resolve().parent / "locales"
    if not locale_path.is_dir():
        return ()
    fingerprints = []
    for locale_file in sorted(locale_path.rglob("*.json")):
        digest = hashlib.sha256(locale_file.read_bytes()).hexdigest()
        fingerprints.append((str(locale_file.relative_to(locale_path)), digest))
    return tuple(fingerprints)


def stable_schema_value(value: Any):
    """将模型元属性规范化为可比较的稳定指纹值。"""
    if value is None or isinstance(value, (bool, int, float, str, bytes)):
        return value
    if isinstance(value, type):
        return f"{value.__module__}.{value.__qualname__}"
    if callable(value):
        return f"{getattr(value, '__module__', '')}.{getattr(value, '__qualname__', repr(value))}"
    if isinstance(value, dict):
        return tuple(sorted((str(key), stable_schema_value(item)) for key, item in value.items()))
    if isinstance(value, (set, frozenset)):
        return tuple(sorted((stable_schema_value(item) for item in value), key=repr))
    if isinstance(value, (list, tuple)):
        return tuple(stable_schema_value(item) for item in value)
    return repr(value)


def field_schema_fingerprint(field_obj: Any):
    """计算单个模型字段的数据表结构指纹。"""
    describe = getattr(field_obj, "describe", None)
    if callable(describe):
        try:
            metadata = describe(serializable=False)
        except TypeError:
            metadata = describe()
        # `default` 仅影响 Python 层赋值，跳过数据表结构比较。
        metadata = {key: value for key, value in metadata.items() if key not in {"default", "python_type", "docstring"}}
        return stable_schema_value(metadata)
    return (
        type(field_obj).__name__,
        str(getattr(field_obj, "max_length", "")),
        bool(getattr(field_obj, "null", False)),
        bool(getattr(field_obj, "pk", False)),
        bool(getattr(field_obj, "unique", False)),
        bool(getattr(field_obj, "index", False)),
    )


def model_schema_fingerprint(py_module: str) -> tuple[tuple, ...]:
    """计算模块包数据库模型的数据表结构指纹，供热重载拦截表结构变更。"""
    models_module = f"{py_module}.database.models"
    try:
        spec = importlib.util.find_spec(models_module)
    except (ModuleNotFoundError, ValueError):
        return ()
    if spec is None:
        return ()
    try:
        module = importlib.import_module(models_module)
    except ModuleNotFoundError as e:
        if e.name in {f"{py_module}.database", models_module}:
            return ()
        raise

    tables = []
    for _, model in inspect.getmembers(module, inspect.isclass):
        if model is DBModel or not issubclass(model, DBModel):
            continue
        meta = getattr(model, "Meta", None)
        table_name = getattr(meta, "table", None)
        if not table_name:
            continue
        fields = []
        for field_name, field_obj in model._meta.fields_map.items():
            fields.append((field_name, field_schema_fingerprint(field_obj)))
        tables.append(
            (
                table_name,
                tuple(sorted(fields)),
                stable_schema_value(getattr(meta, "unique_together", ())),
                stable_schema_value(getattr(meta, "indexes", ())),
                getattr(meta, "table_description", None),
            )
        )
    return tuple(sorted(tables))


def namespace_prefix(module_name: str, import_roots: set[str]) -> str | None:
    """匹配模块导入路径对应的最长命名空间前缀。"""
    # 按点分段比较，避免仅前段相同的 `akaribot.modules_extra` 被误归入 `akaribot.modules`。
    # 命名空间本身也会在此匹配，由调用方判断其是否构成独立的包。
    parts = module_name.split(".")
    matched: str | None = None
    for root in import_roots:
        root_parts = root.split(".")
        if parts[: len(root_parts)] != root_parts:
            continue
        if matched is None or len(root_parts) > len(matched.split(".")):
            matched = root
    return matched


def normalize_package_name(module_name: str, import_roots: set[str]) -> str | None:
    """从模块子路径中提取顶层模块包的导入路径。"""
    # 仅按路径前缀截断，结果交由调用方与已注册包列表取交集。
    # 注册状态校验由 `return_py_module()` 负责。
    prefix = namespace_prefix(module_name, import_roots)
    if prefix is None:
        return None
    depth = len(prefix.split("."))
    parts = module_name.split(".")
    if len(parts) <= depth:
        # 命名空间仅作为容器（`akaribot.modules` 无 `__init__.py`），排除在可注册包之外。
        return None
    return ".".join(parts[: depth + 1])


def scan_package_dependencies(package_name: str, import_roots: set[str]) -> set[str]:
    """扫描模块包源码 AST，收集静态导入与动态导入声明的其他模块包依赖。"""
    module = sys.modules.get(package_name)
    if module is None:
        return set()
    paths = [Path(path) for path in getattr(module, "__path__", ())]
    module_file = getattr(module, "__file__", None)
    if not paths and module_file:
        paths = [Path(module_file)]
    source_files = []
    for path in paths:
        if path.is_dir():
            source_files.extend(path.rglob("*.py"))
        elif path.suffix == ".py":
            source_files.append(path)
    dependencies = set()
    for source_file in source_files:
        if any(part == "locales" for part in source_file.parts):
            continue
        try:
            tree = ast.parse(source_file.read_text(encoding="utf-8"))
        except (OSError, SyntaxError, UnicodeDecodeError):
            continue
        for node in ast.walk(tree):
            imported_names: tuple[str, ...] = ()
            if isinstance(node, ast.Import):
                imported_names = tuple(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported_names = (node.module,)
                if namespace_prefix(node.module, import_roots) is not None:
                    # 直接包导入的 AST 仅提供命名空间或其子路径，子模块名称包含在 `node.names` 中。
                    imported_names += tuple(f"{node.module}.{alias.name}" for alias in node.names)
            elif isinstance(node, ast.Call):
                function = node.func
                function_name = (
                    function.attr
                    if isinstance(function, ast.Attribute)
                    else function.id
                    if isinstance(function, ast.Name)
                    else None
                )
                if function_name not in {"import_module", "__import__"}:
                    continue
                argument = next(
                    (item for item in node.args if isinstance(item, ast.Constant) and isinstance(item.value, str)),
                    None,
                )
                if argument is None:
                    argument = next(
                        (
                            keyword.value
                            for keyword in node.keywords
                            if keyword.arg in {"name", "module"}
                            and isinstance(keyword.value, ast.Constant)
                            and isinstance(keyword.value.value, str)
                        ),
                        None,
                    )
                if argument is not None and isinstance(argument.value, str):
                    imported_names = (argument.value,)
            for imported_name in imported_names:
                dependency = normalize_package_name(imported_name, import_roots)
                if dependency and dependency != package_name:
                    dependencies.add(dependency)
    return dependencies


def declared_package_dependencies(package_name: str) -> set[str]:
    """返回发现层中指定模块包在元数据中声明的依赖集合。"""
    # 获取已注册条目的声明依赖。
    # 目录扫描的包无元数据，此处返回空集，其依赖由 `scan_package_dependencies()` 补充扫描。
    entry = PackageRegistry.by_import_path(package_name)
    if entry is None:
        return set()
    return {dependency.import_path for dependency in PackageRegistry.resolved_dependencies(entry)}


def warn_undeclared_dependencies(package_name: str, undeclared: set[str], warned: set[tuple[str, str]]) -> None:
    """对源码存在但元数据未声明的模块包依赖发出进程内去重告警。"""
    # 热重载每次都会重建依赖图，为避免产生大量重复日志，按“包对”在进程内去重。
    for dependency in sorted(undeclared):
        pair = (package_name, dependency)
        if pair in warned:
            continue
        warned.add(pair)
        Logger.warning(
            f"{package_name} imports {dependency} without declaring it in its distribution metadata; "
            "the dependency is kept in the reload closure."
        )


def rebuild_dependency_graph(manager_cls: Any) -> dict[str, set[str]]:
    """结合元数据声明与源码扫描结果，重建全部已注册模块包的依赖图。"""
    # AST 扫描发现但元数据未声明的依赖仍计入依赖图并记录告警，避免静默忽略导致热重载遗漏关联包。
    packages = {py_module for m in manager_cls.modules if (py_module := manager_cls.return_py_module(m))}
    graph: dict[str, set[str]] = {}
    for package_name in packages:
        declared = manager_cls._declared_package_dependencies(package_name) & packages
        scanned = manager_cls._scan_package_dependencies(package_name) & packages
        manager_cls._warn_undeclared_dependencies(package_name, scanned - declared)
        graph[package_name] = declared | scanned
    manager_cls._dependency_graph = graph
    return graph


def reload_closure(manager_cls: Any, py_module: str) -> list[str]:
    """按被依赖包优先的拓扑顺序计算目标模块包的热重载闭包。"""
    # 依赖图来源于声明依赖与 AST 扫描结果的并集。
    # 存在循环依赖的包已在 `discover()` 阶段被拒绝注册，此处遇到环时直接跳过。
    manager_cls._rebuild_dependency_graph()
    dependents: dict[str, set[str]] = {package_name: set() for package_name in manager_cls._dependency_graph}
    for package_name, dependencies in manager_cls._dependency_graph.items():
        for dependency in dependencies:
            dependents.setdefault(dependency, set()).add(package_name)

    included = set()
    stack = [py_module]
    while stack:
        package_name = stack.pop()
        if package_name in included:
            continue
        included.add(package_name)
        stack.extend(dependents.get(package_name, ()))

    ordered = []
    visiting = set()
    visited = set()

    def visit(package_name: str):
        if package_name in visited:
            return
        if package_name in visiting:
            return
        visiting.add(package_name)
        for dependency in sorted(manager_cls._dependency_graph.get(package_name, frozenset()) & included):
            visit(dependency)
        visiting.discard(package_name)
        visited.add(package_name)
        ordered.append(package_name)

    for package_name in sorted(included):
        visit(package_name)
    return ordered
