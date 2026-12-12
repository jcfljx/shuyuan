import type {
  FixtureInfo,
  HarPage,
  HealthResponse,
  ImportResult,
  PageSnapshot,
  RuleTestResult,
  SettingsView,
  SourceDetail,
  SourceSummary,
  SourceTestResult,
  SystemInfo,
  TaskState,
  VersionInfo,
} from '@/types'

const BASE = '/api'

export class ApiError extends Error {
  status: number
  detail: unknown

  constructor(message: string, status: number, detail?: unknown) {
    super(message)
    this.status = status
    this.detail = detail
  }
}

async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const headers: Record<string, string> = {
    ...(options.body ? { 'Content-Type': 'application/json' } : {}),
    ...(options.headers as Record<string, string> | undefined),
  }
  const response = await fetch(`${BASE}${path}`, { ...options, headers })
  if (!response.ok) {
    let detail: unknown = null
    let message = `请求失败（HTTP ${response.status}）`
    try {
      detail = await response.json()
      const d = detail as { detail?: unknown }
      if (typeof d.detail === 'string') message = d.detail
      else if (d.detail && typeof (d.detail as { message?: string }).message === 'string')
        message = (d.detail as { message: string }).message
      else if (Array.isArray(d.detail)) message = '参数校验失败'
    } catch {
      /* ignore */
    }
    throw new ApiError(message, response.status, detail)
  }
  if (response.status === 204) return {} as T
  return (await response.json()) as T
}

function jsonBody(data: unknown): RequestInit {
  return { method: 'POST', body: JSON.stringify(data) }
}

export const api = {
  // 系统
  health: () => request<HealthResponse>('/system/health'),
  info: () => request<SystemInfo>('/system/info'),
  fixtures: () => request<FixtureInfo[]>('/system/fixtures'),

  // 生成
  generate: (payload: {
    url: string
    options: Record<string, unknown>
    assist?: { site_url: string; page_type: string; html: string; encoding: string }
    har_pages?: HarPage[]
    har_only?: boolean
  }) => request<{ task_id: string; status: string }>('/generate', jsonBody(payload)),
  getTask: (taskId: string) => request<TaskState>(`/tasks/${taskId}`),
  cancelTask: (taskId: string) =>
    request<{ cancelled: boolean }>(`/tasks/${taskId}/cancel`, { method: 'POST' }),
  recentTasks: () =>
    request<
      {
        id: string
        url: string
        status: string
        stage: string
        progress: number
        message: string
        created_at: string
        has_result: boolean
      }[]
    >('/tasks'),

  // 书源
  listSources: () => request<SourceSummary[]>('/sources'),
  getSource: (id: number) => request<SourceDetail>(`/sources/${id}`),
  updateSource: (id: number, bookSource: Record<string, unknown>, note = '手动编辑') =>
    request<{ updated: boolean }>(`/sources/${id}`, {
      method: 'PUT',
      body: JSON.stringify({ book_source: bookSource, note }),
    }),
  deleteSource: (id: number) => request<{ deleted: boolean }>(`/sources/${id}`, { method: 'DELETE' }),
  importSources: (payload: unknown) =>
    request<ImportResult>('/sources/import', jsonBody({ payload })),
  testSource: (id: number, testMode = false, keyword = '') =>
    request<SourceTestResult>(
      `/sources/${id}/test?test_mode=${testMode}&keyword=${encodeURIComponent(keyword)}`,
      { method: 'POST' },
    ),
  repairSource: (id: number, testMode = false, keyword = '') =>
    request<Record<string, unknown>>(
      `/sources/${id}/repair?test_mode=${testMode}&keyword=${encodeURIComponent(keyword)}`,
      { method: 'POST' },
    ),
  batchTest: (ids: number[], testMode = false) =>
    request<
      { source_id: number; name?: string; overall?: string; report?: unknown; error?: string }[]
    >(`/sources/test-batch?test_mode=${testMode}`, jsonBody(ids)),
  versions: (id: number) => request<VersionInfo[]>(`/sources/${id}/versions`),
  restoreVersion: (id: number, version: number) =>
    request<{ restored: boolean }>(`/sources/${id}/versions/${version}/restore`, { method: 'POST' }),

  // 设置
  getSettings: () => request<SettingsView>('/settings'),
  updateSettings: (payload: Record<string, unknown>) =>
    request<SettingsView>('/settings', { method: 'PUT', body: JSON.stringify(payload) }),
  testAI: () =>
    request<{ ok: boolean; provider: string; message: string; latency_ms: number; model: string }>(
      '/settings/ai/test',
      { method: 'POST' },
    ),

  // 调试
  debugPage: (url: string, testMode = false) =>
    request<PageSnapshot>('/debug/page', jsonBody({ url, test_mode: testMode })),
  debugRule: (payload: {
    rule: string
    url?: string
    html?: string
    base_url?: string
    test_mode?: boolean
  }) => request<RuleTestResult>('/debug/rule', jsonBody(payload)),

  // 用户辅助：从 HAR 中提取 HTML 页面
  extractHar: (har: unknown, preferUrl = '') =>
    request<{ pages: HarPage[]; notes: string[] }>(
      '/assist/har',
      jsonBody({ har, prefer_url: preferUrl, max_pages: 50 }),
    ),
}

export async function downloadExport(ids: number[], allowUnverified: boolean): Promise<void> {
  const response = await fetch(`${BASE}/sources/export`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ids, allow_unverified: allowUnverified }),
  })
  if (!response.ok) {
    let message = '导出失败'
    try {
      const data = (await response.json()) as { detail?: string }
      if (data.detail) message = data.detail
    } catch {
      /* ignore */
    }
    throw new ApiError(message, response.status)
  }
  const blob = await response.blob()
  const disposition = response.headers.get('content-disposition') || ''
  const match = /filename\*=UTF-8''([^;]+)/.exec(disposition)
  const filename = match ? decodeURIComponent(match[1]) : 'legado_book_source.json'
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = filename
  document.body.appendChild(anchor)
  anchor.click()
  anchor.remove()
  URL.revokeObjectURL(url)
}

export async function downloadSource(id: number, allowUnverified: boolean): Promise<void> {
  const response = await fetch(
    `${BASE}/sources/${id}/export?allow_unverified=${allowUnverified}`,
  )
  if (!response.ok) {
    let message = '导出失败'
    try {
      const data = (await response.json()) as { detail?: string }
      if (data.detail) message = data.detail
    } catch {
      /* ignore */
    }
    throw new ApiError(message, response.status)
  }
  const blob = await response.blob()
  const disposition = response.headers.get('content-disposition') || ''
  const match = /filename\*=UTF-8''([^;]+)/.exec(disposition)
  const filename = match ? decodeURIComponent(match[1]) : 'legado_book_source.json'
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = filename
  document.body.appendChild(anchor)
  anchor.click()
  anchor.remove()
  URL.revokeObjectURL(url)
}
