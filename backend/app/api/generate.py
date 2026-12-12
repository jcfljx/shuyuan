"""书源生成相关 API：创建任务、查询状态、SSE 进度、取消任务。"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse

from app.models.schemas import GenerateOptions, GenerateRequest, TaskState
from app.services.generator import GenerationService
from app.services.task_manager import task_manager

router = APIRouter(tags=["generate"])


@router.post("/generate")
async def create_generation_task(request: GenerateRequest) -> dict[str, Any]:
    if not request.url.strip() and not (request.assist and request.assist.html):
        raise HTTPException(status_code=400, detail="请输入小说网站网址")
    ctx = task_manager.create(request.url, request.options)
    service = GenerationService()

    if request.assist and request.assist.html.strip():
        assist = request.assist
        site_url = assist.site_url or request.url

        async def _run() -> None:
            await service.run_with_assist(
                ctx,
                site_url,
                request.options,
                html=assist.html,
                page_type=assist.page_type,
            )

        task_manager.start(ctx, _run)
    else:

        async def _run() -> None:
            await service.run(
                ctx,
                request.url,
                request.options,
                har_pages=request.har_pages or None,
                har_only=request.har_only,
            )

        task_manager.start(ctx, _run)
    return {"task_id": ctx.state.id, "status": ctx.state.status}


@router.get("/tasks/{task_id}", response_model=TaskState)
async def get_task(task_id: str) -> TaskState:
    ctx = task_manager.get(task_id)
    if ctx is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    return ctx.state


@router.get("/tasks")
async def list_tasks(limit: int = 20) -> list[dict[str, Any]]:
    from app.storage.db import repository

    tasks = repository.recent_tasks(limit)
    return [
        {
            "id": t.get("id"),
            "url": t.get("url"),
            "status": t.get("status"),
            "stage": t.get("stage"),
            "progress": t.get("progress"),
            "message": t.get("message"),
            "created_at": t.get("created_at"),
            "has_result": bool(t.get("result")),
        }
        for t in tasks
    ]


@router.post("/tasks/{task_id}/cancel")
async def cancel_task(task_id: str) -> dict[str, bool]:
    ok = await task_manager.cancel(task_id)
    if not ok:
        raise HTTPException(status_code=404, detail="任务不存在")
    return {"cancelled": True}


@router.get("/tasks/{task_id}/events")
async def task_events(task_id: str, request: Request) -> StreamingResponse:
    ctx = task_manager.get(task_id)
    if ctx is None:
        raise HTTPException(status_code=404, detail="任务不存在")

    async def event_stream():
        try:
            async for event in task_manager.subscribe(ctx):
                if await request.is_disconnected():
                    break
                payload = event.model_dump()
                yield f"event: {event.type}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
        except asyncio.CancelledError:  # pragma: no cover - 客户端断开
            return

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
