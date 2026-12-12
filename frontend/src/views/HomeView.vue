<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api, downloadSource } from '@/api/client'
import LogPanel from '@/components/LogPanel.vue'
import StatusTag from '@/components/StatusTag.vue'
import { useAppStore } from '@/stores/app'
import { useTaskStore } from '@/stores/task'
import type { HarPage } from '@/types'

const router = useRouter()
const appStore = useAppStore()
const taskStore = useTaskStore()

const url = ref('')
const assistMode = ref(false)
const assistHtml = ref('')
const assistSiteUrl = ref('')
const htmlFileInput = ref<HTMLInputElement | null>(null)
const harFileInput = ref<HTMLInputElement | null>(null)
const harLoading = ref(false)
const harMode = ref(false)
const harOnly = ref(false)
const harPages = ref<HarPage[]>([])
const harFileName = ref('')
const advanced = ref(false)
const errorMessage = ref('')

const options = reactive({
  use_ai: false,
  use_browser: true,
  auto_test: true,
  auto_repair: true,
  enable_explore: true,
  test_keyword: '',
  legado_version: '3.25',
  test_mode: false,
  detail_sample_url: '',
  toc_sample_url: '',
  content_sample_url: '',
})

const stages = [
  { key: 'fetch', label: '访问网站' },
  { key: 'search', label: '搜索接口' },
  { key: 'detail', label: '小说详情' },
  { key: 'toc', label: '章节目录' },
  { key: 'content', label: '正文分页' },
  { key: 'rules', label: '生成规则' },
  { key: 'test', label: '自动测试' },
  { key: 'repair', label: '自动修复' },
  { key: 'save', label: '保存书源' },
]

const result = computed(() => taskStore.result)
const report = computed(() => result.value?.report || null)
const draft = computed(() => result.value?.draft || null)
const source = computed(() => (draft.value?.book_source || {}) as Record<string, unknown>)
const running = computed(() => taskStore.active || taskStore.starting)
const pendingChecks = computed(() => {
  const pending = (report.value?.checks || [])
    .filter(check => ['failed', 'partial', 'untested'].includes(check.status))
    .map(check => `${check.label}：${check.message}`)
  if (result.value && !result.value.site.search.supported) pending.unshift(`搜索功能：${result.value.site.search.error || '未生成搜索规则'}`)
  return pending
})

const stageState = computed(() => {
  const current = taskStore.task?.stage || ''
  const order = stages.findIndex((s) => s.key === current)
  return (key: string) => {
    const index = stages.findIndex((s) => s.key === key)
    if (!taskStore.task) return ''
    if (taskStore.task.status === 'succeeded' || taskStore.task.status === 'partial') return 'done'
    if (index < order) return 'done'
    if (index === order) return 'active'
    return ''
  }
})

function fillFixture() {
  url.value = 'http://127.0.0.1:18080/'
  options.test_mode = true
}

function pickHtmlFile() {
  htmlFileInput.value?.click()
}

async function onHtmlFileChange(event: Event) {
  const target = event.target as HTMLInputElement
  const file = target.files?.[0]
  if (!file) return
  if (file.size > 2 * 1024 * 1024) {
    ElMessage.error('HTML 文件超过 2MB 限制')
    return
  }
  assistMode.value = true
  assistHtml.value = await file.text()
  ElMessage.success(`已读取 HTML 文件（${assistHtml.value.length} 字符）`)
  target.value = ''
}

function pickHarFile() {
  harFileInput.value?.click()
}

async function onHarFileChange(event: Event) {
  const target = event.target as HTMLInputElement
  const file = target.files?.[0]
  if (!file) return
  if (file.size > 8 * 1024 * 1024) {
    ElMessage.error('HAR 文件超过 8MB 限制')
    return
  }
  harLoading.value = true
  try {
    const har = JSON.parse(await file.text())
    const result = await api.extractHar(har, url.value)
    if (!result.pages.length) {
      ElMessage.warning(result.notes.join('；') || 'HAR 中没有可用页面')
      return
    }
    harPages.value = result.pages
    harFileName.value = file.name
    harMode.value = true
    assistMode.value = false
    assistHtml.value = result.pages[0].html
    assistSiteUrl.value = result.pages[0].url
    if (!url.value) url.value = result.pages[0].url
    ElMessage.success(
      `从 HAR 提取 ${result.pages.length} 个页面（HTML/JSON），Cookie 已脱敏`,
    )
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : 'HAR 解析失败')
  } finally {
    harLoading.value = false
    target.value = ''
  }
}

