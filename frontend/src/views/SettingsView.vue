<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api } from '@/api/client'
import { useAppStore } from '@/stores/app'

const appStore = useAppStore()
const loading = ref(true)
const saving = ref(false)
const testingAi = ref(false)
const apiKeyInput = ref('')

const form = reactive({
  request_timeout: 15,
  max_retries: 2,
  max_requests_per_task: 60,
  min_request_interval: 0.8,
  max_concurrency_per_host: 2,
  auto_repair_rounds: 3,
  enable_explore: true,
  enable_auto_repair: true,
  enable_auto_test: true,
  enable_browser: true,
  browser_timeout: 25,
  test_mode: false,
  allowed_hosts_text: '127.0.0.1:18080,localhost:18080',
  log_level: 'INFO',
  theme: 'light' as 'light' | 'dark',
  ai_provider: 'none',
  ai_base_url: 'https://api.openai.com/v1',
  ai_model: 'gpt-4o-mini',
  ai_timeout: 60,
  ai_max_tokens: 2000,
  ai_temperature: 0.1,
})

onMounted(async () => {
  try {
    if (!appStore.settings) await appStore.load()
    const settings = appStore.settings
    if (settings) {
      Object.assign(form, {
        request_timeout: settings.request_timeout,
        max_retries: settings.max_retries,
        max_requests_per_task: settings.max_requests_per_task,
        min_request_interval: settings.min_request_interval,
        max_concurrency_per_host: settings.max_concurrency_per_host,
        auto_repair_rounds: settings.auto_repair_rounds,
        enable_explore: settings.enable_explore,
        enable_auto_repair: settings.enable_auto_repair,
        enable_auto_test: settings.enable_auto_test,
        enable_browser: settings.enable_browser,
        browser_timeout: settings.browser_timeout,
        test_mode: settings.test_mode,
        allowed_hosts_text: (settings.allowed_test_hosts || []).join(','),
        log_level: settings.log_level,
        theme: settings.theme,
        ai_provider: settings.ai.provider,
        ai_base_url: settings.ai.base_url,
        ai_model: settings.ai.model,
        ai_timeout: settings.ai.timeout,
        ai_max_tokens: settings.ai.max_tokens,
        ai_temperature: settings.ai.temperature,
      })
    }
  } finally {
    loading.value = false
  }
})

function onProviderChange(provider: string) {
  if (provider === 'deepseek') {
    form.ai_base_url = 'https://api.deepseek.com/v1'
    form.ai_model = 'deepseek-chat'
  } else if (provider === 'ollama') {
    form.ai_base_url = 'http://127.0.0.1:11434'
    form.ai_model = 'qwen2.5:7b'
  } else if (provider === 'openai') {
    form.ai_base_url = 'https://api.openai.com/v1'
    form.ai_model = 'gpt-4o-mini'
  }
}

async function save() {
  if (form.test_mode && !appStore.isTestMode) {
    try {
      await ElMessageBox.confirm(
        '隔离测试模式允许访问本地白名单主机（如 fixtures 测试站），仅用于开发测试。生产环境请保持关闭。确定开启？',
        '开启隔离测试模式',
        { type: 'warning' },
      )
    } catch {
      form.test_mode = false
      return
    }
  }
  saving.value = true
  try {
    const payload: Record<string, unknown> = {
      request_timeout: form.request_timeout,
      max_retries: form.max_retries,
      max_requests_per_task: form.max_requests_per_task,
      min_request_interval: form.min_request_interval,
      max_concurrency_per_host: form.max_concurrency_per_host,
      auto_repair_rounds: form.auto_repair_rounds,
      enable_explore: form.enable_explore,
      enable_auto_repair: form.enable_auto_repair,
      enable_auto_test: form.enable_auto_test,
      enable_browser: form.enable_browser,
      browser_timeout: form.browser_timeout,
      test_mode: form.test_mode,
      allowed_test_hosts: form.allowed_hosts_text
        .split(',')
        .map((item) => item.trim())
        .filter(Boolean),
      log_level: form.log_level,
      theme: form.theme,
      ai: {
        provider: form.ai_provider,
        base_url: form.ai_base_url,
        model: form.ai_model,
        timeout: form.ai_timeout,
        max_tokens: form.ai_max_tokens,
        temperature: form.ai_temperature,
      },
    }
    if (apiKeyInput.value.trim()) {
      ;(payload.ai as Record<string, unknown>).api_key = apiKeyInput.value.trim()
    }
    await appStore.save(payload)
    apiKeyInput.value = ''
    appStore.setTheme(form.theme)
    ElMessage.success('设置已保存')
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '保存失败')
  } finally {
    saving.value = false
  }
}

async function testAi() {
  testingAi.value = true
  try {
    const result = await api.testAI()
    if (result.ok) ElMessage.success(`AI 可用（${result.latency_ms} ms）`)
    else ElMessage.warning(`AI 不可用：${result.message}`)
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '测试失败')
  } finally {
    testingAi.value = false
  }
}

function setTheme(theme: 'light' | 'dark') {
  form.theme = theme
  appStore.setTheme(theme)
}
</script>

