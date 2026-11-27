<script setup lang="ts">
/**
 * 专业媒体播放器 · 留白叙事 v1.2
 * 影院黑舞台 + 自定义控制条（播放 / 进度 / 时间 / 音量 / 倍速 / 循环 / 全屏），
 * 竖屏内容可套「取景框」设备壳。不使用浏览器原生 controls。
 * 纯展示组件：不改任何业务状态、不碰 8-stage 契约。
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';

const props = withDefaults(defineProps<{
  src: string;
  poster?: string;
  kind?: 'video' | 'audio';
  device?: boolean;
  label?: string;
  loop?: boolean;
}>(), { kind: 'video', device: false, label: '', loop: false });
const emit = defineEmits<{ (e: 'portrait', value: boolean): void }>();

const box = ref<HTMLElement | null>(null);
const el = ref<HTMLVideoElement | null>(null);
const playing = ref(false);
const current = ref(0);
const duration = ref(0);
const volume = ref(0.85);
const muted = ref(false);
const rate = ref(1);
const looping = ref(props.loop);
const ready = ref(false);
const failed = ref(false);
const full = ref(false);
const detectedPortrait = ref(false);
const RATES = [0.75, 1, 1.25, 1.5, 2];

/** 竖屏视频自动套取景框，不依赖素材清单里可能不准的 orientation 标注 */
const useDevice = computed(() => props.device || detectedPortrait.value);
const pct = computed(() => duration.value > 0 ? Math.min(100, current.value / duration.value * 100) : 0);
const rateText = computed(() => rate.value === 1 ? '倍速' : rate.value + '×');

function fmt(s: number): string {
  if (!isFinite(s) || s < 0) s = 0;
  const m = Math.floor(s / 60), sec = Math.floor(s % 60);
  return `${String(m).padStart(2, '0')}:${String(sec).padStart(2, '0')}`;
}
function onMeta() {
  if (!el.value) return;
  const d = el.value.duration;
  if (isFinite(d) && d > 0) duration.value = d;
  if (el.value.videoWidth && el.value.videoHeight) {
    const p = el.value.videoHeight >= el.value.videoWidth;
    if (p !== detectedPortrait.value) { detectedPortrait.value = p; emit('portrait', p); }
  }
  ready.value = true;
  failed.value = false;
}
function onTime() { if (el.value) current.value = el.value.currentTime; }
function onEnded() { playing.value = false; if (el.value) current.value = el.value.currentTime; }
function onError() { failed.value = true; playing.value = false; }
async function toggle() {
  if (!el.value || failed.value) return;
  if (el.value.paused) {
    try { await el.value.play(); playing.value = true; } catch { playing.value = false; }
  } else { el.value.pause(); playing.value = false; }
}
function seek(e: MouseEvent) {
  if (!el.value || !duration.value) return;
  const r = (e.currentTarget as HTMLElement).getBoundingClientRect();
  const p = Math.min(1, Math.max(0, (e.clientX - r.left) / r.width));
  el.value.currentTime = p * duration.value;
  current.value = el.value.currentTime;
}
function skip(d: number) {
  if (!el.value || !duration.value) return;
  el.value.currentTime = Math.min(duration.value, Math.max(0, el.value.currentTime + d));
  current.value = el.value.currentTime;
}
function setVol(e: Event) {
  volume.value = Number((e.target as HTMLInputElement).value);
  if (el.value) { el.value.volume = volume.value; el.value.muted = false; }
  muted.value = false;
}
function toggleMute() {
  muted.value = !muted.value;
  if (el.value) el.value.muted = muted.value;
}
function cycleRate() {
  const i = RATES.indexOf(rate.value);
  rate.value = RATES[(i + 1) % RATES.length];
  if (el.value) el.value.playbackRate = rate.value;
}
function toggleLoop() {
  looping.value = !looping.value;
  if (el.value) el.value.loop = looping.value;
}
async function toggleFull() {
  try {
    if (document.fullscreenElement) await document.exitFullscreen();
    else await box.value?.requestFullscreen();
  } catch { /* 浏览器拒绝时忽略 */ }
}
function onFs() { full.value = !!document.fullscreenElement; }
function onKey(e: KeyboardEvent) {
  const t = e.target as HTMLElement;
  if (t && (t.tagName === 'INPUT' || t.tagName === 'SELECT' || t.tagName === 'TEXTAREA')) return;
  if (e.key === ' ' || e.key === 'k') { e.preventDefault(); toggle(); }
  else if (e.key === 'ArrowRight') { e.preventDefault(); skip(5); }
  else if (e.key === 'ArrowLeft') { e.preventDefault(); skip(-5); }
  else if (e.key === 'm') toggleMute();
  else if (e.key === 'f') toggleFull();
}
watch(() => props.src, () => {
  playing.value = false; current.value = 0; duration.value = 0;
  ready.value = false; failed.value = false; detectedPortrait.value = false;
  if (el.value) { el.value.pause(); el.value.load(); }
});
onMounted(() => {
  if (el.value) { el.value.volume = volume.value; el.value.loop = looping.value; }
  document.addEventListener('fullscreenchange', onFs);
});
onBeforeUnmount(() => document.removeEventListener('fullscreenchange', onFs));
</script>

