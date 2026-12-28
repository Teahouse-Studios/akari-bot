import asyncio
from typing import cast

from core.builtins.bot import Bot
from core.builtins.session.internal import FinishedSession
from core.constants.exceptions import SessionContextUnavailable, SessionFinished, WaitCancelException
from core.logger import Logger
from ..wiki import wiki


class _WikiMessageTracker:
    def __init__(self, session: Bot.MessageSession):
        self.session_info = session.session_info
        self.message_ids: list[str | int] = []
        self.deleted = False

    async def add(self, result: FinishedSession | None) -> None:
        message_ids = getattr(result, "message_id", None) if result else None
        if not message_ids:
            return
        if isinstance(message_ids, (str, int)):
            message_ids = [message_ids]
        new_ids = [message_id for message_id in message_ids if message_id not in self.message_ids]
        if not new_ids:
            return
        if self.deleted:
            await FinishedSession(self.session_info, new_ids).delete()
            return
        self.message_ids.extend(new_ids)

    async def delete(self) -> None:
        self.deleted = True
        if self.message_ids:
            message_ids = self.message_ids
            self.message_ids = []
            await FinishedSession(self.session_info, cast(list[str], message_ids)).delete()


async def _release_background_session(session: Bot.MessageSession) -> None:
    try:
        await session.release()
    except BaseException:
        Logger.exception("Failed to release Wiki background context: ")


async def _run_background_with_release(session: Bot.MessageSession, awaitable):
    try:
        return await awaitable
    finally:
        await _release_background_session(session)


async def _start_background_with_release(
    session: Bot.MessageSession, awaitable_factory, *, name: str
) -> asyncio.Task | None:
    try:
        await session.hold()
    except SessionContextUnavailable:
        Logger.debug("Wiki background skipped because the session context is unavailable.")
        return None
    awaitable = None
    runner = None
    try:
        awaitable = awaitable_factory()
        runner = _run_background_with_release(session, awaitable)
        task = wiki.spawn(
            runner,
            name=name,
            suppress_errors=(SessionContextUnavailable, SessionFinished, WaitCancelException),
        )
    except BaseException:
        # create_task() may fail before taking ownership of either coroutine. Close both explicitly
        # to avoid coroutine-leak warnings, then undo the already successful hold.
        if runner is not None:
            runner.close()
        if awaitable is not None and hasattr(awaitable, "close"):
            awaitable.close()
        await _release_background_session(session)
        raise

    try:
        # Let the runner enter its try/finally before handing it to detached lifecycle code.
        # Cancelling a never-started coroutine skips its finally block and would leak both the
        # inner awaitable and the held platform context.
        await asyncio.sleep(0)
    except BaseException:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        raise
    return task


async def _gather_background(*awaitables):
    results = await asyncio.gather(*awaitables, return_exceptions=True)
    for result in results:
        if isinstance(result, BaseException):
            raise result
    return results