<template>
  <div v-loading="loading">
    <section class="panel">
      <div class="panel-title">
        <h2>设置</h2>
        <el-button type="primary" :loading="saving" @click="save">保存设置</el-button>
      </div>

      <h3>网络访问</h3>
      <div class="grid-3">
        <el-form-item label="请求超时（秒）">
          <el-input-number v-model="form.request_timeout" :min="3" :max="60" :step="1" />
        </el-form-item>
        <el-form-item label="最大重试次数">
          <el-input-number v-model="form.max_retries" :min="0" :max="5" />
        </el-form-item>
        <el-form-item label="单任务最大请求数">
          <el-input-number v-model="form.max_requests_per_task" :min="10" :max="200" />
        </el-form-item>
        <el-form-item label="同域名请求间隔（秒）">
          <el-input-number v-model="form.min_request_interval" :min="0" :max="10" :step="0.1" />
        </el-form-item>
        <el-form-item label="同域名并发上限">
          <el-input-number v-model="form.max_concurrency_per_host" :min="1" :max="5" />
        </el-form-item>
        <el-form-item label="自动修复最大轮次">
          <el-input-number v-model="form.auto_repair_rounds" :min="0" :max="3" />
        </el-form-item>
      </div>
      <div class="grid-3">
        <el-form-item label="默认开启自动测试">
          <el-switch v-model="form.enable_auto_test" />
        </el-form-item>
        <el-form-item label="默认开启自动修复">
          <el-switch v-model="form.enable_auto_repair" />
        </el-form-item>
        <el-form-item label="默认生成发现规则">
          <el-switch v-model="form.enable_explore" />
        </el-form-item>
        <el-form-item label="动态页面自动使用浏览器">
          <el-switch v-model="form.enable_browser" />
          <div class="tiny">安装版已内置组件，使用电脑上的 Edge 或 Chrome；仅在普通请求缺少内容时启用</div>
        </el-form-item>
        <el-form-item label="浏览器超时（秒）">
          <el-input-number v-model="form.browser_timeout" :min="5" :max="90" />
        </el-form-item>
        <el-form-item label="日志级别">
          <el-select v-model="form.log_level" style="width: 140px">
            <el-option label="DEBUG" value="DEBUG" />
            <el-option label="INFO" value="INFO" />
            <el-option label="WARNING" value="WARNING" />
            <el-option label="ERROR" value="ERROR" />
          </el-select>
        </el-form-item>
      </div>

      <el-divider />
      <h3>AI 辅助（可选）</h3>
      <div class="grid-3">
        <el-form-item label="AI Provider">
          <el-select v-model="form.ai_provider" style="width: 200px" @change="onProviderChange">
            <el-option label="不使用 AI" value="none" />
            <el-option label="OpenAI" value="openai" />
            <el-option label="OpenAI 兼容" value="openai_compatible" />
            <el-option label="DeepSeek" value="deepseek" />
            <el-option label="Ollama 本地" value="ollama" />
          </el-select>
        </el-form-item>
        <el-form-item label="API Base URL">
          <el-input v-model="form.ai_base_url" placeholder="https://api.openai.com/v1" />
        </el-form-item>
        <el-form-item label="模型名称">
          <el-input v-model="form.ai_model" placeholder="gpt-4o-mini / deepseek-chat / qwen2.5:7b" />
        </el-form-item>
        <el-form-item label="API Key">
          <el-input v-model="apiKeyInput" type="password" show-password autocomplete="off" :placeholder="appStore.apiKeyMasked ? `已保存：${appStore.apiKeyMasked}（留空不修改）` : '未配置'" />
        </el-form-item>
        <el-form-item label="AI 请求超时（秒）">
          <el-input-number v-model="form.ai_timeout" :min="10" :max="180" />
        </el-form-item>
        <el-form-item label="最大输出 token">
          <el-input-number v-model="form.ai_max_tokens" :min="256" :max="8000" :step="128" />
        </el-form-item>
      </div>
      <div class="toolbar">
        <el-button :loading="testingAi" @click="testAi">测试 AI 连通性</el-button>
        <span class="tiny">API Key 仅保存在本机 data/secrets.json，不会出现在日志或导出文件中。</span>
      </div>

      <el-divider />
      <h3>隔离测试模式</h3>
      <el-alert
        type="warning"
        :closable="false"
        show-icon
        title="默认关闭。开启后仅允许访问下方白名单中的本机测试站，用于自动化测试；不会关闭生产模式的 SSRF 防护。"
        style="margin-bottom: 12px"
      />
      <div class="grid-2">
        <el-form-item label="开启隔离测试模式">
          <el-switch v-model="form.test_mode" />
        </el-form-item>
        <el-form-item label="允许的本地主机（逗号分隔）">
          <el-input v-model="form.allowed_hosts_text" placeholder="127.0.0.1:18080,localhost:18080" />
        </el-form-item>
      </div>

      <el-divider />
      <h3>界面</h3>
      <div class="grid-3">
        <el-form-item label="主题">
          <el-radio-group v-model="form.theme" @change="(v: string | number | boolean) => setTheme(v as 'light' | 'dark')">
            <el-radio-button label="light">浅色</el-radio-button>
            <el-radio-button label="dark">深色</el-radio-button>
          </el-radio-group>
        </el-form-item>
      </div>

      <div class="toolbar" style="margin-top: 16px">
        <el-button type="primary" :loading="saving" @click="save">保存设置</el-button>
        <span class="tiny">目标阅读版本：3.25 · 本工具不保证支持所有小说网站</span>
      </div>
    </section>
  </div>
</template>
