<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api } from '@/api/client'
import StatusTag from '@/components/StatusTag.vue'
import { useAppStore } from '@/stores/app'
import type {
  ContentAnalysis,
  DetailAnalysis,
  SourceDetail,
  SourceTestResult,
  TestReport,
  TocAnalysis,
} from '@/types'

const route = useRoute()
const router = useRouter()
const appStore = useAppStore()
const testMode = ref(false)
const sourceId = Number(route.params.sourceId)
const taskId = route.query.taskId as string | undefined

const loading = ref(true)
const testing = ref(false)
const repairing = ref(false)
const error = ref('')
const source = ref<SourceDetail | null>(null)
const testResult = ref<SourceTestResult | null>(null)
const report = ref<TestReport | null>(null)

const detail = ref<DetailAnalysis | null>(null)
const toc = ref<TocAnalysis | null>(null)
const content = ref<ContentAnalysis | null>(null)
const searchInfo = ref<{ supported: boolean; result_count: number; method: string; url: string } | null>(null)
const limitations = ref<string[]>([])
const verified = ref(false)

const checks = computed(() => report.value?.checks || [])
const pendingChecks = computed(() => checks.value.filter(check => ['failed', 'partial', 'untested'].includes(check.status)
  || (check.name === 'search_result' && check.status === 'not_applicable')))

onMounted(async () => {
  testMode.value = appStore.isTestMode
  try {
    source.value = await api.getSource(sourceId)
    report.value = source.value.report
    verified.value = source.value.verified
    if (taskId) {
      const task = await api.getTask(taskId)
      if (task.result) {
        detail.value = task.result.site.detail
        toc.value = task.result.site.toc
        content.value = task.result.site.content
        searchInfo.value = {
          supported: task.result.site.search.supported,
          result_count: task.result.site.search.result_count,
          method: task.result.site.search.method,
          url: task.result.site.search.result_url,
        }
        limitations.value = task.result.limitations
        report.value = task.result.report
        verified.value = task.result.draft.verified
      }
    }
  } catch (e) {
    error.value = e instanceof Error ? e.message : '加载失败'
  } finally {
    loading.value = false
  }
})

async function runTest() {
  testing.value = true
  error.value = ''
  try {
    const result = await api.testSource(sourceId, testMode.value)
    testResult.value = result
    report.value = result.report
    verified.value = result.verified
    source.value = await api.getSource(sourceId)
    ElMessage.success(`检测完成：${result.report.overall}`)
  } catch (e) {
    error.value = e instanceof Error ? e.message : '检测失败'
  } finally {
    testing.value = false
  }
}

async function repair() {
  repairing.value = true
  try {
    await ElMessageBox.confirm(
      '将重新分析该网站并生成修复版本，修复前会自动保留旧版本。修复结果仍需重新检测，确定继续？',
      '修复书源',
      { type: 'warning' },
    )
    const diff = await api.repairSource(sourceId, testMode.value)
    ElMessage.success('修复完成，已保存为新版本')
    const data = diff as { after?: Record<string, unknown>; diff?: unknown[] }
    if (data.after) {
      source.value = await api.getSource(sourceId)
      report.value = source.value.report
      verified.value = source.value.verified
    }
    await ElMessageBox.alert(
      `修复差异 ${(data.diff || []).length} 项。请重新点击“运行检测”确认效果。`,
      '修复结果',
    )
  } catch (e) {
    if (e instanceof Error) ElMessage.error(e.message)
  } finally {
    repairing.value = false
  }
}

function statusText(status: string) {
  return status === 'passed' ? '通过' : status === 'failed' ? '失败' : status
}
</script>

