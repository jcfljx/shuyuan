export type CheckStatus = 'passed' | 'partial' | 'failed' | 'untested' | 'not_applicable'
export type TaskStatus = 'pending' | 'running' | 'succeeded' | 'partial' | 'failed' | 'cancelled'

export interface LogLine {
  time: string
  level: 'debug' | 'info' | 'warning' | 'error' | 'success'
  message: string
  stage: string
}

export interface CheckResult {
  name: string
  label: string
  status: CheckStatus
  message: string
  details: Record<string, unknown>
  elapsed_ms: number
}

export interface TestReport {
  overall: CheckStatus
  checks: CheckResult[]
  tested_at: string
  legado_version: string
  local_parse_verified: boolean
  legado_compat_verified: boolean
  app_import_tested: boolean
  notes: string[]
}

export interface RuleCandidate {
  field: string
  rule: string
  kind: string
  score: number
  match_count: number
  sample_values: string[]
  reasons: string[]
  source: string
}

export interface FieldRule {
  field: string
  rule: string
  confidence: number
  verified_pages: number
  total_pages: number
  candidates: RuleCandidate[]
  note: string
}

export interface SearchAnalysis {
  supported: boolean
  method: string
  action: string
  keyword_field: string
  hidden_fields: Record<string, string>
  search_url_template: string
  body_template: string
  page_param: string
  result_url: string
  result_count: number
  evidence: string[]
  error: string
}

export interface DetailAnalysis {
  url: string
  name: string
  author: string
  intro: string
  cover_url: string
  kind: string
  serial_status: string
  last_chapter: string
  word_count: string
  toc_url: string
  fields: FieldRule[]
}

export interface ChapterSample {
  title: string
  url: string
  is_volume?: boolean
}

export interface TocAnalysis {
  url: string
  chapter_count: number
  volume_count?: number
  first_chapters: ChapterSample[]
  last_chapters: ChapterSample[]
  paginated: boolean
  merged_pages?: number
  pagination_complete?: boolean
  order_mode?: string
  is_volume_rule?: string
  next_page_url: string
  fields: FieldRule[]
  notes: string[]
}

export interface ContentAnalysis {
  validated?: boolean
  notes?: string[]
  url: string
  title: string
  char_count: number
  paragraph_count: number
  preview: string
  cleaned_preview: string
  removed_blocks: string[]
  next_page_url: string
  paginated: boolean
  fields: FieldRule[]
  noise_rules: string[]
}

export interface ExploreKind {
  name: string
  url: string
}

export interface ExploreAnalysis {
  supported: boolean
  kinds: ExploreKind[]
  rules: FieldRule[]
  notes: string[]
}

export interface PageTypeGuess {
  url: string
  page_type: string
  confidence: number
  reasons: string[]
}

export interface StructureEdge {
  from_url: string
  to_url: string
  relation: string
}

export interface SamplePage {
  url: string
  page_type: string
  status: number
  encoding: string
  title: string
  size: number
  used_browser: boolean
  roles?: string[]
}

export interface SiteAnalysis {
  site_name: string
  root_url: string
  homepage_url: string
  reachable: boolean
  http_status: number
  encoding: string
  page_type: string
  search: SearchAnalysis
  detail: DetailAnalysis
  toc: TocAnalysis
  content: ContentAnalysis
  explore: ExploreAnalysis
  structure: StructureEdge[]
  samples: SamplePage[]
  notes: string[]
}

export interface BookSourceDraft {
  book_source: Record<string, unknown>
  verified: boolean
  warnings: string[]
  confidence: number
  source_type: string
}

export interface RepairAction {
  round: number
  field: string
  old_rule: string
  new_rule: string
  reason: string
  success: boolean
}

export interface GenerationResult {
  task_id: string
  source_id: number
  site: SiteAnalysis
  draft: BookSourceDraft
  report: TestReport
  repairs: RepairAction[]
  requests_made: number
  elapsed_ms: number
  limitations: string[]
}

export interface TaskState {
  id: string
  status: TaskStatus
  stage: string
  progress: number
  message: string
  created_at: string
  updated_at: string
  url: string
  logs: LogLine[]
  result: GenerationResult | null
  error: string
}

export interface SourceSummary {
  id: number
  name: string
  url: string
  group: string
  status: string
  verified: boolean
  created_at: string
  updated_at: string
  last_test_at: string
  source_type: string
  book_source_type: number
}

export interface SourceDetail extends SourceSummary {
  book_source: Record<string, unknown>
  report: TestReport | null
  warnings: string[]
}

export interface SettingsData {
  request_timeout: number
  max_retries: number
  max_requests_per_task: number
  min_request_interval: number
  max_concurrency_per_host: number
  auto_repair_rounds: number
  enable_explore: boolean
  enable_auto_repair: boolean
  enable_auto_test: boolean
  enable_browser: boolean
  browser_timeout: number
  test_mode: boolean
  allowed_test_hosts: string[]
  log_level: string
  theme: 'light' | 'dark'
  ai: {
    provider: string
    base_url: string
    model: string
    timeout: number
    max_tokens: number
    temperature: number
  }
}

export interface SettingsView {
  settings: SettingsData
  api_key_masked: string
  ai_available: boolean
}

export interface ImportResult {
  imported: number
  skipped: number
  errors: string[]
  sources: SourceSummary[]
}

export interface SourceTestResult {
  source_id: number
  report: TestReport
  verified: boolean
  explain: { module: string; reason: string; suggestion: string }[]
  repaired: boolean
}

export interface VersionInfo {
  id: number
  source_id: number
  version: number
  created_at: string
  note: string
  book_source: Record<string, unknown>
}

export interface PageSnapshot {
  url: string
  final_url: string
  status: number
  encoding: string
  title: string
  html: string
  text_preview: string
  page_type: string
  truncated: boolean
  error: string
}

export interface RuleTestResult {
  ok: boolean
  values: string[]
  error: string
  elapsed_ms: number
}

export interface HealthResponse {
  status: string
  version: string
  legado_target: string
  ai_provider: string
  test_mode: boolean
  uptime_s: number
}

export interface SystemInfo {
  app: string
  version: string
  python: string
  platform: string
  data_dir: string
  frontend_built: boolean
  legado_target: string
  test_mode: boolean
  allowed_test_hosts: string[]
  browser_available: boolean
}

export interface FixtureInfo {
  name: string
  url: string
  page_type: string
  description: string
}

export interface HarPage {
  url: string
  final_url: string
  status: number
  mime_type: string
  method: string
  request_body: string
  is_json: boolean
  html: string
  truncated: boolean
}
