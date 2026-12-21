<script setup lang="ts">
/** 新手引导 · 9 步前置准备（按 4.0 NewUserGuide 真值补齐「自动跟踪功能位置」，ADR-0113）。
 *
 *  4.0 只读取证（_reference/asar_extracted/dist/assets/）：
 *   · state-Bx3JkqGg.js：9 步各带 target([data-guide=…]) / placement / padding / action，
 *     推进靠 advance(action) 匹配真点高亮按钮；找不到目标时显示「正在定位下一步，请稍候…」。
 *   · NewUserGuide 组件：measure() 用 querySelector + getBoundingClientRect() 实时算高亮框；
 *     自动跟踪挂在 MutationObserver(body) / ResizeObserver(目标) / setInterval(240ms) /
 *     resize / scroll(capture) / transitionend 上，统一 requestAnimationFrame 节流；
 *     四块 guide-mask-part 挖洞实现「引导期间只有高亮区域可以操作」；
 *     guide-highlight-ring 高亮圈；卡片 style 按 placement 贴合目标、越界翻转、clamp 视口。
 *
 *  ADR-0019「独立设计语言」时这套定位机制被整体丢弃，只剩固定 top:76px 卡片 + 文案，
 *  界面一改版（导航由左侧 Dock 改顶部文字菜单）引导就指错地方。本轮按 4.0 补齐。
 *
 *  保留独立设计的两处（不破坏现有交互，已随拍板口径）：
 *   · 保留「上一步 / 下一步 / 跳过」按钮作为兜底；同时支持「点高亮区域推进」。
 *   · locating（目标未出现，如弹窗还没打开）时降级为不锁屏的半透明背景，
 *     避免 4.0 那种「只有高亮区域可操作」在没有出口时卡死；目标出现即恢复四块挖洞遮罩。
 */
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue';
import { useRouter } from 'vue-router';
import { useMedia } from '../stores/media';
import { useSession } from '../stores/session';

type Placement = 'left' | 'right' | 'dock-left' | 'bottom';
type Step = {
  t: string; d: string; hint?: string; route?: string;
  /** 主锚点。alt 为窄屏兜底锚点：≤980px 左侧栏被隐藏，导航只剩顶栏下拉。 */
  target: string; alt?: string; placement: Placement; padding?: number; final?: boolean;
};
type Rect = { top: number; left: number; right: number; bottom: number; width: number; height: number };

const STEPS: Step[] = [
  { t: '准备数字人 · 1/4', d: '点击「形象」，进入数字人形象库。', hint: '引导期间只有高亮区域可以操作。',
    route: '/avatars', target: '[data-guide="human-menu"]', alt: '.nav-select', placement: 'right', padding: 8 },
  { t: '准备数字人 · 2/4', d: '点击「导入数字人」，添加用于口播的视频素材。建议画面清晰、人物正面出镜。',
    hint: '点击高亮区域继续。', target: '[data-guide="human-import"]', placement: 'left', padding: 8 },
  { t: '准备数字人 · 3/4', d: '填写数字人名称，选择或拖入拍摄好的视频。',
    target: '[data-guide="human-form"]', placement: 'dock-left', padding: 10 },
  { t: '准备数字人 · 4/4', d: '点击「保存数字人」完成导入，随后自动进入音色准备。',
    hint: '保存成功后，将自动引导您创建专属音色。', target: '[data-guide="human-save"]', placement: 'left', padding: 10 },
  { t: '准备专属音色 · 1/4', d: '点击「声音」，进入音色管理页面。', hint: '数字人已经准备好了，现在为它配置声音。',
    route: '/voices', target: '[data-guide="voice-menu"]', alt: '.nav-select', placement: 'right', padding: 8 },
  { t: '准备专属音色 · 2/4', d: '点击「上传声音」。建议环境安静、人声清晰、无背景音乐。',
    target: '[data-guide="voice-upload"]', placement: 'left', padding: 8 },
  { t: '准备专属音色 · 3/4', d: '选择或拖入录制好的音频并命名。',
    target: '[data-guide="voice-form"]', placement: 'dock-left', padding: 10 },
  { t: '准备专属音色 · 4/4', d: '点击高亮按钮完成创建；试听确认后继续「添加音色」。',
    hint: '所需信息已经准备好，请点击高亮按钮完成音色创建。',
    target: '[data-guide="voice-save"]', placement: 'left', padding: 10 },
  { t: '前置准备已完成', d: '数字人与专属音色已就绪，开始创作。', hint: '可以开始创作了！',
    route: '/', target: '[data-guide="video-workflow"]', placement: 'left', padding: 12, final: true },
];

