"""API 公共依赖与响应辅助。"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from app.core.config import Settings, get_settings
from app.models.schemas import SourceDetail, SourceSummary


def settings_dep() -> Settings:
    return get_settings()


def effective_test_mode(requested: bool) -> bool:
    """只有服务器显式开启 test_mode 时才允许本地测试站访问。"""
    return bool(requested and get_settings().test_mode)


def summary_from_row(row: dict[str, Any]) -> SourceSummary:
    return SourceSummary(
        id=int(row["id"]),
        name=str(row.get("name") or ""),
        url=str(row.get("url") or ""),
        group=str(row.get("group_name") or ""),
        status=str(row.get("status") or "draft"),
        verified=bool(row.get("verified")),
        created_at=str(row.get("created_at") or ""),
        updated_at=str(row.get("updated_at") or ""),
        last_test_at=str(row.get("last_test_at") or ""),
        source_type=str(row.get("source_type") or "generated"),
        book_source_type=int((row.get("book_source") or {}).get("bookSourceType", 0)),
    )


def detail_from_row(row: dict[str, Any]) -> SourceDetail:
    summary = summary_from_row(row)
    return SourceDetail(
        **summary.model_dump(),
        book_source=row.get("book_source") or {},
        report=row.get("report") or None,
        warnings=row.get("warnings") or [],
    )


def get_source_or_404(source_id: int) -> dict[str, Any]:
    from app.storage.db import repository

    row = repository.get(source_id)
    if row is None:
        raise HTTPException(status_code=404, detail="书源不存在")
    return row
