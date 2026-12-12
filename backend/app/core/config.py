"""集中配置管理。

配置保存在 ``data/settings.json``，API Key 单独保存在 ``data/secrets.json``，
不会通过接口原样返回，也不会写入日志（见 security/redact.py）。
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, field_validator

# 项目根目录（backend/app/core/config.py -> 上溯三级）
# 打包成 EXE 时由启动器通过 LEGADO_PROJECT_ROOT 指向 PyInstaller 解包目录。
PROJECT_ROOT = Path(
    os.environ.get("LEGADO_PROJECT_ROOT")
    or Path(__file__).resolve().parents[3]
)
DATA_DIR = Path(os.environ.get("LEGADO_DATA_DIR", PROJECT_ROOT / "data"))
CACHE_DIR = DATA_DIR / "cache"
DB_PATH = DATA_DIR / "legado_generator.db"
SETTINGS_PATH = DATA_DIR / "settings.json"
SECRETS_PATH = DATA_DIR / "secrets.json"

for _p in (DATA_DIR, CACHE_DIR):
    _p.mkdir(parents=True, exist_ok=True)


class AIConfig(BaseModel):
    """AI 供应商配置（可插拔，缺省为关闭）。"""

    provider: Literal["none", "openai", "openai_compatible", "deepseek", "ollama"] = "none"
    base_url: str = "https://api.openai.com/v1"
    model: str = "gpt-4o-mini"
    api_key: str = ""  # 仅内存使用，持久化在 secrets.json
    timeout: float = 60.0
    max_tokens: int = 2000
    temperature: float = 0.1

    @property
    def enabled(self) -> bool:
        if self.provider == "none":
            return False
        if self.provider == "ollama":
            return True
        return bool(self.api_key.strip())


class Settings(BaseModel):
    """应用设置（可被前端设置页修改并持久化）。"""

    app_name: str = "智能书源生成器"
    host: str = "127.0.0.1"
    port: int = 8000

    # 网络访问策略
    request_timeout: float = 15.0
    max_retries: int = 2
    max_requests_per_task: int = 60
    max_html_bytes: int = 3_000_000
    min_request_interval: float = 0.8  # 同域名两次请求的最小间隔（秒）
    max_concurrency_per_host: int = 2
    use_system_proxy: bool = True  # 自动跟随系统代理（测试模式自动禁用）
    proxy_url: str = ""  # 可选自定义代理（如 http://127.0.0.1:7890）
    allow_fake_ip_proxy: bool = True  # 仅对公网域名兼容代理 TUN Fake-IP（198.18.0.0/15），绝不放行真实内网
    user_agent: str = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    )

    # 分析与修复
    auto_repair_rounds: int = 3
    max_sample_pages: int = 12
    max_pagination_pages: int = 5
    enable_explore: bool = True
    enable_auto_repair: bool = True
    enable_auto_test: bool = True

    # 浏览器渲染（Playwright）。未安装/未启用时自动降级。
    enable_browser: bool = True
    browser_timeout: float = 35.0
    # P3 高级浏览器能力：严格默认关闭，避免拖慢常规静态站点。
    enable_browser_sniffing: bool = False
    enable_browser_search_interaction: bool = False

    # 本地隔离测试模式：仅用于访问 fixtures 本地样例站，默认关闭。
    test_mode: bool = False
    allowed_test_hosts: list[str] = Field(default_factory=lambda: ["127.0.0.1:18080", "localhost:18080"])

    # 日志与界面
    log_level: str = "INFO"
    max_log_lines: int = 500
    theme: Literal["light", "dark"] = "light"
    ai: AIConfig = Field(default_factory=AIConfig)

    @field_validator("min_request_interval")
    @classmethod
    def _check_interval(cls, v: float) -> float:
        return max(0.0, min(10.0, v))

    @field_validator("max_retries")
    @classmethod
    def _check_retries(cls, v: int) -> int:
        return max(0, min(5, v))

    @field_validator("auto_repair_rounds")
    @classmethod
    def _check_repair(cls, v: int) -> int:
        return max(0, min(3, v))


_lock = threading.RLock()
_settings: Settings | None = None
_api_key_cache: str = ""


def _read_json(path: Path) -> dict:
    try:
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return {}


def load_settings() -> Settings:
    """加载设置；损坏的配置文件不会导致启动失败。"""
    global _settings, _api_key_cache
    with _lock:
        if _settings is not None:
            return _settings
        raw = _read_json(SETTINGS_PATH)
        secrets = _read_json(SECRETS_PATH)
        ai = raw.get("ai") if isinstance(raw.get("ai"), dict) else {}
        # API Key 只从 secrets 读取，忽略 settings.json 中的值
        ai["api_key"] = secrets.get("ai_api_key", "")
        _api_key_cache = ai["api_key"]
        raw["ai"] = ai
        # 环境变量覆盖（测试 / 演示 / CI 使用）
        if os.environ.get("LEGADO_TEST_MODE", "").strip() in ("1", "true", "yes"):
            raw["test_mode"] = True
        if os.environ.get("LEGADO_TEST_HOSTS"):
            raw["allowed_test_hosts"] = [
                h.strip() for h in os.environ["LEGADO_TEST_HOSTS"].split(",") if h.strip()
            ]
        if os.environ.get("LEGADO_PORT"):
            try:
                raw["port"] = int(os.environ["LEGADO_PORT"])
            except ValueError:
                pass
        try:
            _settings = Settings.model_validate(raw)
        except Exception:  # noqa: BLE001 - 配置损坏时回退到默认值
            _settings = Settings()
        return _settings


def save_settings(new_settings: Settings) -> Settings:
    """保存设置；API Key 写独立文件，且不会写入日志。

    返回值中的 api_key 会保留在内存里（前端只看到掩码），
    持久化时 settings.json 里始终不包含 api_key。
    """
    global _settings, _api_key_cache
    with _lock:
        key = (new_settings.ai.api_key or "").strip()
        _api_key_cache = key
        data = new_settings.model_dump()
        data["ai"].pop("api_key", None)
        SETTINGS_PATH.write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        if key:
            SECRETS_PATH.write_text(
                json.dumps({"ai_api_key": key}, ensure_ascii=False), encoding="utf-8"
            )
            try:  # 尽力收紧权限（Windows 上 chmod 语义有限）
                os.chmod(SECRETS_PATH, 0o600)
            except OSError:
                pass
        elif SECRETS_PATH.exists():
            SECRETS_PATH.unlink(missing_ok=True)
        _settings = new_settings
        return _settings


def reset_settings_cache() -> None:
    """测试辅助：丢弃内存中的设置，强制重新读取。"""
    global _settings
    with _lock:
        _settings = None


def get_settings() -> Settings:
    return load_settings()


def apply_ai_key(cfg: AIConfig) -> AIConfig:
    """从 secrets 注入 API Key（用于每次请求重新构造 AI 客户端）。"""
    cfg = cfg.model_copy()
    if not cfg.api_key:
        cfg.api_key = _read_json(SECRETS_PATH).get("ai_api_key", "")
    return cfg
