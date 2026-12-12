"""书源管理 API：列表、导入、编辑、删除、测试、修复、版本、导出。"""

from __future__ import annotations

import asyncio
import json
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response

from app.api.deps import detail_from_row, get_source_or_404, summary_from_row
from app.core.config import get_settings
from app.exporter.json_exporter import (
    ExportError,
    export_many,
    export_single,
    make_filename,
    mark_unverified,
    parse_import_payload,
    sanitize_source,
)
from app.models.schemas import (
    ExportRequest,
    ImportRequest,
    ImportResult,
    SourceDetail,
    SourceSummary,
    SourceTestResult,
    SourceUpdateRequest,
    VersionInfo,
)
from app.rule_engine.builder import validate_book_source_shape
from app.services.source_service import repair_existing_source, test_source
from app.storage.db import repository

router = APIRouter(tags=["sources"])


def _attachment_header(filename: str) -> dict[str, str]:
    """兼容中文文件名的 Content-Disposition（RFC 5987）。"""
    ascii_name = "legado_book_source.json"
    return {
        "Content-Disposition": (
            f'attachment; filename="{ascii_name}"; '
            f"filename*=UTF-8''{quote(filename)}"
        )
    }


@router.get("/sources", response_model=list[SourceSummary])
async def list_sources() -> list[SourceSummary]:
    return [summary_from_row(row) for row in repository.list()]


@router.post("/sources/import", response_model=ImportResult)
async def import_sources(request: ImportRequest) -> ImportResult:
    try:
        parsed = parse_import_payload(request.payload)
    except ExportError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    result = ImportResult()
    for source in parsed:
        try:
            cleaned = sanitize_source(source)
            errors = validate_book_source_shape(cleaned)
            if errors:
                result.skipped += 1
                result.errors.append(
                    f"{cleaned.get('bookSourceName') or '未命名'}: " + "；".join(errors[:3])
                )
                continue
            source_id = repository.upsert(
                cleaned,
                source_type="imported",
                status="draft",
                note="导入书源",
            )
            row = repository.get(source_id)
            if row:
                result.sources.append(summary_from_row(row))
            result.imported += 1
        except Exception as exc:  # noqa: BLE001
            result.skipped += 1
            result.errors.append(f"导入失败: {exc}")
    return result


@router.get("/sources/{source_id}", response_model=SourceDetail)
async def get_source(source_id: int) -> SourceDetail:
    return detail_from_row(get_source_or_404(source_id))


@router.put("/sources/{source_id}")
async def update_source(source_id: int, request: SourceUpdateRequest) -> dict[str, Any]:
    get_source_or_404(source_id)
    errors = validate_book_source_shape(request.book_source)
    if errors:
        raise HTTPException(
            status_code=400, detail={"message": "书源字段校验失败", "errors": errors}
        )
    ok = repository.update_book_source(
        source_id, sanitize_source(request.book_source), note=request.note
    )
    if not ok:
        raise HTTPException(status_code=404, detail="书源不存在")
    return {"updated": True}


@router.delete("/sources/{source_id}")
async def delete_source(source_id: int) -> dict[str, bool]:
    if not repository.delete(source_id):
        raise HTTPException(status_code=404, detail="书源不存在")
    return {"deleted": True}


@router.post("/sources/{source_id}/test", response_model=SourceTestResult)
async def test_source_endpoint(
    source_id: int, test_mode: bool = False, keyword: str = ""
) -> SourceTestResult:
    row = get_source_or_404(source_id)
    source = dict(row["book_source"])
    source["_id"] = source_id
    try:
        return await test_source(
            source, get_settings(), test_mode=test_mode, keyword=keyword
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"检测失败: {exc}") from exc


@router.post("/sources/{source_id}/repair")
async def repair_source_endpoint(
    source_id: int, test_mode: bool = False, keyword: str = ""
) -> dict[str, Any]:
    get_source_or_404(source_id)
    try:
        return await repair_existing_source(
            source_id, get_settings(), test_mode=test_mode, test_keyword=keyword
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"修复失败: {exc}") from exc


@router.get("/sources/{source_id}/versions", response_model=list[VersionInfo])
async def list_versions(source_id: int) -> list[VersionInfo]:
    get_source_or_404(source_id)
    return [
        VersionInfo(
            id=int(v["id"]),
            source_id=int(v["source_id"]),
            version=int(v["version"]),
            created_at=str(v["created_at"]),
            note=str(v.get("note") or ""),
            book_source=v.get("book_source") or {},
        )
        for v in repository.versions(source_id)
    ]


@router.post("/sources/{source_id}/versions/{version}/restore")
async def restore_version(source_id: int, version: int) -> dict[str, bool]:
    get_source_or_404(source_id)
    if not repository.restore_version(source_id, version):
        raise HTTPException(status_code=404, detail="历史版本不存在")
    return {"restored": True}


@router.post("/sources/export")
async def export_sources(request: ExportRequest) -> Response:
    rows = repository.list()
    selected = [r for r in rows if r["id"] in set(request.ids)] if request.ids else rows
    if not selected:
        raise HTTPException(status_code=404, detail="没有可导出的书源")
    unverified = [r for r in selected if not r.get("verified")]
    if unverified and not request.allow_unverified:
        names = "、".join(str(r.get("name")) for r in unverified[:5])
        raise HTTPException(
            status_code=400,
            detail=f"以下书源未通过验证：{names}。如需导出未验证草稿，请显式允许。",
        )
    sources = []
    for row in selected:
        source = dict(row["book_source"])
        if not row.get("verified"):
            source = mark_unverified(source, row.get("warnings") or [])
        sources.append(source)
    try:
        content = export_many(sources)
    except ExportError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    filename = make_filename(sources)
    return Response(
        content=content.encode("utf-8"),
        media_type="application/json; charset=utf-8",
        headers=_attachment_header(filename),
    )


@router.get("/sources/{source_id}/export")
async def export_one(source_id: int, allow_unverified: bool = False) -> Response:
    row = get_source_or_404(source_id)
    if not row.get("verified") and not allow_unverified:
        raise HTTPException(
            status_code=400,
            detail="该书源未通过验证。如需导出未验证草稿，请显式允许（allow_unverified=true）。",
        )
    source = dict(row["book_source"])
    if not row.get("verified"):
        source = mark_unverified(source, row.get("warnings") or [])
    try:
        content = export_single(source)
    except ExportError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return Response(
        content=content.encode("utf-8"),
        media_type="application/json; charset=utf-8",
        headers=_attachment_header(make_filename([source])),
    )


@router.post("/sources/test-batch")
async def batch_test(ids: list[int], test_mode: bool = False) -> list[dict[str, Any]]:
    settings = get_settings()
    semaphore = asyncio.Semaphore(2)  # 明确并发上限
    results: list[dict[str, Any]] = []

    async def _one(source_id: int) -> None:
        async with semaphore:
            row = repository.get(source_id)
            if row is None:
                results.append({"source_id": source_id, "error": "书源不存在"})
                return
            source = dict(row["book_source"])
            source["_id"] = source_id
            try:
                result = await test_source(source, settings, test_mode=test_mode)
                results.append(
                    {
                        "source_id": source_id,
                        "name": row.get("name"),
                        "overall": result.report.overall,
                        "report": result.report.model_dump(),
                    }
                )
            except Exception as exc:  # noqa: BLE001
                results.append({"source_id": source_id, "error": str(exc)})
            await asyncio.sleep(settings.min_request_interval)

    await asyncio.gather(*[_one(i) for i in ids[:20]])
    return results
