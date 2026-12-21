<script setup lang="ts">
import { onMounted, onUnmounted, ref } from 'vue';
import QRCode from 'qrcode';
import { useSession } from '../stores/session';
import { centsPerSecond, money, useTiers, type PointsEntry } from '../stores/tiers';
import { get, post } from '../api/http';

const s = useSession();
const tiers = useTiers();

/** 到账积分按当前档位每秒消费折算成秒数：充多少钱能出多长的片，一眼看清 */
function secondsFor(points: number): number {
  const ppm = Number(tiers.selected?.points_per_minute) || 0;
  return ppm > 0 ? Math.floor((Number(points) || 0) * 60 / ppm) : 0;
}
const buying = ref(false);
const lic = ref<any>(null);
const licenseCode = ref('');
const ledger = ref<PointsEntry[]>([]);
const pay = ref<null | {
  mode: 'qr' | 'offline'; qr?: string; orderId: string;
  amount: number; points: number; license: boolean;
}>(null);
let timer: ReturnType<typeof setInterval> | null = null;

/** 配了微信商户号就走扫码；没配就落「线下转账」单，等管理员后台确认到账。 */
function provider(): string {
  return tiers.payment.wechat ? 'wechat' : 'offline';
}

function fmt(t: string): string {
  const d = new Date(t);
  if (Number.isNaN(d.getTime())) return t;
  return d.toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' });
}

async function loadLedger() {
  try {
    const r: any = await get('/api/points/ledger?limit=50');
    ledger.value = r.items || [];
    if (typeof r.points === 'number') tiers.points = r.points;
  } catch { /* 明细失败不阻塞充值 */ }
}

onMounted(() => {
  tiers.load().catch((e: any) => s.say(e?.message || '档位加载失败', 'error'));
  void loadLedger();
  get('/api/license/product')
    .then((p: any) => { if (p?.enabled) lic.value = p; })
    .catch(() => { /* 授权商品为可选项，取不到不提示 */ });
});

function stopPoll() {
  if (timer) { clearInterval(timer); timer = null; }
}
onUnmounted(stopPoll);

async function openPay(r: any, license = false) {
  const codeUrl = r?.payment?.code_url;
  pay.value = {
    mode: codeUrl ? 'qr' : 'offline',
    qr: codeUrl ? await QRCode.toDataURL(codeUrl, { margin: 1, width: 280 }) : undefined,
    orderId: r.order.id,
    amount: r.order.total_amount_cents,
    points: r.order.points || 0,
    license,
  };
  stopPoll();
  timer = setInterval(checkPaid, 2000);
}

async function checkPaid() {
  if (!pay.value) return;
  try {
    const r = await get<any>(`/api/tiers/orders/${pay.value.orderId}`);
    if (!r?.paid) return;
    const wasLicense = pay.value.license;
    const points = pay.value.points;
    stopPoll();
    pay.value = null;
    licenseCode.value = r.license_code || '';
    await tiers.load();
    await loadLedger();
    s.say(wasLicense ? '支付成功，激活码已生成' : `支付成功，${points} 积分已到账`);
  } catch { /* 轮询失败下一轮再试 */ }
}

function closePay() {
  stopPoll();
  pay.value = null;
}

async function buy(packageId?: string) {
  buying.value = true;
  try { await openPay(await tiers.buy(provider(), packageId)); }
  catch (e: any) { s.say(e?.message || '购买失败，请稍后重试', 'error'); }
  finally { buying.value = false; }
}

async function buyLicense() {
  buying.value = true;
  try {
    await openPay(await post<any>('/api/tiers/orders/license',
      { payment_provider: provider() }), true);
  } catch (e: any) { s.say(e?.message || '购买失败，请稍后重试', 'error'); }
  finally { buying.value = false; }
}
</script>

