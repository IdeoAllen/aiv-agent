<script setup lang="ts">
/** Step1 · 提取文案：严格对标 4.0 的 source-row 形态（ADR-0031 / ADR-0032）。
 *  一个「抖音视频链接」输入框 + 一个「提取文案」按钮 → 文案直接进下方「文案内容」编辑区。
 *  调用链 1:1 复刻 4.0 getLink() → requestDouyinTextWithFallback()，界面零新增元素。 */
import { computed, ref, watch } from 'vue';
import { useFlow } from '../stores/flow';
import { useJobs } from '../stores/jobs';
import { LOADING_REWRITE, LOADING_LEGAL, WORD_DONE, WORD_FAILED } from '../api/m40';

const f = useFlow();
const jobs = useJobs();

/** 4.0 showLegalReviewStep()：改写成功后等待 3 秒「法务审核中」，再落到「完成」。 */
const legalPending = ref(false);
watch(() => jobs.stateOf('rewrite'), (st, prev) => {
  if (st === 'succeeded' && prev !== 'succeeded') {
    legalPending.value = true;
    window.setTimeout(() => { legalPending.value = false; }, 3000);
  }
});
const rewriteState = computed(() => {
  const st = jobs.stateOf('rewrite');
  if (st === 'generating' || st === 'queued') return { text: LOADING_REWRITE, cls: 'run' };
  if (st === 'failed') return { text: WORD_FAILED, cls: 'bad' };
  if (st === 'succeeded') return legalPending.value
    ? { text: LOADING_LEGAL, cls: 'run' } : { text: WORD_DONE, cls: 'ok' };
  return { text: '待改写', cls: '' };
});
function openCompare() {
  if (!f.rewritten) { f.say('完成一次文案改写后可查看对比'); return; }
  f.compareOpen = true;
}
function savePersona() { f.persist(); f.personaOpen = false; f.say('人设信息已保存'); }
</script>

