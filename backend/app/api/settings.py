"""设置 API：读取/更新配置、AI 连通性测试。

API Key 永远不原样返回，只返回掩码。
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.ai.providers import AIError, build_provider
from app.core.config import Settings, get_settings, save_settings
from app.models.schemas import AITestResponse, SettingsUpdate, SettingsView
from app.security.redact import mask_secret

router = APIRouter(tags=["settings"])


def _view(settings: Settings) -> SettingsView:
    data = settings.model_dump()
    data["ai"].pop("api_key", None)
    return SettingsView(
        settings=data,
        api_key_masked=mask_secret(settings.ai.api_key),
        ai_available=settings.ai.enabled,
    )


@router.get("/settings", response_model=SettingsView)
async def read_settings() -> SettingsView:
    return _view(get_settings())


@router.put("/settings", response_model=SettingsView)
async def update_settings(request: SettingsUpdate) -> SettingsView:
    current = get_settings().model_copy(deep=True)
    payload = request.model_dump(exclude_none=True)
    ai_payload = payload.pop("ai", None)
    for key, value in payload.items():
        setattr(current, key, value)
    if ai_payload is not None:
        ai = current.ai.model_copy()
        for key, value in ai_payload.items():
            setattr(ai, key, value)
        current.ai = ai
    try:
        validated = Settings.model_validate(current.model_dump())
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"设置校验失败: {exc}") from exc
    saved = save_settings(validated)
    return _view(saved)


@router.post("/settings/ai/test", response_model=AITestResponse)
async def test_ai() -> AITestResponse:
    settings = get_settings()
    if not settings.ai.enabled:
        return AITestResponse(
            ok=False,
            provider=settings.ai.provider,
            message="未启用 AI 或未配置 API Key",
        )
    provider = build_provider(settings.ai)
    if provider is None:
        return AITestResponse(ok=False, provider=settings.ai.provider, message="AI Provider 配置无效")
    ok, message, latency = await provider.test()
    return AITestResponse(
        ok=ok,
        provider=settings.ai.provider,
        message=message,
        latency_ms=latency,
        model=settings.ai.model,
    )


@router.get("/settings/ai/providers")
async def ai_providers() -> dict:
    return {
        "providers": [
            {"id": "none", "name": "不使用 AI（确定性算法）", "requires_key": False},
            {"id": "openai", "name": "OpenAI API", "requires_key": True},
            {"id": "openai_compatible", "name": "OpenAI 兼容 API", "requires_key": True},
            {"id": "deepseek", "name": "DeepSeek API", "requires_key": True},
            {"id": "ollama", "name": "Ollama 本地模型", "requires_key": False},
        ]
    }