<template>
  <div ref="box" class="mp" :class="{ 'mp-audio': kind === 'audio', 'mp-full': full }" tabindex="0" @keydown="onKey">
    <div class="mp-stage">
      <div v-if="kind === 'audio'" class="mp-wave" aria-hidden="true">
        <span v-for="i in 28" :key="i" :style="{ height: (14 + ((i * 37) % 46)) + 'px' }" />
      </div>

      <div v-else :class="useDevice ? 'mp-device' : 'mp-plain'">
        <div v-if="useDevice" class="mp-device-bar" />
        <video ref="el" :src="src" :poster="poster || undefined"
               preload="metadata" playsinline :loop="looping"
               @loadedmetadata="onMeta" @durationchange="onMeta" @loadeddata="onMeta"
               @timeupdate="onTime" @ended="onEnded"
               @play="playing = true" @pause="playing = false" @error="onError" />
      </div>
      <!-- 音频元素始终存在，供统一控制条驱动 -->
      <video v-if="kind === 'audio'" ref="el" :src="src" preload="metadata" :loop="looping"
             @loadedmetadata="onMeta" @durationchange="onMeta" @loadeddata="onMeta"
             @timeupdate="onTime" @ended="onEnded"
             @play="playing = true" @pause="playing = false" @error="onError" class="mp-hidden" />

      <span v-if="label" class="mp-label">{{ label }}</span>
      <span class="mp-corner tl" /><span class="mp-corner tr" />
      <span class="mp-corner bl" /><span class="mp-corner br" />

      <button v-if="kind === 'video' && !failed && !playing" class="mp-big" @click="toggle" aria-label="播放">
        <svg viewBox="0 0 24 24" width="26" height="26"><path d="M8 5.5v13l11-6.5z" fill="currentColor" /></svg>
      </button>
      <div v-if="failed" class="mp-fail">媒体无法加载 · 请检查文件是否已随包</div>
    </div>

    <div class="mp-ctrl">
      <button class="mp-btn main" @click="toggle" :aria-label="playing ? '暂停' : '播放'">
        <svg v-if="!playing" viewBox="0 0 24 24" width="16" height="16"><path d="M8 5.5v13l11-6.5z" fill="currentColor" /></svg>
        <svg v-else viewBox="0 0 24 24" width="16" height="16"><path d="M7 5h3.4v14H7zm6.6 0H17v14h-3.4z" fill="currentColor" /></svg>
      </button>
      <span class="mp-time">{{ fmt(current) }} <i>/</i> {{ fmt(duration) }}</span>

      <div class="mp-track" @click="seek" role="slider" :aria-valuenow="Math.round(pct)" aria-label="播放进度">
        <span class="mp-fill" :style="{ width: pct + '%' }" />
        <span class="mp-knob" :style="{ left: pct + '%' }" />
      </div>

      <div class="mp-vol">
        <button class="mp-btn" @click="toggleMute" aria-label="静音">
          <svg viewBox="0 0 24 24" width="15" height="15"><path v-if="!muted" d="M4 9v6h4l5 4V5L8 9H4zm12.5 3a4.5 4.5 0 0 0-2.2-3.9v7.8A4.5 4.5 0 0 0 16.5 12z" fill="currentColor" /><path v-else d="M4 9v6h4l5 4V5L8 9H4zm14.6 3 2-2-1.1-1.1-2 2-2-2L14.4 10l2 2-2 2 1.1 1.1 2-2 2 2 1.1-1.1z" fill="currentColor" /></svg>
        </button>
        <input class="mp-range" type="range" min="0" max="1" step="0.05" :value="volume" @input="setVol" aria-label="音量" />
      </div>
      <button class="mp-btn txt" @click="cycleRate" :class="{ on: rate !== 1 }">{{ rateText }}</button>
      <button class="mp-btn" @click="toggleLoop" :class="{ on: looping }" aria-label="循环" title="循环播放">
        <svg viewBox="0 0 24 24" width="15" height="15"><path d="M7 7h9V4l4 4-4 4V9H8v4H6V8a1 1 0 0 1 1-1zm10 10H8v3l-4-4 4-4v2h9v-4h2v6a1 1 0 0 1-1 1z" fill="currentColor" /></svg>
      </button>
      <button class="mp-btn" @click="toggleFull" aria-label="全屏" title="全屏（f）">
        <svg viewBox="0 0 24 24" width="15" height="15"><path d="M4 4h6v2H6v4H4V4zm10 0h6v6h-2V6h-4V4zM4 14h2v4h4v2H4v-6zm14 0h2v6h-6v-2h4v-4z" fill="currentColor" /></svg>
      </button>
    </div>
  </div>
</template>

<style scoped>
.mp{display:flex;flex-direction:column;background:var(--stage);border:1px solid var(--rule2);
  border-radius:4px;overflow:hidden;outline:none;color:var(--stage-tx)}
.mp:focus-visible{box-shadow:0 0 0 2px var(--seal)}
.mp-full{border-radius:0}