const m = useMedia();
const s = useSession();
const router = useRouter();
const open = ref(false);
const idx = ref(0);
const step = computed(() => STEPS[idx.value]);
const rect = ref<Rect | null>(null);
const locating = ref(false);
const vw = ref(window.innerWidth);
const vh = ref(window.innerHeight);
const cardH = ref(0);
const cardEl = ref<HTMLElement | null>(null);

let mo: MutationObserver | null = null;
let ro: ResizeObserver | null = null;
let timer = 0;
let raf = 0;
let lastEl: Element | null = null;

/** 4.0 NewUserGuide::R()：按当前步 target 找真实 DOM，实时 getBoundingClientRect()。
 *  取第一个「可见」匹配：响应式窄屏时 .mainnav 隐藏、同名锚点可能有多处，
 *  只按 4.0 的 querySelector 会拿到 0×0 的隐藏元素，故做可见性过滤（行为在桌面一致）。 */
function measure() {
  if (!open.value) return;
  vw.value = window.innerWidth;
  vh.value = window.innerHeight;
  const pick = (sel: string) =>
    Array.from(document.querySelectorAll(sel)).find(n => (n as HTMLElement).offsetParent !== null) as HTMLElement | undefined;
  const el = pick(step.value.target) || (step.value.alt ? pick(step.value.alt) : undefined) || null;
  if (!el) {
    rect.value = null; locating.value = true; lastEl = null;
    ro?.disconnect(); ro = null;
    if (cardEl.value) cardH.value = cardEl.value.offsetHeight;
    return;
  }
  if (el !== lastEl) {
    ro?.disconnect();
    if (typeof ResizeObserver !== 'undefined') { ro = new ResizeObserver(schedule); ro.observe(el); }
    lastEl = el;
    // 新目标可能停在可视区外（如从设置页重放，画布保留了上一页的滚动位置）：
    // 先滚动到视口中间再量，否则高亮框会被 clamp 成 0 高度贴在顶上，看着就是「对位不准」。
    const pre = el.getBoundingClientRect();
    if (pre.top < 8 || pre.bottom > vh.value - 8) {
      el.scrollIntoView({ block: 'center', inline: 'nearest' });
    }
  }
  const r = el.getBoundingClientRect();
  const pad = step.value.padding ?? 8;
  const top = Math.max(8, r.top - pad);
  const left = Math.max(8, r.left - pad);
  const right = Math.min(vw.value - 8, r.right + pad);
  const bottom = Math.min(vh.value - 8, r.bottom + pad);
  rect.value = { top, left, right, bottom,
                 width: Math.max(0, right - left), height: Math.max(0, bottom - top) };
  locating.value = false;
  if (cardEl.value) cardH.value = cardEl.value.offsetHeight;
}
/** 4.0 NewUserGuide::y()：rAF 节流，六个跟踪源共用。 */
function schedule() { window.cancelAnimationFrame(raf); raf = window.requestAnimationFrame(measure); }

/** 四块遮罩挖洞：上 / 左 / 右 / 下，只留高亮矩形可操作。 */
const masks = computed(() => {
  const r = rect.value, W = vw.value, H = vh.value;
  if (!r) return [];
  return [
    { top: 0, left: 0, width: W, height: r.top },
    { top: r.top, left: 0, width: r.left, height: r.height },
    { top: r.top, left: r.right, width: Math.max(0, W - r.right), height: r.height },
    { top: r.bottom, left: 0, width: W, height: Math.max(0, H - r.bottom) },
  ];
});
const ringStyle = computed(() => rect.value
  ? { top: rect.value.top + 'px', left: rect.value.left + 'px',
      width: rect.value.width + 'px', height: rect.value.height + 'px' }
  : { display: 'none' });

/** 4.0 NewUserGuide::U()：卡片按 placement 贴合目标、越界翻转、clamp 到视口。
 *  bottom 为本产品顶部文字导航新增（4.0 是左侧 Dock，只有 left/right/dock-left）。 */
