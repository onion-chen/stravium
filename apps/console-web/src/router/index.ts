import { createRouter, createWebHistory, type RouteRecordRaw } from 'vue-router'
import { formatDocumentTitle } from '@/config/brand'
import { useAuthStore } from '@/stores/auth'
import { registerUnauthorizedHandler } from '@/utils/http'
import { DATASET_CATEGORY_PAGES, GEOLOGY_WORKSPACE_ROUTES } from '@/utils/gisMeta'

const routes: RouteRecordRaw[] = [
  {
    path: '/login',
    name: 'login',
    component: () => import('@/views/LoginView.vue'),
    meta: { public: true, title: '登录' },
  },
  {
    // 旧版匿名入口已下线：保留旧书签重定向到控制台内置「图层预览」，
    // 由 ConsoleLayout 的 requiresAuth 守卫保护，未登录访问会先跳转登录页。
    path: '/explore',
    redirect: (to) => ({
      path: '/layers/preview',
      query: to.query,
      hash: to.hash,
    }),
  },
  {
    path: '/',
    component: () => import('@/layouts/ConsoleLayout.vue'),
    meta: { requiresAuth: true },
    children: [
      {
        path: '',
        name: 'dashboard',
        component: () => import('@/views/DashboardView.vue'),
        meta: { title: '工作台概览' },
      },
      {
        path: 'datasets',
        redirect: DATASET_CATEGORY_PAGES.vector.route,
        meta: { title: '数据集管理' },
      },
      {
        path: 'datasets/vector',
        name: DATASET_CATEGORY_PAGES.vector.routeName,
        component: () => import('@/views/DatasetsView.vue'),
        meta: { title: DATASET_CATEGORY_PAGES.vector.title, category: 'vector' },
      },
      {
        path: 'datasets/imagery',
        name: DATASET_CATEGORY_PAGES.imagery.routeName,
        component: () => import('@/views/DatasetsView.vue'),
        meta: { title: DATASET_CATEGORY_PAGES.imagery.title, category: 'imagery' },
      },
      {
        path: 'datasets/terrain',
        name: DATASET_CATEGORY_PAGES.terrain.routeName,
        component: () => import('@/views/DatasetsView.vue'),
        meta: { title: DATASET_CATEGORY_PAGES.terrain.title, category: 'terrain' },
      },
      {
        path: 'datasets/model_3d',
        name: DATASET_CATEGORY_PAGES.model_3d.routeName,
        component: () => import('@/views/DatasetsView.vue'),
        meta: { title: DATASET_CATEGORY_PAGES.model_3d.title, category: 'model_3d' },
      },
      {
        // v1.7：three_model 资产类别合并进 model_3d；保留旧书签重定向
        path: 'datasets/three_model',
        redirect: (to) => ({
          path: DATASET_CATEGORY_PAGES.model_3d.route,
          query: to.query,
          hash: to.hash,
        }),
      },
      {
        path: 'datasets/gravity_field',
        name: DATASET_CATEGORY_PAGES.gravity_field.routeName,
        component: () => import('@/views/DatasetsView.vue'),
        meta: { title: DATASET_CATEGORY_PAGES.gravity_field.title, category: 'gravity_field' },
      },
      {
        path: 'datasets/geology',
        name: DATASET_CATEGORY_PAGES.geology.routeName,
        component: () => import('@/views/GeologyWorkspaceView.vue'),
        meta: {
          title: DATASET_CATEGORY_PAGES.geology.title,
          category: 'geology',
          geologyTab: 'datasets',
        },
      },
      {
        // 地质模型工作区：数据集、地质建模、配色贴图作为同一分类下的页签子路由。
        path: 'datasets/geology/modeling',
        name: 'geology-modeling',
        component: () => import('@/views/GeologyWorkspaceView.vue'),
        meta: { title: '地质建模', category: 'geology', geologyTab: 'modeling' },
      },
      {
        path: 'datasets/geology/styles',
        name: 'geology-styles',
        component: () => import('@/views/GeologyWorkspaceView.vue'),
        meta: { title: '配色贴图', category: 'geology', geologyTab: 'styles' },
      },
      {
        // 旧书签兼容：原地重定向到数据集管理内的地质模型工作区，保留 query / hash。
        path: 'geo',
        redirect: (to) => ({
          path: GEOLOGY_WORKSPACE_ROUTES.datasets,
          query: to.query,
          hash: to.hash,
        }),
      },
      {
        path: 'geo/modeling',
        redirect: (to) => ({
          path: GEOLOGY_WORKSPACE_ROUTES.modeling,
          query: to.query,
          hash: to.hash,
        }),
      },
      {
        path: 'geo/styles',
        redirect: (to) => ({
          path: GEOLOGY_WORKSPACE_ROUTES.styles,
          query: to.query,
          hash: to.hash,
        }),
      },
      {
        path: 'jobs',
        name: 'jobs',
        component: () => import('@/views/JobsView.vue'),
        meta: { title: '任务中心' },
      },
      {
        // 旧版「数据工坊」已并入统一数据工坊 /toolbox；保留旧书签兼容，原地重定向并携带 query / hash。
        path: 'processing',
        redirect: (to) => ({
          path: '/toolbox',
          query: to.query,
          hash: to.hash,
        }),
      },
      {
        path: 'toolbox',
        name: 'toolbox',
        component: () => import('@/views/ToolboxView.vue'),
        meta: { title: '数据工坊' },
      },
      {
        path: 'layers',
        name: 'layers',
        component: () => import('@/views/LayersView.vue'),
        meta: { title: '图层服务' },
      },
      {
        // 必须放在 layers/new 与 layers/:id 之前，避免 /layers/preview 被动态段吞掉
        path: 'layers/preview',
        name: 'layer-preview',
        component: () => import('@/views/LayerPreviewView.vue'),
        meta: { title: '图层预览' },
      },
      {
        path: 'layers/new',
        name: 'layer-new',
        component: () => import('@/views/LayerEditorView.vue'),
        meta: { title: '新建图层' },
      },
      {
        path: 'layers/:id',
        name: 'layer-edit',
        component: () => import('@/views/LayerEditorView.vue'),
        meta: { title: '编辑图层' },
      },
      {
        path: 'api-keys',
        name: 'api-keys',
        component: () => import('@/views/ApiKeysView.vue'),
        meta: { title: 'API Key 管理' },
      },
    ],
  },
  {
    path: '/:pathMatch(.*)*',
    redirect: '/',
  },
]

