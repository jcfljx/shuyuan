"""用户辅助模式：HAR 文件解析。

只提取 HAR 中公开页面的 HTML 响应，并对请求/响应头做脱敏。
不读取任意本地路径，文件内容由前端读取后以 JSON 提交。
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.models.schemas import HarExtractRequest, HarExtractResponse, HarPage
from app.security.redact import redact_har

router = APIRouter(tags=["assist"])

MAX_HTML_CHARS = 500_000
MAX_HAR_ENTRIES = 500


@router.post("/assist/har", response_model=HarExtractResponse)
async def extract_har_pages(request: HarExtractRequest) -> HarExtractResponse:
    har = request.har
    if not isinstance(har, dict) or not isinstance(har.get("log"), dict):
        raise HTTPException(status_code=400, detail="不是合法的 HAR 文件（缺少 log 字段）")
    entries = har["log"].get("entries") or []
    if not isinstance(entries, list):
        raise HTTPException(status_code=400, detail="HAR entries 格式不正确")
    if len(entries) > MAX_HAR_ENTRIES:
        entries = entries[:MAX_HAR_ENTRIES]
    try:
        safe_har = redact_har({"log": {"entries": entries}})
    except Exception:  # noqa: BLE001 - 脱敏失败时拒绝而不是泄露
        raise HTTPException(status_code=400, detail="HAR 脱敏失败，已拒绝处理")

    pages: list[HarPage] = []
    notes: list[str] = []
    for entry in safe_har["log"]["entries"]:
        request_data = entry.get("request") or {}
        response = entry.get("response") or {}
        content = response.get("content") or {}
        mime = str(content.get("mimeType") or "")
        text = content.get("text") or ""
        encoding = str(content.get("encoding") or "")
        if encoding == "base64":
            notes.append(f"跳过 base64 编码响应: {request_data.get('url', '')}")
            continue
        lowered = mime.lower()
        is_html = "html" in lowered or "<html" in text[:500].lower()
        is_json = "json" in lowered or text.lstrip()[:1] in ("{", "[")
        is_text = lowered.startswith("text/") or lowered.endswith("xml")
        if not text or not (is_html or is_json or is_text):
            continue
        url = str(request_data.get("url") or "")
        if not url.startswith(("http://", "https://")):
            continue
        truncated = len(text) > MAX_HTML_CHARS
        post_data = request_data.get("postData") or {}
        pages.append(
            HarPage(
                url=url,
                final_url=str(response.get("redirectURL") or url),
                status=int(response.get("status") or 0),
                mime_type=mime or ("application/json" if is_json else "text/html"),
                method=str(request_data.get("method") or "GET").upper(),
                request_body=str(post_data.get("text") or ""),
                is_json=bool(is_json and not is_html),
                html=text[:MAX_HTML_CHARS],
                truncated=truncated,
            )
        )
        if len(pages) >= max(1, min(200, request.max_pages)):
            break
    if request.prefer_url:
        pages.sort(key=lambda p: 0 if request.prefer_url in p.url else 1)
    if not pages:
        notes.append("HAR 中没有找到可用的 HTML/JSON 响应（可能是 base64、二进制或只记录了接口）")
    notes.append("已对 Cookie/Authorization 等敏感请求头做脱敏；请确认 HAR 由你本人合法获取。")
    return HarExtractResponse(pages=pages, notes=notes)
