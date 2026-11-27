<script setup lang="ts">
/** 新手引导 · 4+4 步前置准备说明（独立设计，ADR-0019）。
 *  首次登录自动出现；设置页可重放；引导期间提示前置条件，不阻塞实际操作。 */
import { onMounted, onUnmounted, ref } from 'vue';
import { useRouter } from 'vue-router';
import { useMedia } from '../stores/media';
import { useSession } from '../stores/session';

const m = useMedia();
const s = useSession();
const router = useRouter();
const open = ref(false);
const idx = ref(0);

const STEPS = [
  { t: '准备数字人 · 1/4', d: '点击左侧「数字人管理」，进入数字人形象库。', route: '/avatars' },
  { t: '准备数字人 · 2/4', d: '点击「导入数字人」，添加用于口播的视频素材。建议画面清晰、人物正面出镜。', route: '' },
  { t: '准备数字人 · 3/4', d: '填写数字人名称，选择或拖入拍摄好的视频。', route: '' },
  { t: '准备数字人 · 4/4', d: '点击「保存数字人」完成导入，随后自动进入音色准备。', route: '' },
  { t: '准备专属音色 · 1/4', d: '点击「声音克隆」，进入音色管理页面。', route: '/voices' },
  { t: '准备专属音色 · 2/4', d: '点击「上传声音」。建议环境安静、人声清晰、无背景音乐。', route: '' },
  { t: '准备专属音色 · 3/4', d: '选择或拖入录制好的音频并命名。', route: '' },
  { t: '准备专属音色 · 4/4', d: '点击高亮按钮完成创建；试听确认后继续「添加音色」。', route: '' },
  { t: '前置准备已完成', d: '数字人与专属音色已就绪，开始创作。', route: '/' },
];

async function begin() {
  await m.boot();
  await s.boot();
  if (!m.state.guide_done && s.logged_in && s.licensed) {
    window.setTimeout(() => { open.value = true; }, 900);
  }
}
function replay() { idx.value = 0; open.value = true; }
function next() {
  if (idx.value >= STEPS.length - 1) { void finish(); return; }
  idx.value += 1;
  const r = STEPS[idx.value].route;
  if (r && router.currentRoute.value.path !== r) void router.push(r);
}
function prev() { if (idx.value > 0) idx.value -= 1; }
async function finish() {
  open.value = false;
  m.state.guide_done = true;
  await m.save();
}
function onReplay() { replay(); }

onMounted(() => { void begin(); window.addEventListener('aiv-guide-replay', onReplay); });
onUnmounted(() => window.removeEventListener('aiv-guide-replay', onReplay));
</script>

<template>
  <div v-if="open" class="guide">
    <div class="guide-card">
      <div class="guide-top">
        <span class="u-badge ok">新手引导 {{ idx + 1 }} / {{ STEPS.length }}</span>
        <span class="spacer" />
        <button class="u-link" @click="finish">跳过新手引导</button>
      </div>
      <h3>{{ STEPS[idx].t }}</h3>
      <p>{{ STEPS[idx].d }}</p>
      <div class="guide-dots">
        <span v-for="(_, i) in STEPS" :key="i" :class="{ on: i === idx }" />
      </div>
      <div class="u-btns" style="justify-content:flex-end">
        <button class="btn ghost sm" :disabled="idx === 0" @click="prev">上一步</button>
        <button class="btn primary sm" @click="next">{{ idx >= STEPS.length - 1 ? '开始制作' : '下一步 · 请点击高亮区域继续' }}</button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.guide{position:fixed;inset:0;z-index:120;pointer-events:none;background:rgba(4,8,16,.28)}
.guide-card{position:absolute;left:50%;top:76px;transform:translateX(-50%);width:min(520px,calc(100% - 32px));background:var(--panel);border:1px solid var(--line2);border-radius:var(--radius);box-shadow:var(--shadow);padding:18px 20px;pointer-events:auto}
.guide-top{display:flex;align-items:center;gap:10px;margin-bottom:12px}
.guide-card h3{margin:0 0 8px;font-size:14px;font-weight:500}
.guide-card p{margin:0;color:var(--tx2);font-size:12px;line-height:1.9}
.guide-dots{display:flex;gap:5px;margin:14px 0}
.guide-dots span{width:16px;height:3px;border-radius:3px;background:var(--line2)}
.guide-dots span.on{background:var(--main)}
</style>