<template>
  <div v-loading="loading">
    <div class="panel">
      <div class="panel-title">
        <div>
          <h2>{{ source?.name || '书源测试' }}</h2>
          <div class="tiny">{{ source?.url }}</div>
        </div>
        <div class="toolbar">
          <el-checkbox v-model="testMode" :disabled="!appStore.isTestMode">隔离测试模式</el-checkbox>
          <el-button @click="router.push('/sources')">返回列表</el-button>
          <el-button @click="router.push(`/editor/${sourceId}`)">编辑书源</el-button>
          <el-button type="warning" :loading="repairing" @click="repair">修复书源</el-button>
          <el-button type="primary" :loading="testing" @click="runTest">运行检测</el-button>
        </div>
      </div>
      <el-alert v-if="error" :title="error" type="error" show-icon :closable="false" />
      <div v-if="report" class="toolbar">
        <StatusTag :status="report.overall" />
        <span class="tiny">书源：{{ verified ? '本地验证通过' : '未验证草稿' }}</span>
        <span class="tiny">检测时间：{{ report.tested_at || '未检测' }}</span>
        <span class="tiny">本地解析：{{ report.local_parse_verified ? '已通过' : '未通过' }}</span>
        <span class="tiny">Legado 兼容检查：{{ report.legado_compat_verified ? '通过' : '未通过' }}</span>
        <span class="tiny" style="color: var(--warn)">真实 APP 导入：未实测</span>
      </div>
      <el-alert v-if="verified && report?.overall === 'partial'" type="info" :closable="false" show-icon
        title="关键解析已通过，以下功能或检查尚未完成" style="margin-top: 12px">
        <div v-for="check in pendingChecks" :key="check.name" class="tiny">· {{ check.label }}：{{ check.message }}</div>
      </el-alert>
    </div>

    <section v-if="checks.length" class="panel">
      <div class="panel-title"><h3>测试项</h3></div>
      <div v-for="check in checks" :key="check.name" class="rule-field" style="grid-template-columns: 200px 1fr">
        <div class="rule-name" style="font-family: inherit">
          {{ check.label }}
          <div><StatusTag :status="check.status" /></div>
        </div>
        <div>
          <div>{{ check.message }}</div>
          <div v-if="Object.keys(check.details).length" class="tiny" style="margin-top: 6px">
            <template v-for="(value, key) in check.details" :key="key">
              <div v-if="key !== 'preview' && key !== 'cleaned_preview'">
                <b>{{ key }}:</b> {{ typeof value === 'object' ? JSON.stringify(value) : value }}
              </div>
            </template>
          </div>
        </div>
      </div>
    </section>

    <section v-if="testResult?.explain.length" class="panel">
      <div class="panel-title"><h3>失败原因与建议</h3></div>
      <el-alert
        v-for="(item, index) in testResult.explain"
        :key="index"
        type="warning"
        :closable="false"
        show-icon
        :title="`${item.module}：${item.reason}`"
        style="margin-bottom: 10px"
      >
        {{ item.suggestion }}
      </el-alert>
    </section>

    <div v-if="detail" class="grid-2">
      <section class="panel">
        <div class="panel-title"><h3>详情预览</h3></div>
        <div style="display: flex; gap: 16px">
          <img v-if="detail.cover_url" :src="detail.cover_url" class="cover-img" alt="封面" referrerpolicy="no-referrer" />
          <div>
            <h3 style="margin: 0 0 8px">{{ detail.name }}</h3>
            <div class="muted">作者：{{ detail.author }} · {{ detail.kind }}</div>
            <div class="muted">状态：{{ detail.serial_status }} · {{ detail.word_count }}</div>
            <p style="line-height: 1.8; font-size: 13px">{{ detail.intro }}</p>
          </div>
        </div>
      </section>

      <section class="panel" v-if="searchInfo">
        <div class="panel-title"><h3>搜索预览</h3><StatusTag :status="searchInfo.supported ? 'passed' : 'failed'" /></div>
        <div class="stat">
          <div class="stat-label">搜索方式</div>
          <div class="stat-value">{{ searchInfo.method }} · 命中 {{ searchInfo.result_count }} 本</div>
        </div>
        <p class="tiny" style="margin-top: 8px; word-break: break-all">{{ searchInfo.url }}</p>
      </section>
    </div>

    <div class="grid-2">
      <section class="panel" v-if="toc">
        <div class="panel-title"><h3>章节目录预览</h3><span class="tiny">{{ toc.chapter_count }} 章</span></div>
        <ol class="toc-list">
          <li v-for="chapter in toc.first_chapters" :key="chapter.url">{{ chapter.title }}</li>
        </ol>
      </section>

      <section class="panel" v-if="content">
        <div class="panel-title"><h3>正文预览</h3><span class="tiny">{{ content.char_count }} 字</span></div>
        <div class="preview-text">{{ content.cleaned_preview || content.preview }}</div>
        <p v-for="note in content.notes || []" :key="note" class="tiny">{{ note }}</p>
        <p v-if="content.removed_blocks.length" class="tiny" style="margin-top: 8px">
          已净化：{{ content.removed_blocks.join('；') }}
        </p>
      </section>
    </div>

    <section v-if="limitations.length" class="panel">
      <div class="panel-title"><h3>限制与说明</h3></div>
      <div v-for="item in limitations" :key="item" class="tiny" style="padding: 3px 0">· {{ item }}</div>
    </section>

    <section v-if="source?.warnings?.length" class="panel">
      <div class="panel-title"><h3>生成警告</h3></div>
      <div v-for="item in source.warnings" :key="item" class="tiny" style="padding: 3px 0">· {{ item }}</div>
    </section>
  </div>
</template>
