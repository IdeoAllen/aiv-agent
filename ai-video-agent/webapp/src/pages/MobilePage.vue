<script setup lang="ts">
/** 移动端成片库（需求 #5）：与桌面 5 步向导完全解耦的极简列表界面。
 *  创建新成片库 → 列表（待生成/生成中/完成 + 开始生成/查看视频/删除）→ 一键生成 → 查看视频。
 *  仅关注核心业务，不暴露任何 5 步编辑入口。 */
import { ref, onMounted, onUnmounted, computed } from 'vue';
import { get, post, del } from '../api/http';
import { useSession } from '../stores/session';
import { useMedia } from '../stores/media';
import { centsPerSecond, money, useTiers } from '../stores/tiers';

const session = useSession();
const media = useMedia();
const tiers = useTiers();

interface Counts { pending: number; generating: number; done: number; failed: number }
interface Batch {
  id: string; name: string; source_kind: string; source_text: string;
  item_count: number; created_at: string; counts: Counts;
}
interface Item {
  id: string; batch_id: string; title: string; script: string;
  status: string; video_url: string | null; error: string | null;
}

const batches = ref<Batch[]>([]);
const itemsMap = ref<Record<string, Item[]>>({});
const balance = computed(() => tiers.points);
const loading = ref(true);
const busy = ref(false);
const creating = ref(false);
const buying = ref(false);
const provider = ref('wechat');

const showCreate = ref(false);
const showRedeem = ref(false);
const playing = ref<string | null>(null);
const form = ref({ source: '', count: 5 });
const batchGenLock = ref<Record<string, boolean>>({});
const selected = ref({ avatar_id: '', voice_id: '' });
const avatars = computed(() => (media.state.avatars || []).filter(a => a.video));
const voices = computed(() => (media.state.voices || []).filter(v => v.url || v.sample || v.voice_id));

const token = () => { try { return localStorage.getItem('aiv-token') || ''; } catch { return ''; } };
const videoSrc = (it: Item) => it.video_url ? `${it.video_url}?token=${encodeURIComponent(token())}` : '';
const statusLabel = (s: string) =>
  ({ pending: '待生成', generating: '生成中', done: '完成', failed: '失败' }[s] || s);

const hasGenerating = computed(() =>
  Object.values(itemsMap.value).some(arr => arr.some(i => i.status === 'generating')));
const itemsOf = (bid: string) => itemsMap.value[bid] || [];

/** 生成前先把「预计多少秒、大概多少钱」说清楚；最终以成片实际时长为准。
 *  与后端同一算法：中文口播约 4.5 字/秒、不足 15 秒按 15 秒估。 */
function estimateOf(it: Item): string {
  const ppm = Number(tiers.selected?.points_per_minute) || 0;
  if (!ppm) return '';
  const chars = String(it.script || '').replace(/\s/g, '').length;
  const sec = Math.max(15, Math.ceil(chars / 4.5));
  const pts = Math.max(1, Math.ceil(sec * ppm / 60));
  return `预计 ${sec} 秒 · 约 ¥${money(Math.round(pts * 100 / (tiers.rate || 10)))}`;
}

async function loadBalance() {
  try { await tiers.load(); } catch { /* ignore */ }
}
async function loadBatches() {
  try {
    const r = await get<{ items: Batch[] }>('/api/mobile/batches');
    batches.value = r.items || [];
    await Promise.all(batches.value.map(b => loadItems(b.id)));
  } catch (e: any) { session.say(e?.message || '加载失败', 'error'); }
  finally { loading.value = false; }
}
async function loadItems(bid: string) {
  try {
    const r = await get<{ items: Item[] }>(`/api/mobile/batches/${bid}/items`);
    itemsMap.value[bid] = r.items || [];
  } catch { /* keep stale */ }
}

let timer: number | null = null;
function startPoll() {
  if (timer) return;
  timer = window.setInterval(async () => {
    await Promise.all(batches.value.map(b => loadItems(b.id)));
    await loadBalance();
    if (!hasGenerating.value) stopPoll();
  }, 3000);
}
function stopPoll() { if (timer) { clearInterval(timer); timer = null; } }

