<script setup lang="ts">
/** Step1 · 提取文案：严格对标 4.0 的 source-row 形态（ADR-0031 / ADR-0032）。
 *  一个「抖音视频链接」输入框 + 一个「提取文案」按钮 → 文案直接进下方「文案内容」编辑区。
 *  调用链 1:1 复刻 4.0 getLink() → requestDouyinTextWithFallback()，界面零新增元素。 */
import { computed, onMounted, onUnmounted, ref, watch } from 'vue';
import { useFlow } from '../stores/flow';
import { useJobs } from '../stores/jobs';
import { LOADING_REWRITE, LOADING_LEGAL, WORD_DONE, WORD_FAILED } from '../api/m40';

const f = useFlow();
/** 移动端只留核心动作：提取/编辑文案 → 开始改写。改写模式、参数、
 *  人设、对比、重置等辅助项在窄屏一律不展示。 */
const narrow = ref(typeof window !== 'undefined' && window.innerWidth <= 900);
function onResize() { narrow.value = window.innerWidth <= 900; }
onMounted(() => window.addEventListener('resize', onResize));
onUnmounted(() => window.removeEventListener('resize', onResize));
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

/** 文案来源三通道：抖音链接 / 视频号链接 复刻转写，或手动输入。
 *  后端 /text/douyin/ 同一个入口按链接自动分流（douyin_extract._is_sph），
 *  这里只负责把「用户选了哪个来源」讲清楚，不重复实现解析。 */
const src = ref<'douyin' | 'sph' | 'manual'>('douyin');
const copyArea = ref<HTMLTextAreaElement | null>(null);
const detected = computed<'douyin' | 'sph' | ''>(() => {
  const u = String(f.douyinUrl || '').toLowerCase();
  if (!u) return '';
  if (/weixin\.qq\.com\/sph|channels\.weixin\.qq\.com|finder-preview/.test(u)) return 'sph';
  if (/douyin\.com|iesdouyin\.com/.test(u)) return 'douyin';
  return '';
});
// 粘贴的是另一个平台的链接时自动切过去，避免「选了抖音却传视频号链接」的困惑。
watch(detected, (v) => {
  if (v && src.value !== 'manual' && src.value !== v) src.value = v;
});
function pickSource(v: 'douyin' | 'sph' | 'manual') {
  src.value = v;
  if (v === 'manual') copyArea.value?.focus();
}
const srcLabel = computed(() => (src.value === 'sph' ? '视频号链接' : '抖音视频链接'));
const srcPlaceholder = computed(() => (src.value === 'sph'
  ? '粘贴视频号链接或整段分享文字'
  : '粘贴抖音链接或整段分享文字'));
</script>

