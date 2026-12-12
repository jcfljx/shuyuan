"""pytest 全局配置：启动本地测试站、准备隔离数据目录、提供 API 客户端。"""

from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(ROOT))

# 必须在导入 app 之前设置
TEST_DATA = ROOT / ".test-data"
TEST_DATA.mkdir(exist_ok=True)
os.environ["LEGADO_DATA_DIR"] = str(TEST_DATA)
os.environ["LEGADO_TEST_MODE"] = "1"
os.environ["LEGADO_TEST_HOSTS"] = "127.0.0.1:18080"
os.environ.setdefault("PYTHONIOENCODING", "utf-8")

import pytest  # noqa: E402

from fixtures.server import make_server  # noqa: E402


@pytest.fixture(scope="session")
def fixture_server():
    try:
        server = make_server(18080)
    except OSError:
        # 端口已被占用：由外部测试站提供，直接复用
        yield None
        return
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    time.sleep(0.3)
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture(scope="session")
def base_url(fixture_server) -> str:
    return "http://127.0.0.1:18080"


@pytest.fixture(scope="session")
def settings():
    from app.core.config import get_settings, load_settings

    load_settings()
    return get_settings()


@pytest.fixture(scope="session")
def client(fixture_server):
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as test_client:
        yield test_client
