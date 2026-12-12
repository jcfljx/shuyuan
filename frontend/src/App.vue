<script setup lang="ts">
import { computed, onMounted } from 'vue'
import { useRoute } from 'vue-router'
import { useAppStore } from '@/stores/app'

const appStore = useAppStore()
const route = useRoute()

const navs = [
  { path: '/', name: '智能生成', icon: 'MagicStick' },
  { path: '/sources', name: '书源管理', icon: 'Collection' },
  { path: '/settings', name: '设置', icon: 'Setting' },
]

const activePath = computed(() => {
  if (route.path.startsWith('/sources') || route.path.startsWith('/editor') || route.path.startsWith('/test'))
    return '/sources'
  if (route.path.startsWith('/settings')) return '/settings'
  return '/'
})

const pageTitle = computed(() => (route.meta.title as string) || '智能书源生成器')
const healthy = computed(() => appStore.health?.status === 'ok')

onMounted(() => {
  appStore.load()
})
</script>

<template>
  <div class="app-shell">
    <aside class="app-aside">
      <div class="brand">
        <div class="brand-logo">书</div>
        <div>
          <div class="brand-title">智能书源生成器</div>
          <div class="brand-sub">Legado 3.25 Studio</div>
        </div>
      </div>

      <nav class="nav-menu">
        <router-link
          v-for="nav in navs"
          :key="nav.path"
          :to="nav.path"
          class="nav-item"
          :class="{ active: activePath === nav.path }"
        >
          <el-icon :size="18"><component :is="nav.icon" /></el-icon>
          <span>{{ nav.name }}</span>
        </router-link>
      </nav>

      <div class="aside-footer">
        <div class="aside-badge">
          <span class="health-dot" :class="healthy ? 'ok' : 'bad'"></span>
          <span>目标版本 · 阅读 3.25</span>
        </div>
        <div>本地运行 · 仅监听 127.0.0.1</div>
        <div>不上传书源、不保存登录态</div>
        <div v-if="appStore.isTestMode" style="color: var(--warn); margin-top: 6px; font-weight: 600">
          ● 隔离测试模式已开启
        </div>
      </div>
    </aside>

    <div class="app-main">
      <header class="app-header">
        <div class="header-title">{{ pageTitle }}</div>
        <div class="header-actions">
          <span class="health-badge">
            <span class="health-dot" :class="healthy ? 'ok' : 'bad'"></span>
            {{ healthy ? '服务运行中' : '未连接后端' }}
            <template v-if="appStore.health"> · v{{ appStore.health.version }}</template>
          </span>
          <el-tooltip :content="`切换到${appStore.theme === 'light' ? '深色' : '浅色'}主题`">
            <el-button circle plain @click="appStore.toggleTheme()">
              <el-icon :size="17">
                <Moon v-if="appStore.theme === 'light'" />
                <Sunny v-else />
              </el-icon>
            </el-button>
          </el-tooltip>
        </div>
      </header>

      <main class="content">
        <router-view v-slot="{ Component }">
          <transition name="page-fade" mode="out-in">
            <component :is="Component" />
          </transition>
        </router-view>
      </main>
    </div>
  </div>
</template>
