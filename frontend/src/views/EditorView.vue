<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api, downloadSource } from '@/api/client'
import { useAppStore } from '@/stores/app'
import type { PageSnapshot, RuleTestResult, SourceDetail, VersionInfo } from '@/types'

const route = useRoute()
const router = useRouter()
const appStore = useAppStore()
const sourceId = Number(route.params.sourceId)

const loading = ref(true)
const saving = ref(false)
const source = ref<SourceDetail | null>(null)
const bookSource = ref<Record<string, any>>({})
const jsonText = ref('')
const activeTab = ref('basic')
const versions = ref<VersionInfo[]>([])
const versionDrawer = ref(false)

const tester = ref({
  url: '',
  rule: '',
  testMode: false,
  loading: false,
  html: '',
  pageTitle: '',
  result: null as RuleTestResult | null,
  error: '',
})

const fieldLabels: Record<string, string> = {
  bookList: '书籍列表容器',
  name: '书名',
  author: '作者',
  intro: '简介',
  kind: '分类',
  lastChapter: '最新章节',
  coverUrl: '封面地址',
  bookUrl: '书籍链接',
  wordCount: '字数',
  updateTime: '更新时间',
  tocUrl: '目录地址',
  chapterList: '章节列表容器',
  chapterName: '章节名',
  chapterUrl: '章节链接',
  isVolume: '卷名标识',
  isVip: 'VIP标识',
  isPay: '付费标识',
  preUpdateJs: '目录预处理JS',
  nextTocUrl: '目录下一页',
  content: '正文容器',
  title: '章节标题',
  nextContentUrl: '正文下一页',
  replaceRegex: '正文净化规则',
  searchUrl: '搜索地址',
  exploreUrl: '发现地址',
}

const tabs = [
  { key: 'basic', title: '基本信息' },
  { key: 'ruleSearch', title: '搜索规则' },
  { key: 'ruleBookInfo', title: '详情规则' },
  { key: 'ruleToc', title: '目录规则' },
  { key: 'ruleContent', title: '正文规则' },
  { key: 'ruleExplore', title: '发现规则' },
  { key: 'json', title: '原始 JSON' },
]

const activeRules = computed<[string, string][]>(() => {
  const group = bookSource.value[activeTab.value]
  if (!group || typeof group !== 'object') return []
  return Object.entries(group as Record<string, unknown>)
    .filter(([, value]) => typeof value === 'string')
    .map(([key, value]) => [key, value as string]) as [string, string][]
})

const highlightedHtml = computed(() => {
  const html = tester.value.html
  if (!html) return ''
  const escapeHtml = (text: string) =>
    text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
  const value = tester.value.result?.values?.[0] || ''
  let escaped = escapeHtml(html.slice(0, 20000))
  if (value && value.length >= 2) {
    const safe = escapeHtml(value)
    escaped = escaped.split(safe).join(`<mark>${safe}</mark>`)
  }
  return escaped
})

onMounted(async () => {
  try {
    source.value = await api.getSource(sourceId)
    bookSource.value = JSON.parse(JSON.stringify(source.value.book_source || {}))
    jsonText.value = JSON.stringify(bookSource.value, null, 2)
    tester.value.url = String(bookSource.value.bookSourceUrl || '')
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '加载失败')
  } finally {
    loading.value = false
  }
})

function syncJson() {
  jsonText.value = JSON.stringify(bookSource.value, null, 2)
}

function formatJson() {
  try {
    bookSource.value = JSON.parse(jsonText.value)
    jsonText.value = JSON.stringify(bookSource.value, null, 2)
    ElMessage.success('JSON 已格式化')
  } catch (e) {
    ElMessage.error(`JSON 格式错误：${e instanceof Error ? e.message : ''}`)
  }
}

function applyJson() {
  try {
    const parsed = JSON.parse(jsonText.value)
    if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) {
      throw new Error('书源必须是 JSON 对象')
    }
    bookSource.value = parsed
    ElMessage.success('已应用 JSON 到表单')
  } catch (e) {
    ElMessage.error(`JSON 不正确：${e instanceof Error ? e.message : ''}`)
  }
}

function setRule(key: string, value: string) {
  const group = bookSource.value[activeTab.value]
  if (!group) return
  group[key] = value
  syncJson()
}

function addRule() {
  const key = window.prompt('字段名（例如 tocUrl）', '')
  if (!key) return
  if (!bookSource.value[activeTab.value]) bookSource.value[activeTab.value] = {}
  bookSource.value[activeTab.value][key] = ''
  syncJson()
}

function removeRule(key: string) {
  ElMessageBox.confirm(`确定删除规则字段 ${key}？`, '删除字段', { type: 'warning' })
    .then(() => {
      delete bookSource.value[activeTab.value][key]
      syncJson()
    })
    .catch(() => undefined)
}

