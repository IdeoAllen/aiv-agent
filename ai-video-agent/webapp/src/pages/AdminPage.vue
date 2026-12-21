<script setup lang="ts">
/**
 * 售卖管理：一屏看清「档位成本 / 每分钟积分 / 兑换比例 / 每分钟毛利」，
 * 下方是毛利看板（已确认收入 − 已消耗成本）。
 * 站内余额只有积分一个口径：充值套餐 = 固定积分 + 售价；档位按分钟标价，
 * 生成价 = 每分钟积分 × 成片真实秒数 ÷ 60。
 */
import { computed, onMounted, ref, watch } from 'vue';
import { get, patch, post, put } from '../api/http';
import { useSession } from '../stores/session';
import { money } from '../stores/tiers';

const s = useSession();
const loading = ref(true);
const saving = ref('');
const tiers = ref<any[]>([]);
const accounts = ref<any[]>([]);
const drafts = ref<Record<string, any>>({});
const packages = ref<any[]>([]);
const pkgForm = ref({ name: '', point_amount: 1000, price_yuan: 100 });
const rate = ref(10);
const rateDraft = ref(10);
const adjust = ref({ user_id: '', delta: 100, note: '' });
const omni = ref({ access_key: '', secret_key: '', public_base_url: '', tos_bucket: '', tos_region: '' });
const lic = ref<any>({ title: '', price_yuan: 0, vram_gb: 8, validity_days: 0, enabled: true });
const unpaidList = ref<any[]>([]);
const backfilling = ref(false);
const invites = ref<any[]>([]);
const inviteForm = ref({ count: 10, note: '' });
const margin = ref<any>(null);
const marginLoading = ref(false);
const budget = ref({ job_yuan: 20, daily_yuan: 300 });
const orders = ref<any[]>([]);
const orderState = ref<'all' | 'pending' | 'paid'>('all');
const orderCounts = ref<Record<string, number>>({});
const confirming = ref('');
const ledger = ref<any[]>([]);
const ledgerTotals = ref<any[]>([]);
const ledgerTab = ref<'recharge' | 'consume' | 'all'>('recharge');
const sales = ref<any>(null);
/** 售卖管理按管理动作分页签：一屏一件事，宽度铺满，不再竖着堆成长卷 */
const TABS = [
  { id: 'pricing', name: '档位与套餐', badge: '' },
  { id: 'orders', name: '订单与到账', badge: '' },
  { id: 'customers', name: '客户与流水', badge: '' },
  { id: 'overview', name: '毛利概览', badge: '' },
  { id: 'settings', name: '系统配置', badge: '' },
] as const;
type AdminTab = typeof TABS[number]['id'];
const tab = ref<AdminTab>('pricing');

