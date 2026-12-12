import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import { api, ApiError } from '@/api/client'
import type { HealthResponse, SettingsData, SettingsView, SystemInfo } from '@/types'

const THEME_KEY = 'legado-generator-theme'

export const useAppStore = defineStore('app', () => {
  const settings = ref<SettingsData | null>(null)
  const apiKeyMasked = ref('')
  const aiAvailable = ref(false)
  const health = ref<HealthResponse | null>(null)
  const systemInfo = ref<SystemInfo | null>(null)
  const theme = ref<'light' | 'dark'>(
    (localStorage.getItem(THEME_KEY) as 'light' | 'dark') || 'light',
  )
  const loading = ref(false)

  const isTestMode = computed(() => Boolean(settings.value?.test_mode))
  const themeLabel = computed(() => (theme.value === 'light' ? '浅色' : '深色'))

  function applyTheme() {
    const root = document.documentElement
    root.classList.toggle('dark', theme.value === 'dark')
    root.dataset.theme = theme.value
    localStorage.setItem(THEME_KEY, theme.value)
  }

  function toggleTheme() {
    theme.value = theme.value === 'light' ? 'dark' : 'light'
    applyTheme()
  }

  function applySettings(view: SettingsView) {
    settings.value = view.settings
    apiKeyMasked.value = view.api_key_masked
    aiAvailable.value = view.ai_available
    if (view.settings.theme && view.settings.theme !== theme.value) {
      theme.value = view.settings.theme
      applyTheme()
    }
  }

  async function load() {
    loading.value = true
    try {
      const [settingView, healthInfo, info] = await Promise.all([
        api.getSettings(),
        api.health(),
        api.info(),
      ])
      applySettings(settingView)
      health.value = healthInfo
      systemInfo.value = info
      if (settingView.settings.theme) {
        theme.value = settingView.settings.theme
      }
      applyTheme()
    } catch (error) {
      if (error instanceof ApiError) {
        health.value = null
      }
    } finally {
      loading.value = false
    }
  }

  async function save(payload: Record<string, unknown>) {
    const view = await api.updateSettings(payload)
    applySettings(view)
    return view
  }

  function setTheme(next: 'light' | 'dark') {
    theme.value = next
    applyTheme()
  }

  return {
    settings,
    apiKeyMasked,
    aiAvailable,
    health,
    systemInfo,
    theme,
    themeLabel,
    isTestMode,
    loading,
    load,
    save,
    toggleTheme,
    setTheme,
  }
})
