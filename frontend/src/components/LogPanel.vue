<script setup lang="ts">
import { nextTick, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import type { LogLine } from '@/types'

const props = defineProps<{ logs: LogLine[]; maxHeight?: string }>()
const box = ref<HTMLElement | null>(null)

watch(
  () => props.logs.length,
  async () => {
    await nextTick()
    if (box.value) box.value.scrollTop = box.value.scrollHeight
  },
)

function levelClass(level: string) {
  return level === 'success' || level === 'warning' || level === 'error' ? `log-${level}` : ''
}

function copyLogs() {
  if (!props.logs.length) return
  const text = props.logs.map((l) => `[${l.time}] [${l.level}] ${l.message}`).join('\n')
  navigator.clipboard
    .writeText(text)
    .then(() => ElMessage.success('日志已复制'))
    .catch(() => ElMessage.error('复制失败'))
}
</script>

<template>
  <div class="terminal-shell">
    <div class="terminal-header">
      <div class="terminal-dots">
        <span class="terminal-dot" style="background: #f87171"></span>
        <span class="terminal-dot" style="background: #fbbf24"></span>
        <span class="terminal-dot" style="background: #4ade80"></span>
        <span class="terminal-title" style="margin-left: 8px">实时分析日志 · {{ logs.length }} 条</span>
      </div>
      <el-button v-if="logs.length" size="small" link style="color: #94a3b8" @click="copyLogs">
        复制日志
      </el-button>
    </div>
    <div ref="box" class="log-box" :style="{ maxHeight: maxHeight || '320px' }">
      <div v-if="!logs.length" class="muted">等待输出日志…</div>
      <div v-for="(line, index) in logs" :key="index" class="log-line" :class="levelClass(line.level)">
        <span class="log-time">{{ line.time }}</span>{{ line.message }}
      </div>
    </div>
  </div>
</template>
