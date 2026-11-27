<script setup lang="ts">
/**
 * 章节底部操作条 · ADR-0023。
 *
 * 结构性修复（2026-11-27）：旧实现把本条放在滚动容器 .canvas 内部的 StepPage 里，
 * 用 position:sticky;bottom:0 悬浮贴底 —— 内容会从它下面滚过，被拦腰盖住，
 * 五章 × 多分辨率均出现「按钮栏与内容样式重叠」。
 * 现提升为应用壳层（WorkbenchLayout）的固定末项，与画布物理隔离：
 * 不 sticky、不设 z-index、不盖内容，按钮始终常驻可见。
 */
import { computed } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { useFlow } from '../stores/flow';
import { CHAPTERS } from '../brand';

const route = useRoute();
const router = useRouter();
const f = useFlow();

const pid = computed(() => String(route.params.id || ''));
const n = computed(() => Math.max(1, Math.min(5, Number(route.params.n) || 1)));
const curStep = computed(() => CHAPTERS[n.value - 1]);
const nextLabel = computed(() => {
  if (n.value >= 5) return '流程已完成';
  return `下一章 · ${CHAPTERS[n.value].name} →`;
});

function goStep(i: number) { router.push(`/project/${pid.value}/step/${i}`); }
function next() { if (n.value < 5) goStep(n.value + 1); }
</script>

<template>
  <div class="step-statusbar">
    <span class="saved"><i />制作参数已随项目保存</span>
    <span class="sb-note">{{ curStep.name }} · {{ curStep.hint }}</span>
    <span class="spacer" />
    <button class="btn ghost sm" @click="router.push('/history')">返回日志</button>
    <button class="btn ghost" :disabled="n === 1" @click="goStep(n - 1)">上一章</button>
    <button class="btn primary" :disabled="f.busy || n === 5" @click="next">{{ nextLabel }}</button>
  </div>
</template>

<style scoped>
/* 壳层固定末项：只占自己那一行的高度，不参与画布滚动、不覆盖任何内容 */
.step-statusbar{
  flex:none;display:flex;align-items:center;gap:14px;flex-wrap:wrap;
  border-top:1px solid var(--rule2);background:var(--sheet);
  padding:11px 26px;
}
.saved{display:flex;align-items:center;gap:7px;font-size:11.5px;color:var(--ok);white-space:nowrap}
.saved i{width:5px;height:5px;border-radius:50%;background:currentColor}
.sb-note{font-size:11.5px;color:var(--ink3)}
.spacer{flex:1}
@media (max-width:980px){
  .step-statusbar{padding:11px 18px}
}
@media (max-width:720px){
  .step-statusbar{flex-direction:column;align-items:flex-start;gap:10px;padding:11px 12px}
  .step-statusbar .btn.primary{width:100%}
  .sb-note,.spacer{display:none}
}
</style>
