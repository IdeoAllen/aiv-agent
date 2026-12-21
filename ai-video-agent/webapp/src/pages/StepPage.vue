<script setup lang="ts">
/**
 * 章节容器 · 设计语言「留白叙事」v1.1（ADR-0019 / ADR-0020）。
 * 页头（标题 + 副标题 + 全自动出片）、当前步骤提示条、内容区。
 * 章节操作条（保存态 / 上一章 / 下一章）已提升到壳层 StepStatusBar，见 ADR-0023。
 * 章节名与 8-stage 分组集中在 brand.ts；调度器 / 控件链路 / 路由语义不变。
 * ADR-0053：按复刻对象逐帧重排章节内容归属；组件文件名按章号对齐。
 * ADR-0062：按产品定义拆出第②章「标题话题」，共六章；8-stage 契约顺序不动。
 */
import { computed, onMounted, ref, watch } from 'vue';
import { useRoute } from 'vue-router';
import { useFlow } from '../stores/flow';
import { useJobs } from '../stores/jobs';
import { get } from '../api/http';
import { CHAPTERS } from '../brand';
import Step1Copy from '../steps/Step1Copy.vue';
import Step2Topic from '../steps/Step2Topic.vue';
import Step3Voice from '../steps/Step3Voice.vue';
import Step4Clip from '../steps/Step4Clip.vue';
import Step5Cover from '../steps/Step5Cover.vue';
import Step6Publish from '../steps/Step6Publish.vue';

const route = useRoute();
const f = useFlow();
const jobs = useJobs();

const pid = computed(() => String(route.params.id || ''));
const n = computed(() => Math.max(1, Math.min(CHAPTERS.length, Number(route.params.n) || 1)));

const curStep = computed(() => CHAPTERS[n.value - 1]);
const curState = computed(() => f.stepState(n.value - 1, CHAPTERS as any));

onMounted(() => { void f.load(pid.value); jobs.connect(); void checkPlaceholder(); });
watch(pid, (v) => { if (v) void f.load(v); });
watch(n, (v) => { f.n = v; });

/** 无外部模型时的「本地示意」产物：明确标注，避免用户误当真片。 */
const hasPlaceholder = ref(false);
async function checkPlaceholder() {
  try {
    const r: any = await get(`/api/jobs?project_id=${pid.value}&limit=50`, 5000);
    const rows = r?.items ?? [];
    hasPlaceholder.value = rows.some((x: any) => {
      const raw = String(x?.result_json || '');
      return raw.includes('"placeholder": true') || raw.includes('"placeholder":true');
    });
  } catch {
    hasPlaceholder.value = false;
  }
}
watch(curState, () => { void checkPlaceholder(); });

function retry() { void f.runTo(curStep.value.stages[0]); }
</script>

<template>
  <div class="step-page">
    <div class="page-head">
      <h1>{{ curStep.name }}</h1>
      <div class="head-actions">
        <span v-if="curState === '需检查'" class="u-badge warn">{{ curState }}</span>
        <span v-if="hasPlaceholder" class="ph-tag" title="本地示意素材，非模型生成结果">示意结果</span>
        <button v-if="curState === '需检查'" class="btn sm" @click="retry">重试</button>
        <button v-if="curState === '进行中'" class="btn ghost sm" @click="f.cancelRun()">取消</button>
        <button class="btn primary auto" :class="{ running: f.autoRunning }" @click="f.auto()">
          <svg class="bolt" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M13 2 4 14h7l-1 8 9-12h-7z" /></svg>
          {{ f.autoRunning ? '执行中' : '全自动出片' }}
        </button>
      </div>
    </div>

    <div class="body">
      <Step1Copy v-if="n === 1" />
      <Step2Topic v-else-if="n === 2" />
      <Step3Voice v-else-if="n === 3" />
      <Step4Clip v-else-if="n === 4" />
      <Step5Cover v-else-if="n === 5" />
      <Step6Publish v-else />
    </div>
  </div>
</template>

<style scoped>
.step-page{display:flex;flex-direction:column;gap:16px;min-height:0;flex:1}
.page-head{display:flex;align-items:center;justify-content:space-between;gap:20px;padding-bottom:12px;border-bottom:1px solid var(--rule)}
.page-head h1{margin:0;font-size:20px;font-weight:600;line-height:1.3}
.head-actions{display:flex;align-items:center;gap:9px;flex-wrap:wrap;justify-content:flex-end}
.ph-tag{
  font-size:11.5px;color:var(--ink3);border:1px dashed var(--rule2);border-radius:6px;
  padding:2px 8px;cursor:help;
}
/* ADR-0054：颜色全交给 .btn.primary（6 主题同源，含 classic 渐变），
   本组件只管图标与间距；running 只用亮度区分，不再自配色值。 */
.auto{
  display:inline-flex;align-items:center;gap:7px;
  padding:8px 14px;border-radius:2px;
  font-size:12.5px;white-space:nowrap;
}
.auto.running{filter:brightness(1.12)}
.auto .bolt{width:13px;height:13px}

.body{display:flex;flex-direction:column;gap:var(--gap);flex:1;min-height:0}

/* 章节操作条已提升到壳层（StepStatusBar），本组件只负责页头 / 提示条 / 内容区，
   画布内不再有任何浮层，内容不会被拦腰盖住。
   窄屏仍解除 flex 压缩链：内容按自身高度自然撑开，由 .canvas 统一滚动，
   否则 .step-page / .body 被压扁后卡片内容会与相邻卡片重叠。 */
@media (max-width:1100px){
  .step-page{flex:0 0 auto;min-height:auto}
  .body{flex:0 0 auto;min-height:auto}
}
@media (max-width:720px){
  .page-head{flex-direction:column;align-items:flex-start}
  .head-actions{justify-content:flex-start}
}
</style>
