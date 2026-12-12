<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api, downloadExport, downloadSource } from '@/api/client'
import StatusTag from '@/components/StatusTag.vue'
import { useAppStore } from '@/stores/app'
import type { ImportResult, SourceSummary } from '@/types'

const router = useRouter()
const appStore = useAppStore()

const sources = ref<SourceSummary[]>([])
const loading = ref(false)
const keyword = ref('')
const statusFilter = ref('')
const selectedIds = ref<number[]>([])
const batchTesting = ref(false)

const importDialog = ref(false)
const importText = ref('')
const importResult = ref<ImportResult | null>(null)
const importing = ref(false)
const fileInput = ref<HTMLInputElement | null>(null)

const exportDialog = ref(false)
const allowUnverified = ref(false)

const batchDialog = ref(false)
const batchResults = ref<
  { source_id: number; name?: string; overall?: string; error?: string; report?: unknown }[]
>([])

const filtered = computed(() =>
  sources.value.filter((source) => {
    const text = `${source.name} ${source.url} ${source.group}`.toLowerCase()
    if (keyword.value && !text.includes(keyword.value.toLowerCase())) return false
    if (statusFilter.value === 'verified' && !source.verified) return false
    if (statusFilter.value === 'draft' && source.verified) return false
    return true
  }),
)

onMounted(load)

async function load() {
  loading.value = true
  try {
    sources.value = await api.listSources()
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '加载失败')
  } finally {
    loading.value = false
  }
}

function onSelectionChange(rows: SourceSummary[]) {
  selectedIds.value = rows.map((row) => row.id)
}

async function remove(source: SourceSummary) {
  try {
    await ElMessageBox.confirm(`确定删除书源「${source.name}」？历史版本也会一并删除。`, '删除书源', {
      type: 'warning',
    })
    await api.deleteSource(source.id)
    ElMessage.success('已删除')
    await load()
  } catch (e) {
    if (e instanceof Error) ElMessage.error(e.message)
  }
}

async function repair(source: SourceSummary) {
  try {
    await ElMessageBox.confirm(
      `将重新分析 ${source.url} 并生成修复版本，修复前自动保留历史版本。是否继续？`,
      '修复书源',
      { type: 'warning' },
    )
    ElMessage.info('正在重新分析网站，请稍候…')
    const result = (await api.repairSource(source.id, appStore.isTestMode)) as {
      diff?: unknown[]
      report?: { overall?: string }
    }
    ElMessage.success(`修复完成，差异 ${(result.diff || []).length} 项`)
    await load()
  } catch (e) {
    if (e instanceof Error) ElMessage.error(e.message)
  }
}

async function openImport() {
  importText.value = ''
  importResult.value = null
  importDialog.value = true
}

function pickFile() {
  fileInput.value?.click()
}

async function onFileChange(event: Event) {
  const target = event.target as HTMLInputElement
  const file = target.files?.[0]
  if (!file) return
  if (file.size > 5 * 1024 * 1024) {
    ElMessage.error('文件过大（限制 5MB）')
    return
  }
  importText.value = await file.text()
  target.value = ''
}

async function doImport() {
  if (!importText.value.trim()) {
    ElMessage.warning('请粘贴或选择 JSON 文件')
    return
  }
  importing.value = true
  try {
    importResult.value = await api.importSources(importText.value)
    ElMessage.success(`导入 ${importResult.value.imported} 个，跳过 ${importResult.value.skipped} 个`)
    await load()
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '导入失败')
  } finally {
    importing.value = false
  }
}

async function batchTest() {
  if (!selectedIds.value.length) {
    ElMessage.warning('请先选择书源')
    return
  }
  batchTesting.value = true
  batchResults.value = []
  batchDialog.value = true
  try {
    batchResults.value = await api.batchTest(selectedIds.value, appStore.isTestMode)
    await load()
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '批量检测失败')
  } finally {
    batchTesting.value = false
  }
}

async function doExport() {
  const ids = selectedIds.value.length ? selectedIds.value : sources.value.map((s) => s.id)
  if (!ids.length) {
    ElMessage.warning('没有可导出的书源')
    return
  }
  try {
    await downloadExport(ids, allowUnverified.value)
    ElMessage.success('已开始下载')
    exportDialog.value = false
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '导出失败')
  }
}

async function quickExport(source: SourceSummary) {
  try {
    await downloadSource(source.id, !source.verified)
    ElMessage.success('已开始下载')
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '导出失败')
  }
}

function keywordOf(source: SourceSummary) {
  return source.name.replace(/（自动生成）$/, '')
}
</script>

