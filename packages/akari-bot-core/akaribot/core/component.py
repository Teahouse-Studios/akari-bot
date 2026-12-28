import re
import sys
from pathlib import Path
from typing import overload

from apscheduler.triggers.combining import AndTrigger, OrTrigger
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger

from akaribot.core.builtins.parser.args import parse_template
from akaribot.core.builtins.types import MessageElement
from akaribot.core.builtins.config.decorator import process_config_class
from akaribot.core.constants.exceptions import InvalidTemplatePattern
from akaribot.core.loader import ModulesManager
from akaribot.core.module_runtime import ModuleRuntimeManager, RuntimeResource
from akaribot.core.registry import PackageRegistry, declared_authors, has_package_docs
from akaribot.core.scheduler import IntervalTrigger
from akaribot.core.types import Module
from akaribot.core.types.module.component_meta import *


class Bind:
    """模块组件绑定命名空间，提供命令、正则、定时任务、Hook 与事件等注册装饰器。"""

    class Module:
        def __init__(self, module_name: str):
            self.module_name = module_name

        def command(
            self,
            command_template: str | list | tuple | None = None,
            *command_templates,
            options_desc: dict | None = None,
            required_admin: bool = False,
            required_superuser: bool = False,
            required_base_superuser: bool = False,
            available_without_enable: bool = False,
            available_for: str | list | tuple = "*",
            exclude_from: str | list | tuple = "",
            load: bool = True,
            parallel: bool = False,
            priority: int = 1,
        ):
            """绑定模块命令。

            命令模板语法参见 :func:`akaribot.core.builtins.parser.args.parse_template`。
            模板中的参数与选项可直接映射为被装饰函数的参数：

            - ``<name>``：位置参数，对应同名函数参数。未提供时使用默认值或 ``None``。
            - ``[flag]``：标志选项，对应同名函数参数，标注为 ``bool`` 时直接解析为表示选项是否传入的布尔值。
            - ``[-b]`` / ``[--foo <bar>]``：以连字符开头的选项，对应同名函数参数，参数名中的下划线按连字符匹配（例如参数 ``no_cover`` 对应 ``--no-cover``）。带单个子参数时，将该子参数的值直接传入。
            - 也可直接使用选项的子参数名，例如 ``[-p <page>]`` 对应函数参数 ``page``。
            - ``-i``、``<address:port>`` 等无法作为函数参数名的模板元素，可用 ``Param`` 标注指定对应的模板元素，例如 ``data: Param("-i", bool) = False``。
            - ``(a|b)`` / ``[a|b]``：互斥字面量选项，可用 ``Choice`` 标注按顺序接收匹配项，例如 ``status: Choice(bool)``。

            示例：

                @module.command("test [-b] [--foo <bar>]")
                async def _(msg: Bot.MessageSession, b: bool = False, foo: str | None = None):
                    ...

            :param command_template: 命令模板，可传入多个模板作为同一命令的多个变体。
            :param command_templates: 额外的命令模板。
            :param options_desc: 选项描述，用于生成帮助文档。
            :param required_admin: 此命令是否需要场景管理员权限。
            :param required_superuser: 此命令是否仅超级用户可执行。
            :param required_base_superuser: 此命令是否仅基础超级用户可执行。
            :param available_without_enable: 场景未启用所属模块时此命令仍可执行。
            :param available_for: 此命令支持的平台列表。
            :param exclude_from: 此命令排除的平台列表。
            :param load: 是否加载此命令。
            :param parallel: 此命令是否跳过执行锁，允许与其他命令并行执行。
            :param priority: 匹配优先级，数值越大优先级越高。
            """

            def decorator(function):
                templates: list[str] = []
                if isinstance(command_template, str):
                    templates.append(command_template)
                elif isinstance(command_template, (list, tuple)):
                    templates.extend(command_template)
                templates.extend(command_templates)

                try:
                    parsed_templates = parse_template(templates)
                except InvalidTemplatePattern:
                    return

                ModulesManager.bind_to_module(
                    self.module_name,
                    CommandMeta(
                        function=function,
                        command_template=parsed_templates,
                        options_desc=options_desc,
                        required_admin=required_admin,
                        required_superuser=required_superuser,
                        required_base_superuser=required_base_superuser,
                        available_without_enable=available_without_enable,
                        available_for=available_for,
                        exclude_from=exclude_from,
                        parallel=parallel,
                        load=load,
                        priority=priority,
                    ),
                )
                return function

            return decorator

        def regex(
            self,
            pattern: str | re.Pattern,
            mode: str = "M",
            flags: re.RegexFlag = re.NOFLAG,
            desc: str | None = None,
            required_admin: bool = False,
            required_superuser: bool = False,
            required_base_superuser: bool = False,
            available_for: str | list | tuple = "*",
            exclude_from: str | list | tuple = "",
            load: bool = True,
            logging: bool = True,
            show_typing: bool = True,
            text_only: bool = True,
            element_filter: tuple[type[MessageElement], ...] | None = None,
            trigger_once_startup: bool = False,
            skip_long_message_confirm: bool = False,
        ):
            def decorator(function):
                ModulesManager.bind_to_module(
                    self.module_name,
                    RegexMeta(
                        function=function,
                        pattern=pattern,
                        # 在注册阶段转换为大写，避免匹配时重复转换。
                        mode=mode.upper(),
                        flags=flags,
                        desc=desc,
                        required_admin=required_admin,
                        required_superuser=required_superuser,
                        required_base_superuser=required_base_superuser,
                        available_for=available_for,
                        exclude_from=exclude_from,
                        load=load,
                        logging=logging,
                        show_typing=show_typing,
                        text_only=text_only,
                        element_filter=element_filter,
                        trigger_once_startup=trigger_once_startup,
                        skip_long_message_confirm=skip_long_message_confirm,
                    ),
                )
                return function

            return decorator

        def schedule(
            self,
            trigger: AndTrigger | OrTrigger | DateTrigger | CronTrigger | IntervalTrigger,
        ):
            def decorator(function):
                ModulesManager.bind_to_module(self.module_name, ScheduleMeta(function=function, trigger=trigger))
                return function

            return decorator

        def hook(
            self,
            name: str | None = None,
            *,
            point: str | None = None,
            priority: int = 100,
            available_for: str | list | tuple = "*",
            exclude_from: str | list | tuple = "",
            load: bool = True,
            timeout: float = 5.0,
            server_scope: bool = False,
        ):
            """注册带名称的 Hook 或解析器入口订阅。

            :param name: 带名称的能力名称。入口订阅时可作为固定订阅 ID 后缀。
            :param point: ``HookPoint`` 入口常量或其字符串值。与 ``name`` 同时提供时通过入口索引查找。
            :param priority: 入口订阅优先级，升序执行。
            :param available_for: 入口订阅的平台限制，规则与 ``command`` 相同。
            :param exclude_from: 入口订阅的平台排除，规则与 ``command`` 相同。
            :param load: 入口订阅开关。
            :param timeout: 入口订阅的单次最长执行时间（单位为秒）。传入 <= 0 时不限制执行时间。
            :param server_scope: 系统扩展作用域，全局生效并跳过场景 ``enabled_modules`` 检查。
            """

            def decorator(function):
                ModulesManager.bind_to_module(
                    self.module_name,
                    HookMeta(
                        function=function,
                        name=name,
                        point=str(point) if point is not None else None,
                        priority=priority,
                        available_for=available_for,
                        exclude_from=exclude_from,
                        load=load,
                        timeout=timeout,
                        server_scope=server_scope,
                    ),
                )
                return function

            return decorator

        def event(
            self,
            name: str,
            available_for: str | list | tuple = "*",
            exclude_from: str | list | tuple = "",
            load: bool = True,
        ):
            def decorator(function):
                ModulesManager.bind_to_module(
                    self.module_name,
                    EventMeta(
                        function=function,
                        name=name,
                        available_for=available_for,
                        exclude_from=exclude_from,
                        load=load,
                    ),
                )
                return function

            return decorator

        on_command = command
        on_regex = regex
        on_schedule = schedule
        on_hook = hook
        on_event = event

        def state(
            self,
            name: str,
            *,
            default=None,
            default_factory=None,
            preserve: bool = False,
            version: int = 1,
            migrate=None,
        ):
            """声明由框架跨热重载管理的模块内存状态。"""
            return ModuleRuntimeManager.state(
                self.module_name,
                name,
                default=default,
                default_factory=default_factory,
                preserve=preserve,
                version=version,
                migrate=migrate,
            )

        def cache(
            self,
            name: str,
            *,
            default_factory=dict,
            version: int = 1,
        ):
            """声明版本变化时自动失效的模块内存缓存。"""
            return self.state(
                name,
                default_factory=default_factory,
                preserve=True,
                version=version,
            )

        def resource(
            self,
            name: str,
            factory,
            close=None,
            *,
            timeout: float = 10,
        ) -> RuntimeResource:
            """声明由框架运行时按需创建并托管的模块资源。"""
            return ModuleRuntimeManager.resource(
                self.module_name,
                name,
                factory,
                close,
                timeout=timeout,
            )

        def cache_path(self, name: str, *, version: int = 1):
            """返回由框架管理的带版本号的模块缓存目录。"""
            return ModuleRuntimeManager.cache_path(self.module_name, name, version)

        def cleanup(self, callback, *, name: str | None = None, timeout: float = 10):
            """注册当前模块版本停止时执行的幂等清理回调。"""
            return ModuleRuntimeManager.cleanup(self.module_name, callback, name=name, timeout=timeout)

        def spawn(self, awaitable, *, name: str | None = None, suppress_errors=()):
            """创建归属当前模块运行时的受追踪后台任务。"""
            return ModuleRuntimeManager.spawn(
                self.module_name,
                awaitable,
                name=name,
                suppress_errors=suppress_errors,
            )

        @overload
        def handle(
            self,
            command_template: str | list | tuple | None = None,
            *command_templates,
            options_desc: dict | None = None,
            required_admin: bool = False,
            required_superuser: bool = False,
            required_base_superuser: bool = False,
            available_for: str | list | tuple = "*",
            exclude_from: str | list | tuple = "",
            load: bool = True,
            parallel: bool = False,
            priority: int = 1,
        ): ...

        @overload
        def handle(
            self,
            pattern: str | re.Pattern,
            mode: str = "M",
            flags: re.RegexFlag = re.NOFLAG,
            desc: str | None = None,
            required_admin: bool = False,
            required_superuser: bool = False,
            required_base_superuser: bool = False,
            available_for: str | list | tuple = "*",
            exclude_from: str | list | tuple = "",
            load: bool = True,
            show_typing: bool = True,
            logging: bool = True,
            element_filter: tuple[type[MessageElement], ...] | None = None,
        ): ...

        @overload
        def handle(
            self,
            trigger: AndTrigger | OrTrigger | DateTrigger | CronTrigger | IntervalTrigger,
        ): ...

        def handle(self, *args, **kwargs):
            first_key = args[0] if args else (kwargs[list(kwargs.keys())[0]] if kwargs else None)
            if isinstance(first_key, re.Pattern):
                return self.regex(*args, **kwargs)
            if isinstance(
                first_key,
                (AndTrigger, OrTrigger, DateTrigger, CronTrigger, IntervalTrigger),
            ):
                return self.schedule(*args, **kwargs)
            return self.command(*args, **kwargs)

        def config(self, cls=None, secret: bool = False):
            """声明模块的配置模板。

            .. deprecated::
                改用 :func:`akaribot.core.builtins.config.decorator.on_module_config`。
                该方法要求配置模板反向导入模块对象（``from . import <模块变量>``），同包内任何文件在顶层读取该模板都会与包的初始化互相等待而形成循环导入。

            :param cls: 要装饰的配置类，为 ``None`` 时返回装饰器。
            :param secret: 是否将该配置的值视为敏感信息并加密存储。
            """

            def wrap(cls):
                return process_config_class(cls, "module_" + self.module_name, secret=secret)

            if cls is None:
                return wrap
            return wrap(cls)


