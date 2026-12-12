"""生成、持久化和导出共用的本地验证标准，不代表真实 APP 实测。"""

from __future__ import annotations

import re
from typing import Any

CRITICAL_CHECK_GROUPS = (
    {"detail_name", "source_detail"},
    {"toc_list", "source_toc"},
    {"content_text", "source_content"},
)


def critical_checks_passed(report: Any) -> bool:
    if hasattr(report, "model_dump"):
        report = report.model_dump()
    if not isinstance(report, dict) or not isinstance(report.get("checks"), list):
        return False
    checks = [c for c in report["checks"] if isinstance(c, dict)]
    return all(
        bool(matches := [c for c in checks if c.get("name") in names])
        and all(c.get("status") == "passed" for c in matches)
        for names in CRITICAL_CHECK_GROUPS
    )


def source_uses_js(source: dict) -> bool:
    for key, value in source.items():
        if isinstance(value, dict):
            if source_uses_js(value):
                return True
        elif isinstance(value, str) and value.strip():
            if key in {"preUpdateJs", "webJs", "loginCheckJs", "jsLib"}:
                return True
            if re.search(r"@js:|<js>|^\s*javascript:", value, re.I):
                return True
    return False


def is_source_verified(source: dict, report: Any) -> bool:
    if hasattr(report, "model_dump"):
        report = report.model_dump()
    return bool(
        isinstance(report, dict)
        and report.get("overall") in {"passed", "partial"}
        and critical_checks_passed(report)
        and not source_uses_js(source)
    )
