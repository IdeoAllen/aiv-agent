<script setup lang="ts">
import { computed } from 'vue';

const props = defineProps<{ state: string; dirty?: boolean }>();
const zh: Record<string, string> = {
  not_started: '未开始', waiting_input: '等待输入', queued: '排队中',
  generating: '生成中', succeeded: '已完成', failed: '失败',
  cancelled: '已中断', cached: '缓存命中', blocked_config: '去配置',
};
const label = computed(() => zh[props.state] ?? props.state);
const cls = computed(() => `state-badge state-${props.state}`);
</script>

<template>
  <span :class="cls" :title="dirty ? '上游已变更，建议重新生成' : ''">
    <i class="dot" />
    {{ label }}
    <span v-if="dirty" class="dirty-flag">· 待重新生成</span>
  </span>
</template>