<template>
  <div class="step1-grid">
    <div class="u-col">
      <!-- 对标 4.0 source-row：一个输入框 + 一个「提取文案」按钮，无结果面板 -->
      <section class="card u-card">
        <div class="u-h"><span class="bar" /><h2>提取文案</h2></div>
        <div class="u-field">
          <label>抖音视频链接</label>
          <input v-model="f.douyinUrl" class="u-inp" type="text" placeholder="粘贴抖音视频链接" />
        </div>
        <div class="u-btns">
          <button class="btn primary" :disabled="f.extracting || !f.douyinUrl" @click="f.extractText()">提取文案</button>
        </div>
      </section>

      <!-- 对标 4.0 editor-card：文案内容，提取后可直接编辑 -->
      <section class="card u-card grow">
        <div class="u-h"><span class="bar" /><h2>文案内容</h2>
          <button class="act" @click="f.copy(f.sourceText || ' ')">复制原稿</button></div>
        <p class="u-mini u-tip">提取后可直接编辑，改写结果会覆盖当前内容</p>
        <textarea v-model="f.sourceText" class="u-inp u-area" placeholder="提取后这里会出现原文案，也可以直接在这里输入或修改文案" />
      </section>
    </div>

    <div class="u-col">
      <section class="card u-card grow">
        <div class="u-h"><span class="bar" /><h2>改写文案</h2>
          <span class="state" :class="rewriteState.cls">{{ rewriteState.text }}</span></div>

        <div class="u-tabs">
          <button :class="{ on: f.rewriteMode === 'smart' }" @click="f.rewriteMode = 'smart'; f.persist()">智能改写</button>
          <button :class="{ on: f.rewriteMode === 'custom' }" @click="f.rewriteMode = 'custom'; f.persist()">自定义改写</button>
        </div>
        <div v-if="f.rewriteMode === 'custom'" class="u-field">
          <label>提示词</label>
          <textarea v-model="f.prompt" class="u-inp" style="min-height:62px" placeholder="输入改写要求" />
        </div>

        <div class="u-row3">
          <div class="u-field"><label>视频类型</label><select v-model="f.videoType" class="u-inp"><option>老板口播</option><option>知识分享</option><option>剧情口播</option></select></div>
          <div class="u-field"><label>人设类型</label><select v-model="f.persona" class="u-inp"><option>老板人设</option><option>专业顾问</option><option>亲切邻家</option><option>行业专家</option></select></div>
          <div class="u-field"><label>改写语言</label><select v-model="f.language" class="u-inp"><option>中文（普通话）</option><option>中文（方言）</option><option>English</option></select></div>
        </div>
        <div class="u-btns" style="margin-bottom:10px">
          <button class="btn primary" :disabled="f.busy || !f.sourceText" @click="f.doRewrite()">开始改写</button>
          <button class="btn" @click="f.resetRewrite()">重置</button>
          <button class="btn ghost sm" @click="f.personaOpen = true">人设信息</button>
        </div>
        <textarea v-model="f.rewritten" class="u-inp u-area" placeholder="改写结果" />
        <div class="u-btns" style="margin-top:10px">
          <button class="u-link" @click="openCompare">
            <svg viewBox="0 0 24 24" style="width:13px;height:13px;stroke:currentColor;fill:none;stroke-width:1.8"><path d="M9 5 4 12l5 7M15 5l5 7-5 7" /></svg>
            查看改写前后的文案
          </button>
        </div>
      </section>
    </div>
  </div>

  <div v-if="f.personaOpen" class="u-mask" @click.self="f.personaOpen = false">
    <div class="u-modal">
      <div class="u-modal-h"><h3>人设信息</h3><button @click="f.personaOpen = false">×</button></div>
      <div class="u-modal-b">
        <textarea v-model="f.personaInfo" class="u-inp" style="min-height:190px" />
      </div>
      <div class="u-modal-f"><button class="btn" @click="f.personaOpen = false">取消</button><button class="btn primary" @click="savePersona">确认</button></div>
    </div>
  </div>

  <div v-if="f.compareOpen" class="u-mask" @click.self="f.compareOpen = false">
    <div class="u-modal wide">
      <div class="u-modal-h"><h3>查看改写前后的文案</h3><button @click="f.compareOpen = false">×</button></div>
      <div class="u-modal-b">
        <p class="u-mini u-tip">左侧为最近一次改写前的原文，右侧为当前文案，可直接编辑，修改会自动同步</p>
        <div class="u-grid2">
          <div class="u-field"><label>改写前 · 原文</label><textarea v-model="f.sourceText" class="u-inp" style="min-height:230px" /></div>
          <div class="u-field"><label>改写后 · 当前文案</label><textarea v-model="f.rewritten" class="u-inp" style="min-height:230px" /></div>
        </div>
      </div>
      <div class="u-modal-f"><button class="btn" @click="f.compareOpen = false">关闭</button><button class="btn primary" @click="f.compareOpen = false; f.persist()">确定</button></div>
    </div>
  </div>
</template>

<style scoped>
/* 内容型卡片撑满画布，避免下方大片空白（ADR-0019） */
.step1-grid{display:grid;grid-template-columns:1fr 1fr;gap:var(--gap);flex:1;min-height:0;align-items:stretch}
.step1-grid .u-col{min-height:0}
.grow{flex:1}
.u-tip{margin:0 0 6px}
/* 单列窄屏：解除 flex 压缩，卡片按内容自然高度排列，交给 .canvas 滚动。
   原实现里 grid 行被父级 flex:1 + min-height:0 压扁，三张卡的内容会互相覆盖，
   状态栏也会插进「改写文案」表单中间（移动端样式重叠的根因）。 */
@media (max-width:1100px){
  .step1-grid{grid-template-columns:1fr;flex:0 0 auto;min-height:auto;align-items:start}
  .step1-grid .u-col{min-height:auto}
  .grow{flex:0 0 auto}
  .u-area{flex:0 0 auto}
}
</style>