const router = createRouter({
  history: createWebHistory(import.meta.env.BASE_URL),
  routes,
})

registerUnauthorizedHandler((currentPath) => {
  const authStore = useAuthStore()
  authStore.logout()
  if (router.currentRoute.value.path !== '/login') {
    router.replace({
      path: '/login',
      query: currentPath && currentPath !== '/' ? { redirect: currentPath } : undefined,
    })
  }
})

router.beforeEach(async (to) => {
  const authStore = useAuthStore()
  authStore.syncFromStorage()

  document.title = formatDocumentTitle(to.meta.title)

  if (to.path === '/login' && authStore.isAuthenticated) {
    const redirect = typeof to.query.redirect === 'string' ? to.query.redirect : '/'
    return redirect.startsWith('/') && !redirect.startsWith('/login') ? redirect : '/'
  }

  if (to.meta.public) {
    return true
  }

  if (!authStore.isAuthenticated) {
    return {
      path: '/login',
      query: to.fullPath && to.fullPath !== '/' ? { redirect: to.fullPath } : undefined,
    }
  }

  if (!authStore.meLoaded) {
    try {
      await authStore.fetchMe()
    } catch {
      authStore.logout()
      return {
        path: '/login',
        query: to.fullPath && to.fullPath !== '/' ? { redirect: to.fullPath } : undefined,
      }
    }
  }

  return true
})

export default router
