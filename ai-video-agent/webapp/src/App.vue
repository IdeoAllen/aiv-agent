<script setup lang="ts">
import { useSession } from './stores/session';
import { transition } from './stores/transition';
import AuthTransition from './components/AuthTransition.vue';
import LoadingMask from './components/LoadingMask.vue';
const s = useSession();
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
