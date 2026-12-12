"""API 与内部流程共用的 Pydantic 数据模型。

这些模型同时承担：
1. 前后端接口契约；
2. AI 结构化输出的校验（AI 只允许返回这里定义的结构）；
3. 测试报告 / 分析结果的序列化。
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

PageType = Literal[
    "homepage",
    "category",
    "search",
    "book_detail",
    "toc",
    "chapter",
    "ranking",
    "unknown",
]

CheckStatus = Literal["passed", "partial", "failed", "untested", "not_applicable"]
TaskStatus = Literal["pending", "running", "succeeded", "partial", "failed", "cancelled"]


# --------------------------------------------------------------------------
# 规则候选
# --------------------------------------------------------------------------
class RuleCandidate(BaseModel):
    """单个候选解析规则。"""

    field: str
    rule: str
    kind: Literal["css", "xpath", "jsonpath", "regex", "js"] = "css"
    score: float = 0.0
    match_count: int = 0
    sample_values: list[str] = Field(default_factory=list)
    reasons: list[str] = Field(default_factory=list)
    source: Literal["deterministic", "ai", "manual"] = "deterministic"


class FieldRule(BaseModel):
    """一个字段最终选用的规则及候选集合。"""

    field: str
    rule: str = ""
    confidence: float = 0.0
    verified_pages: int = 0
    total_pages: int = 0
    candidates: list[RuleCandidate] = Field(default_factory=list)
    note: str = ""


# --------------------------------------------------------------------------
# 网站分析
# --------------------------------------------------------------------------
class SearchAnalysis(BaseModel):
    supported: bool = False
    method: Literal["GET", "POST"] = "GET"
    action: str = ""
    keyword_field: str = ""
    hidden_fields: dict[str, str] = Field(default_factory=dict)
    search_url_template: str = ""
    body_template: str = ""
    page_param: str = ""
    result_url: str = ""
    result_count: int = 0
    evidence: list[str] = Field(default_factory=list)
    error: str = ""


class DetailAnalysis(BaseModel):
    url: str = ""
    name: str = ""
    author: str = ""
    intro: str = ""
    cover_url: str = ""
    kind: str = ""
    serial_status: str = ""
    last_chapter: str = ""
    word_count: str = ""
    toc_url: str = ""
    fields: list[FieldRule] = Field(default_factory=list)


class ChapterSample(BaseModel):
    title: str
    url: str
    is_volume: bool = False


class TocAnalysis(BaseModel):
    url: str = ""
    chapter_count: int = 0
    volume_count: int = 0
    first_chapters: list[ChapterSample] = Field(default_factory=list)
    last_chapters: list[ChapterSample] = Field(default_factory=list)
    paginated: bool = False
    merged_pages: int = 1
    pagination_complete: bool = True
    order_mode: str = "normal"
    is_volume_rule: str = ""
    next_page_url: str = ""
    fields: list[FieldRule] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class ContentAnalysis(BaseModel):
    validated: bool = False
    notes: list[str] = Field(default_factory=list)
    url: str = ""
    title: str = ""
    char_count: int = 0
    paragraph_count: int = 0
    preview: str = ""
    cleaned_preview: str = ""
    removed_blocks: list[str] = Field(default_factory=list)
    next_page_url: str = ""
    paginated: bool = False
    fields: list[FieldRule] = Field(default_factory=list)
    noise_rules: list[str] = Field(default_factory=list)
    uses_js: bool = False


class ExploreKind(BaseModel):
    name: str
    url: str


class ExploreAnalysis(BaseModel):
    supported: bool = False
    kinds: list[ExploreKind] = Field(default_factory=list)
    rules: list[FieldRule] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class PageTypeGuess(BaseModel):
    url: str = ""
    page_type: PageType = "unknown"
    confidence: float = 0.0
    reasons: list[str] = Field(default_factory=list)


class StructureEdge(BaseModel):
    from_url: str
    to_url: str
    relation: Literal["homepage", "search", "detail", "toc", "chapter", "category", "unknown"] = "unknown"


class SamplePage(BaseModel):
    url: str
    page_type: PageType = "unknown"
    status: int = 0
    encoding: str = ""
    title: str = ""
    size: int = 0
    used_browser: bool = False
    roles: list[PageType] = Field(default_factory=list)


class SiteAnalysis(BaseModel):
    site_name: str = ""
    root_url: str = ""
    homepage_url: str = ""
    reachable: bool = False
    http_status: int = 0
    encoding: str = ""
    page_type: PageType = "unknown"
    search: SearchAnalysis = Field(default_factory=SearchAnalysis)
    detail: DetailAnalysis = Field(default_factory=DetailAnalysis)
    toc: TocAnalysis = Field(default_factory=TocAnalysis)
    content: ContentAnalysis = Field(default_factory=ContentAnalysis)
    explore: ExploreAnalysis = Field(default_factory=ExploreAnalysis)
    structure: list[StructureEdge] = Field(default_factory=list)
    samples: list[SamplePage] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


# --------------------------------------------------------------------------
# 测试报告
# --------------------------------------------------------------------------
class CheckResult(BaseModel):
    name: str
    label: str
    status: CheckStatus = "untested"
    message: str = ""
    details: dict[str, Any] = Field(default_factory=dict)
    elapsed_ms: int = 0


class TestReport(BaseModel):
    overall: CheckStatus = "untested"
    checks: list[CheckResult] = Field(default_factory=list)
    tested_at: str = ""
    legado_version: str = "3.25"
    local_parse_verified: bool = False
    legado_compat_verified: bool = False
    app_import_tested: bool = False
    notes: list[str] = Field(default_factory=list)

    def add(self, check: CheckResult) -> None:
        self.checks.append(check)


class BookSourceDraft(BaseModel):
    """书源草稿：同时保留结构化字段与最终 JSON。"""

    book_source: dict[str, Any] = Field(default_factory=dict)
    verified: bool = False
    warnings: list[str] = Field(default_factory=list)
    confidence: float = 0.0
    source_type: str = "generated"


class RepairAction(BaseModel):
    round: int
    field: str
    old_rule: str
    new_rule: str
    reason: str
    success: bool


# --------------------------------------------------------------------------
# 任务
# --------------------------------------------------------------------------
class LogLine(BaseModel):
    time: str
    level: Literal["debug", "info", "warning", "error", "success"] = "info"
    message: str
    stage: str = ""


class TaskEvent(BaseModel):
    task_id: str
    type: Literal["log", "progress", "stage", "result", "error", "done"] = "log"
    stage: str = ""
    progress: float = 0.0
    message: str = ""
    level: str = "info"
    data: dict[str, Any] | None = None


class GenerationResult(BaseModel):
    task_id: str = ""
    source_id: int = 0
    site: SiteAnalysis = Field(default_factory=SiteAnalysis)
    draft: BookSourceDraft = Field(default_factory=BookSourceDraft)
    report: TestReport = Field(default_factory=TestReport)
    repairs: list[RepairAction] = Field(default_factory=list)
    requests_made: int = 0
    elapsed_ms: int = 0
    limitations: list[str] = Field(default_factory=list)


class TaskState(BaseModel):
    id: str
    status: TaskStatus = "pending"
    stage: str = "queued"
    progress: float = 0.0
    message: str = "任务已创建"
    created_at: str = ""
    updated_at: str = ""
    url: str = ""
    logs: list[LogLine] = Field(default_factory=list)
    result: GenerationResult | None = None
    error: str = ""


# --------------------------------------------------------------------------
# 请求 / 设置
# --------------------------------------------------------------------------
class GenerateOptions(BaseModel):
    use_ai: bool = False
    use_browser: bool = True
    auto_test: bool = True
    auto_repair: bool = True
    enable_explore: bool = True
    test_keyword: str = ""
    legado_version: str = "3.25"
    test_mode: bool = False
    detail_sample_url: str = Field(default="", max_length=2048)
    toc_sample_url: str = Field(default="", max_length=2048)
    content_sample_url: str = Field(default="", max_length=2048)


class GenerateRequest(BaseModel):
    url: str
    options: GenerateOptions = Field(default_factory=GenerateOptions)
    assist: AssistRequest | None = None
    # HAR 抓包模式：用浏览器捕获的响应代替真实网络请求
    har_pages: list[HarPage] = Field(default_factory=list)
    har_only: bool = False


class AssistRequest(BaseModel):
    """用户辅助模式：直接提交 HTML 源码或已保存页面。"""

    site_url: str = ""
    page_type: PageType = "unknown"
    html: str = ""
    encoding: str = "utf-8"

    @field_validator("html")
    @classmethod
    def _limit_html(cls, value: str) -> str:
        if len(value) > 2_000_000:
            raise ValueError("辅助 HTML 超过 2MB 限制")
        return value


class HarExtractRequest(BaseModel):
    har: dict[str, Any]
    prefer_url: str = ""
    max_pages: int = 50


class HarPage(BaseModel):
    url: str
    final_url: str = ""
    status: int = 0
    mime_type: str = "text/html"
    method: str = "GET"
    request_body: str = ""
    is_json: bool = False
    html: str = ""
    truncated: bool = False


class HarExtractResponse(BaseModel):
    pages: list[HarPage] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class RuleTestRequest(BaseModel):
    url: str = ""
    html: str = ""
    rule: str
    field: str = ""
    test_mode: bool = False


class RuleTestResponse(BaseModel):
    ok: bool
    values: list[str] = Field(default_factory=list)
    error: str = ""
    elapsed_ms: int = 0


class SourceSummary(BaseModel):
    id: int
    name: str
    url: str
    group: str = ""
    status: str = "draft"
    verified: bool = False
    created_at: str = ""
    updated_at: str = ""
    last_test_at: str = ""
    source_type: str = "generated"
    book_source_type: int = 0


class SourceDetail(SourceSummary):
    book_source: dict[str, Any] = Field(default_factory=dict)
    report: TestReport | None = None
    warnings: list[str] = Field(default_factory=list)


class ImportRequest(BaseModel):
    payload: Any  # 单个对象 / 数组 / 字符串均可
    test_mode: bool = False


class ImportResult(BaseModel):
    imported: int = 0
    skipped: int = 0
    errors: list[str] = Field(default_factory=list)
    sources: list[SourceSummary] = Field(default_factory=list)


class ExportRequest(BaseModel):
    ids: list[int] = Field(default_factory=list)
    allow_unverified: bool = False


class SettingsUpdate(BaseModel):
    request_timeout: float | None = None
    max_retries: int | None = None
    max_requests_per_task: int | None = None
    min_request_interval: float | None = None
    max_concurrency_per_host: int | None = None
    auto_repair_rounds: int | None = None
    enable_explore: bool | None = None
    enable_auto_repair: bool | None = None
    enable_auto_test: bool | None = None
    enable_browser: bool | None = None
    browser_timeout: float | None = None
    test_mode: bool | None = None
    allowed_test_hosts: list[str] | None = None
    log_level: str | None = None
    theme: Literal["light", "dark"] | None = None
    ai: AIConfigUpdate | None = None


class AIConfigUpdate(BaseModel):
    provider: Literal["none", "openai", "openai_compatible", "deepseek", "ollama"] | None = None
    base_url: str | None = None
    model: str | None = None
    api_key: str | None = None
    timeout: float | None = None
    max_tokens: int | None = None
    temperature: float | None = None


class AITestResponse(BaseModel):
    ok: bool
    provider: str
    message: str
    latency_ms: int = 0
    model: str = ""


class SettingsView(BaseModel):
    settings: dict[str, Any]
    api_key_masked: str = ""
    ai_available: bool = False


class AiPageAnalysis(BaseModel):
    """AI 对页面的结构化分析结果（经过 Pydantic 校验后才允许使用）。"""

    page_type: PageType = "unknown"
    confidence: float = 0.0
    fields: list[RuleCandidate] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class ImportedFixture(BaseModel):
    name: str
    url: str
    page_type: PageType
    description: str = ""


class HealthResponse(BaseModel):
    status: str
    version: str
    legado_target: str
    ai_provider: str
    test_mode: bool
    uptime_s: float = 0.0


class ExplainFailure(BaseModel):
    module: str
    reason: str
    suggestion: str = ""


class SourceTestResult(BaseModel):
    source_id: int
    report: TestReport
    verified: bool = False
    explain: list[ExplainFailure] = Field(default_factory=list)
    repaired: bool = False


class VersionInfo(BaseModel):
    id: int
    source_id: int
    version: int
    created_at: str
    note: str = ""
    book_source: dict[str, Any] = Field(default_factory=dict)


class PageSnapshot(BaseModel):
    url: str
    final_url: str = ""
    status: int = 0
    encoding: str = ""
    title: str = ""
    html: str = ""
    text_preview: str = ""
    page_type: PageType = "unknown"
    truncated: bool = False
    error: str = ""


class DebugRunRequest(BaseModel):
    rule: str
    url: str = ""
    html: str = ""
    base_url: str = ""
    test_mode: bool = False

    @field_validator("rule")
    @classmethod
    def _rule_not_empty(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("规则不能为空")
        return v


class DebugPageRequest(BaseModel):
    url: str
    test_mode: bool = False
    max_chars: int = 300_000


class SourceUpdateRequest(BaseModel):
    book_source: dict[str, Any]
    note: str = "手动编辑"