function fmt(iso: string): string {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const p = (n: number) => String(n).padStart(2, '0');
  return `${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

function fmtSec(v: number): string {
  return v > 0 ? `${Math.round(v)} 秒` : '—';
}

async function loadOrders() {
  try {
    const q = orderState.value === 'all' ? '' : `?state=${orderState.value}`;
    const r: any = await get(`/api/admin/tiers/orders${q}`);
    orders.value = r.items || [];
    orderCounts.value = r.counts || {};
  } catch { orders.value = []; }
}

async function loadSales() {
  try { sales.value = await get('/api/admin/sales/overview'); }
  catch { sales.value = null; }
}

async function loadLedger() {
  try {
    const q = ledgerTab.value === 'all' ? '' : `?reason=${ledgerTab.value}`;
    const r: any = await get(`/api/admin/points/ledger${q}`);
    ledger.value = r.items || [];
    ledgerTotals.value = r.totals || [];
  } catch { ledger.value = []; ledgerTotals.value = []; }
}

async function confirmOrder(o: any) {
  confirming.value = o.id;
  try {
    await post(`/api/admin/tiers/orders/${o.id}/confirm`, { note: '线下转账确认' });
    await Promise.all([loadOrders(), loadSales(), loadLedger(), loadMargin()]);
    s.say(`已确认到账：${o.account} +${o.points} 积分`);
  } catch (e: any) { s.say(e?.message || '确认到账失败', 'error'); }
  finally { confirming.value = ''; }
}

watch(orderState, loadOrders);
watch(ledgerTab, loadLedger);

/** 每秒价（分）：报价、毛利、后台录入都按秒，一句话就能对外说。 */
function unitRevenue(d: any): number {
  return Math.round((Number(d?.yuan_per_sec) || 0) * 100);
}
function unitCost(d: any): number {
  return Math.round((Number(d?.cost_yuan) || 0) * 100 / 60);
}
/** 充值包积分按当前售价折算成秒数：套餐里也直接写清「这钱能出多长」 */
function draftSeconds(d: any): number {
  const perSec = Number(d?.yuan_per_sec) || 0;
  const perYuan = Number(rate.value) || 10;
  return perSec > 0 ? Math.floor((Number(d?.point_cost) || 0) / (perSec * perYuan)) : 0;
}
function unitGross(d: any): number {
  return unitRevenue(d) - unitCost(d);
}
function unitMargin(d: any): string {
  const rev = unitRevenue(d);
  if (!rev) return '—';
  return (unitGross(d) / rev * 100).toFixed(1) + '%';
}
function pct(v: number | null | undefined): string {
  return typeof v === 'number' && Number.isFinite(v) ? v.toFixed(1) + '%' : '—';
}
/** 与在售档同引擎：上架只会多收钱、成片不变，后台先提示，后端也会拒绝上架。 */
function sameEngineOf(t: any): string {
  if (!t?.engine) return '';
  const dup = tiers.value.find(o => o.code !== t.code && o.enabled && o.engine === t.engine);
  return dup ? dup.name : '';
}
const costSourceLabel = computed(() => {
  const src = margin.value?.summary?.cost_source;
  if (src === 'actual') return '按真实云账单归集';
  if (src === 'estimate') return '按成片真实秒数 × 每秒成本估算';
  return '暂无消耗';
});

async function loadMargin() {
  marginLoading.value = true;
  try { margin.value = await get('/api/admin/margin'); }
  catch { margin.value = null; }
  finally { marginLoading.value = false; }
}

/** 云唇形花费护栏：超过就直接阻止付费调用，所以默认值要能覆盖正常口播时长。 */
async function loadBudget() {
  try {
    const r: any = await get('/api/admin/cloud-budget');
    for (const item of r.items || []) {
      if (item.key === 'cloud_job_budget_milli') budget.value.job_yuan = item.yuan;
      if (item.key === 'cloud_daily_budget_milli') budget.value.daily_yuan = item.yuan;
    }
  } catch { /* 护栏读取失败不阻塞页面 */ }
}

async function saveBudget() {
  saving.value = 'budget';
  try {
    await patch('/api/admin/cloud-budget', {
      job_yuan: Number(budget.value.job_yuan),
      daily_yuan: Number(budget.value.daily_yuan),
    });
    await loadBudget();
    s.say('云成本护栏已保存');
  } catch (e: any) { s.say(e?.message || '护栏保存失败', 'error'); }
  finally { saving.value = ''; }
}

const unusedInvites = computed(() => invites.value.filter(i => !i.used).length);

async function loadInvites() {
  try {
    const r: any = await get('/api/admin/invites');
    invites.value = r.items || [];
  } catch { invites.value = []; }
}

async function genInvites() {
  saving.value = 'invite';
  try {
    const r: any = await post('/api/admin/invites', {
      count: Number(inviteForm.value.count) || 1,
      note: inviteForm.value.note,
    });
    await loadInvites();
    s.say(`已生成 ${r.items?.length || 0} 个邀请码`);
  } catch (e: any) { s.say(e?.message || '生成失败', 'error'); }
  finally { saving.value = ''; }
}

async function copyCode(code: string) {
  try {
    await navigator.clipboard.writeText(code);
    s.say(`已复制 ${code}`);
  } catch { s.say(code); }
}

const currentPoints = computed(
  () => accounts.value.find(a => a.id === adjust.value.user_id)?.points || 0);

async function loadUnpaid() {
  try {
    const r: any = await get('/api/admin/unpaid');
    unpaidList.value = r.items || [];
  } catch { unpaidList.value = []; }
}

async function backfillPreviews() {
  backfilling.value = true;
  try {
    const r: any = await post('/api/admin/previews/backfill?limit=50', {}, 600000);
    const miss = Number(r.missing || 0);
    s.say(`补转码：新建 ${r.built}，失败 ${r.failed}` + (miss ? `，产物缺失 ${miss}` : ''));
    await loadUnpaid();
  } catch (e: any) { s.say(e?.message || '补转码失败', 'error'); }
  finally { backfilling.value = false; }
}

async function confirmPaid(u: any) {
  saving.value = `unpaid-${u.id}`;
  try {
    await post(`/api/admin/unpaid/${u.id}/confirm`, { note: '线下收款确认' });
    await loadUnpaid();
    s.say('已确认收款，用户可下载与发布');
  } catch (e: any) { s.say(e?.message || '确认失败', 'error'); }
  finally { saving.value = ''; }
}

async function loadLic() {
  try {
    const p: any = await get('/api/admin/license-product');
    lic.value = { ...p, price_yuan: (p.price_cents || 0) / 100 };
  } catch { /* 非关键配置，失败不阻塞页面 */ }
}

async function saveLic() {
  saving.value = 'lic';
  try {
    await patch('/api/admin/license-product', {
      title: lic.value.title, price_cents: Math.round(Number(lic.value.price_yuan) * 100),
      vram_gb: Number(lic.value.vram_gb), validity_days: Number(lic.value.validity_days),
      enabled: lic.value.enabled,
    });
    await loadLic();
    s.say('授权商品已保存');
  } catch (e: any) { s.say(e?.message || '授权商品保存失败', 'error'); }
  finally { saving.value = ''; }
}

async function toggleLic() {
  lic.value.enabled = !lic.value.enabled;
  await saveLic();
}

async function load() {
  loading.value = true;
  try {
    const [t, a] = await Promise.all([
      get<{ items: any[]; packages: any[]; rate: number }>('/api/admin/tiers'),
      get<{ items: any[] }>('/api/admin/accounts'),
    ]);
    tiers.value = t.items || [];
    packages.value = t.packages || [];
    rate.value = rateDraft.value = t.rate || 10;
    accounts.value = a.items || [];
    for (const tier of tiers.value) {
      const perYuan = Number(t.rate) || 10;
      drafts.value[tier.code] = {
        name: tier.name, cost_yuan: tier.model_cost_cents / 100,
        price_yuan: tier.unit_price_cents / 100, point_cost: tier.point_cost,
        yuan_per_sec: Number(((tier.points_per_minute || 0) / 60 / perYuan).toFixed(2)),
        default_trial_count: tier.default_trial_count,
      };
    }
    if (!adjust.value.user_id && accounts.value.length) adjust.value.user_id = accounts.value[0].id;
    void loadLic();
    void loadUnpaid();
    void loadMargin();
    void loadBudget();
    void loadOrders();
    void loadSales();
    void loadLedger();
  } catch (e: any) { s.say(e?.message || '管理员数据加载失败', 'error'); }
  finally { loading.value = false; }
}

async function saveRate() {
  saving.value = 'rate';
  try {
    const r = await patch<{ rate: number }>('/api/admin/points/rate',
      { points_per_yuan: Number(rateDraft.value) });
    rate.value = rateDraft.value = r.rate;
    await loadMargin();
    s.say(`兑换比例已保存：1 元 = ${r.rate} 积分`);
  } catch (e: any) { s.say(e?.message || '比例保存失败', 'error'); }
  finally { saving.value = ''; }
}

async function saveTier(t: any) {
  const d = drafts.value[t.code];
  saving.value = t.code;
  try {
    await patch(`/api/admin/tiers/${t.code}`, {
      name: d.name, model_cost_cents: Math.round(Number(d.cost_yuan) * 100),
      unit_price_cents: Math.round(Number(d.price_yuan) * 100),
      point_cost: Number(d.point_cost),
      // 后台按「每秒多少钱」填，落库换算成每分钟积分（1 积分 = 1/rate 元）
      points_per_minute: Math.max(1, Math.round(
        Number(d.yuan_per_sec) * 60 * (Number(rate.value) || 10))),
      default_trial_count: Number(d.default_trial_count),
    });
    s.say(`${d.name}档已保存`);
    await load();
  } catch (e: any) { s.say(e?.message || '保存失败', 'error'); }
  finally { saving.value = ''; }
}

async function toggleTier(t: any) {
  saving.value = t.code;
  try {
    await patch(`/api/admin/tiers/${t.code}`, { enabled: !t.enabled });
    s.say(!t.enabled ? `${t.name}档已上架` : `${t.name}档已下架`);
    await load();
  } catch (e: any) { s.say(e?.message || '上下架操作失败', 'error'); }
  finally { saving.value = ''; }
}

async function createPackage() {
  if (!String(pkgForm.value.name || '').trim()) { s.say('请输入套餐名称', 'error'); return; }
  saving.value = 'package';
  try {
    await post('/api/admin/packages', {
      name: pkgForm.value.name, point_amount: Number(pkgForm.value.point_amount),
      price_cents: Math.round(Number(pkgForm.value.price_yuan) * 100), enabled: true,
    });
    pkgForm.value = { name: '', point_amount: 1000, price_yuan: 100 };
    s.say('充值套餐已创建');
    await load();
  } catch (e: any) { s.say(e?.message || '套餐创建失败', 'error'); }
  finally { saving.value = ''; }
}

async function togglePackage(p: any) {
  saving.value = p.id;
  try {
    await patch(`/api/admin/packages/${p.id}`, { enabled: !p.enabled });
    await load();
    s.say(p.enabled ? '套餐已下架' : '套餐已上架');
  } catch (e: any) { s.say(e?.message || '套餐操作失败', 'error'); }
  finally { saving.value = ''; }
}

async function saveAdjust() {
  if (!adjust.value.user_id) { s.say('请选择账号', 'error'); return; }
  if (!Number(adjust.value.delta)) { s.say('调整积分不能为 0', 'error'); return; }
  saving.value = 'points';
  try {
    await put(`/api/admin/accounts/${adjust.value.user_id}/points`,
              { delta: Number(adjust.value.delta), note: adjust.value.note || '' });
    s.say('积分已调整并记录审计');
    adjust.value.delta = 100;
    adjust.value.note = '';
    await load();
  } catch (e: any) { s.say(e?.message || '积分调整失败', 'error'); }
  finally { saving.value = ''; }
}

async function saveOmni() {
  saving.value = 'omnihuman';
  try {
    const r = await put<{ ready: boolean; reason?: string }>(
      '/api/admin/tiers/models/omnihuman', {
        access_key: omni.value.access_key,
        secret_key: omni.value.secret_key,
        public_base_url: omni.value.public_base_url,
        tos_bucket: omni.value.tos_bucket,
        tos_region: omni.value.tos_region,
      });
    omni.value = { access_key: '', secret_key: '', public_base_url: '', tos_bucket: '', tos_region: '' };
    s.say(r.ready ? '高品质模型凭证已保存，可上架' : `已保存，但仍未就绪：${r.reason}`);
    await load();
  } catch (e: any) { s.say(e?.message || '凭证保存失败', 'error'); }
  finally { saving.value = ''; }
}

onMounted(() => { load(); loadInvites(); });
</script>

<template>
  <div class="page admin-page">
    <div class="admin-head">
      <div><h2>售卖管理</h2><p class="muted">按页签分开管：档位套餐、订单到账、客户流水、系统配置。</p></div>
      <button class="btn ghost sm" :disabled="loading" @click="load">刷新</button>
    </div>

    <!-- 页签：一屏只做一件事，避免所有管理块竖着堆成一条长卷 -->
    <nav class="admin-tabs">
      <button v-for="t in TABS" :key="t.id" :class="{ on: tab === t.id }" @click="tab = t.id">
        {{ t.name }}<em v-if="t.badge">{{ t.badge }}</em>
      </button>
    </nav>

    <!-- 一屏主区：兑换比例 + 三档成本/售价/积分/毛利 -->
    <section v-show="tab === 'pricing'" class="card">
      <div class="sec-head"><h3>档位定价与单条毛利</h3><span class="muted">单条 = 60 秒成片</span></div>
      <div class="rate-line">
        <label>兑换比例：1 元 =
          <input v-model.number="rateDraft" class="inp rate-inp" type="number" min="1" step="1" />
          积分
        </label>
        <span class="muted">当前 1 元 = {{ rate }} 积分 · 单条实收 = 消耗积分 ÷ 兑换比例</span>
        <button class="btn ghost sm" :disabled="saving === 'rate'" @click="saveRate">保存比例</button>
      </div>
      <div class="tier-head">
        <span>档位</span><span>成本 ¥/秒</span><span>单次充值 ¥</span>
        <span>售价 ¥/秒</span><span>每秒毛利</span><span>毛利率</span><span />
      </div>
      <div v-for="t in tiers" :key="t.code" class="tier-row">
        <div class="tier-line">
          <div class="tier-name">
            <b>{{ drafts[t.code].name }}</b>
            <div class="tier-tags">
              <span class="model-tag" :class="{ off: !t.enabled }">{{ t.model_label }}</span>
              <em>{{ t.enabled ? '在售' : '已下架' }}</em>
            </div>
          </div>
          <label>成本 ¥/分钟<input v-model.number="drafts[t.code].cost_yuan" class="inp" type="number" min="0" step="0.01" /></label>
          <label>充值包 ¥<input v-model.number="drafts[t.code].price_yuan" class="inp" type="number" min="0" step="0.01" />
            <em class="conv">≈ {{ draftSeconds(drafts[t.code]) }} 秒</em></label>
          <label>售价 ¥/秒<input v-model.number="drafts[t.code].yuan_per_sec" class="inp" type="number" min="0.01" step="0.01" />
            <em class="conv">1 分钟 ¥{{ money(Math.round((drafts[t.code].yuan_per_sec || 0) * 100 * 60)) }}</em></label>
          <div class="calc">
            <b>¥{{ money(unitGross(drafts[t.code])) }}</b>
            <em>实收 ¥{{ money(unitRevenue(drafts[t.code])) }}</em>
          </div>
          <div class="calc"><b>{{ unitMargin(drafts[t.code]) }}</b></div>
          <div class="row-actions">
            <button class="btn ghost sm" :disabled="saving === t.code" @click="saveTier(t)">保存</button>
            <button class="btn sm" :class="{ primary: !t.enabled }"
                    :disabled="saving === t.code || (!t.enabled && !t.model?.ready)"
                    @click="toggleTier(t)">{{ t.enabled ? '下架' : '上架' }}</button>
          </div>
        </div>
        <p v-if="t.model && !t.model.ready" class="warn-line">模型未就绪：{{ t.model.reason }}</p>
        <p v-else-if="sameEngineOf(t)" class="warn-line">与在售档位「{{ sameEngineOf(t) }}」同一套生成引擎，上架只会多收钱、成片不变。</p>

        <details class="fold">
          <summary>档位名称 · 新用户赠送条数</summary>
          <div class="fold-body">
            <div class="mini-grid">
              <label>档位名称<input v-model="drafts[t.code].name" class="inp" /></label>
              <label>赠送（条）<input v-model.number="drafts[t.code].default_trial_count" class="inp" type="number" min="0" step="1" /></label>
            </div>
          </div>
        </details>
      </div>
      <p class="muted">销售口径：一切按成片秒数收费——标准一秒一毛三、加强一秒一毛二、高品质一秒八毛。后台只填「每秒多少钱」，充值包与每分钟金额自动换算显示；生成价 = 每秒价 × 成片真实秒数，一分不多收。云成本参考：百炼唇形 ¥0.08/秒、OmniHuman ¥0.50/秒。</p>
    </section>

    <!-- 毛利看板：只认已付款与真出片 -->
    <section v-show="tab === 'overview'" class="card">
      <div class="sec-head">
        <h3>毛利看板</h3>
        <div class="row-actions">
          <span class="muted">累计 · 已确认收入 − 已消耗成本</span>
          <button class="btn ghost sm" :disabled="marginLoading" @click="loadMargin">刷新</button>
        </div>
      </div>
      <template v-if="margin">
        <div class="kpi-grid">
          <div class="kpi"><span>已确认收入</span>
            <strong>¥{{ money(margin.summary.revenue_cents) }}</strong>
            <em>已售 {{ margin.summary.paid_points }} 积分</em></div>
          <div class="kpi"><span>已消耗成本</span>
            <strong>¥{{ money(margin.summary.cost_cents) }}</strong>
            <em>{{ costSourceLabel }}</em></div>
          <div class="kpi"><span>毛利</span>
            <strong :class="{ minus: margin.summary.gross_cents < 0 }">¥{{ money(margin.summary.gross_cents) }}</strong>
            <em>毛利率 {{ pct(margin.summary.margin_pct) }}</em></div>
          <div class="kpi"><span>已出片</span>
            <strong>{{ margin.summary.generations }} 条</strong>
            <em>{{ fmtSec(margin.summary.seconds) }} · 消耗 {{ margin.summary.consumed_points }} 积分</em></div>
        </div>
        <table class="list margin-table">
          <thead><tr><th>档位</th><th>售价 ¥/秒</th><th>成本 ¥/秒</th>
            <th>每秒毛利</th><th>已出片</th><th>累计成本</th></tr></thead>
          <tbody>
            <tr v-for="m in margin.tiers" :key="m.code">
              <td data-label="档位">{{ m.name }}{{ m.enabled ? '' : '（下架）' }}</td>
              <td data-label="售价 ¥/秒">¥{{ money(m.revenue_per_second_cents) }}</td>
              <td data-label="成本 ¥/秒">¥{{ money(m.cost_per_second_cents) }}</td>
              <td data-label="每秒毛利">¥{{ money(m.gross_per_second_cents) }} · {{ pct(m.margin_pct) }}</td>
              <td data-label="已出片">{{ m.generations }} 条 · {{ fmtSec(m.seconds) }}</td>
              <td data-label="累计成本">¥{{ money(m.cost_cents) }}</td>
            </tr>
          </tbody>
        </table>
        <p class="muted">未消耗预收 ¥{{ money(margin.summary.unconsumed_cents) }}
          （{{ margin.summary.unconsumed_points }} 积分）不计入毛利，出片后才产生成本。买断授权不计入本看板。</p>
      </template>
      <p v-else class="muted">毛利数据读取失败，点「刷新」重试。</p>
    </section>

    <!-- 订单与到账：线下转账单在这里确认，确认后与在线支付走同一段入账逻辑 -->
    <section v-show="tab === 'orders'" class="card">
      <div class="sec-head">
        <h3>订单与到账 <em v-if="orderCounts.pending" class="pill">{{ orderCounts.pending }} 待确认</em></h3>
        <div class="seg">
          <button :class="{ on: orderState === 'all' }" @click="orderState = 'all'">全部</button>
          <button :class="{ on: orderState === 'pending' }" @click="orderState = 'pending'">待支付</button>
          <button :class="{ on: orderState === 'paid' }" @click="orderState = 'paid'">已到账</button>
        </div>
      </div>
      <table v-if="orders.length" class="list">
        <thead><tr><th>时间</th><th>客户</th><th>商品</th><th>金额</th><th>支付方式</th><th>状态</th><th /></tr></thead>
        <tbody>
          <tr v-for="o in orders" :key="o.id">
            <td data-label="时间">{{ fmt(o.created_at) }}</td>
            <td data-label="客户">{{ o.account || '—' }}</td>
            <td data-label="商品">{{ o.product_label }}</td>
            <td data-label="金额">¥{{ money(o.total_amount_cents) }}</td>
            <td data-label="支付方式">{{ o.provider_label }}</td>
            <td data-label="状态"><span class="st" :class="o.status">{{ o.status_label }}</span></td>
            <td data-label="操作">
              <button v-if="o.status === 'pending' && o.payment_provider === 'offline'"
                      class="btn primary sm" :disabled="confirming === o.id" @click="confirmOrder(o)">
                {{ confirming === o.id ? '处理中…' : '确认到账' }}
              </button>
              <span v-else class="muted">—</span>
            </td>
          </tr>
        </tbody>
      </table>
      <p v-else class="muted">暂无订单</p>
    </section>

    <!-- 客户与余额：一人一行，余额与流水同源 -->
    <section v-show="tab === 'customers'" class="card">
      <div class="sec-head"><h3>客户与余额</h3>
        <span class="muted">余额 = 赠送 + 充值 + 退款 − 消费</span></div>
      <template v-if="sales">
        <div class="kpi-grid">
          <div class="kpi"><span>客户数</span><strong>{{ sales.summary.customers }}</strong><em>不含管理员</em></div>
          <div class="kpi"><span>累计充值</span><strong>¥{{ money(sales.summary.paid_cents) }}</strong>
            <em>{{ sales.summary.recharge_points }} 积分</em></div>
          <div class="kpi"><span>累计消费</span><strong>{{ sales.summary.consume_points }}</strong>
            <em>积分 · 已出片扣费</em></div>
          <div class="kpi"><span>账上余额</span><strong>{{ sales.summary.points_total }}</strong>
            <em>积分 · 预收未消耗</em></div>
        </div>
        <table v-if="sales.items.length" class="list">
          <thead><tr><th>客户</th><th>余额</th><th>累计充值</th><th>累计消费</th><th>订单</th><th>最近下单</th></tr></thead>
          <tbody>
            <tr v-for="u in sales.items" :key="u.id">
              <td data-label="客户">{{ u.nickname || u.account }}<em class="sub">{{ u.account }}</em></td>
              <td data-label="余额">{{ u.points }}</td>
              <td data-label="累计充值">{{ u.recharge_points }}</td>
              <td data-label="累计消费">{{ u.consume_points }}</td>
              <td data-label="订单">{{ u.orders_paid }} 已付<template v-if="u.orders_pending"> · {{ u.orders_pending }} 待付</template></td>
              <td data-label="最近下单">{{ fmt(u.last_order_at) }}</td>
            </tr>
          </tbody>
        </table>
        <p v-else class="muted">暂无客户</p>
      </template>
      <p v-else class="muted">客户数据读取失败，点右上角「刷新」重试。</p>
    </section>

    <!-- 全站积分流水：充值记录 / 消费记录同一口径，只是按类型过滤 -->
    <section v-show="tab === 'customers'" class="card">
      <div class="sec-head">
        <h3>积分流水</h3>
        <div class="seg">
          <button :class="{ on: ledgerTab === 'recharge' }" @click="ledgerTab = 'recharge'">充值记录</button>
          <button :class="{ on: ledgerTab === 'consume' }" @click="ledgerTab = 'consume'">消费记录</button>
          <button :class="{ on: ledgerTab === 'all' }" @click="ledgerTab = 'all'">全部</button>
        </div>
      </div>
      <div v-if="ledgerTotals.length" class="totals">
        <span v-for="t in ledgerTotals" :key="t.reason">{{ t.label }}
          <b>{{ t.delta > 0 ? '+' : '' }}{{ t.delta }}</b>（{{ t.count }} 笔）</span>
      </div>
      <table v-if="ledger.length" class="list">
        <thead><tr><th>时间</th><th>客户</th><th>类型</th><th>变动</th><th>余额</th><th>备注</th></tr></thead>
        <tbody>
          <tr v-for="l in ledger" :key="l.id">
            <td data-label="时间">{{ fmt(l.created_at) }}</td>
            <td data-label="客户">{{ l.account || '—' }}</td>
            <td data-label="类型">{{ l.reason_label }}</td>
            <td data-label="变动"><b :class="{ plus: l.delta > 0 }">{{ l.delta > 0 ? '+' : '' }}{{ l.delta }}</b></td>
            <td data-label="余额">{{ l.balance_after }}</td>
            <td data-label="备注">{{ l.note || '—' }}</td>
          </tr>
        </tbody>
      </table>
      <p v-else class="muted">暂无记录</p>
    </section>

    <!-- 充值套餐 -->
    <section v-show="tab === 'pricing'" class="card">
      <div class="sec-head"><h3>充值套餐</h3><span class="muted">固定积分 + 售价</span></div>
      <div class="pack-list">
        <div v-for="p in packages" :key="p.id" class="pack-line">
          <b>{{ p.name }}<span v-if="p.model_label" class="model-tag sm">{{ p.model_label }}</span></b>
          <span>{{ p.point_amount }} 积分 · ¥{{ money(p.price_cents) }} · {{ p.enabled ? '在售' : '已下架' }}</span>
          <button class="btn ghost sm" :disabled="saving === p.id" @click="togglePackage(p)">{{ p.enabled ? '下架' : '上架' }}</button>
        </div>
        <p v-if="!packages.length" class="muted">暂无套餐</p>
      </div>
      <div class="mini-grid pkg-form">
        <input v-model="pkgForm.name" class="inp" placeholder="新套餐名称" />
        <label>积分<input v-model.number="pkgForm.point_amount" class="inp" type="number" min="1" step="1" /></label>
        <label>售价（元）<input v-model.number="pkgForm.price_yuan" class="inp" type="number" min="0" step="0.01" /></label>
        <button class="btn sm" :disabled="saving === 'package'" @click="createPackage">新建套餐</button>
      </div>
    </section>

    <!-- 待支付：空态一行；有单才展开 -->
    <section v-show="tab === 'orders'" class="card">
      <div class="sec-head">
        <h3>待收款 <em v-if="unpaidList.length" class="pill">{{ unpaidList.length }}</em></h3>
        <div class="row-actions">
          <button class="btn ghost sm" :disabled="backfilling" @click="backfillPreviews">补转码</button>
          <button class="btn ghost sm" @click="loadUnpaid">刷新</button>
        </div>
      </div>
      <div v-if="unpaidList.length" class="pack-list">
        <div v-for="u in unpaidList" :key="u.id" class="pack-line">
          <b>{{ u.account }}</b>
          <span>{{ u.project_title || '—' }} · ¥{{ money(u.amount_cents) }}</span>
          <button class="btn primary sm" :disabled="saving === `unpaid-${u.id}`" @click="confirmPaid(u)">确认收款</button>
        </div>
      </div>
      <p v-else class="muted">暂无待收款（先做后付的成片会出现在这里）</p>
    </section>

    <!-- 其余配置全部折叠 -->
    <section v-show="tab === 'settings'" class="card">
      <details class="fold standalone">
        <summary>账号积分调整</summary>
        <div class="fold-body">
          <div class="mini-grid">
            <label>账号<select v-model="adjust.user_id" class="inp">
              <option v-for="a in accounts" :key="a.id" :value="a.id">{{ a.account }}</option>
            </select></label>
            <label>当前积分<input class="inp" :value="currentPoints" disabled /></label>
            <label>调整（正加负减）<input v-model.number="adjust.delta" class="inp" type="number" step="1" /></label>
            <label>备注<input v-model="adjust.note" class="inp" placeholder="线下收款 / 补偿" /></label>
          </div>
          <button class="btn primary sm" :disabled="saving === 'points'" @click="saveAdjust">保存并记录审计</button>
        </div>
      </details>

      <details class="fold standalone">
        <summary>邀请码 · 注册用（{{ unusedInvites }} 个未使用）</summary>
        <div class="fold-body">
          <div class="mini-grid">
            <label>生成数量<input v-model.number="inviteForm.count" class="inp" type="number" min="1" max="200" /></label>
            <label>备注<input v-model="inviteForm.note" class="inp" placeholder="渠道 / 客户名" /></label>
          </div>
          <button class="btn primary sm" :disabled="saving === 'invite'" @click="genInvites">
            {{ saving === 'invite' ? '生成中…' : '生成邀请码' }}
          </button>
          <ul class="invite-list">
            <li v-for="i in invites.slice(0, 20)" :key="i.code">
              <b>{{ i.code }}</b>
              <span class="muted">{{ i.used ? '已使用' : '未使用' }} · {{ i.note || '—' }} · {{ (i.created_at || '').slice(0, 10) }}</span>
              <button v-if="!i.used" class="btn sm" @click="copyCode(i.code)">复制</button>
            </li>
          </ul>
        </div>
      </details>

      <details class="fold standalone">
        <summary>本机永久授权 · {{ lic.title }} ¥{{ lic.price_yuan }}</summary>
        <div class="fold-body">
          <div class="mini-grid">
            <label>商品名称<input v-model="lic.title" class="inp" /></label>
            <label>售价（元）<input v-model.number="lic.price_yuan" class="inp" type="number" min="0" step="1" /></label>
            <label>显存（GB）<input v-model.number="lic.vram_gb" class="inp" type="number" min="0" step="1" /></label>
            <label>有效期（0=终生）<input v-model.number="lic.validity_days" class="inp" type="number" min="0" step="1" /></label>
          </div>
          <div class="row-actions">
            <button class="btn primary sm" :disabled="saving === 'lic'" @click="saveLic">保存</button>
            <button class="btn sm" @click="toggleLic">{{ lic.enabled ? '下架' : '上架' }}</button>
          </div>
        </div>
      </details>

      <details class="fold standalone">
        <summary>云成本护栏 · 单条 ¥{{ budget.job_yuan }} / 每日 ¥{{ budget.daily_yuan }}</summary>
        <div class="fold-body">
          <div class="mini-grid">
            <label>单条上限（元）<input v-model.number="budget.job_yuan" class="inp" type="number" min="1" step="1" /></label>
            <label>每日上限（元）<input v-model.number="budget.daily_yuan" class="inp" type="number" min="1" step="1" /></label>
          </div>
          <p class="muted">超限会直接阻止云唇形付费调用（不会偷偷降级成静态片，也不会扣积分）。
            标准档 0.08 元/秒：单条 20 元 ≈ 250 秒，每日 300 元 ≈ 62 条。</p>
          <button class="btn primary sm" :disabled="saving === 'budget'" @click="saveBudget">保存护栏</button>
        </div>
      </details>

      <details class="fold standalone">
        <summary>即梦 OmniHuman 凭证（专业档）</summary>
        <div class="fold-body">
          <div class="mini-grid">
            <label>AccessKey<input v-model="omni.access_key" class="inp" placeholder="留空保留原值" /></label>
            <label>SecretKey<input v-model="omni.secret_key" class="inp" type="password" placeholder="留空保留原值" /></label>
            <label>公网地址<input v-model="omni.public_base_url" class="inp" placeholder="https://…" /></label>
            <label>TOS Bucket<input v-model="omni.tos_bucket" class="inp" /></label>
            <label>TOS Region<input v-model="omni.tos_region" class="inp" /></label>
          </div>
          <button class="btn primary sm" :disabled="saving === 'omnihuman'" @click="saveOmni">保存凭证</button>
        </div>
      </details>
    </section>

    <div v-if="!loading && !tiers.length" class="card empty">没有读取到档位配置，请检查数据库迁移。</div>
  </div>
</template>

<style scoped>
.row-actions{display:flex;gap:8px;align-items:center}
.conv{display:block;font-style:normal;font-size:11px;color:#9aa0a6;margin-top:2px}
.admin-page{width:100%;display:flex;flex-direction:column;gap:12px}
.admin-tabs{
  display:flex;gap:6px;flex-wrap:wrap;padding:4px;width:fit-content;max-width:100%;
  border:1px solid var(--rule);border-radius:12px;background:rgba(255,255,255,.03);
}
.admin-tabs button{
  display:flex;align-items:center;gap:6px;padding:7px 14px;border:0;border-radius:9px;
  background:none;color:var(--ink2);font-size:12.5px;white-space:nowrap;cursor:pointer;
}
.admin-tabs button:hover{color:var(--tx);background:rgba(255,255,255,.05)}
.admin-tabs button.on{background:var(--seal-soft);color:var(--seal);font-weight:600}
.admin-tabs em{font-style:normal;font-size:10.5px;padding:0 6px;border-radius:999px;background:var(--warn);color:#1b1b1b}
.admin-head{display:flex;align-items:flex-start;justify-content:space-between;gap:16px;margin-bottom:2px}
.admin-head h2{font-family:var(--serif);font-size:24px;font-weight:600;margin:0 0 4px}
.admin-head p{margin:0;font-size:12.5px}
.card{padding:16px 18px;margin:0}
.sec-head{display:flex;align-items:center;justify-content:space-between;gap:12px;margin-bottom:10px}
.sec-head h3{margin:0;font-size:15px;font-weight:600}
.sec-head .muted{font-size:12px}
.pill{display:inline-block;margin-left:6px;padding:0 7px;border-radius:999px;background:var(--seal-soft);
  color:var(--seal);font-size:11px;font-style:normal}
.rate-line{display:flex;align-items:center;gap:12px;flex-wrap:wrap;padding-bottom:12px;margin-bottom:4px;
  border-bottom:1px solid var(--rule);font-size:12.5px;color:var(--ink2)}
.rate-inp{width:80px;display:inline-block}
.tier-row{padding:12px 0;border-top:1px solid var(--rule)}
.tier-row:first-of-type{border-top:0;padding-top:2px}
.tier-head{display:grid;grid-template-columns:1.2fr 94px 94px 80px 100px 64px auto;gap:12px;
  padding:0 0 6px;margin-top:10px;font-size:11px;color:var(--ink3);border-bottom:1px solid var(--rule)}
.tier-line{display:grid;grid-template-columns:1.2fr 94px 94px 80px 100px 64px auto;gap:12px;align-items:end}
.calc{display:flex;flex-direction:column;gap:2px;padding-bottom:8px;font-variant-numeric:tabular-nums}
.calc b{font-size:13px;font-weight:600;color:var(--tx)}
.calc b.minus{color:var(--bad)}
.calc em{font-style:normal;font-size:10.5px;color:var(--ink3)}
.kpi-grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;margin-bottom:12px}
.kpi{display:flex;flex-direction:column;gap:4px;padding:12px 14px;border:1px solid var(--rule);
  border-radius:12px;background:var(--panel2)}
.kpi span{font-size:11.5px;color:var(--ink3)}
.kpi strong{font-size:20px;font-weight:600;color:var(--tx);font-variant-numeric:tabular-nums}
.kpi strong.minus{color:var(--bad)}
.kpi em{font-style:normal;font-size:11px;color:var(--ink3);line-height:1.5}
.margin-table{margin-top:2px}
.margin-table th,.margin-table td{font-variant-numeric:tabular-nums}
.tier-name{display:flex;flex-direction:column;gap:3px;padding-bottom:6px}
.tier-name b{font-size:14.5px;font-weight:600;color:var(--tx)}
.tier-name em{font-style:normal;font-size:11.5px;color:var(--ink3)}
.tier-tags{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.model-tag{font-size:10.5px;line-height:1.7;padding:0 8px;border-radius:999px;white-space:nowrap;
  background:var(--seal-soft);color:var(--seal);border:1px solid var(--seal-line)}
.model-tag.sm{margin-left:8px}
.model-tag.off{background:rgba(255,255,255,.05);color:var(--ink3);border-color:var(--rule2)}
.tier-line label,.mini-grid label{display:flex;flex-direction:column;gap:5px;font-size:11.5px;color:var(--ink2)}
.inp{width:100%;padding:7px 9px;border:1px solid var(--rule2);border-radius:7px;background:var(--panel2);
  color:var(--tx);font-size:13px}
.warn-line{margin:8px 0 0;font-size:12px;color:var(--warn)}
.fold{margin-top:10px;border-top:1px solid var(--rule);padding-top:8px}
.fold.standalone{border-top:0;padding:0;margin:0}
.fold.standalone + .fold.standalone{margin-top:8px;border-top:1px solid var(--rule);padding-top:8px}
.fold summary{cursor:pointer;font-size:12px;color:var(--ink3);list-style:none;user-select:none}
.fold summary::-webkit-details-marker{display:none}
.fold summary::before{content:'+ ';color:var(--seal)}
.fold[open] summary::before{content:'− '}
.fold-body{display:flex;flex-direction:column;gap:10px;margin-top:10px}
.pack-list{display:flex;flex-direction:column}
.pack-line{display:grid;grid-template-columns:1fr 1.4fr auto;gap:12px;align-items:center;
  padding:8px 0;border-bottom:1px solid var(--rule);font-size:12.5px}
.pack-line:last-child{border-bottom:0}
.pack-line span{color:var(--ink2);font-variant-numeric:tabular-nums}
.mini-grid{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;align-items:end}
.pkg-form{margin-top:10px;padding-top:10px;border-top:1px solid var(--rule)}
.muted{color:var(--ink3);font-size:12.5px;margin:6px 0 0}
.empty{padding:30px;text-align:center;color:var(--ink3)}
@media(max-width:820px){
  .tier-line{grid-template-columns:1fr 1fr;row-gap:10px}
  .tier-head{display:none}
  .tier-name{grid-column:1/-1}
  .calc{padding-bottom:0}
  .kpi-grid{grid-template-columns:1fr 1fr}
  .mini-grid{grid-template-columns:1fr 1fr}
  .pack-line{grid-template-columns:1fr auto}
  .pack-line span{grid-column:1/-1}
}
.invite-list{list-style:none;margin:10px 0 0;padding:0;display:flex;flex-direction:column;gap:6px;max-height:220px;overflow:auto}
.invite-list li{display:flex;align-items:center;gap:10px;font-size:13px}
.invite-list b{font-family:ui-monospace,Consolas,monospace;letter-spacing:1px;color:#f8f5ff}
.invite-list .muted{flex:1}
.sub{display:block;font-style:normal;font-size:11px;color:var(--ink3)}
.st{font-size:11.5px;padding:2px 8px;border-radius:999px;background:rgba(255,255,255,.06);color:var(--ink2)}
.st.paid{background:var(--seal-soft);color:var(--seal)}
.st.pending{background:var(--st-warn-bg);color:var(--warn)}
.totals{display:flex;flex-wrap:wrap;gap:14px;margin:0 0 10px;font-size:12px;color:var(--ink3)}
.totals b{color:var(--tx);font-variant-numeric:tabular-nums}
.list b.plus{color:var(--seal)}
</style>
