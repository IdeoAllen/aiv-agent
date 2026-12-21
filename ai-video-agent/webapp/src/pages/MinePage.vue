<script setup lang="ts">
/**
 * 我的：账号 + 钱包 + 账单。
 * 交互口径（2026-12-18 重做）：
 * - 余额先说「多少钱、还能出多长」，再说积分；积分与金额永远并排出现。
 * - 每一笔消费写清「这条片子多长、扣了多少」，点一行展开明细，不用去猜。
 * - 统计只留用户真正关心的：本月花多少、本月充多少、累计出片。
 * - 头像/账号就在页面里改，不再依赖顶栏浮层。
 */
import { computed, onMounted, ref } from 'vue';
import { useRouter } from 'vue-router';
import { useSession } from '../stores/session';
import { centsPerSecond, money, secondsOf, useTiers } from '../stores/tiers';
import { get } from '../api/http';

type Entry = {
  id: number;
  delta: number;
  balance_after: number;
  reason: string;
  reason_label: string;
  note?: string | null;
  created_at: string;
  seconds?: number | null;
  tier_name?: string | null;
  yuan_cents?: number;
};

const s = useSession();
const tiers = useTiers();
const router = useRouter();

const balance = ref(0);
const rate = ref(10);
const items = ref<Entry[]>([]);
const loading = ref(false);
const tab = ref<'all' | 'consume' | 'income'>('all');
const openId = ref<number | null>(null);
const avatarInput = ref<HTMLInputElement | null>(null);
const uploading = ref(false);

/** 标准档每秒价：余额、账单都按它折算，销售口径只有一个数 */
const perSecond = computed(() => {
  const t = (tiers.items || []).find((x: any) => x.code === 'ordinary');
  return centsPerSecond(Number(t?.points_per_minute) || 0, rate.value);
});
const canSeconds = computed(() => {
  const t = (tiers.items || []).find((x: any) => x.code === 'ordinary');
  return secondsOf(balance.value, Number(t?.points_per_minute) || 0);
});
/** 积分折人民币（分）：账单里任何时候都能对上「这等于多少钱」 */
function yuanOf(points: number): number {
  return Math.round(Math.abs(points) * 100 / Math.max(1, rate.value));
}
const balanceYuan = computed(() => money(yuanOf(balance.value)));

const list = computed(() => {
  if (tab.value === 'all') return items.value;
  return items.value.filter((it) =>
    tab.value === 'consume' ? it.reason === 'consume' : it.reason !== 'consume');
});

/** 本月口径：月初 0 点之后的所有流水 */
const monthStart = computed(() => {
  const d = new Date();
  return new Date(d.getFullYear(), d.getMonth(), 1).getTime();
});
const monthConsume = computed(() => items.value
  .filter((i) => i.reason === 'consume' && new Date(i.created_at).getTime() >= monthStart.value)
  .reduce((n, i) => n + Math.abs(i.delta), 0));
const monthIncome = computed(() => items.value
  .filter((i) => i.delta > 0 && new Date(i.created_at).getTime() >= monthStart.value)
  .reduce((n, i) => n + i.delta, 0));
const madeCount = computed(() => items.value.filter((i) => i.reason === 'consume').length);
const madeSeconds = computed(() => items.value
  .filter((i) => i.reason === 'consume')
  .reduce((n, i) => n + Number(i.seconds || 0), 0));

function title(it: Entry): string {
  if (it.reason === 'consume') return it.tier_name ? `成片消费 · ${it.tier_name}` : '成片消费';
  if (it.reason === 'refund') return '生成失败退回';
  return it.reason_label || it.reason;
}

function subline(it: Entry): string {
  const when = fmt(it.created_at);
  const span = Number(it.seconds || 0);
  if (span > 0) return `${when} · 本条 ${span.toFixed(span % 1 ? 1 : 0)} 秒`;
  return it.tier_name ? `${when} · ${it.tier_name}` : when;
}

function minuteText(sec: number): string {
  if (sec <= 0) return '0 秒';
  if (sec < 60) return `${sec} 秒`;
  return `${sec} 秒（约 ${(sec / 60).toFixed(sec % 60 ? 1 : 0)} 分钟）`;
}