<template>
  <div class="page shop-page">
    <h2>积分充值</h2>

    <section class="wallet">
      <div class="wallet-main">
        <span>当前余额</span>
        <strong>{{ tiers.points }}<small> 积分</small></strong>
      </div>
      <div class="wallet-meta">1 元 = {{ tiers.rate }} 积分 · 永久有效 · 不清零</div>
    </section>

    <div v-if="!tiers.payment.wechat" class="pay-notice">
      本机未接微信商户号：下单后为「线下转账」待确认订单，管理员在后台「订单与到账」点确认即到账。
    </div>

    <div class="tier-head">
      <h3>效果档位</h3>
      <span class="muted">按成片秒数扣积分 · 每秒价 × 成片秒数 · 1 元 = {{ tiers.rate }} 积分</span>
    </div>
    <section class="tier-grid">
      <button v-for="t in tiers.items" :key="t.code" class="tier-card"
              :class="{ on: tiers.selected?.code === t.code }" @click="tiers.select(t.code)">
        <div class="tier-top">
          <span class="tier-name">{{ t.name }}</span>
          <span class="model-tag">{{ t.model_label }}</span>
        </div>
        <strong>¥{{ money(centsPerSecond(t.points_per_minute, tiers.rate)) }}<small> / 秒</small></strong>
        <span class="tier-cash">{{ ((t.points_per_minute || 0) / 60).toFixed(1).replace(/\.0$/, '') }} 积分/秒</span>
        <span>{{ t.description }}</span>
      </button>
    </section>
    <p v-if="!tiers.items.length" class="muted empty">档位均已下架，请稍后再来。</p>

    <section class="card purchase-card">
      <div class="purchase-head">
        <h3>充值套餐</h3>
        <span class="muted">到账即入积分钱包 · 永久有效</span>
      </div>
      <div v-if="tiers.packages.length" class="package-list">
        <div v-for="p in tiers.packages" :key="p.id" class="package-row">
          <div>
            <div class="pkg-meta">
              <b>{{ p.name }}</b>
              <span v-if="p.model_label" class="model-tag sm">{{ p.model_label }}</span>
            </div>
            <span>到账 {{ p.point_amount }} 积分 · 约可出 {{ secondsFor(p.point_amount) }} 秒</span>
          </div>
          <strong>¥{{ money(p.price_cents) }}</strong>
          <button class="btn primary sm" :disabled="buying" @click="buy(p.id)">充值</button>
        </div>
      </div>
      <p v-else class="muted empty">暂无可充套餐</p>
      <div v-if="tiers.selected" class="single-row">
        <span>单次充值
          <span class="model-tag sm">{{ tiers.selected.model_label }}</span>
        </span>
        <b>{{ tiers.selected.point_cost }} 积分 · ¥{{ money(tiers.selected.unit_price_cents) }}</b>
        <button class="btn sm" :disabled="buying" @click="buy()">充值</button>
      </div>
    </section>

    <section class="card ledger-card">
      <div class="purchase-head">
        <h3>积分明细</h3>
        <button class="btn ghost sm" @click="loadLedger">刷新</button>
      </div>
      <div v-if="ledger.length" class="ledger-list">
        <div v-for="e in ledger" :key="e.id" class="ledger-row">
          <span class="lg-time">{{ fmt(e.created_at) }}</span>
          <span class="lg-reason">{{ e.reason_label }}<em v-if="e.note">{{ e.note }}</em></span>
          <b class="lg-delta" :class="{ minus: e.delta < 0 }">{{ e.delta > 0 ? '+' : '' }}{{ e.delta }}</b>
          <span class="lg-balance">余 {{ e.balance_after }}</span>
        </div>
      </div>
      <p v-else class="muted empty">暂无记录</p>
    </section>

    <!-- 本机授权只对「还没激活」的机器有意义：已激活再卖一次是死按钮 -->
    <section v-if="lic && !s.licensed" class="card license-row">
      <div class="license-info">
        <b>{{ lic.title }}</b>
        <span>显存 {{ lic.vram_gb }}G · {{ lic.validity_days ? lic.validity_days + ' 天' : '终生' }} · 付款后自动签发本机激活码</span>
        <code v-if="licenseCode" class="license-code">{{ licenseCode }}</code>
      </div>
      <strong>¥{{ money(lic.price_cents) }}</strong>
      <button class="btn primary sm" :disabled="buying" @click="buyLicense">立即购买</button>
    </section>

    <!-- 支付弹窗：配了商户号是真扫码；没配就是线下转账待管理员确认到账 -->
    <div v-if="pay" class="pay-mask" @click.self="closePay">
      <div class="pay-box">
        <template v-if="pay.mode === 'qr'">
          <h3>微信扫码支付</h3>
          <img class="pay-qr" :src="pay.qr" alt="微信支付二维码" />
          <b class="pay-amount">¥{{ money(pay.amount) }}</b>
          <p class="pay-tip">{{ pay.license ? '支付成功后自动签发激活码' : `支付成功后 ${pay.points} 积分自动到账` }}</p>
          <div class="pay-actions">
            <button class="btn sm" @click="closePay">稍后支付</button>
            <button class="btn primary sm" @click="checkPaid">我已完成支付</button>
          </div>
        </template>
        <template v-else>
          <h3>线下转账 · 待确认到账</h3>
          <b class="pay-amount">¥{{ money(pay.amount) }}</b>
          <p class="pay-tip">订单号 {{ pay.orderId.slice(0, 8) }}<br />
            {{ pay.license ? '确认后自动签发激活码' : `确认后 ${pay.points} 积分到账` }}，
            管理员在后台「订单与到账」点确认即可；本页会自动刷新。</p>
          <div class="pay-actions">
            <button class="btn sm" @click="closePay">稍后处理</button>
            <button class="btn primary sm" @click="checkPaid">刷新状态</button>
          </div>
        </template>
      </div>
    </div>
  </div>
</template>

<style scoped>
.shop-page h2{font-size:22px;font-weight:600;margin:0}
.wallet{display:flex;align-items:center;justify-content:space-between;gap:16px;margin:16px 0 0;
  padding:16px 20px;border:1px solid var(--rule);border-radius:var(--radius);background:var(--sheet)}
