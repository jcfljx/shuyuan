<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api } from '@/api/client'
import StatusTag from '@/components/StatusTag.vue'
import type { GenerationResult } from '@/types'

const route = useRoute()
const router = useRouter()
const loading = ref(true)
const error = ref('')
const result = ref<GenerationResult | null>(null)

const site = computed(() => result.value?.site || null)

onMounted(async () => {
  try {
    const task = await api.getTask(String(route.params.taskId))
    result.value = task.result
    if (!task.result) error.value = '该任务没有分析结果'
  } catch (e) {
    error.value = e instanceof Error ? e.message : '加载失败'
  } finally {
    loading.value = false
  }
})

function fieldPercent(value: number) {
  return Math.round((value || 0) * 100)
}

function shortUrl(url: string) {
  return url.replace(/^https?:\/\//, '').slice(0, 90)
}

function orderModeLabel(mode?: string) {
  const labels: Record<string, string> = {
    normal: '正序',
    reversed: '整体倒序（- 反序）',
    leading_latest: '已剥离前置最新章节',
    volume_all_reversed: '分卷全倒序（受控重排）',
    volume_chapters_reversed: '卷内倒序（受控重排）',
    volume_blocks_reversed: '卷间倒序（受控重排）',
    page_local_reversed: '页内倒序（受控重排）',
    chapter_number_asc: '乱序按章号重排',
  }
  return labels[mode || 'normal'] || mode || '正序'
}
</script>

<template>
  <div v-loading="loading">
    <div class="panel">
      <div class="panel-title">
        <h2>网站分析</h2>
        <div class="toolbar">
          <el-button @click="router.push('/')">返回生成</el-button>
          <el-button v-if="result?.source_id" type="primary" @click="router.push(`/test/${result.source_id}?taskId=${result.task_id}`)">
            查看测试
          </el-button>
        </div>
      </div>
      <el-alert v-if="error" :title="error" type="error" show-icon :closable="false" />
      <template v-if="site">
        <div class="grid-3">
          <div class="stat"><div class="stat-label">网站名称</div><div class="stat-value">{{ site.site_name }}</div></div>
          <div class="stat"><div class="stat-label">根地址</div><div class="stat-value" style="font-size: 14px">{{ site.root_url }}</div></div>
          <div class="stat"><div class="stat-label">输入页类型</div><div class="stat-value">{{ site.page_type }}</div></div>
          <div class="stat"><div class="stat-label">编码</div><div class="stat-value">{{ site.encoding || '-' }}</div></div>
          <div class="stat"><div class="stat-label">访问状态</div><div class="stat-value">{{ site.reachable ? '可访问' : '不可访问' }}</div></div>
          <div class="stat"><div class="stat-label">样本页面</div><div class="stat-value">{{ site.samples.length }}</div></div>
        </div>

        <div class="chips" style="margin-top: 14px">
          <span v-for="note in site.notes.slice(0, 6)" :key="note" class="chip">{{ note }}</span>
        </div>
      </template>
    </div>

    <template v-if="site">
      <div class="grid-2">
        <section class="panel">
          <div class="panel-title"><h3>搜索接口</h3><StatusTag :status="site.search.supported ? 'passed' : 'failed'" /></div>
          <template v-if="site.search.supported">
            <div class="rule-field"><div class="rule-name">method</div><div>{{ site.search.method }}</div></div>
            <div class="rule-field"><div class="rule-name">action</div><div style="word-break: break-all">{{ site.search.action }}</div></div>
            <div class="rule-field"><div class="rule-name">searchUrl</div><div style="word-break: break-all">{{ site.search.search_url_template }}</div></div>
            <div class="rule-field" v-if="site.search.body_template"><div class="rule-name">POST body</div><div style="word-break: break-all">{{ site.search.body_template }}</div></div>
            <div class="rule-field"><div class="rule-name">结果数量</div><div>{{ site.search.result_count }}</div></div>
            <div class="rule-field"><div class="rule-name">分页参数</div><div>{{ site.search.page_param || '未发现' }}</div></div>
            <div style="margin-top: 10px">
              <div v-for="item in site.search.evidence" :key="item" class="tiny">· {{ item }}</div>
            </div>
          </template>
          <el-alert v-else type="warning" :closable="false" show-icon :title="site.search.error || '未发现搜索接口'" />
        </section>

        <section class="panel">
          <div class="panel-title"><h3>网站结构</h3></div>
          <div v-if="!site.structure.length" class="empty-tip">暂无结构数据</div>
          <div v-for="(edge, index) in site.structure" :key="index" style="padding: 5px 0; font-size: 12px; word-break: break-all">
            <span class="chip">{{ edge.relation }}</span>
            <span class="muted">{{ shortUrl(edge.from_url) }}</span>
            <span style="margin: 0 6px">→</span>
            <span>{{ shortUrl(edge.to_url) }}</span>
          </div>
        </section>
      </div>

      <section class="panel">
        <div class="panel-title"><h3>样本页面</h3><span class="tiny">共访问 {{ result?.requests_made }} 次</span></div>
        <el-table :data="site.samples" size="small" style="width: 100%">
          <el-table-column label="内容确认的用途" width="190">
            <template #default="{ row }">{{ row.roles?.length ? row.roles.join(' + ') : row.page_type }}</template>
          </el-table-column>
          <el-table-column prop="status" label="状态" width="80" />
          <el-table-column prop="encoding" label="编码" width="90" />
          <el-table-column prop="size" label="大小" width="90" />
          <el-table-column prop="url" label="URL" show-overflow-tooltip />
          <el-table-column label="浏览器" width="80">
            <template #default="{ row }">{{ row.used_browser ? '是' : '否' }}</template>
          </el-table-column>
        </el-table>
      </section>

      <section class="panel">
        <div class="panel-title"><h3>详情字段候选规则</h3></div>
        <el-table :data="site.detail.fields" size="small" style="width: 100%">
          <el-table-column prop="field" label="字段" width="110" />
          <el-table-column prop="rule" label="最终规则" show-overflow-tooltip min-width="240" />
          <el-table-column label="置信度" width="130">
            <template #default="{ row }">
              <el-progress :percentage="fieldPercent(row.confidence)" :stroke-width="8" />
            </template>
          </el-table-column>
          <el-table-column label="候选数" width="90">
            <template #default="{ row }">{{ row.candidates.length }}</template>
          </el-table-column>
        </el-table>
        <div class="grid-2" style="margin-top: 14px">
          <div>
            <div class="tiny">书名 / 作者</div>
            <div>{{ site.detail.name }} / {{ site.detail.author }}</div>
            <div class="tiny" style="margin-top: 6px">分类 / 状态</div>
            <div>{{ site.detail.kind }} / {{ site.detail.serial_status }}</div>
          </div>
          <div>
            <div class="tiny">简介</div>
            <div style="line-height: 1.8; font-size: 13px">{{ site.detail.intro }}</div>
          </div>
        </div>
      </section>

      <div class="grid-2">
        <section class="panel">
          <div class="panel-title"><h3>章节目录</h3><StatusTag :status="site.toc.chapter_count >= 2 ? 'passed' : 'failed'" /></div>
          <p class="muted">
            共 {{ site.toc.chapter_count }} 章
            <template v-if="site.toc.volume_count"> · {{ site.toc.volume_count }} 卷</template>
            <template v-if="site.toc.paginated">
              · 已合并 {{ site.toc.merged_pages || 1 }} 页{{ site.toc.pagination_complete === false ? '（受预算截断）' : '' }}
            </template>
            <template v-if="site.toc.order_mode && site.toc.order_mode !== 'normal'">
              · {{ orderModeLabel(site.toc.order_mode) }}
            </template>
            ，目录 URL：{{ site.toc.url }}
          </p>
          <ol class="toc-list">
            <li v-for="(chapter, idx) in site.toc.first_chapters" :key="chapter.url || `vol-${idx}`">
              <span v-if="chapter.is_volume" class="chip" style="margin-right: 6px">卷</span>{{ chapter.title }}
            </li>
          </ol>
          <p v-if="site.toc.notes.length" class="tiny">{{ site.toc.notes.join('；') }}</p>
        </section>

        <section class="panel">
          <div class="panel-title"><h3>正文样本</h3><StatusTag :status="site.content.validated ? 'passed' : 'failed'" /></div>
          <p class="muted">{{ site.content.title }} · {{ site.content.char_count }} 字 · {{ site.content.paragraph_count }} 段</p>
          <div class="preview-text">{{ site.content.cleaned_preview || site.content.preview }}</div>
          <p v-for="note in site.content.notes || []" :key="note" class="tiny">{{ note }}</p>
          <p v-if="site.content.noise_rules.length" class="tiny" style="margin-top: 8px">
            净化规则：{{ site.content.noise_rules.join(' | ') }}
          </p>
        </section>
      </div>

      <section class="panel" v-if="site.explore.kinds.length">
        <div class="panel-title"><h3>发现分类</h3><StatusTag :status="site.explore.supported ? 'passed' : 'partial'" /></div>
        <div class="chips">
          <span v-for="kind in site.explore.kinds" :key="kind.url" class="chip">{{ kind.name }}</span>
        </div>
      </section>
    </template>
  </div>
</template>