const cardStyle = computed(() => {
  const r = rect.value, W = vw.value, H = vh.value;
  const p = Math.min(360, W - 32), gap = 20;
  const h = cardH.value || (step.value.final ? 292 : 260);
  if (!r) return { width: p + 'px', left: Math.max(16, (W - p) / 2) + 'px',
                   top: Math.max(16, (H - h) / 2) + 'px' };
  const pl = step.value.placement;
  if (pl === 'dock-left') {
    const w = Math.min(p, Math.max(260, r.left - 40));
    // 左侧空间足够：贴目标左边、垂直居中（4.0 dock-left 原口径）。
    if (r.left - gap - 16 >= w) {
      return { width: w + 'px', left: Math.max(16, r.left - w - gap) + 'px',
               top: Math.max(16, (H - h) / 2) + 'px' };
    }
    // 目标过宽 / 过靠左（如整块面板）：左侧放不下时卡片会被 clamp 到 left:16
    // 压住高亮区域 → 按 4.0 U() 越界翻转口径改挂目标下方（不够则上方），水平居中。
    let top = r.bottom + gap;
    if (top + h > H - 16) top = Math.max(16, r.top - h - gap);
    top = Math.min(Math.max(16, top), Math.max(16, H - h - 16));
    const left = Math.min(Math.max(16, r.left + r.width / 2 - p / 2), Math.max(16, W - p - 16));
    return { width: p + 'px', left: left + 'px', top: top + 'px' };
  }
  if (pl === 'bottom') {
    let top = r.bottom + gap;
    if (top + h > H - 16) top = Math.max(16, r.top - h - gap);
    top = Math.min(Math.max(16, top), Math.max(16, H - h - 16));
    const left = Math.min(Math.max(16, r.left + r.width / 2 - p / 2), Math.max(16, W - p - 16));
    return { width: p + 'px', left: left + 'px', top: top + 'px' };
  }
  const toRight = pl === 'right';
  let left = toRight ? r.right + gap : r.left - p - gap;
  if (left < 16 || left + p > W - 16) left = toRight ? r.left - p - gap : r.right + gap;
  if (left < 16 || left + p > W - 16) left = Math.min(Math.max(16, r.left), W - p - 16);
  const top = Math.min(Math.max(16, r.top + (r.height - h) / 2), Math.max(16, H - h - 16));
  return { width: p + 'px', left: left + 'px', top: top + 'px' };
});

async function begin() {
  await m.boot(); await s.boot();
  if (!m.state.guide_done && s.logged_in && s.licensed) {
    // 第 1 步锚点在「形象」导航上，先落到该页，避免开局就「正在定位下一步」。
    const r = STEPS[idx.value].route;
    if (r && router.currentRoute.value.path !== r) void router.push(r);
    window.setTimeout(() => { open.value = true; }, 900);
  }
}
function replay() {
  idx.value = 0; open.value = true;
  // 重放时若在别的页面（如设置页），先回到第 1 步所在页面，否则锚点找不到。
  const r = STEPS[0].route;
  if (r && router.currentRoute.value.path !== r) void router.push(r);
}
function next() {
  if (idx.value >= STEPS.length - 1) { void finish(); return; }
  idx.value += 1;
  const r = step.value.route;
  if (r && router.currentRoute.value.path !== r) void router.push(r);
}
function prev() { if (idx.value > 0) idx.value -= 1; }
async function finish() {
  open.value = false;
  m.state.guide_done = true;
  await m.save();
}
function onReplay() { replay(); }

/** 4.0 advance(action)：点当前步高亮区域内的真实控件即推进（原点击先执行，
 *  如打开导入弹窗 / 路由跳转，再由 MutationObserver + 240ms 轮询定位下一步）。 */
function onDocClick(e: MouseEvent) {
  if (!open.value || locating.value || step.value.final) return;
  const t = e.target as Element | null;
  if (!t || typeof t.closest !== 'function') return;
  const el = t.closest('[data-guide]');
  if (!el || !el.matches(step.value.target)) return;
  window.setTimeout(() => { if (open.value) next(); }, 60);
}
/** 4.0 NewUserGuide::O()：Tab 焦点只在「高亮目标 + 卡片」内循环，Esc 不关闭。 */
function onKeydown(e: KeyboardEvent) {
  if (!open.value) return;
  if (e.key === 'Escape') { e.preventDefault(); return; }
  if (e.key !== 'Tab') return;
  const sel = 'button:not([disabled]), input:not([disabled]), textarea:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])';
  const nodes: HTMLElement[] = [];
  for (const n of Array.from(lastEl?.querySelectorAll(sel) || [])) nodes.push(n as HTMLElement);
  if (lastEl && (lastEl as HTMLElement).matches(sel)) nodes.unshift(lastEl as HTMLElement);
  for (const n of Array.from(cardEl.value?.querySelectorAll(sel) || [])) nodes.push(n as HTMLElement);
  const uniq = [...new Set(nodes)].filter(n => n.offsetParent !== null);
  if (!uniq.length) { e.preventDefault(); return; }
  const i = uniq.indexOf(document.activeElement as HTMLElement);
  e.preventDefault();
  uniq[e.shiftKey ? (i <= 0 ? uniq.length - 1 : i - 1) : (i === uniq.length - 1 ? 0 : i + 1)]?.focus();
}

watch(idx, async () => { rect.value = null; locating.value = true; await nextTick(); schedule(); });
watch(open, async (v) => {
  if (v) { await nextTick(); schedule(); }
  else { rect.value = null; locating.value = false; }
});