function fmt(iso: string) {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const p = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

async function load() {
  loading.value = true;
  try {
    const r = await get<any>('/api/points/ledger?limit=300');
    balance.value = r?.points ?? 0;
    rate.value = r?.rate ?? 10;
    items.value = r?.items ?? [];
  } catch (e: any) {
    s.say(e?.message || '账单加载失败，请点刷新重试', 'error');
  } finally {
    loading.value = false;
  }
}

async function pickAvatar() {
  avatarInput.value?.click();
}

async function onAvatar(e: Event) {
  const f = (e.target as HTMLInputElement).files?.[0];
  if (!f) return;
  uploading.value = true;
  try {
    await s.uploadAvatar(f);
    s.say('头像已更新');
  } catch (err: any) {
    s.say(err?.message || '头像上传失败', 'error');
  } finally {
    uploading.value = false;
    (e.target as HTMLInputElement).value = '';
  }
}

onMounted(async () => {
  if (!tiers.items?.length) await tiers.load();
  await load();
});
</script>

<template>
  <div class="page mine-page">
    <header class="mine-head">
      <div>
        <h2>我的</h2>
        <p class="muted">账号、余额与每一笔消费都在这里对得上</p>
      </div>
      <button class="btn ghost sm" :disabled="loading" @click="load">
        {{ loading ? '刷新中…' : '刷新' }}
      </button>
    </header>

    <section class="wallet-card">
      <div class="wallet-id">
        <button class="avatar" title="点击更换头像" @click="pickAvatar">
          <img v-if="s.avatar" :src="`/media-avatars/${s.avatar}`" alt="头像" />
          <span v-else>{{ (s.account || 'U').slice(0, 1).toUpperCase() }}</span>
        </button>
        <div class="who">
          <b>{{ s.account || '未登录' }}</b>
          <span>{{ s.role === 'admin' ? '管理员' : '普通用户' }} · 点头像可更换</span>
        </div>
        <input ref="avatarInput" type="file" accept="image/png,image/jpeg,image/webp" hidden @change="onAvatar" />
      </div>

      <div class="balance">
        <span>积分余额</span>
        <strong>{{ balance }}<small>积分</small></strong>
        <em>≈ {{ balanceYuan }} 元 · 还能出 {{ minuteText(canSeconds) }}成片</em>
      </div>

      <div class="wallet-side">
        <span class="rate-chip">1 元 = {{ rate }} 积分 · 永久有效 · 标准档 ¥{{ money(perSecond) }}/秒</span>
        <button class="btn primary sm" @click="router.push('/shop')">去充值</button>
      </div>
    </section>

    <section class="stats">
      <div class="stat">
        <span>本月消费</span>
        <strong>{{ monthConsume }}<small> 积分</small></strong>
        <em>≈ {{ money(yuanOf(monthConsume)) }} 元</em>
      </div>
      <div class="stat">
        <span>本月充值</span>
        <strong>{{ monthIncome }}<small> 积分</small></strong>
        <em>≈ {{ money(yuanOf(monthIncome)) }} 元</em>
      </div>
      <div class="stat">
        <span>累计出片</span>
        <strong>{{ madeCount }}<small> 条</small></strong>
        <em v-if="madeSeconds > 0">共 {{ madeSeconds >= 60 ? (madeSeconds / 60).toFixed(madeSeconds % 60 ? 1 : 0) + ' 分钟' : madeSeconds + ' 秒' }}成片</em>
        <em v-else-if="madeCount > 0">历史按条计费，暂无时长</em>
        <em v-else>生成后自动记账</em>
      </div>
    </section>

    <section class="card ledger-card">
      <div class="ledger-head">
        <div class="seg">
          <button :class="{ on: tab === 'all' }" @click="tab = 'all'">全部</button>
          <button :class="{ on: tab === 'consume' }" @click="tab = 'consume'">消费</button>
          <button :class="{ on: tab === 'income' }" @click="tab = 'income'">充值</button>
        </div>
        <span class="muted">共 {{ list.length }} 笔 · 点一行看明细</span>
      </div>

      <ul class="ledger">
        <li v-for="it in list" :key="it.id" class="row" :class="{ open: openId === it.id }"
            @click="openId = openId === it.id ? null : it.id">
          <span class="dot" :class="{ neg: it.delta < 0 }" />
          <div class="l-main">
            <span class="l-label">{{ title(it) }}</span>
            <span class="l-sub">{{ subline(it) }}</span>
          </div>
          <div class="l-money">
            <b class="l-amount" :class="{ neg: it.delta < 0 }">
              {{ it.delta > 0 ? '+' : '' }}{{ it.delta }}<small> 积分</small>
            </b>
            <span class="l-yuan">≈ {{ money(it.yuan_cents || 0) }}</span>
          </div>
          <span class="l-balance">余 {{ it.balance_after }}</span>

          <div v-if="openId === it.id" class="detail">
            <div><span>时间</span><b>{{ fmt(it.created_at) }}</b></div>
            <div><span>类型</span><b>{{ title(it) }}</b></div>
            <div v-if="it.seconds"><span>成片时长</span><b>{{ it.seconds }} 秒</b></div>
            <div><span>积分变动</span><b>{{ it.delta > 0 ? '+' : '' }}{{ it.delta }} 积分（≈ {{ money(it.yuan_cents || 0) }} 元）</b></div>
            <div><span>变动后余额</span><b>{{ it.balance_after }} 积分（≈ {{ money(yuanOf(it.balance_after)) }} 元）</b></div>
            <div v-if="it.note"><span>备注</span><b>{{ it.note }}</b></div>
          </div>
        </li>

        <li v-if="loading" class="empty-row"><div><b>加载中…</b></div></li>
        <li v-else-if="!list.length" class="empty-row">
          <div>
            <b>{{ tab === 'consume' ? '还没有消费记录' : tab === 'income' ? '还没有充值记录' : '还没有账单' }}</b>
            <span>{{ tab === 'consume'
              ? '去工作台生成一条成片，这里会按秒记账'
              : '在充值页购买套餐，到账后自动入账' }}</span>
          </div>
        </li>
      </ul>
    </section>

    <section class="card account-card">
      <div class="acc-row">
        <span>账号</span><b>{{ s.account || '—' }}</b>
      </div>
      <div class="acc-row">
        <span>身份</span><b>{{ s.role === 'admin' ? '管理员' : '普通用户' }}</b>
      </div>
      <div class="acc-row">
        <span>头像</span>
        <span class="acc-action">
          <button class="btn ghost sm" :disabled="uploading" @click="pickAvatar">
            {{ uploading ? '上传中…' : '更换头像' }}
          </button>
          <em>PNG / JPG / WEBP，不超过 2MB，只存本机</em>
        </span>
      </div>
    </section>
  </div>
</template>

<style scoped>
/* 页面宽度跟着窗口走：不再固定 920，宽屏也不浪费右侧空间 */
.mine-page{width:100%;max-width:none;display:flex;flex-direction:column;gap:14px}
.mine-head{display:flex;align-items:flex-start;justify-content:space-between;gap:16px}
.mine-head h2{font-family:var(--serif);font-size:24px;font-weight:600;margin:0 0 4px}
.mine-head p{margin:0;font-size:12.5px}
.muted{color:var(--ink3);font-size:12.5px}

.wallet-card{position:relative;overflow:hidden;display:grid;grid-template-columns:auto 1fr auto;
  gap:26px;align-items:center;padding:22px 24px;border-radius:16px;
  border:1px solid var(--glass-line);
  background:
    radial-gradient(120% 150% at 0% 0%, rgba(255,255,255,.10), transparent 55%),
    linear-gradient(135deg, rgba(255,255,255,.07), rgba(255,255,255,.02));}
.wallet-card::after{content:'';position:absolute;right:-70px;top:-80px;width:240px;height:240px;
  border-radius:50%;background:radial-gradient(circle, var(--seal-soft), transparent 65%);
  pointer-events:none}
.wallet-id{display:flex;align-items:center;gap:12px;position:relative;z-index:1}
.avatar{width:48px;height:48px;border-radius:50%;flex:none;display:flex;align-items:center;
  justify-content:center;background:var(--seal);color:#1b1b1b;font-weight:700;font-size:17px;
  border:0;padding:0;overflow:hidden;cursor:pointer}
.avatar img{width:100%;height:100%;object-fit:cover}
.who b{display:block;font-size:15px;color:var(--tx)}
.who span{font-size:11.5px;color:var(--ink3)}
.balance{display:flex;flex-direction:column;gap:3px;position:relative;z-index:1}
.balance>span{font-size:12px;color:var(--ink3)}
.balance strong{font-size:40px;line-height:1.05;font-weight:600;color:var(--tx);
  font-variant-numeric:tabular-nums;letter-spacing:-.5px}
.balance strong small{font-size:13px;font-weight:400;color:var(--ink3);margin-left:6px;letter-spacing:0}
.balance em{font-style:normal;font-size:12px;color:var(--ink3)}
.wallet-side{display:flex;flex-direction:column;align-items:flex-end;gap:10px;position:relative;z-index:1}
.rate-chip{font-size:11.5px;color:var(--ink2);padding:3px 10px;border-radius:999px;
  border:1px solid var(--rule);background:rgba(255,255,255,.04);white-space:nowrap}

.stats{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px}
.stat{display:flex;flex-direction:column;gap:3px;padding:14px 16px;border-radius:12px;
  border:1px solid var(--rule);background:var(--panel2)}
.stat span{font-size:11.5px;color:var(--ink3)}
.stat strong{font-size:19px;font-weight:600;color:var(--tx);font-variant-numeric:tabular-nums}
.stat strong small{font-size:11.5px;font-weight:400;color:var(--ink3)}
.stat em{font-style:normal;font-size:11px;color:var(--ink3)}

.ledger-card{padding:0;overflow:hidden}
.ledger-head{display:flex;align-items:center;justify-content:space-between;gap:12px;
  padding:14px 16px;border-bottom:1px solid var(--rule)}
.ledger{list-style:none;margin:0;padding:0}
.ledger li{display:grid;grid-template-columns:auto 1fr auto auto;gap:14px;align-items:center;
  padding:12px 16px;border-top:1px solid rgba(255,255,255,.05)}
.ledger li.row{cursor:pointer}
.ledger li:first-child{border-top:0}
.ledger li.row:hover{background:rgba(255,255,255,.03)}
.ledger li.open{background:rgba(255,255,255,.04)}
.dot{width:8px;height:8px;border-radius:50%;background:var(--seal);opacity:.85}
.dot.neg{background:var(--warn)}
.l-main{display:flex;flex-direction:column;gap:3px;min-width:0}
.l-label{font-size:13px;color:var(--tx)}
.l-sub{font-size:11px;color:var(--ink3);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.l-money{display:flex;flex-direction:column;align-items:flex-end;gap:1px}
.l-amount{font-size:14.5px;font-variant-numeric:tabular-nums;color:var(--seal)}
.l-amount small{font-size:10.5px;font-weight:400;color:var(--ink3)}
.l-amount.neg{color:var(--warn)}
.l-yuan{font-size:10.5px;color:var(--ink3);font-variant-numeric:tabular-nums}
.l-balance{font-size:11px;color:var(--ink3);min-width:76px;text-align:right;
  font-variant-numeric:tabular-nums}
.detail{grid-column:1/-1;display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:6px 18px;
  margin-top:8px;padding-top:10px;border-top:1px dashed var(--rule)}
.detail div{display:flex;justify-content:space-between;gap:12px;font-size:11.5px}
.detail span{color:var(--ink3)}
.detail b{font-weight:500;color:var(--ink2);text-align:right}
.empty-row{grid-column:1/-1;padding:40px 16px;text-align:center}
.empty-row b{display:block;font-size:13px;font-weight:600;color:var(--ink2);margin-bottom:5px}
.empty-row span{font-size:12px;color:var(--ink3)}

.account-card{padding:6px 16px}
.acc-row{display:flex;align-items:center;justify-content:space-between;gap:16px;
  padding:11px 0;border-top:1px solid rgba(255,255,255,.05);font-size:12.5px}
.acc-row:first-child{border-top:0}
.acc-row>span:first-child{color:var(--ink3)}
.acc-row b{font-weight:500;color:var(--tx)}
.acc-action{display:flex;align-items:center;gap:10px}
.acc-action em{font-style:normal;font-size:11px;color:var(--ink3)}

@media(max-width:760px){
  .wallet-card{grid-template-columns:1fr;gap:16px;padding:18px}
  .wallet-side{align-items:flex-start}
  .balance strong{font-size:34px}
  .stats{grid-template-columns:1fr}
  .ledger li{grid-template-columns:auto 1fr auto;row-gap:2px}
  .l-balance{grid-column:2/-1;text-align:left;min-width:0}
  .detail{grid-template-columns:1fr}
  .acc-row{flex-direction:column;align-items:flex-start;gap:6px}
}
</style>
