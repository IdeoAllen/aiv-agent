<script setup lang="ts">
/**
 * 章节容器 · 设计语言「留白叙事」v1.1（ADR-0019 / ADR-0020）。
 * 页头（标题 + 副标题 + 全自动出片）、当前步骤提示条、内容区、底部状态栏。
 * 五章名与 8-stage 分组集中在 brand.ts；调度器 / 控件链路 / 路由语义不变。
 */
import { computed, onMounted, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { useFlow } from '../stores/flow';
import { useJobs } from '../stores/jobs';
import { useSession } from '../stores/session';
import { CHAPTERS } from '../brand';
import Step1Copy from '../steps/Step1Copy.vue';
import Step2Title from '../steps/Step2Title.vue';
import Step3Audio from '../steps/Step3Audio.vue';
import Step4Clip from '../steps/Step4Clip.vue';
import Step5Publish from '../steps/Step5Publish.vue';

const route = useRoute();
const router = useRouter();
const f = useFlow();
const jobs = useJobs();
const s = useSession();

const pid = computed(() => String(route.params.id || ''));
const n = computed(() => Math.max(1, Math.min(5, Number(route.params.n) || 1)));

const curStep = computed(() => CHAPTERS[n.value - 1]);
const nextLabel = computed(() => {
  if (n.value >= 5) return '流程已完成';
  return `下一章 · ${CHAPTERS[n.value].name} →`;
});
const curState = computed(() => f.stepState(n.value - 1, CHAPTERS as any));
const notice = computed(() => {
  const hints: Record<string, string> = {
    '立意': '上传口播音频或粘贴原文案，提取并改写为成片脚本；参数随项目保存。',
    '命题': '基于改写结果生成标题与话题，可直接编辑后用于封面与发布。',
    '成声': '选择音色与形象，生成本地配音与数字人画面；离线链路可自足出片。',
    '成片': '剪辑、字幕、混音与封面在这一章汇总为成片，产物落在本机目录。',
    '发布': '成片、封面、标题、话题汇总为一份发布单，可一键复制并导出到指定目录。',
  };
  return hints[curStep.value.name] || curStep.value.hint;
});

onMounted(() => { void f.load(pid.value); jobs.connect(); });
watch(pid, (v) => { if (v) void f.load(v); });
watch(n, (v) => { f.n = v; });

function goStep(i: number) { router.push(`/project/${pid.value}/step/${i}`); }
function next() { if (n.value < 5) goStep(n.value + 1); }
function retry() { void f.runTo(curStep.value.stages[0]); }
</script>

<template>
  <div class="step-page">
    <div class="page-head">
      <div class="head-left">
        <span class="eyebrow">第 {{ String(n).padStart(2, '0') }} 章 / 共 05 章</span>
        <h1>{{ curStep.name }}</h1>
        <p class="hint">检查本章产物与参数，完成后推进到下一章</p>
      </div>
      <div class="head-actions">
        <span class="u-badge" :class="curState === '已完成' ? 'ok' : (curState === '需检查' ? 'warn' : '')">{{ curState }}</span>
        <button v-if="curState === '需检查'" class="btn sm" @click="retry">失败重试</button>
        <button v-if="curState === '进行中'" class="btn ghost sm" @click="f.cancelRun()">取消</button>
        <button class="auto" :class="{ running: f.autoRunning }" @click="f.auto()">
          <svg class="bolt" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M13 2 4 14h7l-1 8 9-12h-7z" /></svg>
          {{ f.autoRunning ? '全自动执行中' : '全自动出片' }}
        </button>
        <span v-if="!s.licensed" class="u-badge warn">本机未激活</span>
      </div>
    </div>

    <div class="notice">
      <span class="notice-k">当前步骤</span>
      <span class="notice-t">{{ notice }}</span>
    </div>

    <div class="body">
      <Step1Copy v-if="n === 1" />
      <Step2Title v-else-if="n === 2" />
      <Step3Audio v-else-if="n === 3" />
      <Step4Clip v-else-if="n === 4" />
      <Step5Publish v-else />
    </div>

    <div class="statusbar">
      <span class="saved"><i />制作参数已随项目保存</span>
      <span class="sb-note">{{ curStep.name }} · {{ curStep.hint }}</span>
      <span class="spacer" />
      <button class="btn ghost sm" @click="router.push('/history')">返回日志</button>
      <button class="btn ghost" :disabled="n === 1" @click="goStep(n - 1)">上一章</button>
      <button class="btn primary" :disabled="f.busy || n === 5" @click="next">{{ nextLabel }}</button>
    </div>
  </div>
</template>

<style scoped>
.step-page{display:flex;flex-direction:column;gap:18px;min-height:0;flex:1}
.page-head{display:flex;align-items:flex-end;justify-content:space-between;gap:20px;padding-bottom:16px;border-bottom:1px solid var(--rule)}
.head-left .eyebrow{display:block;font-size:10.5px;letter-spacing:.2em;color:var(--ink3);font-family:var(--num);margin-bottom:6px}
.page-head h1{margin:0;font-size:27px;font-family:var(--serif);font-weight:600;line-height:1.3}
.hint{margin:4px 0 0;color:var(--ink2);font-size:12.5px}
.head-actions{display:flex;align-items:center;gap:9px;flex-wrap:wrap;justify-content:flex-end}
.auto{
  display:flex;align-items:center;gap:7px;background:var(--solid);color:var(--solid-tx);
  border:1px solid var(--solid);padding:8px 14px;border-radius:2px;
  font-size:12.5px;cursor:pointer;white-space:nowrap;transition:.18s ease;
}
.auto:hover{background:var(--seal);border-color:var(--seal);color:#fff}
.auto.running{background:var(--seal);border-color:var(--seal);color:#fff}
.auto .bolt{width:13px;height:13px}

/* 当前步骤提示条：细线 + 朱砂标签，不做深色渐变 */
.notice{display:flex;align-items:flex-start;gap:12px;background:var(--sheet);border:1px solid var(--rule);border-left:2px solid var(--seal);padding:10px 14px;border-radius:2px}
.notice-k{flex:none;font-size:11px;color:var(--seal);border:1px solid var(--seal-line);background:var(--seal-soft);padding:1px 8px;border-radius:1px;letter-spacing:.06em;white-space:nowrap}
.notice-t{font-size:12.5px;color:var(--ink2);line-height:1.65}

.body{display:flex;flex-direction:column;gap:var(--gap);flex:1;min-height:0}

/* 底部状态栏：保存态 + 上一步 / 主操作 */
.statusbar{
  display:flex;align-items:center;gap:14px;flex-wrap:wrap;
  border-top:1px solid var(--rule);background:var(--sheet);
  padding:11px 14px;margin-top:2px;border-radius:2px;
  /* 章节内容超过一屏时（尤其 step3 音频+形象双栏、<=1100px 自然撑高），
     粘在画布可视底部，避免被推到长内容最下方而看不到「上一章/下一章」。
     sticky 相对 .canvas 滚动容器定位；wide 屏高度未超一屏时位置不变。 */
  position:sticky;bottom:0;z-index:6;flex:none;
  box-shadow:0 -6px 16px rgba(0,0,0,.10);
}
.saved{display:flex;align-items:center;gap:7px;font-size:11.5px;color:var(--ok);white-space:nowrap}
.saved i{width:5px;height:5px;border-radius:50%;background:currentColor}
.sb-note{font-size:11.5px;color:var(--ink3)}
.spacer{flex:1}
/* 窄屏解除 flex 压缩链：内容按自身高度自然撑开，由 .canvas 统一滚动。
   否则 .step-page / .body 被压到约 200px，卡片内容溢出后会与状态栏、相邻卡片重叠。 */
@media (max-width:1100px){
  .step-page{flex:0 0 auto;min-height:auto}
  .body{flex:0 0 auto;min-height:auto}
}
@media (max-width:720px){
  .page-head{flex-direction:column;align-items:flex-start}
  .head-actions{justify-content:flex-start}
  .statusbar{flex-direction:column;align-items:flex-start;gap:10px}
  .statusbar .btn.primary{width:100%}
  .sb-note,.spacer{display:none}
}
</style>