<template>
  <div class="step1-grid">
    <div class="u-col">
      <!-- 文案来源：抖音 / 视频号 链接复刻转写，或直接手动输入 -->
      <section class="card u-card">
        <div class="u-h"><span class="bar" /><h2>文案来源</h2></div>
        <div class="u-tabs src-tabs">
          <button :class="{ on: src === 'douyin' }" @click="pickSource('douyin')">抖音</button>
          <button :class="{ on: src === 'sph' }" @click="pickSource('sph')">视频号</button>
          <button :class="{ on: src === 'manual' }" @click="pickSource('manual')">手动输入</button>
        </div>
        <template v-if="src !== 'manual'">
          <div class="u-field">
            <label>{{ srcLabel }}</label>
            <input v-model="f.douyinUrl" class="u-inp" type="text" :placeholder="srcPlaceholder" />
          </div>
          <p class="u-mini src-hint">
            <template v-if="detected">已识别：{{ detected === 'sph' ? '微信视频号' : '抖音' }}，可直接提取</template>
            <template v-else>支持粘贴整段分享文字，自动识别其中的链接</template>
          </p>
          <div class="u-btns">
            <button class="btn primary" :disabled="f.extracting || !f.douyinUrl" @click="f.extractText()">提取文案</button>
          </div>
        </template>
        <p v-else class="u-mini src-hint">直接在下方「文案内容」里输入或粘贴你的口播稿，跳过提取。</p>
      </section>

      <!-- 对标 4.0 editor-card：文案内容，提取后可直接编辑 -->
      <section class="card u-card grow">
        <div class="u-h"><span class="bar" /><h2>文案内容</h2>
          <button v-if="!narrow" class="act" @click="f.copy(f.sourceText || ' ')">复制原稿</button></div>
        <textarea ref="copyArea" v-model="f.sourceText" class="u-inp u-area" placeholder="粘贴或手动输入原文案" />
      </section>
    </div>

    <div class="u-col">
      <section class="card u-card grow">
        <div class="u-h"><span class="bar" /><h2>改写文案</h2>
          <span class="state" :class="rewriteState.cls">{{ rewriteState.text }}</span></div>

        <div class="u-tabs" v-if="!narrow">
          <button :class="{ on: f.rewriteMode === 'smart' }" @click="f.rewriteMode = 'smart'; f.persist()">智能改写</button>
          <button :class="{ on: f.rewriteMode === 'custom' }" @click="f.rewriteMode = 'custom'; f.persist()">自定义改写</button>
        </div>
        <div v-if="!narrow && f.rewriteMode === 'custom'" class="u-field">
          <label>提示词</label>
          <textarea v-model="f.prompt" class="u-inp" style="min-height:62px" placeholder="输入改写要求" />
        </div>

        <div class="u-row3" v-if="!narrow">
          <div class="u-field"><label>视频类型</label><select v-model="f.videoType" class="u-inp"><option>老板口播</option><option>知识分享</option><option>剧情口播</option></select></div>
          <div class="u-field"><label>人设类型</label><select v-model="f.persona" class="u-inp"><option>老板人设</option><option>专业顾问</option><option>亲切邻家</option><option>行业专家</option></select></div>
          <div class="u-field"><label>改写语言</label><select v-model="f.language" class="u-inp"><option>中文（普通话）</option><option>中文（方言）</option><option>English</option></select></div>
        </div>
        <div class="u-btns" style="margin-bottom:10px">
          <button class="btn primary" :disabled="!f.sourceText" @click="f.doRewrite()">开始改写</button>
          <button v-if="!narrow" class="btn" @click="f.resetRewrite()">重置</button>
          <button v-if="!narrow" class="btn ghost sm" @click="f.personaOpen = true">人设信息</button>
        </div>
        <textarea v-model="f.rewritten" class="u-inp u-area" placeholder="改写结果" />
        <div class="u-btns" style="margin-top:10px" v-if="!narrow">
          <button class="u-link" @click="openCompare">
            <svg viewBox="0 0 24 24" style="width:13px;height:13px;stroke:currentColor;fill:none;stroke-width:1.8"><path d="M9 5 4 12l5 7M15 5l5 7-5 7" /></svg>
            改写前后对比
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
      <div class="u-modal-h"><h3>改写前后对比</h3><button @click="f.compareOpen = false">×</button></div>
      <div class="u-modal-b">
        <div class="u-grid2">
          <div class="u-field"><label>改写前</label><textarea v-model="f.sourceText" class="u-inp" style="min-height:230px" /></div>
          <div class="u-field"><label>改写后</label><textarea v-model="f.rewritten" class="u-inp" style="min-height:230px" /></div>
        </div>
      </div>
      <div class="u-modal-f"><button class="btn primary" @click="f.compareOpen = false; f.persist()">确定</button></div>
    </div>
  </div>
</template>

<style scoped>
/* 内容型卡片撑满画布，避免下方大片空白（ADR-0019） */
.step1-grid{display:grid;grid-template-columns:1fr 1fr;gap:var(--gap);flex:1;min-height:0;align-items:stretch}
.step1-grid .u-col{min-height:0}
.grow{flex:1}
/* 文案来源三通道：抖音 / 视频号 / 手动输入，等宽铺满卡片便于点选 */
.src-tabs{margin-bottom:10px}
.src-tabs button{flex:1}
.src-hint{margin:6px 0 0;line-height:1.6}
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