async function save() {
  saving.value = true
  try {
    await api.updateSource(sourceId, bookSource.value)
    ElMessage.success('书源已保存（旧版本自动备份）')
    source.value = await api.getSource(sourceId)
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '保存失败')
  } finally {
    saving.value = false
  }
}

async function fetchPage() {
  if (!tester.value.url) {
    ElMessage.warning('请填写要测试的页面 URL')
    return
  }
  tester.value.loading = true
  tester.value.error = ''
  try {
    const page: PageSnapshot = await api.debugPage(tester.value.url, tester.value.testMode)
    tester.value.html = page.html
    tester.value.pageTitle = page.title
    tester.value.result = null
    ElMessage.success(`已获取页面（${page.page_type}，${page.html.length} 字节）`)
  } catch (e) {
    tester.value.error = e instanceof Error ? e.message : '抓取失败'
  } finally {
    tester.value.loading = false
  }
}

async function testRule() {
  if (!tester.value.rule.trim()) {
    ElMessage.warning('请输入要测试的规则')
    return
  }
  tester.value.loading = true
  tester.value.error = ''
  try {
    const result = await api.debugRule({
      rule: tester.value.rule,
      url: tester.value.html ? undefined : tester.value.url,
      html: tester.value.html || undefined,
      base_url: tester.value.url,
      test_mode: tester.value.testMode,
    })
    tester.value.result = result
    if (!result.ok) tester.value.error = result.error || '没有匹配结果'
  } catch (e) {
    tester.value.error = e instanceof Error ? e.message : '规则测试失败'
  } finally {
    tester.value.loading = false
  }
}

function testThisRule(key: string, value: string) {
  tester.value.rule = value
  activeTab.value = activeTab.value === 'json' ? 'json' : activeTab.value
  testRule()
}

async function exportSource() {
  try {
    await downloadSource(sourceId, !source.value?.verified)
    ElMessage.success('已开始下载')
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '导出失败')
  }
}

async function openVersions() {
  versions.value = await api.versions(sourceId)
  versionDrawer.value = true
}

async function restore(version: number) {
  try {
    await ElMessageBox.confirm(`恢复到历史版本 v${version}？当前版本会自动备份。`, '恢复版本', {
      type: 'warning',
    })
    await api.restoreVersion(sourceId, version)
    source.value = await api.getSource(sourceId)
    bookSource.value = JSON.parse(JSON.stringify(source.value.book_source || {}))
    syncJson()
    versionDrawer.value = false
    ElMessage.success('已恢复历史版本')
  } catch (e) {
    if (e instanceof Error) ElMessage.error(e.message)
  }
}
</script>

