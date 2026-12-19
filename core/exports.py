# Export some functions to be dynamically called by the core module to avoid circular imports...
# Only use them when resolving circular import hell...

from typing import Any, TypeVar, Type, cast

T = TypeVar("T")


class Exports(dict[str, Any]):
    def register(self, exporter: Type[T], name: str | None = None):
        self[exporter.__name__ if not name else name] = exporter

    def get(self, name: object, default: Any = None) -> Any:
        return self[cast(str, name)] if name in self else default


exports = Exports()


add_export = exports.register
