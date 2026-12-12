import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import { api } from '@/api/client'
import type { LogLine, TaskState } from '@/types'

function initialTask(): TaskState {
  return {
    id: '',
    status: 'pending',
    stage: 'created',
    progress: 0,
    message: '',
    created_at: '',
    updated_at: '',
    url: '',
    logs: [],
    result: null,
    error: '',
  }
}

export const useTaskStore = defineStore('task', () => {
  const task = ref<TaskState | null>(null)
  const logs = ref<LogLine[]>([])
  const connected = ref(false)
  const starting = ref(false)
  let source: EventSource | null = null

  const active = computed(
    () => Boolean(task.value) && ['pending', 'running'].includes(task.value!.status),
  )
  const progress = computed(() => Math.round((task.value?.progress || 0) * 100))
  const result = computed(() => task.value?.result || null)

  function reset() {
    disconnect()
    task.value = null
    logs.value = []
  }

  function mergeState(state: TaskState) {
    task.value = state
    logs.value = state.logs || []
  }

  function appendLog(line: LogLine) {
    logs.value.push(line)
    if (logs.value.length > 500) logs.value = logs.value.slice(-500)
    if (task.value) task.value.message = line.message
  }

  function disconnect() {
    if (source) {
      source.close()
      source = null
    }
    connected.value = false
  }

  function connect(taskId: string) {
    disconnect()
    connected.value = true
    source = new EventSource(`/api/tasks/${taskId}/events`)
    source.addEventListener('log', (event) => {
      try {
        const data = JSON.parse((event as MessageEvent).data) as {
          message: string
          level: LogLine['level']
          stage: string
        }
        appendLog({
          time: new Date().toLocaleTimeString('zh-CN', { hour12: false }),
          level: data.level as LogLine['level'],
          message: data.message,
          stage: data.stage,
        })
      } catch {
        /* ignore */
      }
    })
    source.addEventListener('progress', (event) => {
      try {
        const data = JSON.parse((event as MessageEvent).data) as {
          progress: number
          stage: string
          message: string
        }
        if (task.value) {
          task.value.progress = data.progress
          task.value.stage = data.stage
          if (data.message) task.value.message = data.message
        }
      } catch {
        /* ignore */
      }
    })
    source.addEventListener('stage', (event) => {
      try {
        const data = JSON.parse((event as MessageEvent).data) as { stage: string }
        if (task.value) task.value.stage = data.stage
      } catch {
        /* ignore */
      }
    })
    source.addEventListener('done', async () => {
      disconnect()
      try {
        const state = await api.getTask(taskId)
        mergeState(state)
      } catch {
        /* ignore */
      }
    })
    source.onerror = async () => {
      disconnect()
      try {
        const state = await api.getTask(taskId)
        mergeState(state)
      } catch {
        /* ignore */
      }
    }
  }

  async function start(
    url: string,
    options: Record<string, unknown>,
    assist?: { site_url: string; page_type: string; html: string; encoding: string },
    harPages?: import('@/types').HarPage[],
    harOnly = false,
  ) {
    reset()
    starting.value = true
    try {
      const response = await api.generate({
        url,
        options,
        assist,
        har_pages: harPages,
        har_only: harOnly,
      })
      mergeState({ ...initialTask(), id: response.task_id, status: 'pending', url })
      connect(response.task_id)
      return response.task_id
    } finally {
      starting.value = false
    }
  }

  async function loadTask(taskId: string) {
    reset()
    const state = await api.getTask(taskId)
    mergeState(state)
    if (['pending', 'running'].includes(state.status)) {
      connect(taskId)
    }
    return state
  }

  async function cancel() {
    if (!task.value) return
    await api.cancelTask(task.value.id)
    disconnect()
    task.value.status = 'cancelled'
  }

  return {
    task,
    logs,
    connected,
    starting,
    active,
    progress,
    result,
    reset,
    start,
    loadTask,
    cancel,
    connect,
    disconnect,
  }
})
