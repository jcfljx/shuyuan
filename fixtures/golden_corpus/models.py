"""P0 Golden Corpus 数据模型与标准化失败码定义。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from app.models.schemas import HarPage

# 标准化失败码（供 scorer 与未来 P1/P2 validator/repairer 共用）
FC_ANALYSIS_ERROR = "ANALYSIS_ERROR"
FC_VERIFICATION_FAILED = "VERIFICATION_FAILED"
FC_NAME_MISMATCH = "NAME_MISMATCH"
FC_NAME_MISMATCH_SITE_NAME = "NAME_MISMATCH_SITE_NAME"
FC_NAME_CONSTANT_ACROSS_BOOKS = "NAME_CONSTANT_ACROSS_BOOKS"
FC_AUTHOR_MISMATCH = "AUTHOR_MISMATCH"
FC_AUTHOR_MISSING = "AUTHOR_MISSING"
FC_COVER_MISMATCH = "COVER_MISMATCH"
FC_TOC_FIRST_MISMATCH = "TOC_FIRST_MISMATCH"
FC_TOC_LAST_MISMATCH = "TOC_LAST_MISMATCH"
FC_CONTENT_MISSING = "CONTENT_MISSING"
FC_CONTENT_TOO_SHORT = "CONTENT_TOO_SHORT"
FC_CONTENT_HAS_AD_NOISE = "CONTENT_HAS_AD_NOISE"
FC_CONTENT_HAS_HIDDEN_NOISE = "CONTENT_HAS_HIDDEN_NOISE"
FC_CONTENT_OVER_CLEANED = "CONTENT_OVER_CLEANED"
FC_NEXT_CONTENT_MISSING = "NEXT_CONTENT_MISSING"
FC_NEXT_CONTENT_MISFIRE = "NEXT_CONTENT_MISFIRE"
FC_SEARCH_UNEXPECTED_SUPPORTED = "SEARCH_UNEXPECTED_SUPPORTED"
FC_SEARCH_302_UNHANDLED = "SEARCH_302_UNHANDLED"
FC_SEARCH_MISSING = "SEARCH_MISSING"
FC_HAR_XHR_UNEXTRACTED = "HAR_XHR_UNEXTRACTED"


@dataclass
class MockRoute:
    """离线内存站点中的单条 HTTP 响应定义。"""

    body: str = ""
    status: int = 200
    content_type: str = "text/html; charset=utf-8"
    encoding: str = "utf-8"
    location: str = ""  # 若为 301/302 重定向，填写目标 URL


@dataclass
class GroundTruth:
    """结构化真值断言（用于精确衡量字段准确率与噪声泄漏）。"""

    name: str
    author: str
    toc_first: str
    toc_last: str
    content_contains: list[str] = field(default_factory=list)
    content_forbidden: list[str] = field(default_factory=list)
    hidden_forbidden: list[str] = field(default_factory=list)
    min_content_chars: int = 180
    cover_contains: str = ""
    forbidden_names: list[str] = field(default_factory=list)
    expect_search_supported: bool | None = None
    expect_next_content_url: bool = False
    second_page_content_contains: list[str] = field(default_factory=list)
    second_page_content_forbidden: list[str] = field(default_factory=list)


@dataclass
class GoldenSite:
    """单个黄金回归站型定义（全合成虚构文本，零联网）。"""

    site_id: str
    title: str
    entry_url: str
    target_phase: Literal["P0", "P1", "P2", "P3"]
    expected_verified: bool
    known_failure_codes: list[str]
    ground_truth: GroundTruth
    routes: dict[str, MockRoute] = field(default_factory=dict)
    har_pages: list[HarPage] = field(default_factory=list)
    mode: Literal["http", "har"] = "http"
    is_negative_control: bool = False
    enable_explore: bool = False
    notes: str = ""


@dataclass
class SiteScore:
    """单个站型的离线运行与评分结果。"""

    site_id: str
    target_phase: str
    mode: str
    is_negative_control: bool
    expected_verified: bool
    known_failure_codes: list[str]
    verified: bool
    passed: bool
    failure_codes: list[str]
    field_accuracy: dict[str, bool]
    noise_leak: bool
    requests: int
    elapsed_ms: int
    extracted: dict[str, Any] = field(default_factory=dict)
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "site_id": self.site_id,
            "target_phase": self.target_phase,
            "mode": self.mode,
            "is_negative_control": self.is_negative_control,
            "expected_verified": self.expected_verified,
            "known_failure_codes": list(self.known_failure_codes),
            "verified": self.verified,
            "passed": self.passed,
            "failure_codes": list(self.failure_codes),
            "field_accuracy": dict(self.field_accuracy),
            "noise_leak": self.noise_leak,
            "requests": self.requests,
            "elapsed_ms": self.elapsed_ms,
            "extracted": dict(self.extracted),
            "error": self.error,
        }


@dataclass
class BaselineReport:
    """全量站型聚合基线报告。"""

    schema_version: int
    site_count: int
    gate_pass_rate: float
    target_pass_rates: dict[str, float]
    known_fail_count: int
    regression_count: int
    noise_leak_rate: float
    avg_requests_http: float
    avg_requests_har: float
    field_accuracy_summary: dict[str, float]
    sites: list[SiteScore]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "site_count": self.site_count,
            "gate_pass_rate": round(self.gate_pass_rate, 4),
            "target_pass_rates": {k: round(v, 4) for k, v in self.target_pass_rates.items()},
            "known_fail_count": self.known_fail_count,
            "regression_count": self.regression_count,
            "noise_leak_rate": round(self.noise_leak_rate, 4),
            "avg_requests_http": round(self.avg_requests_http, 2),
            "avg_requests_har": round(self.avg_requests_har, 2),
            "field_accuracy_summary": {k: round(v, 4) for k, v in self.field_accuracy_summary.items()},
            "sites": [s.to_dict() for s in self.sites],
        }
