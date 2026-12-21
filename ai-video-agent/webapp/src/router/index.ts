import { createRouter, createWebHashHistory } from 'vue-router';
import { useSession } from '../stores/session';

const routes = [
  { path: '/login', component: () => import('../pages/LoginPage.vue') },
  { path: '/m', component: () => import('../pages/MobilePage.vue') },
  {
    path: '/',
    component: () => import('../pages/WorkbenchLayout.vue'),
    children: [
      { path: '', component: () => import('../pages/HomePage.vue') },
      { path: 'project/:id/step/:n', component: () => import('../pages/StepPage.vue') },
      { path: 'avatars', component: () => import('../pages/AvatarsPage.vue') },
      { path: 'voices', component: () => import('../pages/VoicesPage.vue') },
      { path: 'assets', component: () => import('../pages/AssetsPage.vue') },
      { path: 'models', component: () => import('../pages/ModelsPage.vue') },
      { path: 'history', component: () => import('../pages/HistoryPage.vue') },
      { path: 'shop', component: () => import('../pages/ShopPage.vue') },
      { path: 'me', component: () => import('../pages/MinePage.vue') },
      { path: 'admin', component: () => import('../pages/AdminPage.vue') },
      { path: 'settings', component: () => import('../pages/SettingsPage.vue') },
    ],
  },
  { path: '/:pathMatch(.*)*', redirect: '/' },
];

export const router = createRouter({
  history: createWebHashHistory(),
  routes,
});

// 路由守卫：登录 → 本机授权（登录页内分步）→ 业务页
router.beforeEach(async (to) => {
  const s = useSession();
  await s.boot();
  if (to.path === '/login') return true;
  if (!s.logged_in) return { path: '/login' };
  if (!s.licensed) return { path: '/login' };
  if (to.path === '/admin' && s.role !== 'admin') return { path: '/' };
  return true;
});