/* 影院舞台 */
.mp-stage{position:relative;flex:1;min-height:200px;background:var(--stage);
  display:flex;align-items:center;justify-content:center;overflow:hidden;padding:16px}
.mp-plain{width:100%;height:100%;display:flex;align-items:center;justify-content:center}
.mp-plain video{max-width:100%;max-height:100%;object-fit:contain;display:block}

/* 竖屏取景框（设备壳）：克制的一圈细边 + 顶部取景标记，不做拟物手机 */
.mp-device{position:relative;width:min(280px,72%);aspect-ratio:9/16;background:#000;
  border:1px solid #4A4740;border-radius:16px;padding:7px;
  box-shadow:0 0 0 1px rgba(255,255,255,.04),0 10px 34px rgba(0,0,0,.5);overflow:hidden}
.mp-device-bar{position:absolute;top:3px;left:50%;transform:translateX(-50%);
  width:34px;height:2px;border-radius:2px;background:#5A5650;z-index:2}
.mp-device video{width:100%;height:100%;object-fit:contain;display:block;border-radius:10px}

.mp-hidden{position:absolute;width:1px;height:1px;opacity:0;pointer-events:none}
.mp-wave{display:flex;align-items:center;gap:4px;height:100px;opacity:.5}
.mp-wave span{width:3px;background:var(--seal);border-radius:2px}
.mp-label{position:absolute;left:14px;top:12px;font-size:11px;letter-spacing:.1em;color:rgba(242,238,229,.62);z-index:3}
.mp-corner{position:absolute;width:11px;height:11px;border-color:rgba(242,238,229,.24);pointer-events:none}
.mp-corner.tl{left:10px;top:10px;border-left:1px solid;border-top:1px solid}
.mp-corner.tr{right:10px;top:10px;border-right:1px solid;border-top:1px solid}
.mp-corner.bl{left:10px;bottom:10px;border-left:1px solid;border-bottom:1px solid}
.mp-corner.br{right:10px;bottom:10px;border-right:1px solid;border-bottom:1px solid}
.mp-big{position:absolute;left:50%;top:50%;transform:translate(-50%,-50%);
  width:64px;height:64px;border-radius:50%;display:flex;align-items:center;justify-content:center;
  background:rgba(242,238,229,.94);color:#141311;border:1px solid rgba(255,255,255,.5);
  box-shadow:0 6px 26px rgba(0,0,0,.4);transition:transform .18s ease,background .18s ease;z-index:4}
.mp-big:hover{transform:translate(-50%,-50%) scale(1.07);background:#fff}
.mp-fail{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;
  font-size:12.5px;color:rgba(242,238,229,.7)}

/* 控制条 */
.mp-ctrl{flex:none;display:flex;align-items:center;gap:10px;padding:9px 12px;
  background:#1C1A17;border-top:1px solid #38342E}
.mp-btn{display:flex;align-items:center;justify-content:center;width:26px;height:26px;flex:none;
  color:rgba(242,238,229,.72);border-radius:2px;transition:color .16s ease,background .16s ease}
.mp-btn:hover{color:#F2EEE5;background:rgba(255,255,255,.08)}
.mp-btn.on{color:var(--seal)}
.mp-btn.main{color:#F2EEE5}
.mp-btn.txt{width:auto;padding:0 7px;font-size:11px;font-family:var(--num);letter-spacing:.04em}
.mp-time{font-family:var(--num);font-size:11px;color:rgba(242,238,229,.66);
  font-variant-numeric:tabular-nums;white-space:nowrap;letter-spacing:.04em}
.mp-time i{font-style:normal;opacity:.45;margin:0 2px}
.mp-track{position:relative;flex:1;min-width:50px;height:16px;display:flex;align-items:center;cursor:pointer}
.mp-track::before{content:"";position:absolute;left:0;right:0;height:3px;background:rgba(255,255,255,.16);border-radius:2px}
.mp-fill{position:absolute;left:0;height:3px;background:var(--seal);border-radius:2px;pointer-events:none}
.mp-knob{position:absolute;width:9px;height:9px;border-radius:50%;background:#F2EEE5;
  transform:translateX(-50%);pointer-events:none;box-shadow:0 0 0 2px rgba(0,0,0,.3)}
.mp-vol{display:flex;align-items:center;gap:2px;flex:none}
.mp-range{width:0;opacity:0;transition:width .18s ease,opacity .18s ease;
  -webkit-appearance:none;appearance:none;height:3px;background:rgba(255,255,255,.25);border-radius:2px;outline:none}
.mp-vol:hover .mp-range,.mp-range:focus{width:64px;opacity:1}
.mp-range::-webkit-slider-thumb{-webkit-appearance:none;width:9px;height:9px;border-radius:50%;background:#F2EEE5;cursor:pointer}
.mp-range::-moz-range-thumb{width:9px;height:9px;border:0;border-radius:50%;background:#F2EEE5;cursor:pointer}
@media (max-width:560px){.mp-stage{min-height:170px;padding:10px}.mp-ctrl{gap:6px;padding:8px}.mp-btn.txt{display:none}}
</style>