function openCreate() { form.value = { source: '', count: 5 }; showCreate.value = true; }
async function create() {
  const src = form.value.source.trim();
  if (!src) { session.say('请输入链接内容或关键词', 'error'); return; }
  creating.value = true;
  try {
    await post('/api/mobile/batches', { source: src, count: form.value.count });
    showCreate.value = false;
    await loadBatches();
    await loadBalance();
    session.say('成片库已创建');
  } catch (e: any) { session.say(e?.message || '创建失败', 'error'); }
  finally { creating.value = false; }
}

async function gen(it: Item) {
  busy.value = true;
  try {
    await post(`/api/mobile/items/${it.id}/generate`,
               { ...selected.value, tier_code: tiers.selected?.code || 'ordinary' });
    await loadItems(it.batch_id);
    await loadBalance();
    startPoll();
  } catch (e: any) {
    session.say(e?.message || '生成失败', 'error');
    await loadBalance();
  } finally { busy.value = false; }
}
async function batchGen(b: Batch) {
  if (batchGenLock.value[b.id]) return;
  batchGenLock.value[b.id] = true;
  try {
    await post(`/api/mobile/batches/${b.id}/generate-batch`,
               { ...selected.value, tier_code: tiers.selected?.code || 'ordinary' });
    await loadItems(b.id);
    await loadBatches();
    await loadBalance();
    startPoll();
    session.say('已开始批量生成');
  } catch (e: any) { session.say(e?.message || '批量生成失败', 'error'); }
  finally { batchGenLock.value[b.id] = false; }
}
async function removeItem(it: Item) {
  if (!window.confirm(`删除「${it.title}」？`)) return;
  try {
    await del(`/api/mobile/items/${it.id}`);
    await loadItems(it.batch_id);
    await loadBatches();
  } catch (e: any) { session.say(e?.message || '删除失败', 'error'); }
}
function view(it: Item) { playing.value = videoSrc(it); }

async function buy(packageId?: string) {
  buying.value = true;
  try {
    const r = await tiers.buy(provider.value, packageId);
    // 当前只接微信 Native 扫码：手机端不能直接唤起，提示到电脑端扫码，避免跳转失败。
    if (r?.payment?.code_url) session.say('订单已创建，请到电脑端「售卖管理」扫码完成支付', 'error');
    else session.say('订单已创建，但支付通道未返回扫码信息；未支付不会到账', 'error');
  } catch (e: any) { session.say(e?.message || '购买失败，请稍后重试', 'error'); }
  finally { buying.value = false; }
}

async function loadMedia() {
  try {
    await media.boot();
    const avatar = avatars.value.find(a => a.id.startsWith('avatar-u-')) || avatars.value[0];
    const voice = voices.value.find(v => v.id.startsWith('voice-u-')) || voices.value[0];
    selected.value = { avatar_id: avatar?.id || '', voice_id: voice?.id || '' };
  } catch (e: any) { session.say(e?.message || '形象声音加载失败', 'error'); }
}

onMounted(async () => { await Promise.all([loadBatches(), loadBalance(), loadMedia()]); });
onUnmounted(stopPoll);
</script>

