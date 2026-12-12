"""Offline-ish wheel installer (fallback when pip cannot reach a usable index).

This is a maintenance utility for environments where pip's proxy/temp handling
is broken. Normal users should just use `pip install -r backend/requirements.txt`.

It downloads pinned wheels from a Chinese PyPI mirror with urllib (no pip),
then unpacks them into a target site-packages directory.

Usage:
    python scripts/offline_install.py --target backend/.venv/Lib/site-packages
"""

from __future__ import annotations

import argparse
import io
import os
import re
import shutil
import ssl
import sys
import time
import urllib.parse
import urllib.request
import zipfile
from html.parser import HTMLParser
from pathlib import Path

INDEX = os.environ.get(
    "WHEEL_INDEX", "https://repo.huaweicloud.com/repository/pypi/simple/"
)
CTX = ssl._create_unverified_context()

# name==version; dependencies are listed explicitly to avoid a resolver.
PACKAGES = [
    "fastapi==0.115.6",
    "starlette==0.41.3",
    "pydantic==2.10.4",
    "pydantic-core==2.27.2",
    "annotated-types==0.7.0",
    "typing-extensions==4.12.2",
    "anyio==4.8.0",
    "sniffio==1.3.1",
    "idna==3.10",
    "click==8.1.8",
    "h11==0.14.0",
    "httpx==0.28.1",
    "httpcore==1.0.7",
    "certifi==2024.12.14",
    "beautifulsoup4==4.12.3",
    "soupsieve==2.6",
    "lxml==5.3.0",
    "pytest==8.3.4",
    "iniconfig==2.0.0",
    "packaging==24.2",
    "pluggy==1.5.0",
    "colorama==0.4.6",
    "pytest-asyncio==0.25.0",
    "python-multipart==0.0.20",
    "charset-normalizer==3.4.0",
    "exceptiongroup==1.2.2",
    "tomli==2.0.2",
    "uvicorn==0.34.0",
]


class IndexParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.links: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:  # noqa: ANN001
        if tag == "a":
            href = dict(attrs).get("href")
            if href:
                self.links.append(href)


def fetch(url: str, attempts: int = 4) -> bytes:
    last: Exception | None = None
    for attempt in range(attempts):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "offline-install"})
            with urllib.request.urlopen(request, timeout=90, context=CTX) as response:
                data = response.read()
                expected = response.headers.get("Content-Length")
                if expected and expected.isdigit() and len(data) != int(expected):
                    raise IOError(f"incomplete read: {len(data)}/{expected}")
                return data
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(0.8 * (attempt + 1))
    raise RuntimeError(f"download failed: {url}: {last}")


def version_key(version: str):
    return [int(p) if p.isdigit() else 0 for p in re.split(r"[.\-]", version)]


def parse_wheel(filename: str):
    stem = filename[:-4]
    parts = stem.split("-")
    if len(parts) < 5:
        return None
    py, abi, plat = parts[-3], parts[-2], parts[-1]
    build = parts[-4] if len(parts) >= 6 and parts[-4][:1].isdigit() else None
    head = parts[:-4] if build else parts[:-3]
    if len(head) < 2:
        return None
    return {"name": head[0], "ver": head[1], "py": py, "abi": abi, "plat": plat}


def compatible(info: dict, py_minor: int) -> bool:
    pys = info["py"].split(".")
    exact = f"cp3{py_minor}"
    if not any(p in ("py3", "py2.py3", exact) for p in pys):
        return False
    if "any" not in info["plat"].split(".") and "win_amd64" not in info["plat"].split("."):
        return False
    if "any" not in info["plat"].split(".") and "none" not in info["abi"].split("."):
        if exact not in info["abi"].split("."):
            return False
    return True


def norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def install(spec: str, target: Path, py_minor: int) -> None:
    name, version = spec.split("==", 1)
    normalized = name.replace("-", "_")
    package_dir = target / normalized
    if package_dir.exists():
        print(f"skip {name}=={version} (already present)")
        return
    html = fetch(INDEX + name + "/").decode("utf-8", "replace")
    parser = IndexParser()
    parser.feed(html)
    candidates = []
    for href in parser.links:
        filename = href.split("#")[0].split("/")[-1]
        info = parse_wheel(filename)
        if not info or info["ver"] != version or norm(info["name"]) != norm(name):
            continue
        if compatible(info, py_minor):
            candidates.append((info, href))
    if not candidates:
        raise RuntimeError(f"no compatible wheel for {spec}")
    info, href = candidates[-1]
    url = urllib.parse.urljoin(INDEX + name + "/", href)
    data = fetch(url)
    # 清理旧版本/错误 ABI 的残留文件
    for child in target.iterdir():
        if child.name == normalized or child.name.startswith(normalized + "-"):
            if child.is_dir():
                shutil.rmtree(child, ignore_errors=True)
            else:
                child.unlink(missing_ok=True)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        archive.extractall(target)
    print(f"installed {name}=={version} ({href.split('/')[-1]})")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--target", required=True)
    parser.add_argument("--python-minor", type=int, default=sys.version_info.minor)
    parser.add_argument("packages", nargs="*", help="additional name==version specs")
    args = parser.parse_args()
    target = Path(args.target).resolve()
    target.mkdir(parents=True, exist_ok=True)
    specs = list(PACKAGES) + list(args.packages)
    for spec in specs:
        try:
            install(spec, target, args.python_minor)
        except Exception as exc:  # noqa: BLE001
            print(f"[error] {spec}: {exc}", file=sys.stderr)
            return 1
    print("done ->", target)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
