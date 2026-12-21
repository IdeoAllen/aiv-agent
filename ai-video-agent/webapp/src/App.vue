<script setup lang="ts">
import { onBeforeUnmount, onMounted } from 'vue';
import { useRouter } from 'vue-router';
import { useSession } from './stores/session';
import { transition } from './stores/transition';
import AuthTransition from './components/AuthTransition.vue';
import LoadingMask from './components/LoadingMask.vue';
const s = useSession();
const router = useRouter();

/** 余额不足：任何入口被拦都统一提示并把人带到充值页，用户不必自己找 */
function onNeedRecharge(e: Event) {
  const msg = (e as CustomEvent).detail || '积分不足，请先充值';
  s.say(msg, 'error');
  void router.push('/shop');
}
/** 界面版本自检：磁盘上的前端比窗口里的新（程序更新过、旧窗口还开着）就强制刷新。 */
async function ensureFreshUi() {
  try {
    const r = await fetch('/api/health', { cache: 'no-store' });
    const want = String((await r.json())?.ui_entry || '');
    if (!want) return;
    const cur = [...document.querySelectorAll('script[src]')]
      .map((el) => (el as HTMLScriptElement).getAttribute('src') || '')
      .find((src) => src.includes('assets/index-')) || '';
    const name = (p: string) => p.split('/').pop() || '';
    if (cur && name(cur) !== name(want) && !sessionStorage.getItem('aiv-ui-reloaded')) {
      sessionStorage.setItem('aiv-ui-reloaded', '1');
      location.reload();
    }
  } catch { /* 后端还没起来时不阻塞页面 */ }
}

onMounted(() => {
  window.addEventListener('aiv-need-recharge', onNeedRecharge);
  void ensureFreshUi();
});
onBeforeUnmount(() => window.removeEventListener('aiv-need-recharge', onNeedRecharge));
</script>

<template>
  <router-view />
  <!-- 4.0 project-layout 的 open/close 全屏 loading 遮罩：长任务全程可见 -->
  <LoadingMask />
  <div v-if="s.toast" class="toast" :class="{ err: s.toastKind === 'error' }">{{ s.toast }}</div>
  <!-- 授权 / 启动过渡层：挂在根组件，路由与模式切换时不重建，
       可跨页面盖住白屏。pointer-events:none，不拦截任何交互。 -->
  <Transition name="tr">
    <AuthTransition v-if="transition.visible"
      :title="transition.title" :label="transition.label" :note="transition.note"
      :progress="transition.progress" :steps="transition.steps" :active="transition.active" />
  </Transition>
</template>
