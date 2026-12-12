<script setup lang="ts">
import { computed } from 'vue'

const props = defineProps<{ status: string; label?: string }>()

const labels: Record<string, string> = {
  passed: '通过',
  partial: '部分通过',
  failed: '失败',
  untested: '未测试',
  not_applicable: '不适用',
  succeeded: '已完成',
  running: '进行中',
  pending: '等待中',
  cancelled: '已取消',
  verified: '已验证',
  draft: '草稿',
  ok: '正常',
}

const pillClass = computed(() => {
  const s = props.status
  if (s === 'passed' || s === 'succeeded' || s === 'verified' || s === 'ok') return 'status-passed'
  if (s === 'running' || s === 'pending') return 'status-running'
  if (s === 'failed') return 'status-failed'
  if (s === 'partial' || s === 'untested' || s === 'draft') return 'status-partial'
  return 'status-not_applicable'
})
</script>

<template>
  <span class="status-pill" :class="pillClass">
    <span class="status-dot"></span>
    {{ label || labels[status] || status }}
  </span>
</template>
