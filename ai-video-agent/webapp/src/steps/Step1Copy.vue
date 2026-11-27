<script setup lang="ts">
/** ① 立意 · 内容优先：关键动作直给，说明文字不铺陈（独立设计，ADR-0019）。 */
import { computed, ref } from 'vue';
import { useRouter } from 'vue-router';
import { useFlow } from '../stores/flow';
import { useJobs } from '../stores/jobs';

const f = useFlow();
const jobs = useJobs();
const router = useRouter();
const audioInput = ref<HTMLInputElement | null>(null);
function onAudio(e: Event) {
  const file = (e.target as HTMLInputElement).files?.[0];
  if (file) void f.uploadSourceAudio(file);
  (e.target as HTMLInputElement).value = '';
}

const extractState = computed(() => {
  const st = jobs.stateOf('asr');
  if (st === 'generating' || st === 'queued' || f.extracting) return { text: '提取中', cls: 'run' };
  if (st === 'failed') return { text: '需检查', cls: 'bad' };
  if (st === 'succeeded') return { text: '已完成', cls: 'ok' };
  return { text: '待提取', cls: '' };
});
const rewriteState = computed(() => {
  const st = jobs.stateOf('rewrite');
  if (st === 'generating' || st === 'queued') return { text: '改写中', cls: 'run' };
  if (st === 'failed') return { text: '需检查', cls: 'bad' };
  if (st === 'succeeded') return { text: '已完成 · 法务审核中', cls: 'ok' };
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
      <section class="card u-card">
        <div class="u-h"><span class="bar" /><h2>提取文案</h2>
          <span class="state" :class="extractState.cls">{{ extractState.text }}</span></div>
        <div class="u-field">
          <label>抖音视频链接 <span class="u-mini">（仅记录，暂不解析）</span></label>
          <input v-model="f.douyinUrl" class="u-inp" type="text" placeholder="可选：记录来源链接；文案请上传音频或直接粘贴" />
        </div>
        <div class="u-field">
          <label>本地口播音频</label>
          <div class="u-row tight">
            <button class="btn sm" @click="audioInput?.click()">选择音频</button>
            <input ref="audioInput" type="file" accept=".wav,.mp3,.m4a,.aac,.flac,.ogg,.mp4,.mov,.mkv" hidden @change="onAudio" />
            <span class="u-mini">{{ f.audioName || '未选择' }}</span>
          </div>
        </div>
        <div class="u-btns">
          <button class="btn" @click="f.pasteLink()">粘贴</button>
          <button class="btn primary" :disabled="f.busy || (!f.douyinUrl && !f.sourceAudio)" @click="f.extractText()">开始提取</button>
          <button class="btn ghost sm" @click="router.push('/models')">配置</button>
        </div>
        <div class="u-progress" v-if="f.extracting || f.extractPct > 0"><i :style="{ width: f.extractPct + '%' }" /></div>
        <div v-if="f.extracting || f.extractPct > 0" class="u-meta">
          <span>识别中</span><span>{{ f.extractPct }}%</span>
        </div>
      </section>

      <section class="card u-card grow">
        <div class="u-h"><span class="bar" /><h2>原始口播文案</h2>
          <button class="act" @click="f.copy(f.sourceText || ' ')">复制原稿</button></div>
        <textarea v-model="f.sourceText" class="u-inp u-area" placeholder="粘贴或提取原文案" />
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
/* 内容型卡片撑满画布，避免下方大片空白（P1 内容优先） */
.step1-grid{display:grid;grid-template-columns:1fr 1fr;gap:var(--gap);flex:1;min-height:0;align-items:stretch}
.step1-grid .u-col{min-height:0}
.grow{flex:1}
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