<template>
  <div>
    <div class="panel">
      <div class="panel-title">
        <div>
          <h2>书源管理</h2>
          <div class="tiny">共 {{ sources.length }} 个书源，已验证 {{ sources.filter((s) => s.verified).length }} 个</div>
        </div>
        <div class="toolbar">
          <el-input v-model="keyword" placeholder="搜索名称/网址" clearable style="width: 200px" />
          <el-select v-model="statusFilter" placeholder="全部状态" clearable style="width: 130px">
            <el-option label="已验证" value="verified" />
            <el-option label="草稿" value="draft" />
          </el-select>
          <el-button @click="load">刷新</el-button>
          <el-button @click="openImport">导入书源</el-button>
        </div>
      </div>

      <div class="toolbar" style="margin-bottom: 14px">
        <el-button :disabled="!selectedIds.length" @click="batchTest" :loading="batchTesting">
          批量检测（{{ selectedIds.length }}）
        </el-button>
        <el-button @click="exportDialog = true">导出 JSON</el-button>
        <span class="tiny">批量检测最多 20 个，并发限制 2，遵守目标网站访问频率。</span>
      </div>

      <el-table
        v-loading="loading"
        :data="filtered"
        size="small"
        style="width: 100%"
        @selection-change="onSelectionChange"
      >
        <el-table-column type="selection" width="42" />
        <el-table-column prop="name" label="名称" min-width="180">
          <template #default="{ row }">
            <div style="font-weight: 600">{{ row.name }}</div>
            <div class="tiny">{{ row.group }}</div>
          </template>
        </el-table-column>
        <el-table-column prop="url" label="网址" min-width="220" show-overflow-tooltip />
        <el-table-column label="状态" width="110">
          <template #default="{ row }">
            <StatusTag :status="row.verified ? 'passed' : 'partial'" :label="row.verified ? '已验证' : '草稿'" />
          </template>
        </el-table-column>
        <el-table-column prop="last_test_at" label="最后检测" width="150" />
        <el-table-column prop="updated_at" label="更新时间" width="150" />
        <el-table-column label="操作" width="300" fixed="right">
          <template #default="{ row }">
            <div class="table-actions">
              <el-button size="small" @click="router.push(`/test/${row.id}`)">测试</el-button>
              <el-button size="small" @click="router.push(`/editor/${row.id}`)">编辑</el-button>
              <el-button size="small" @click="repair(row)">修复</el-button>
              <el-button size="small" text @click="quickExport(row)">导出</el-button>
              <el-button size="small" text type="danger" @click="remove(row)">删除</el-button>
            </div>
          </template>
        </el-table-column>
      </el-table>
      <div v-if="!filtered.length" class="empty-tip">暂无书源，先到“智能生成”页面输入网址生成一个吧。</div>
    </div>

    <el-dialog v-model="importDialog" title="导入 Legado 书源" width="640px">
      <div class="toolbar" style="margin-bottom: 10px">
        <el-button size="small" @click="pickFile">选择 JSON 文件</el-button>
        <input ref="fileInput" type="file" accept=".json,application/json" style="display: none" @change="onFileChange" />
        <span class="tiny">支持单个书源对象或书源数组，也支持直接粘贴 JSON。</span>
      </div>
      <el-input v-model="importText" type="textarea" :rows="12" placeholder="在此粘贴书源 JSON…" />
      <el-alert
        v-if="importResult"
        style="margin-top: 12px"
        :type="importResult.errors.length ? 'warning' : 'success'"
        :closable="false"
        show-icon
        :title="`导入 ${importResult.imported} 个，跳过 ${importResult.skipped} 个`"
      >
        <div v-for="err in importResult.errors" :key="err" class="tiny">· {{ err }}</div>
      </el-alert>
      <template #footer>
        <el-button @click="importDialog = false">关闭</el-button>
        <el-button type="primary" :loading="importing" @click="doImport">开始导入</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="exportDialog" title="导出书源 JSON" width="480px">
      <p class="muted">
        将导出 {{ selectedIds.length ? selectedIds.length : sources.length }} 个书源。默认不会写入 Cookie、API Key、登录配置等敏感信息。
      </p>
      <el-checkbox v-model="allowUnverified">允许导出未验证草稿（会加醒目标记）</el-checkbox>
      <template #footer>
        <el-button @click="exportDialog = false">取消</el-button>
        <el-button type="primary" @click="doExport">下载 JSON</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="batchDialog" title="批量检测结果" width="720px">
      <el-table v-loading="batchTesting" :data="batchResults" size="small">
        <el-table-column prop="source_id" label="ID" width="70" />
        <el-table-column prop="name" label="名称" min-width="160" />
        <el-table-column label="结果" width="120">
          <template #default="{ row }">
            <StatusTag :status="row.overall || (row.error ? 'failed' : 'untested')" />
          </template>
        </el-table-column>
        <el-table-column prop="error" label="错误" show-overflow-tooltip />
      </el-table>
      <template #footer>
        <el-button @click="batchDialog = false">关闭</el-button>
      </template>
    </el-dialog>
  </div>
</template>
