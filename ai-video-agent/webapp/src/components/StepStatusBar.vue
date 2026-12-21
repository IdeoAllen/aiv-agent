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
import { computed, onMounted, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { CHAPTERS } from '../brand';
import { money, centsPerSecond, secondsOf, useTiers } from '../stores/tiers';
import { get } from '../api/http';

const route = useRoute();
const router = useRouter();
const tiers = useTiers();
const pending = ref<{ count: number; total_cents: number }>({ count: 0, total_cents: 0 });
const open = ref(false);
/** 每秒价与余额可出时长：一个数就能判断要不要充值 */
const perSecond = computed(() =>
  centsPerSecond(tiers.selected?.points_per_minute || 0, tiers.rate));
const seconds = computed(() =>
  secondsOf(tiers.points || 0, tiers.selected?.points_per_minute || 0));
function choose(code: string) {
  tiers.select(code);
  open.value = false;
}

async function loadPending() {
  try {
    const r: any = await get('/api/tiers/unpaid', 5000);
    pending.value = { count: r?.count || 0, total_cents: r?.total_cents || 0 };
  } catch { pending.value = { count: 0, total_cents: 0 }; }
}
onMounted(() => { tiers.load().catch(() => {}); void loadPending(); });

const pid = computed(() => String(route.params.id || ''));
const n = computed(() => Math.max(1, Math.min(CHAPTERS.length, Number(route.params.n) || 1)));
/** 切换章节时刷新待支付状态（生成/支付会改变它）。 */
watch(n, () => { void loadPending(); });
const nextLabel = computed(() => {
  if (n.value >= CHAPTERS.length) return '流程已完成';
  return `下一章 · ${CHAPTERS[n.value].name} →`;
});

function goStep(i: number) { router.push(`/project/${pid.value}/step/${i}`); }
function next() { if (n.value < CHAPTERS.length) goStep(n.value + 1); }
</script>

<template>
  <div class="step-statusbar">
    <!-- 档位：常驻底部但把「用哪套模型 / 每秒多少 / 余额还能出多少秒」一次说清 -->
    <div class="sb-tier">
      <button class="sb-tier-btn" @click="open = !open"
              :title="`效果档位：按成片时长扣积分，每秒 ¥${money(perSecond)}（1 元 = ${tiers.rate} 积分）`">
        <b>{{ tiers.selected?.name || '标准' }}</b>
        <span>¥{{ money(perSecond) }}/秒</span>
        <em v-if="tiers.selected?.model_label">{{ tiers.selected.model_label }}</em>
      </button>
      <!-- 状态条本身 overflow:hidden（保证按钮位置恒定），弹层必须挂到 body 才不会被裁掉 -->
      <Teleport to="body">
        <div v-if="open" class="sb-mask" @click="open = false" />
        <div v-if="open" class="sb-pop">
          <div class="pop-head">
            <b>本次出片效果</b>
            <span>1 元 = {{ tiers.rate }} 积分</span>
          </div>
          <button v-for="t in tiers.items" :key="t.code" class="pop-item"
                  :class="{ on: tiers.selected?.code === t.code }" @click="choose(t.code)">
            <div class="pi-top">
              <b>{{ t.name }}</b>
              <span v-if="t.model_label" class="pi-tag">{{ t.model_label }}</span>
              <strong>¥{{ money(centsPerSecond(t.points_per_minute, tiers.rate)) }}/秒</strong>
            </div>
            <p>{{ t.description }}</p>
          </button>
          <div class="pop-foot">
            <span>余额 {{ tiers.points }} 积分 · 约可出 {{ seconds }} 秒</span>
            <button v-if="seconds < 1" class="btn primary sm" @click="router.push('/shop')">去充值</button>
          </div>
        </div>
      </Teleport>
    </div>
    <button v-if="pending.count" class="sb-pending" @click="router.push('/shop')">
      待支付 ¥{{ money(pending.total_cents) }} · {{ pending.count }} 条
    </button>
    <div class="sb-actions">
      <button class="btn ghost sm" :disabled="n === 1" @click="goStep(n - 1)">上一章</button>
      <button class="btn primary next-btn" :disabled="n === CHAPTERS.length" @click="next">{{ nextLabel }}</button>
    </div>
  </div>
</template>

<style scoped>
/* 壳层固定末项：不换行 + 固定高度 → 按钮在屏幕上的 x/y 恒定，不与画布内容互相挤压 */
.step-statusbar{
  flex:none;height:56px;box-sizing:border-box;
  display:flex;align-items:center;gap:12px;flex-wrap:nowrap;
  border-top:1px solid var(--glass-line);background:rgba(255,255,255,.04);
  backdrop-filter:var(--glass-blur);-webkit-backdrop-filter:var(--glass-blur);
  padding:0 18px;overflow:hidden;
}
.sb-tier{position:relative;flex:none}
.sb-tier-btn{
  display:flex;align-items:center;gap:8px;padding:6px 12px;cursor:pointer;white-space:nowrap;
  border:1px solid var(--glass-line);border-radius:12px;background:rgba(255,255,255,.06);
  color:var(--tx);font-size:12px;
}
.sb-tier-btn b{font-size:12.5px;font-weight:600}
.sb-tier-btn span{color:var(--ink3)}
.sb-tier-btn em{
  font-style:normal;font-size:10.5px;padding:1px 7px;border-radius:999px;
  background:var(--seal-soft);color:var(--seal);border:1px solid var(--seal-line);
}
.sb-mask{position:fixed;inset:0;z-index:30}
.sb-pop{
  position:fixed;left:18px;bottom:70px;z-index:31;width:330px;padding:12px;
  border:1px solid var(--glass-line);border-radius:14px;background:var(--sheet);
  box-shadow:var(--shell-shadow);backdrop-filter:var(--glass-blur);
}
.pop-head{display:flex;align-items:baseline;justify-content:space-between;margin-bottom:8px}
.pop-head b{font-size:13px;color:var(--tx)}
.pop-head span{font-size:11px;color:var(--ink3)}
.pop-item{
  display:block;width:100%;text-align:left;margin-bottom:6px;padding:9px 10px;cursor:pointer;
  border:1px solid var(--rule);border-radius:10px;background:none;color:var(--tx);
}
.pop-item:hover{background:rgba(255,255,255,.05)}
.pop-item.on{border-color:var(--seal-line);background:var(--seal-soft)}
.pi-top{display:flex;align-items:center;gap:8px}
.pi-top b{font-size:12.5px}
.pi-tag{
  font-size:10px;padding:0 7px;border-radius:999px;
  background:var(--seal-soft);color:var(--seal);border:1px solid var(--seal-line);
}
.pi-top strong{margin-left:auto;font-size:12px;color:var(--seal);font-variant-numeric:tabular-nums}
.pop-item p{margin:4px 0 0;font-size:11px;line-height:1.5;color:var(--ink3)}
.pop-foot{
  display:flex;align-items:center;justify-content:space-between;gap:10px;padding-top:8px;
  border-top:1px solid var(--rule);font-size:11.5px;color:var(--ink3);
}
.shop-btn{flex:none}
.sb-pending{
  flex:none;font-size:12px;color:var(--warn);border:1px solid var(--st-warn-ln);
  background:var(--st-warn-bg);padding:5px 11px;border-radius:10px;white-space:nowrap;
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
  /* 窄屏保留「上一章」：只压缩档位与主按钮宽度，不隐藏任何导航动作 */
  .step-statusbar{padding:0 12px;gap:8px}
  .sb-tier-btn{font-size:11.5px;padding:5px 9px;gap:6px}
  .sb-tier-btn em{display:none}
  .sb-pop{width:min(300px, calc(100vw - 32px))}
  .sb-actions{gap:8px}
  .sb-actions .next-btn{width:126px;min-width:126px;max-width:126px}
}
</style>