.wallet-main{display:flex;flex-direction:column;gap:4px}
.wallet-main>span{font-size:12px;color:var(--ink3)}
.wallet-main strong{font-size:30px;font-weight:600;color:var(--seal);font-variant-numeric:tabular-nums}
.wallet-main small{font-size:13px;font-weight:400;color:var(--ink3)}
.wallet-meta{font-size:12px;color:var(--ink3)}
.pay-notice{padding:11px 14px;border:1px solid var(--st-warn-ln);color:var(--warn);background:var(--st-warn-bg);border-radius:12px;margin:16px 0;font-size:12.5px;line-height:1.6}
.tier-head{display:flex;align-items:baseline;justify-content:space-between;gap:12px;margin:20px 0 0}
.tier-head h3{margin:0;font-size:15px;font-weight:600}
.tier-head .muted{font-size:12px}
.tier-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;margin:10px 0 18px}
.tier-card{display:flex;flex-direction:column;align-items:flex-start;gap:8px;text-align:left;padding:18px;border:1px solid var(--rule);border-radius:var(--radius);background:var(--sheet);color:var(--ink2);cursor:pointer;font:inherit;transition:border-color .18s ease,background .18s ease}
.tier-card:hover{border-color:var(--seal-line)}
.tier-card.on{border-color:var(--seal-line);background:var(--seal-soft)}
.tier-name{font-size:15px;font-weight:600;color:var(--tx)}
.tier-top{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.model-tag{font-size:11px;line-height:1.7;padding:0 8px;border-radius:999px;white-space:nowrap;
  background:var(--seal-soft);color:var(--seal);border:1px solid var(--seal-line)}
.model-tag.sm{font-size:10.5px;padding:0 7px}
.pkg-meta{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.tier-card strong{font-size:24px;font-weight:600;color:var(--seal);font-variant-numeric:tabular-nums}
.tier-card small{font-size:12px;font-weight:400;color:var(--ink3)}
.tier-cash{font-size:12.5px;color:var(--ink2);font-variant-numeric:tabular-nums}
.purchase-card{padding:20px}
.purchase-head{display:flex;align-items:center;justify-content:space-between;gap:16px;margin-bottom:12px}
.purchase-head h3{margin:0;font-size:16px;font-weight:600}
.single-row,.package-row{display:grid;grid-template-columns:1fr auto auto;align-items:center;gap:18px;padding:14px 0;border-top:1px solid var(--rule)}
.single-row b,.package-row strong{font-variant-numeric:tabular-nums;color:var(--tx)}
.package-row>div{display:flex;flex-direction:column;gap:4px}
.package-row span{font-size:12px;color:var(--ink3)}
.empty{padding:24px;text-align:center;color:var(--ink3);font-size:13px}
.ledger-card{padding:20px;margin-top:18px}
.ledger-list{display:flex;flex-direction:column}
.ledger-row{display:grid;grid-template-columns:104px 1fr auto 76px;align-items:center;gap:12px;
  padding:10px 0;border-top:1px solid var(--rule);font-size:12.5px}
.lg-time{color:var(--ink3);font-variant-numeric:tabular-nums}
.lg-reason{display:flex;flex-direction:column;gap:2px;color:var(--tx)}
.lg-reason em{font-style:normal;font-size:11px;color:var(--ink3)}
.lg-delta{font-variant-numeric:tabular-nums;color:var(--seal)}
.lg-delta.minus{color:var(--warn)}
.lg-balance{text-align:right;color:var(--ink3);font-variant-numeric:tabular-nums}
.license-row{display:grid;grid-template-columns:1fr auto auto;align-items:center;gap:18px;padding:16px 20px;margin-top:18px}
.license-info{display:flex;flex-direction:column;gap:4px}
.license-info b{font-size:15px;color:var(--tx)}
.license-info span{font-size:12px;color:var(--ink3)}
.license-row strong{font-size:22px;color:var(--seal);font-variant-numeric:tabular-nums}
.license-code{font-size:11px;color:var(--ink3);word-break:break-all;background:var(--panel2);padding:6px 8px;border-radius:6px}
.pay-mask{position:fixed;inset:0;z-index:120;background:rgba(12,8,20,.55);display:flex;align-items:center;justify-content:center;padding:20px}
.pay-box{width:min(340px,92vw);background:var(--sheet);border:1px solid var(--rule);border-radius:16px;padding:22px;text-align:center;box-shadow:var(--shadow)}
.pay-box h3{margin:0 0 14px;font-size:16px;font-weight:600}
.pay-qr{width:240px;height:240px;display:block;margin:0 auto;border-radius:8px;background:#fff}
.pay-amount{display:block;margin:12px 0 4px;font-size:24px;color:var(--seal);font-variant-numeric:tabular-nums}
.pay-tip{margin:0;font-size:12px;color:var(--ink3)}
.pay-actions{display:flex;gap:10px;justify-content:center;margin-top:16px}
@media(max-width:760px){.tier-grid{grid-template-columns:1fr}.purchase-head{align-items:flex-start;flex-direction:column}.single-row,.package-row{grid-template-columns:1fr auto}.single-row .btn,.package-row .btn{grid-column:1/-1}.ledger-row{grid-template-columns:1fr auto;row-gap:4px}.lg-time{grid-column:1/-1}.lg-balance{text-align:left}.wallet{flex-direction:column;align-items:flex-start;gap:8px}}
</style>
