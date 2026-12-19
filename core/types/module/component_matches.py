from copy import deepcopy
from typing import Generic, TypeVar

from attrs import define, field

from .component_meta import *

_MetaT = TypeVar("_MetaT", bound=ModuleMeta)


@define
class BaseMatches(Generic[_MetaT]):
    set: list[_MetaT] = field(factory=list)

    def add(self, meta: _MetaT) -> list[_MetaT]:
        self.set.append(meta)
        return self.set

    @classmethod
    def init(cls):
        return deepcopy(cls())


@define
class CommandMatches(BaseMatches[CommandMeta]):
    def get(
        self,
        target_from: str | None = None,
        show_required_superuser: bool = False,
        show_required_base_superuser: bool = False,
        show_required_admin: bool = True,
    ) -> list[CommandMeta]:
        metas = []
        for meta in self.set:
            if not show_required_base_superuser and meta.required_base_superuser:
                continue
            if not show_required_superuser and meta.required_superuser:
                continue
            if not show_required_admin and meta.required_admin:
                continue
            if not meta.load:
                continue
            if target_from:
                if "|" in target_from:
                    client_name = target_from.split("|")[0]
                else:
                    client_name = target_from

                if target_from in meta.exclude_from or client_name in meta.exclude_from:
                    continue
                if target_from in meta.available_for or client_name in meta.available_for or "*" in meta.available_for:
                    metas.append(meta)
            else:
                metas.append(meta)
        return metas


@define
class RegexMatches(BaseMatches[RegexMeta]):
    def get(
        self,
        target_from: str | None = None,
        show_required_superuser: bool = False,
        show_required_base_superuser: bool = False,
        show_required_admin: bool = True,
    ) -> list[RegexMeta]:
        metas = []
        for meta in self.set:
            if not show_required_base_superuser and meta.required_base_superuser:
                continue
            if not show_required_superuser and meta.required_superuser:
                continue
            if not show_required_admin and meta.required_admin:
                continue
            if not meta.load:
                continue
            if target_from:
                if "|" in target_from:
                    client_name = target_from.split("|")[0]
                else:
                    client_name = target_from

                if target_from in meta.exclude_from or client_name in meta.exclude_from:
                    continue
                if target_from in meta.available_for or client_name in meta.available_for or "*" in meta.available_for:
                    metas.append(meta)
            else:
                metas.append(meta)
        return metas


@define
class ScheduleMatches(BaseMatches[ScheduleMeta]):
    pass


@define
class HookMatches(BaseMatches[HookMeta]):
    pass


@define
class EventMatches(BaseMatches[EventMeta]):
    def get(self, target_from: str | None = None) -> list[EventMeta]:
        metas = []
        for meta in self.set:
            if not meta.load:
                continue
            if target_from:
                client_name = target_from.split("|")[0]
                if target_from in meta.exclude_from or client_name in meta.exclude_from:
                    continue
                if (
                    target_from not in meta.available_for
                    and client_name not in meta.available_for
                    and "*" not in meta.available_for
                ):
                    continue
            metas.append(meta)
        return metas


__all__ = ["CommandMatches", "RegexMatches", "ScheduleMatches", "HookMatches", "EventMatches"]