async function start() {
  errorMessage.value = ''
  if (!url.value.trim()) {
    errorMessage.value = '请输入小说网站网址'
    return
  }
  if (assistMode.value && !assistHtml.value.trim()) {
    errorMessage.value = '辅助模式需要填写网页 HTML 源码'
    return
  }
  if (harMode.value && !harPages.value.length) {
    errorMessage.value = 'HAR 模式需要先选择浏览器导出的 HAR 文件'
    return
  }
  try {
    const taskId = await taskStore.start(
      url.value.trim(),
      { ...options },
      assistMode.value
        ? {
            site_url: (assistSiteUrl.value || url.value).trim(),
            page_type: 'unknown',
            html: assistHtml.value,
            encoding: 'utf-8',
          }
        : undefined,
      harMode.value ? harPages.value : undefined,
      harOnly.value,
    )
    if (taskId) ElMessage.success('任务已开始')
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '任务创建失败'
  }
}

async function cancel() {
  try {
    await ElMessageBox.confirm('确定要取消当前任务吗？', '取消任务', { type: 'warning' })
    await taskStore.cancel()
    ElMessage.info('任务已取消')
  } catch {
    /* user cancelled */
  }
}

function copyJson() {
  if (!source.value || !Object.keys(source.value).length) return
  navigator.clipboard
    .writeText(JSON.stringify([source.value], null, 2))
    .then(() => ElMessage.success('书源 JSON 已复制（数组格式，可直接导入阅读）'))
    .catch(() => ElMessage.error('复制失败，请手动选择文本'))
}

async function exportJson() {
  if (!result.value?.source_id) {
    ElMessage.warning('没有可导出的书源')
    return
  }
  const verified = Boolean(draft.value?.verified)
  try {
    if (!verified) {
      await ElMessageBox.confirm(
        '该书源未通过全部关键验证，将作为“未验证草稿”导出，并在注释中标记。确定继续？',
        '导出未验证草稿',
        { type: 'warning', confirmButtonText: '仍然导出' },
      )
    }
    await downloadSource(result.value.source_id, !verified)
    ElMessage.success('已开始下载')
  } catch (error) {
    if (error instanceof Error) ElMessage.error(error.message)
  }
}

function openTest() {
  if (!result.value?.source_id) return
  router.push({ path: `/test/${result.value.source_id}`, query: { taskId: result.value.task_id } })
}

function openEditor() {
  if (!result.value?.source_id) return
  router.push(`/editor/${result.value.source_id}`)
}

function openAnalysis() {
  if (!result.value?.task_id) return
  router.push(`/analysis/${result.value.task_id}`)
}

function resetAll() {
  taskStore.reset()
  errorMessage.value = ''
  url.value = ''
  assistHtml.value = ''
  harPages.value = []
  harFileName.value = ''
  options.detail_sample_url = ''
  options.toc_sample_url = ''
  options.content_sample_url = ''
}
</script>