def _caller_package_root(frame) -> Path | None:
    caller_module = frame.f_globals.get("__name__", "")
    entry = PackageRegistry.by_import_path(caller_module)
    if entry is not None:
        return entry.root
    caller_package = frame.f_globals.get("__package__") or ""
    if isinstance(caller_package, str) and caller_package:
        # 沿包前缀由外向内查找首个包含 `__file__` 的常规包目录，跳过无 `__file__` 的命名空间包。
        parts = [part for part in caller_package.split(".") if part]
        for depth in range(1, len(parts) + 1):
            pkg = sys.modules.get(".".join(parts[:depth]))
            pkg_file = getattr(pkg, "__file__", None) if pkg is not None else None
            if isinstance(pkg_file, str) and pkg_file:
                return Path(pkg_file).resolve().parent
    caller_file = frame.f_globals.get("__file__")
    if isinstance(caller_file, str) and caller_file:
        return Path(caller_file).resolve().parent
    return None


def module(
    module_name: str,
    alias: str | list | tuple | dict | None = None,
    desc: str | None = None,
    recommend_modules: str | list | tuple | None = None,
    required_admin: bool = False,
    base: bool = False,
    hidden: bool = False,
    load: bool = True,
    rss: bool = False,
    regex: bool = False,
    event: bool = False,
    required_superuser: bool = False,
    required_base_superuser: bool = False,
    required_bot_permissions: str | list | tuple = (),
    suppress_invalid_prompt: bool = False,
    available_for: str | list | tuple = "*",
    exclude_from: str | list | tuple = "",
    support_languages: str | list | tuple | None = None,
):
    """绑定模块。

    模块是否存在在线文档由框架自动判断，依据为模块包根目录下是否存在 ``docs/index.md``。

    :param module_name: 绑定的命令前缀。
    :param alias: 此命令的别名，同时用于命令解析。此项非空时会尝试解析其中的语法，并将结果存入 ``MessageSession.parsed_msg``。
    :param desc: 此命令的简介。
    :param recommend_modules: 推荐启用的其他模块。
    :param required_admin: 此命令是否需要场景管理员权限。
    :param base: 将此命令设为基础命令，设为 ``True`` 时强制启用，默认为 ``False``。
    :param hidden: 将此命令设为隐藏命令，设为 ``True`` 时在帮助列表中不可见，默认为 ``False``。
    :param load: 设置此命令是否加载，默认为 ``True``。
    :param rss: 将此命令设为 RSS 命令，默认为 ``False``。
    :param regex: 将此命令设为正则命令，默认为 ``False``。
    :param event: 将此命令设为事件模块，事件模块要求平台可读取全部消息，默认为 ``False``。
    :param required_superuser: 将此命令设为仅机器人的超级用户可执行，默认为 ``False``。
    :param required_base_superuser: 将此命令设为仅机器人的基础超级用户可执行，默认为 ``False``。
    :param required_bot_permissions: 启用模块前要求机器人具备的平台权限字段。
    :param suppress_invalid_prompt: 命令未能匹配任何模板时是否抑制语法错误提示，适用于按平台分流且未匹配模板属于预期结果的模块，默认为 ``False``。
    :param available_for: 此命令支持的平台列表，默认为 ``*``。
    :param exclude_from: 此命令排除的平台列表。
    :param support_languages: 此命令支持的语言列表。
    """

    # 调用方即定义模块本身，外层为 importlib，获取的值为 "importlib._bootstrap"。
    frame = sys._getframe(1)
    caller_module = frame.f_globals["__name__"]

    # 包名统一由发现层解析，确保在不同目录布局下都能获取准确名称。
    # 空包名会影响热重载、locale 变更检测、依赖图与模块卸载。
    entry = PackageRegistry.by_import_path(caller_module)
    py_module_name = entry.stem if entry and entry.kind == "module" else ""
    package_root = _caller_package_root(frame)

    module = Module.assign(
        module_name=module_name,
        alias=alias,
        desc=desc,
        recommend_modules=recommend_modules,
        developers=declared_authors(entry.root, entry.dist_name) if entry else [],
        base=base,
        doc=has_package_docs(package_root),
        hidden=hidden,
        load=load,
        rss=rss,
        regex=regex,
        event=event,
        required_admin=required_admin,
        required_superuser=required_superuser,
        required_base_superuser=required_base_superuser,
        required_bot_permissions=required_bot_permissions,
        suppress_invalid_prompt=suppress_invalid_prompt,
        available_for=available_for,
        exclude_from=exclude_from,
        support_languages=support_languages,
        _py_module_name=py_module_name,
        _db_load=True,
    )
    caller_frame = sys._getframe(1)
    ModulesManager.add_module(module, caller_frame.f_globals["__name__"])
    return Bind.Module(module_name)
