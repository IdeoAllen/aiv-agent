<script setup lang="ts">
/**
 * 章节底部操作条 · ADR-0023 / ADR-0054。
 *
 * 结构性修复（2026-11-27）：旧实现把本条放在滚动容器 .canvas 内部的 StepPage 里，
 * 用 position:sticky;bottom:0 悬浮贴底 —— 内容会从它下面滚过，被拦腰盖住，
 * 五章 × 多分辨率均出现「按钮栏与内容样式重叠」。
 * 现提升为应用壳层（WorkbenchLayout）的固定末项，与画布物理隔离：
 * 不 sticky、不设 z-index、不盖内容，按钮始终常驻可见。
 *
 * ADR-0053：按复刻对象「每一步都可返回调整」，章节导航不再被 f.busy 锁死。
 * 实测 8765 上存在 title/tts queued 僵尸态时 waitDone() 会长期占住 busy，
 * 导致「下一章」常灰、流程走到选题就不动；任务态只影响本步动作，不阻塞翻页。
 *
 * ADR-0054：成哥要求「下一步按钮屏幕位置相对固定」。改为整条不换行、固定高度，
 * 右侧按钮组 margin-left:auto 恒定贴右，「下一章」设固定 min-width，
 * 章节名长度变化 / 制作状态文字变化 / 窄屏都不再让按钮左右或上下漂移。
 */
import { computed } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { CHAPTERS } from '../brand';

const route = useRoute();
const router = useRouter();

const pid = computed(() => String(route.params.id || ''));
const n = computed(() => Math.max(1, Math.min(CHAPTERS.length, Number(route.params.n) || 1)));
const curStep = computed(() => CHAPTERS[n.value - 1]);
const nextLabel = computed(() => {
  if (n.value >= CHAPTERS.length) return '流程已完成';
  return `下一章 · ${CHAPTERS[n.value].name} →`;
});

function goStep(i: number) { router.push(`/project/${pid.value}/step/${i}`); }
function next() { if (n.value < CHAPTERS.length) goStep(n.value + 1); }
</script>

<template>
  <div class="step-statusbar">
    <span class="saved"><i />制作参数已随项目保存</span>
    <span class="sb-note">{{ curStep.name }} · {{ curStep.hint }}</span>
    <div class="sb-actions">
      <button class="btn ghost sm" @click="router.push('/history')">返回日志</button>
      <button class="btn ghost" :disabled="n === 1" @click="goStep(n - 1)">上一章</button>
      <button class="btn primary next-btn" :disabled="n === CHAPTERS.length" @click="next">{{ nextLabel }}</button>
    </div>
  </div>
</template>

<style scoped>
/* 壳层固定末项：不换行 + 固定高度 → 按钮在屏幕上的 x/y 恒定，不与画布内容互相挤压 */
.step-statusbar{
  flex:none;height:56px;box-sizing:border-box;
  display:flex;align-items:center;gap:14px;flex-wrap:nowrap;
  border-top:1px solid var(--rule2);background:var(--sheet);
  padding:0 26px;overflow:hidden;
}
.saved{
  display:flex;align-items:center;gap:7px;font-size:11.5px;color:var(--ok);
  white-space:nowrap;flex:none;
}
.saved i{width:5px;height:5px;border-radius:50%;background:currentColor;flex:none}
.sb-note{
  font-size:11.5px;color:var(--ink3);white-space:nowrap;
  flex:0 1 auto;min-width:0;overflow:hidden;text-overflow:ellipsis;
}
/* 右侧操作组：恒定贴右，三个按钮顺序与宽度都不随章节变化 */
.sb-actions{
  margin-left:auto;flex:none;display:flex;align-items:center;gap:10px;
}
/* 主按钮固定宽度（不是 min-width）：章节名 / 「流程已完成」长短变化时，
   按钮宽度与左右边缘都不动，屏幕位置绝对固定 */
.sb-actions .next-btn{
  width:152px;min-width:152px;max-width:152px;
  display:inline-flex;align-items:center;justify-content:center;
  text-align:center;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;
}
@media (max-width:980px){
  .step-statusbar{padding:0 18px}
}
@media (max-width:720px){
  /* 窄屏只收起说明文字，按钮组仍保持右下角同一位置，不换行、不上下漂移 */
  .step-statusbar{padding:0 12px;gap:8px}
  .saved,.sb-note,.sb-actions .btn.ghost.sm{display:none}
  .sb-actions .next-btn{width:136px;min-width:136px;max-width:136px}
}
</style>