<template>
  <div>
    <section class="hero">
      <div class="hero-eyebrow">
        <span>✦ Legado 3.25</span>
        <span>·</span>
        <span>本地分析与验证</span>
        <span>·</span>
        <span>支持分卷 / 分页合并 / 复杂重排</span>
      </div>
      <h1>输入网址，自动生成高质量 Legado 书源</h1>
      <p>
        自动完成网站探索、搜索接口发现、详情与分卷目录识别、正文净化及多轮自修复，输出干净兼容阅读 3.25 的书源 JSON。
      </p>
      <div class="url-row">
        <el-input
          v-model="url"
          size="large"
          clearable
          placeholder="粘贴小说网站任意网址（首页 / 分类页 / 详情页 / 目录页 / 正文页均可）"
          :disabled="running"
          @keyup.enter="start"
        />
        <el-button v-if="!running" type="primary" size="large" @click="start">
          <el-icon style="margin-right: 6px"><MagicStick /></el-icon>
          开始生成
        </el-button>
        <el-button v-else type="danger" size="large" @click="cancel">取消任务</el-button>
      </div>
      <div class="hero-controls">
        <el-checkbox v-model="advanced" label="高级选项" />
        <el-switch v-model="assistMode" active-text="用户辅助 HTML 模式" />
        <el-switch v-model="harMode" active-text="HAR 抓包模式" />
        <el-button v-if="appStore.isTestMode" size="small" plain style="border-radius: 999px" @click="fillFixture">
          填入本地测试站地址
        </el-button>
        <span class="tiny" style="color: rgba(255, 255, 255, 0.8); margin-left: auto">
          仅用于公开可访问内容 · 不绕过验证码 / 登录 / 付费限制
        </span>
      </div>
    </section>

    <div v-if="!taskStore.task && !result && !advanced && !harMode" class="grid-3" style="margin-bottom: 20px">
      <div class="feature-card">
        <div class="feature-icon"><el-icon><Compass /></el-icon></div>
        <h3 class="feature-title">全链路自动识别</h3>
        <p class="feature-desc">支持任意入口页面自动探索，覆盖 GET/POST/JSON 搜索、分卷目录（isVolume）、全量分页合并及复杂倒序重排。</p>
      </div>
      <div class="feature-card">
        <div class="feature-icon" style="background: var(--ok-soft); color: var(--ok)"><el-icon><CircleCheck /></el-icon></div>
        <h3 class="feature-title">先执行再采纳</h3>
        <p class="feature-desc">每条规则均经本地 Legado 模拟器真实执行、跨书跨章交叉校验及最多 3 轮自动修复，诚实区分本地验证与真机实测。</p>
      </div>
      <div class="feature-card">
        <div class="feature-icon" style="background: var(--warn-soft); color: var(--warn)"><el-icon><Lock /></el-icon></div>
        <h3 class="feature-title">本地隐私安全</h3>
        <p class="feature-desc">仅在本机 127.0.0.1 运行，内建 SSRF 防护与脱敏导出；一键导出按站名命名的 JSON 文件或剪贴板直接导入阅读 APP。</p>
      </div>
    </div>

    <el-alert
      v-if="errorMessage"
      :title="errorMessage"
      type="error"
      show-icon
      closable
      style="margin-bottom: 16px"
      @close="errorMessage = ''"
    />

    <input ref="harFileInput" type="file" accept=".har,application/json" style="display: none" @change="onHarFileChange" />

    <section v-if="harMode" class="panel">
      <div class="panel-title">
        <h3>HAR 抓包模式</h3>
        <span class="tiny">用浏览器已捕获的页面分析，适合网站无法直连/需要登录态的公开页面</span>
      </div>
      <div class="toolbar" style="margin-bottom: 10px">
        <el-button type="primary" :loading="harLoading" @click="pickHarFile">选择 HAR 文件</el-button>
        <span class="chip" v-if="harPages.length">已载入 {{ harPages.length }} 个页面</span>
        <span class="tiny" v-if="harFileName">{{ harFileName }}</span>
        <el-checkbox v-model="harOnly">仅使用 HAR（不联网）</el-checkbox>
      </div>
      <el-alert
        type="info"
        :closable="false"
        show-icon
        title="在浏览器 F12 → Network 中，先访问首页、搜索、详情、目录、正文页，再右键 Save all as HAR。"
      >
        程序会按 URL/路径匹配 HAR 中的 HTML/JSON 响应；缺失的页面在“仅使用 HAR”模式下会明确失败。
        动态 JavaScript 渲染后的 DOM 通常不在 HAR 里，这类站点仍建议用“用户辅助 HTML 模式”保存渲染后的页面。
      </el-alert>
    </section>

    <section v-if="advanced" class="panel">
      <div class="panel-title"><h3>高级选项</h3></div>
      <div class="grid-3">
        <el-form-item label="AI 辅助分析">
          <el-switch v-model="options.use_ai" :disabled="!appStore.aiAvailable" />
          <div class="tiny" v-if="!appStore.aiAvailable">未配置可用 AI，仍可使用确定性算法</div>
        </el-form-item>
        <el-form-item label="动态页面自动使用浏览器">
          <el-switch v-model="options.use_browser" />
        </el-form-item>
        <el-form-item label="自动测试">
          <el-switch v-model="options.auto_test" />
        </el-form-item>
        <el-form-item label="自动修复">
          <el-switch v-model="options.auto_repair" />
        </el-form-item>
        <el-form-item label="生成发现规则">
          <el-switch v-model="options.enable_explore" />
        </el-form-item>
        <el-form-item label="隔离测试模式（仅本地样例站）">
          <el-switch v-model="options.test_mode" :disabled="!appStore.isTestMode" />
        </el-form-item>
        <el-form-item label="测试搜索关键词">
          <el-input v-model="options.test_keyword" placeholder="留空则自动挑选书名" />
        </el-form-item>
        <el-form-item label="目标阅读版本">
          <el-input v-model="options.legado_version" disabled />
        </el-form-item>
      </div>

      <div style="margin-top: 12px">
        <h4 style="margin-bottom: 8px">找不到页面时，指定样本（可选）</h4>
        <p class="tiny">填写同一网站、同一本书的地址，工具会验证页面内容和关联关系；留空则自动探索。</p>
        <el-form-item label="书籍详情地址">
          <el-input v-model="options.detail_sample_url" placeholder="这本书的介绍或详情页网址" clearable />
        </el-form-item>
        <el-form-item label="章节目录地址">
          <el-input v-model="options.toc_sample_url" placeholder="详情与目录同页时，可以填相同地址" clearable />
        </el-form-item>
        <el-form-item label="一章正文地址">
          <el-input v-model="options.content_sample_url" placeholder="从上面的书中打开任意一章，粘贴网址" clearable />
        </el-form-item>
      </div>

      <div v-if="assistMode" style="margin-top: 12px">
        <div class="toolbar" style="margin-bottom: 10px">
          <el-button size="small" @click="pickHtmlFile">导入 HTML 文件</el-button>
          <el-button size="small" :loading="harLoading" @click="pickHarFile">从 HAR 提取页面</el-button>
          <input ref="htmlFileInput" type="file" accept=".html,.htm,text/html" style="display: none" @change="onHtmlFileChange" />
          <span class="tiny">HAR 中的 Cookie/Authorization 会被脱敏</span>
        </div>
        <el-form-item label="辅助 HTML（从浏览器保存或粘贴的网页源代码）">
          <el-input
            v-model="assistHtml"
            type="textarea"
            :rows="7"
            placeholder="粘贴合法获取的搜索结果页 / 详情页 / 目录页 HTML。注意：Cookie 等敏感信息不会被使用。"
          />
        </el-form-item>
        <el-form-item label="辅助页面所属站点（可选）">
          <el-input v-model="assistSiteUrl" placeholder="默认使用上方网址" />
        </el-form-item>
      </div>
    </section>

    <section v-if="taskStore.task" class="panel">
      <div class="panel-title">
        <h2>生成进度</h2>
        <StatusTag :status="taskStore.task.status" />
      </div>
      <div class="stage-steps">
        <span
          v-for="stage in stages"
          :key="stage.key"
          class="stage-step"
          :class="stageState(stage.key)"
        >
          {{ stage.label }}
        </span>
      </div>
      <el-progress
        :percentage="taskStore.progress"
        :status="taskStore.task.status === 'failed' ? 'exception' : undefined"
        :stroke-width="12"
      />
      <p class="muted" style="margin: 10px 0 14px">{{ taskStore.task.message }}</p>
      <LogPanel :logs="taskStore.logs" />
    </section>

    <section v-if="result" class="panel">
      <div class="panel-title">
        <h2>生成结果</h2>
        <div class="toolbar">
          <StatusTag :status="report?.overall || 'untested'" />
          <span v-if="draft" class="status-pill" :class="draft.verified ? 'status-passed' : 'status-partial'">
            {{ draft.verified ? '本地验证通过' : '未验证草稿' }}
          </span>
        </div>
      </div>

      <div class="grid-3" style="margin-bottom: 16px">
        <div class="stat">
          <div class="stat-label">书源名称</div>
          <div class="stat-value">{{ source.bookSourceName || '-' }}</div>
        </div>
        <div class="stat">
          <div class="stat-label">搜索接口</div>
          <div class="stat-value">
            {{ result.site.search.supported ? `${result.site.search.method} · ${result.site.search.result_count} 本` : '不可用' }}
          </div>
        </div>
        <div class="stat">
          <div class="stat-label">章节目录</div>
          <div class="stat-value">
            {{ result.site.toc.chapter_count }} 章
            <span v-if="result.site.toc.volume_count" class="tiny">· {{ result.site.toc.volume_count }} 卷</span>
            <span v-if="(result.site.toc.merged_pages || 1) > 1" class="tiny">· 合并 {{ result.site.toc.merged_pages }} 页</span>
          </div>
        </div>
        <div class="stat">
          <div class="stat-label">正文样本</div>
          <div class="stat-value">{{ result.site.content.char_count }} 字</div>
        </div>
        <div class="stat">
          <div class="stat-label">请求次数 / 耗时</div>
          <div class="stat-value">{{ result.requests_made }} 次 / {{ (result.elapsed_ms / 1000).toFixed(1) }} s</div>
        </div>
        <div class="stat">
          <div class="stat-label" title="本地检查项目的通过比例，不代表真实阅读 APP 的成功率">本地检查通过率</div>
          <div class="stat-value">{{ Math.round((draft?.confidence || 0) * 100) }}%</div>
        </div>
      </div>

      <el-alert v-if="draft?.verified && report?.overall === 'partial'" type="info" :closable="false" show-icon
        title="详情、目录和正文关键验证已通过，仍有以下检查未完成" style="margin-bottom: 14px">
        <div v-for="item in pendingChecks" :key="item" class="tiny">· {{ item }}</div>
        <div class="tiny">真实阅读 APP 导入与阅读仍需实测。</div>
      </el-alert>

      <el-alert
        v-if="draft && !draft.verified"
        type="warning"
        :closable="false"
        show-icon
        title="书源未通过全部关键验证"
        style="margin-bottom: 14px"
      >
        <div v-for="warning in draft.warnings" :key="warning" class="tiny">· {{ warning }}</div>
        <div class="tiny">可以导出为未验证草稿，但不保证在阅读 APP 中可用。</div>
      </el-alert>

      <div class="toolbar">
        <el-button type="primary" @click="openTest">
          <el-icon style="margin-right: 4px"><DataAnalysis /></el-icon>查看测试报告
        </el-button>
        <el-button @click="openAnalysis">网站分析</el-button>
        <el-button @click="openEditor">编辑书源</el-button>
        <el-button @click="exportJson">导出 JSON</el-button>
        <el-button @click="copyJson">复制 JSON</el-button>
        <div class="spacer"></div>
        <el-button text @click="resetAll">重新开始</el-button>
      </div>

      <el-collapse style="margin-top: 16px">
        <el-collapse-item title="查看书源 JSON（数组格式，供阅读导入）" name="json">
          <pre class="code-block">{{ JSON.stringify([source], null, 2) }}</pre>
        </el-collapse-item>
        <el-collapse-item title="查看修复记录与限制" name="notes">
          <div v-if="result.repairs.length">
            <div v-for="(repair, index) in result.repairs" :key="index" class="tiny" style="padding: 4px 0">
              · 第 {{ repair.round }} 轮 {{ repair.field }}：
              {{ repair.success ? '成功' : '未成功' }}
              <code>{{ repair.new_rule }}</code>
            </div>
          </div>
          <div v-else class="tiny">没有执行修复（或无需修复）。</div>
          <el-divider />
          <div v-for="note in result.limitations" :key="note" class="tiny" style="padding: 3px 0">
            · {{ note }}
          </div>
        </el-collapse-item>
      </el-collapse>
    </section>
  </div>
</template>