<template>
  <div class="m-app">
    <header class="m-head">
      <div class="m-title">成片库</div>
      <button class="m-bal" @click="showRedeem = true">积分 {{ balance }}</button>
    </header>

    <div class="m-toolbar">
      <button class="m-create" @click="openCreate">+ 创建新成片库</button>
    </div>

    <div class="m-tier-picker" aria-label="效果档位">
      <button v-for="t in tiers.items" :key="t.code" :class="{ on: tiers.selected?.code === t.code }"
              @click="tiers.select(t.code)">
        <b>{{ t.name }}</b><span>¥{{ money(centsPerSecond(t.points_per_minute, tiers.rate)) }}/秒</span>
      </button>
    </div>

    <div class="m-profile">
      <label>形象
        <select v-model="selected.avatar_id">
          <option value="">系统默认</option>
          <option v-for="a in avatars" :key="a.id" :value="a.id">{{ a.name }}</option>
        </select>
      </label>
      <label>声音
        <select v-model="selected.voice_id">
          <option value="">系统默认</option>
          <option v-for="v in voices" :key="v.id" :value="v.id">{{ v.name }}</option>
        </select>
      </label>
    </div>

    <p class="m-hint">
      云端生成一条约 6–10 分钟（真唇形对齐最花时间）。提交后可以退出页面，
      稍后回来点「查看视频」即可，生成过程不占用手机。
    </p>

    <div v-if="!loading && !tiers.items.length" class="m-empty">档位均已下架</div>
    <div v-if="loading" class="m-empty">加载中…</div>

    <div v-for="b in batches" :key="b.id" class="m-batch">
      <div class="m-batch-head">
        <div class="m-batch-name">{{ b.name }}</div>
        <button
          v-if="b.counts.pending > 0"
          class="m-batch-btn"
          :class="{ 'is-running': batchGenLock[b.id] }"
          :disabled="batchGenLock[b.id]"
          @click="batchGen(b)"
        >{{ batchGenLock[b.id] ? '批量生成中…' : '批量生成' }}</button>
      </div>
      <div class="m-table">
        <div class="m-row m-row-head"><span>状态</span><span>操作</span></div>
        <div v-for="it in itemsOf(b.id)" :key="it.id" class="m-row">
          <span class="m-st-cell">
            <span class="m-status" :class="'s-' + it.status">{{ statusLabel(it.status) }}</span>
            <em v-if="it.status === 'pending'" class="m-est">{{ estimateOf(it) }}</em>
          </span>
          <span class="m-act">
            <button v-if="it.status === 'done'" class="btn-view" @click="view(it)">查看视频</button>
            <button v-else-if="it.status === 'generating'" class="btn-gen" disabled>生成中</button>
            <button v-else class="btn-gen" :disabled="busy" @click="gen(it)">开始生成</button>
            <button class="btn-del" title="删除" @click="removeItem(it)">删除</button>
          </span>
        </div>
        <div v-if="itemsOf(b.id).length === 0" class="m-row m-row-empty">暂无条目</div>
      </div>
    </div>

    <div v-if="!loading && batches.length === 0" class="m-empty">
      还没有成片库
    </div>

    <!-- 创建 -->
    <div v-if="showCreate" class="m-mask" @click.self="showCreate = false">
      <div class="m-sheet">
        <h3>创建新成片库</h3>
        <textarea v-model="form.source" rows="4"
          placeholder="粘贴链接或输入关键词"></textarea>
        <label class="m-count">
          生成条数
          <input type="number" v-model.number="form.count" min="1" max="20" />
        </label>
        <div class="m-actions">
          <button @click="showCreate = false">取消</button>
          <button class="primary" :disabled="creating" @click="create">
            {{ creating ? '创建中…' : '创建' }}
          </button>
        </div>
      </div>
    </div>

    <!-- 积分余额与充值（手机端只读，扫码在电脑端完成） -->
    <div v-if="showRedeem" class="m-mask" @click.self="showRedeem = false">
      <div class="m-sheet">
        <h3>积分余额</h3>
        <div class="m-balance-detail">
          当前可用 {{ balance }} 积分 · 1 元 = {{ tiers.rate }} 积分 · 永久有效
        </div>
        <div v-if="!tiers.payment.wechat && !tiers.payment.alipay" class="m-pay-notice">
          在线支付未配置，不会创建订单或扣款。
        </div>
        <label class="m-provider">支付方式
          <select v-model="provider">
            <option value="wechat">微信支付</option>
            <option value="alipay">支付宝</option>
          </select>
        </label>
        <div v-if="tiers.selected" class="m-purchase-row">
          <span>单次充值 {{ tiers.selected.point_cost }} 积分 · ¥{{ money(tiers.selected.unit_price_cents) }}</span>
          <button class="primary" :disabled="buying" @click="buy()">购买</button>
        </div>
        <div v-for="p in tiers.packages" :key="p.id" class="m-package">
          <div><b>{{ p.name }}</b><span>{{ p.point_amount }} 积分</span></div>
          <strong>¥{{ money(p.price_cents) }}</strong>
          <button class="primary" :disabled="buying" @click="buy(p.id)">购买</button>
        </div>
        <p v-if="!tiers.packages.length" class="m-no-package">暂无可售套餐</p>
        <div class="m-actions">
          <button @click="showRedeem = false">关闭</button>
        </div>
      </div>
    </div>

    <!-- 播放 -->
    <div v-if="playing" class="m-mask dark" @click.self="playing = null">
      <div class="m-video">
        <video :src="playing" controls autoplay playsinline></video>
        <button class="primary" @click="playing = null">关闭</button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.m-app {
  max-width: 480px;
  margin: 0 auto;
  min-height: 100vh;
  background: var(--paper, #2a1a45);
  padding: 14px 14px 40px;
  box-sizing: border-box;
  font-family: var(--sans, system-ui, -apple-system, "PingFang SC", sans-serif);
  color: var(--tx, #f6f2fd);
}
.m-head { display: flex; align-items: center; justify-content: space-between; margin-bottom: 12px; }
.m-title { font-size: 20px; font-weight: 700; letter-spacing: .04em; }
.m-bal {
  border: 1px solid var(--rule2, #e3e3e8); background: var(--panel, #fff);
  color: var(--seal, #7c5cff); border-radius: 999px; padding: 6px 14px;
  font-size: 13px; font-weight: 600; cursor: pointer;
}
.m-toolbar { display: flex; justify-content: flex-end; margin-bottom: 12px; }
.m-tier-picker { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; margin-bottom: 12px; }
.m-tier-picker button { min-width: 0; padding: 10px 6px; border: 1px solid var(--rule2, #e0e0e6); border-radius: 12px; background: var(--panel, #fff); color: var(--tx, #1f2329); display: flex; flex-direction: column; gap: 5px; cursor: pointer; }
.m-tier-picker button.on { border-color: var(--seal, #b39bfb); background: rgba(179,155,251,.16); }
.m-tier-picker button.on b { color: var(--seal, #b39bfb); }
.m-tier-picker b { font-size: 14px; }
.m-tier-picker span { font-size: 11px; color: var(--ink2, #5f6368); line-height: 1.4; }
.m-profile { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin-bottom: 12px; }
.m-hint {
  margin: 0 0 14px; font-size: 12px; line-height: 1.65;
  color: var(--ink2, #5f6368);
  background: var(--panel2, rgba(255,255,255,.05));
  border: 1px solid var(--rule2, rgba(255,255,255,.08));
  border-radius: 12px; padding: 10px 12px;
}
.m-profile label { display: flex; flex-direction: column; gap: 6px; font-size: 12px; color: var(--ink2, #5f6368); }
.m-profile select {
  width: 100%; min-width: 0; border: 1px solid var(--rule2, #e0e0e6);
  border-radius: 12px; padding: 10px 11px; background: var(--panel, #fff);
  color: var(--tx, #1f2329); font: 14px inherit;
}
.m-create {
  background: var(--solid, #c8b5fb); color: var(--solid-tx, #241539); border: 0; border-radius: 12px;
  padding: 10px 16px; font-size: 14px; font-weight: 600; cursor: pointer;
}
.m-batch {
  background: var(--panel, #fff); border: 1px solid var(--rule2, #ececf0);
  border-radius: 16px; margin-bottom: 14px; overflow: hidden;
}
.m-batch-head { display: flex; align-items: center; justify-content: space-between; padding: 12px 14px; border-bottom: 1px solid var(--rule2, #f0f0f3); }
.m-batch-name { font-size: 15px; font-weight: 600; }
.m-batch-btn {
  background: var(--seal-soft, #efeaff); color: var(--seal, #7c5cff); border: 0;
  border-radius: 999px; padding: 7px 14px; font-size: 13px; font-weight: 600; cursor: pointer;
}
.m-batch-btn.is-running { opacity: .65; cursor: default; }
.m-table { display: flex; flex-direction: column; }
.m-row { display: flex; align-items: center; justify-content: space-between; padding: 11px 14px; border-top: 1px solid var(--rule2, #f3f3f6); gap: 10px; }
.m-row:first-child { border-top: 0; }
.m-row-head { font-size: 12px; color: var(--ink3, #9aa0a6); font-weight: 600; padding-top: 9px; padding-bottom: 9px; background: var(--panel2, #fafafa); }
.m-row-empty { justify-content: center; color: var(--ink3, #9aa0a6); font-size: 13px; padding: 20px; }
.m-status { font-size: 12.5px; padding: 4px 11px; border-radius: 8px; font-weight: 600; flex: none; }
.m-st-cell { display: flex; flex-direction: column; gap: 3px; flex: none; }
.m-est { font-style: normal; font-size: 11px; color: var(--ink3, #9aa0a6); }
.s-pending { background: var(--st-warn-bg, #3a2c1a); color: var(--warn, #f0b45f); }
.s-generating { background: var(--st-run-bg, #2d2348); color: var(--seal, #b39bfb); }
.s-done { background: var(--st-ok-bg, #1c3a2c); color: var(--ok, #5fd6a3); }
.s-failed { background: var(--st-bad-bg, #3d1f2a); color: var(--bad, #ff7f93); }
.m-act { display: flex; align-items: center; gap: 8px; }
.btn-view { background: var(--st-ok-bg, #1c3a2c); color: var(--ok, #5fd6a3); border: 0; border-radius: 8px; padding: 7px 14px; font-size: 13px; font-weight: 600; cursor: pointer; }
.btn-gen { background: var(--solid, #c8b5fb); color: var(--solid-tx, #241539); border: 0; border-radius: 8px; padding: 7px 14px; font-size: 13px; font-weight: 600; cursor: pointer; }
.btn-gen:disabled { opacity: .5; cursor: default; }
.btn-del { background: transparent; border: 0; color: var(--ink3, #b3b8be); font-size: 12px; cursor: pointer; padding: 6px; }
.btn-del:hover { color: #d9534f; }
.m-empty { text-align: center; color: var(--ink3, #9aa0a6); font-size: 13px; padding: 40px 16px; }
.m-mask { position: fixed; inset: 0; background: rgba(10,5,20,.66); display: flex; align-items: flex-end; justify-content: center; z-index: 50; }
.m-mask.dark { align-items: center; background: rgba(6,2,14,.88); }
.m-sheet {
  width: 100%; max-width: 480px;
  background: var(--sheet, #332050);
  border: 1px solid var(--glass-line, rgba(255,255,255,.13));
  backdrop-filter: var(--glass-blur, blur(22px));
  -webkit-backdrop-filter: var(--glass-blur, blur(22px));
  border-radius: 20px 20px 0 0; padding: 20px; box-sizing: border-box;
  display: flex; flex-direction: column; gap: 12px;
  max-height: 88dvh; overflow-y: auto;
}
.m-balance-detail { font-size: 13px; line-height: 1.6; color: var(--ink2, #5f6368); }
.m-pay-notice { padding: 10px 12px; background: var(--st-warn-bg, #3a2c1a); border-radius: 12px; font-size: 13px; line-height: 1.6; color: var(--warn, #f0b45f); }
.m-provider { display: flex; flex-direction: column; gap: 6px; font-size: 13px; }
.m-provider select { padding: 10px 12px; border: 1px solid var(--rule2, #e0e0e6); border-radius: 12px; background: var(--panel, #fff); font-size: 16px; }
.m-purchase-row, .m-package { display: grid; grid-template-columns: 1fr auto auto; align-items: center; gap: 10px; padding: 10px 0; border-top: 1px solid var(--rule2, #ececf0); font-size: 13px; }
.m-purchase-row { grid-template-columns: 1fr auto; }
.m-package > div { display: flex; flex-direction: column; gap: 4px; }
.m-package span { color: var(--ink3, #777); font-size: 12px; }
.m-package strong { font-variant-numeric: tabular-nums; }
.m-purchase-row button, .m-package button { border: 0; border-radius: 8px; padding: 8px 12px; background: var(--solid, #c8b5fb); color: var(--solid-tx, #241539); font-weight: 600; }
.m-redeem-title { padding-top: 10px; border-top: 1px solid var(--rule2, #ececf0); font-size: 13px; font-weight: 600; }
.m-no-package { margin: 0; color: var(--ink3, #777); font-size: 13px; }
.m-sheet h3 { margin: 0; font-size: 17px; }
.m-sheet textarea, .m-sheet input {
  width: 100%; box-sizing: border-box; border: 1px solid var(--rule2, rgba(255,255,255,.16));
  border-radius: 12px; padding: 11px 12px; font-size: 16px; font-family: inherit;
  background: rgba(255,255,255,.05); color: var(--tx, #f6f2fd);
}
.m-count { display: flex; align-items: center; gap: 10px; font-size: 13px; color: var(--ink2, #5f6368); }
.m-count input { width: 90px; }
.m-actions { display: flex; justify-content: flex-end; gap: 10px; margin-top: 4px; }
.m-actions button { border: 0; border-radius: 8px; padding: 9px 18px; font-size: 14px; font-weight: 600; cursor: pointer; background: rgba(255,255,255,.06); color: var(--tx, #f6f2fd); }
.m-actions button.primary { background: var(--solid, #c8b5fb); color: var(--solid-tx, #241539); }
.m-actions button:disabled { opacity: .6; cursor: default; }
.m-video { width: 100%; max-width: 480px; padding: 16px; box-sizing: border-box; display: flex; flex-direction: column; gap: 12px; }
.m-video video { width: 100%; border-radius: 12px; background: #000; }
.m-video button { align-self: center; }
</style>