onMounted(() => {
  void begin();
  window.addEventListener('aiv-guide-replay', onReplay);
  mo = new MutationObserver(schedule);
  mo.observe(document.body, { childList: true, subtree: true });
  timer = window.setInterval(schedule, 240);
  window.addEventListener('resize', schedule);
  window.addEventListener('scroll', schedule, true);
  document.addEventListener('transitionend', schedule, true);
  document.addEventListener('keydown', onKeydown, true);
  document.addEventListener('click', onDocClick, true);
});
onUnmounted(() => {
  window.removeEventListener('aiv-guide-replay', onReplay);
  window.cancelAnimationFrame(raf); window.clearInterval(timer);
  mo?.disconnect(); ro?.disconnect();
  window.removeEventListener('resize', schedule);
  window.removeEventListener('scroll', schedule, true);
  document.removeEventListener('transitionend', schedule, true);
  document.removeEventListener('keydown', onKeydown, true);
  document.removeEventListener('click', onDocClick, true);
});
</script>

<template>
  <!-- 必须 Teleport 到 body：.shell 带 backdrop-filter，会成为 fixed 后代的包含块，
       挂在里面时高亮框/遮罩会整体偏移 ~13px（这就是「引导对位不准」的根因）。 -->
  <Teleport to="body">
    <div v-if="open" class="guide" aria-live="polite">
      <!-- 四块遮罩挖洞：只有高亮矩形内的真实控件可操作（4.0 guide-mask-part） -->
      <template v-if="!locating">
        <div v-for="(mk, i) in masks" :key="i" class="guide-mask-part"
             :style="{ top: mk.top + 'px', left: mk.left + 'px', width: mk.width + 'px', height: mk.height + 'px' }"
             @click.stop @mousedown.stop @wheel.prevent />
        <div class="guide-highlight-ring" :style="ringStyle" />
      </template>
      <!-- 目标尚未出现（弹窗没打开 / 窄屏导航隐藏）：降级为不锁屏，保留按钮出口 -->
      <div v-else class="guide-dim" />

      <section ref="cardEl" class="guide-card"
               :class="{ 'is-final': step.final, 'is-locating': locating }"
               :style="cardStyle" role="dialog" aria-modal="true" :aria-label="step.t">
        <div class="guide-top">
          <span class="u-badge ok">新手引导 {{ idx + 1 }} / {{ STEPS.length }}</span>
          <span class="spacer" />
          <button class="u-link" @click="finish">跳过新手引导</button>
        </div>
        <h3>{{ step.t }}</h3>
        <p>{{ step.d }}</p>
        <p v-if="step.hint || locating" class="guide-hint">
          {{ locating && !step.final ? '正在定位下一步，请稍候…' : step.hint }}
        </p>
        <div class="guide-dots">
          <span v-for="(_, i) in STEPS" :key="i" :class="{ on: i === idx }" />
        </div>
        <div class="u-btns" style="justify-content:flex-end">
          <button class="btn ghost sm" :disabled="idx === 0" @click="prev">上一步</button>
          <button class="btn primary sm" @click="next">{{ idx >= STEPS.length - 1 ? '开始制作' : '下一步 · 请点击高亮区域继续' }}</button>
        </div>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
/* .guide 自身不拦截点击：只有四块遮罩拦截，高亮矩形内点击穿透到真实功能控件。
   z-index 120 > .u-mask(90)：导入弹窗内的表单/按钮也能被高亮圈与卡片覆盖定位。 */
.guide{position:fixed;inset:0;z-index:120;pointer-events:none}
.guide-dim{position:fixed;inset:0;background:rgba(4,8,16,.28);pointer-events:none}
.guide-mask-part{position:fixed;background:rgba(4,8,16,.55);pointer-events:auto;z-index:1}
.guide-highlight-ring{position:fixed;z-index:2;pointer-events:none;border:2px solid var(--seal);
  border-radius:8px;box-shadow:0 0 0 3px var(--seal-soft)}
/* 卡片位置由 cardStyle 按目标 rect 实时算出，不再写死 top:76px 居中。 */
.guide-card{position:fixed;z-index:3;background:var(--panel);border:1px solid var(--line2);
  border-radius:var(--radius);box-shadow:var(--shadow);padding:18px 20px;pointer-events:auto}
.guide-card.is-locating{border-color:var(--rule2)}
.guide-top{display:flex;align-items:center;gap:10px;margin-bottom:12px}
.guide-card h3{margin:0 0 8px;font-size:14px;font-weight:500}
.guide-card p{margin:0;color:var(--tx2);font-size:12px;line-height:1.9}
.guide-card .guide-hint{margin-top:8px;font-size:11.5px;color:var(--ink3);line-height:1.7}
.guide-dots{display:flex;gap:5px;margin:14px 0}
.guide-dots span{width:16px;height:3px;border-radius:3px;background:var(--line2)}
.guide-dots span.on{background:var(--main)}
</style>
