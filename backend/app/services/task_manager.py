"""后台任务管理：进度事件、日志、取消、SSE 订阅。

每个生成任务有独立 task_id；进度来自真实分析阶段，不是固定动画。
事件通过 asyncio.Queue 广播给 SSE 订阅者，同时写入 SQLite 便于刷新后查看。
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Coroutine

from app.core.logging import get_logger
from app.models.schemas import LogLine, TaskEvent, TaskState
from app.storage.db import repository

logger = get_logger(__name__)

MAX_LOG_LINES = 500


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S")


class TaskContext:
    def __init__(self, state: TaskState):
        self.state = state
        self.queue: asyncio.Queue[TaskEvent] = asyncio.Queue(maxsize=1000)
        self.task: asyncio.Task | None = None
        self.cancelled = False
        self._done = False

    # ------------------------------------------------------------------
    def _emit(self, event: TaskEvent) -> None:
        try:
            self.queue.put_nowait(event)
        except asyncio.QueueFull:
            # 丢弃最旧事件，保证不会阻塞任务
            try:
                self.queue.get_nowait()
                self.queue.put_nowait(event)
            except asyncio.QueueEmpty:
                pass

    def log(self, message: str, *, level: str = "info", stage: str = "") -> None:
        line = LogLine(time=_now(), level=level, message=message, stage=stage or self.state.stage)  # type: ignore[arg-type]
        self.state.logs.append(line)
        if len(self.state.logs) > MAX_LOG_LINES:
            self.state.logs = self.state.logs[-MAX_LOG_LINES:]
        self.state.message = message
        self.state.updated_at = _now()
        self._emit(
            TaskEvent(
                task_id=self.state.id,
                type="log",
                stage=self.state.stage,
                progress=self.state.progress,
                message=message,
                level=level,
            )
        )
        logger.info("[task %s] %s", self.state.id, message)

    def stage(self, stage: str, message: str = "") -> None:
        self.state.stage = stage
        self.state.updated_at = _now()
        if message:
            self.log(message, stage=stage)
        self._emit(
            TaskEvent(
                task_id=self.state.id,
                type="stage",
                stage=stage,
                progress=self.state.progress,
                message=message or stage,
            )
        )

    def progress(self, value: float, message: str = "", stage: str = "") -> None:
        value = max(0.0, min(1.0, value))
        self.state.progress = round(value, 3)
        if stage:
            self.state.stage = stage
        if message:
            self.state.message = message
        self.state.updated_at = _now()
        self._emit(
            TaskEvent(
                task_id=self.state.id,
                type="progress",
                stage=self.state.stage,
                progress=self.state.progress,
                message=message,
            )
        )

    def set_status(self, status: str, message: str = "") -> None:
        self.state.status = status  # type: ignore[assignment]
        if message:
            self.state.message = message
        self.state.updated_at = _now()
        if status in ("succeeded", "partial", "failed", "cancelled"):
            self._done = True
            self.progress(1.0 if status in ("succeeded", "partial") else self.state.progress)
            self._emit(
                TaskEvent(
                    task_id=self.state.id,
                    type="done",
                    stage=self.state.stage,
                    progress=self.state.progress,
                    message=message or self.state.message,
                    data={"status": status},
                )
            )
            repository.save_task(self.state.model_dump())
        else:
            repository.save_task(self.state.model_dump())

    def finish(self) -> None:
        self._done = True

    @property
    def done(self) -> bool:
        return self._done


class TaskManager:
    def __init__(self) -> None:
        self._tasks: dict[str, TaskContext] = {}
        self._running: dict[str, asyncio.Task] = {}

    def create(self, url: str, options: Any) -> TaskContext:
        from app.models.schemas import TaskState

        task_id = uuid.uuid4().hex[:16]
        now = _now()
        state = TaskState(
            id=task_id,
            status="pending",
            stage="created",
            progress=0.0,
            message="任务已创建，等待开始",
            created_at=now,
            updated_at=now,
            url=url,
        )
        ctx = TaskContext(state)
        self._tasks[task_id] = ctx
        repository.save_task(state.model_dump())
        return ctx

    def get(self, task_id: str) -> TaskContext | None:
        ctx = self._tasks.get(task_id)
        if ctx is not None:
            return ctx
        # 从数据库恢复已结束任务
        data = repository.load_task(task_id)
        if not data:
            return None
        try:
            state = TaskState.model_validate(data)
        except Exception:  # noqa: BLE001
            return None
        ctx = TaskContext(state)
        ctx._done = state.status in ("succeeded", "partial", "failed", "cancelled")
        self._tasks[task_id] = ctx
        return ctx

    def start(self, ctx: TaskContext, coro_factory: Callable[[], Coroutine[Any, Any, None]]) -> None:
        async def _runner() -> None:
            try:
                await coro_factory()
            except asyncio.CancelledError:
                ctx.cancelled = True
                ctx.set_status("cancelled", "任务已取消")
                raise
            except Exception as exc:  # noqa: BLE001
                logger.exception("任务执行失败")
                ctx.state.error = str(exc)[:1000]
                ctx.log(f"任务失败：{exc}", level="error")
                ctx.set_status("failed", f"任务失败：{exc}")
            finally:
                ctx.finish()

        loop = asyncio.get_event_loop()
        task = loop.create_task(_runner())
        self._running[ctx.state.id] = task
        ctx.task = task

    async def cancel(self, task_id: str) -> bool:
        ctx = self.get(task_id)
        if ctx is None:
            return False
        ctx.cancelled = True
        if ctx.task is not None and not ctx.task.done():
            ctx.task.cancel()
        if not ctx.done:
            ctx.set_status("cancelled", "用户取消了任务")
        return True

    def remove(self, task_id: str) -> None:
        self._tasks.pop(task_id, None)
        self._running.pop(task_id, None)

    async def subscribe(self, ctx: TaskContext):
        """SSE 事件生成器：先回放已有日志，再推送实时事件。"""
        for line in ctx.state.logs[-50:]:
            yield TaskEvent(
                task_id=ctx.state.id,
                type="log",
                stage=line.stage,
                progress=ctx.state.progress,
                message=line.message,
                level=line.level,
            )
        if ctx.done:
            yield TaskEvent(
                task_id=ctx.state.id,
                type="done",
                stage=ctx.state.stage,
                progress=ctx.state.progress,
                message=ctx.state.message,
                data={"status": ctx.state.status},
            )
            return
        while True:
            try:
                event = await asyncio.wait_for(ctx.queue.get(), timeout=15)
            except asyncio.TimeoutError:
                yield TaskEvent(
                    task_id=ctx.state.id,
                    type="progress",
                    stage=ctx.state.stage,
                    progress=ctx.state.progress,
                    message="",
                )
                continue
            yield event
            if event.type == "done":
                return


task_manager = TaskManager()
