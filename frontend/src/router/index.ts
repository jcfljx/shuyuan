import { createRouter, createWebHistory } from 'vue-router'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    {
      path: '/',
      name: 'home',
      component: () => import('@/views/HomeView.vue'),
      meta: { title: '智能生成' },
    },
    {
      path: '/analysis/:taskId',
      name: 'analysis',
      component: () => import('@/views/AnalysisView.vue'),
      meta: { title: '网站分析' },
    },
    {
      path: '/test/:sourceId',
      name: 'test',
      component: () => import('@/views/TestView.vue'),
      meta: { title: '书源测试' },
    },
    {
      path: '/editor/:sourceId',
      name: 'editor',
      component: () => import('@/views/EditorView.vue'),
      meta: { title: '书源编辑器' },
    },
    {
      path: '/sources',
      name: 'sources',
      component: () => import('@/views/SourcesView.vue'),
      meta: { title: '书源管理' },
    },
    {
      path: '/settings',
      name: 'settings',
      component: () => import('@/views/SettingsView.vue'),
      meta: { title: '设置' },
    },
    { path: '/:pathMatch(.*)*', redirect: '/' },
  ],
  scrollBehavior() {
    return { top: 0 }
  },
})

router.afterEach((to) => {
  const title = (to.meta.title as string) || '智能书源生成器'
  document.title = `${title} - 智能书源生成器`
})

export default router