<template>
  <div v-loading="loading">
    <div class="panel">
      <div class="panel-title">
        <div>
          <h2>{{ bookSource.bookSourceName || '书源编辑器' }}</h2>
          <div class="tiny">{{ bookSource.bookSourceUrl }}</div>
        </div>
        <div class="toolbar">
          <el-button @click="router.push('/sources')">返回列表</el-button>
          <el-button @click="openVersions">历史版本</el-button>
          <el-button @click="exportSource">导出 JSON</el-button>
          <el-button type="primary" :loading="saving" @click="save">保存书源</el-button>
        </div>
      </div>
      <el-alert
        type="info"
        :closable="false"
        show-icon
        title="提示：Python 本地规则测试通过 ≠ 阅读 APP 内一定成功。保存后请重新运行“书源测试”。"
      />
    </div>

    <div class="editor-layout">
      <div>
        <section class="panel">
          <div class="panel-title">
            <h3>规则编辑</h3>
            <div class="toolbar">
              <el-button v-if="activeTab === 'json'" @click="formatJson">格式化 JSON</el-button>
              <el-button v-if="activeTab === 'json'" type="primary" plain @click="applyJson">应用到表单</el-button>
              <el-button v-if="activeTab.startsWith('rule')" @click="addRule">添加字段</el-button>
            </div>
          </div>
          <el-tabs v-model="activeTab">
            <el-tab-pane v-for="tab in tabs" :key="tab.key" :label="tab.title" :name="tab.key" />
          </el-tabs>

          <template v-if="activeTab === 'basic'">
            <div class="rule-field">
              <div class="rule-name">bookSourceName</div>
              <el-input v-model="bookSource.bookSourceName" @input="syncJson" />
            </div>
            <div class="rule-field">
              <div class="rule-name">bookSourceUrl</div>
              <el-input v-model="bookSource.bookSourceUrl" @input="syncJson" />
            </div>
            <div class="rule-field">
              <div class="rule-name">bookSourceGroup</div>
              <el-input v-model="bookSource.bookSourceGroup" @input="syncJson" />
            </div>
            <div class="rule-field">
              <div class="rule-name">bookSourceType</div>
              <el-input-number v-model="bookSource.bookSourceType" :min="0" :max="5" @change="syncJson" />
            </div>
            <div class="rule-field">
              <div class="rule-name">bookUrlPattern</div>
              <el-input v-model="bookSource.bookUrlPattern" @input="syncJson" />
            </div>
            <div class="rule-field">
              <div class="rule-name">searchUrl</div>
              <el-input v-model="bookSource.searchUrl" type="textarea" :rows="2" @input="syncJson" />
            </div>
            <div class="rule-field">
              <div class="rule-name">exploreUrl</div>
              <el-input v-model="bookSource.exploreUrl" type="textarea" :rows="2" @input="syncJson" />
            </div>
            <div class="rule-field">
              <div class="rule-name">enabled / explore</div>
              <div>
                <el-switch v-model="bookSource.enabled" active-text="启用" @change="syncJson" />
                <el-switch
                  v-model="bookSource.enabledExplore"
                  active-text="启用发现"
                  style="margin-left: 18px"
                  @change="syncJson"
                />
              </div>
            </div>
            <div class="rule-field">
              <div class="rule-name">bookSourceComment</div>
              <el-input v-model="bookSource.bookSourceComment" type="textarea" :rows="4" @input="syncJson" />
            </div>
          </template>

          <template v-else-if="activeTab.startsWith('rule')">
            <div v-if="!activeRules.length" class="empty-tip">该分组暂无规则字段</div>
            <div v-for="[key, value] in activeRules" :key="key" class="rule-field">
              <div class="rule-name">{{ key }}<div class="tiny">{{ fieldLabels[key] || '' }}</div></div>
              <div>
                <el-input
                  :model-value="value"
                  type="textarea"
                  :rows="2"
                  class="rule-input"
                  @update:model-value="(v: string) => setRule(key, v)"
                />
                <div class="toolbar" style="margin-top: 6px">
                  <el-button size="small" plain @click="testThisRule(key, value)">测试此规则</el-button>
                  <el-button size="small" text type="danger" @click="removeRule(key)">删除</el-button>
                </div>
              </div>
            </div>
          </template>

          <template v-else>
            <el-input v-model="jsonText" type="textarea" :rows="24" class="json-textarea" />
          </template>
        </section>
      </div>

      <div>
        <section class="panel">
          <div class="panel-title"><h3>规则调试器</h3></div>
          <el-form label-position="top" size="small">
            <el-form-item label="页面 URL">
              <el-input v-model="tester.url" placeholder="要执行规则的页面地址" />
            </el-form-item>
            <div class="toolbar" style="margin-bottom: 10px">
              <el-button size="small" :loading="tester.loading" @click="fetchPage">抓取页面 HTML</el-button>
              <el-checkbox v-model="tester.testMode">隔离测试模式</el-checkbox>
            </div>
            <el-form-item label="规则">
              <el-input v-model="tester.rule" type="textarea" :rows="2" placeholder="例如 #content@html 或 .book-name@text" />
            </el-form-item>
            <el-button type="primary" size="small" :loading="tester.loading" @click="testRule">执行规则</el-button>
          </el-form>

          <el-alert
            v-if="tester.error"
            :title="tester.error"
            type="warning"
            :closable="false"
            show-icon
            style="margin-top: 12px"
          />
          <template v-if="tester.result">
            <div class="tiny" style="margin-top: 10px">
              命中 {{ tester.result.values.length }} 个值 · {{ tester.result.elapsed_ms }} ms
            </div>
            <div class="preview-text" style="max-height: 180px; margin-top: 6px">
              <div v-for="(value, index) in tester.result.values" :key="index">{{ value }}</div>
            </div>
          </template>
          <div v-if="tester.html" style="margin-top: 12px">
            <div class="tiny">页面 HTML 预览（前 20000 字符，匹配值高亮）：</div>
            <pre class="code-block" style="max-height: 260px" v-html="highlightedHtml"></pre>
          </div>
        </section>
      </div>
    </div>

    <el-drawer v-model="versionDrawer" title="历史版本" size="520px">
      <div v-if="!versions.length" class="empty-tip">暂无历史版本</div>
      <div v-for="version in versions" :key="version.id" class="rule-field" style="grid-template-columns: 1fr auto">
        <div>
          <b>v{{ version.version }}</b>
          <span class="tiny"> · {{ version.created_at }}</span>
          <div class="tiny">{{ version.note }}</div>
        </div>
        <el-button size="small" @click="restore(version.version)">恢复</el-button>
      </div>
    </el-drawer>
  </div>
</template>
