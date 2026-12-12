"""FastAPI 应用入口。

默认仅绑定 127.0.0.1；启动命令：
    uvicorn app.main:app --host 127.0.0.1 --port 8000
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

import app as app_pkg
from app.api import assist, debug, generate, settings as settings_api, sources, system
from app.core.config import PROJECT_ROOT, get_settings
from app.core.logging import setup_logging
from app.storage.db import init_db

logger = logging.getLogger(__name__)

FRONTEND_DIST = PROJECT_ROOT / "frontend" / "dist"


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    setup_logging(settings.log_level)
    init_db()
    logger.info(
        "智能书源生成器启动：目标 Legado %s，测试模式=%s",
        "3.25",
        settings.test_mode,
    )
    yield
    logger.info("智能书源生成器已停止")


app = FastAPI(
    title="智能书源生成器 API",
    description="输入小说网站网址，自动分析并生成 Legado（阅读）书源。",
    version=app_pkg.__version__,
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://127.0.0.1:5173",
        "http://localhost:5173",
        "http://127.0.0.1:8000",
        "http://localhost:8000",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    return response


app.include_router(generate.router, prefix="/api")
app.include_router(sources.router, prefix="/api")
app.include_router(settings_api.router, prefix="/api")
app.include_router(system.router, prefix="/api")
app.include_router(debug.router, prefix="/api")
app.include_router(assist.router, prefix="/api")

if (FRONTEND_DIST / "assets").exists():
    app.mount("/assets", StaticFiles(directory=FRONTEND_DIST / "assets"), name="assets")


@app.get("/favicon.ico", include_in_schema=False)
async def favicon():
    icon = FRONTEND_DIST / "favicon.ico"
    if icon.exists():
        return FileResponse(icon)
    return JSONResponse(content={}, status_code=204)


@app.get("/{full_path:path}", include_in_schema=False)
async def spa_fallback(full_path: str):
    if full_path.startswith("api/"):
        return JSONResponse(content={"detail": "Not Found"}, status_code=404)
    index = FRONTEND_DIST / "index.html"
    if index.exists():
        return FileResponse(index)
    return JSONResponse(
        content={
            "message": "后端已启动。前端尚未构建。",
            "hint": "在 frontend 目录执行 npm install 与 npm run build，或使用 npm run dev 访问开发界面。",
            "docs": "/docs",
            "health": "/api/system/health",
        }
    )
