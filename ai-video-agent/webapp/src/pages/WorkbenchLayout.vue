<script setup lang="ts">
/**
 * 应用骨架 · 雾紫玻璃 v3.0。
 *
 * 极简：顶栏只留 品牌 / 管理员入口 / 头像（进设置）。
 * 左栏平时 5 个业务入口（工作台·素材·声音·形象·充值）；
 * 进入项目后切换为「制作流程」六章 + 返回工作台，一屏一事。
 * 路由、8-stage 分组、调度器、控件链路不变；章节名集中在 brand.ts。
 */
import { computed, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { useSession } from '../stores/session';
import { useJobs } from '../stores/jobs';
import { BRAND, CHAPTERS } from '../brand';
import GuideOverlay from '../components/GuideOverlay.vue';
import StepStatusBar from '../components/StepStatusBar.vue';

const route = useRoute();
const router = useRouter();
const s = useSession();
const jobs = useJobs();

type NavItem = { path: string; title: string; icon: string; guide?: string };
/** ADR-0113：引导锚点挂在真实导航控件上。 */
const NAV: NavItem[] = [
  { path: '/', title: '工作台', icon: 'home' },
  { path: '/assets', title: '素材', icon: 'assets' },
  { path: '/voices', title: '声音', icon: 'mic', guide: 'voice-menu' },
  { path: '/avatars', title: '形象', icon: 'user', guide: 'human-menu' },
  { path: '/history', title: '记录', icon: 'clock' },
  { path: '/shop', title: '充值', icon: 'wallet' },
];

const ICONS: Record<string, string> = {
  home: 'M3 10.7 12 3.5l9 7.2V20a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z',
  assets: 'M3 5.5h6.2l1.8 2H21v11.5H3z',
  mic: 'M12 3.5a2.7 2.7 0 0 1 2.7 2.7v5.1a2.7 2.7 0 0 1-5.4 0V6.2A2.7 2.7 0 0 1 12 3.5zM5.5 11.2a6.5 6.5 0 0 0 13 0M12 17.7V21',
  user: 'M12 11.5a3.75 3.75 0 1 0 0-7.5 3.75 3.75 0 0 0 0 7.5zM4.5 20.5a7.5 7.5 0 0 1 15 0',
  clock: 'M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM12 7.5V12l3.2 2',
  wallet: 'M3.5 7.5h17v12h-17zM3.5 7.5 7 4h10l3.5 3.5M16.5 13.5h2',
  me: 'M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM12 12a2.7 2.7 0 1 0 0-5.4 2.7 2.7 0 0 0 0 5.4zM7.2 17.8a4.9 4.9 0 0 1 9.6 0',
};

function isOn(it: { path: string }) {
  const p = route.path;
  if (it.path === '/') return p === '/';
  return p.startsWith(it.path);
}
function navSelect(e: Event) {
  const v = (e.target as HTMLSelectElement).value;
  if (v === '__last') { if (lastProject.value) router.push(lastProject.value); return; }
  if (v) router.push(v);
}

const inProject = computed(() => !!route.params.id && !!route.params.n);
const curN = computed(() => Number(route.params.n) || 0);

/** 每章真实状态：直接读 8-stage 的 job 状态，不写死、不造假。 */
function chapterState(i: number): string {
  const stages = CHAPTERS[i].stages as readonly string[];
  const st = stages.map(x => jobs.stateOf(x));
  if (st.some(x => x === 'failed')) return '需检查';
  if (st.every(x => x === 'succeeded')) return '已完成';
  if (st.some(x => x === 'succeeded' || x === 'generating' || x === 'queued')) return '进行中';
  return '待处理';
}
function stepClass(i: number) {
  if (curN.value === i + 1) return 'on';
  if (curN.value > i + 1) return 'done';
  return '';
}
function stateDot(i: number) {
  const st = chapterState(i);
  if (st === '已完成') return 'ok';
  if (st === '需检查') return 'bad';
  if (st === '进行中') return 'run';
  return '';
}
function goStep(i: number) {
  const id = route.params.id;
  if (id) router.push(`/project/${id}/step/${i}`);
  else { router.push('/'); s.say('请先新建项目'); }
}
/** ADR-0104：记住最近的项目章节，从设置/充值页一键返回。 */
const LAST_PROJECT_KEY = 'aiv-last-project';
const lastProject = ref<string>((() => {
  try { return sessionStorage.getItem(LAST_PROJECT_KEY) || ''; } catch { return ''; }
})());
watch(() => route.fullPath, (p) => {
  if (/^\/project\/[^/]+\/step\/\d+/.test(p)) {
    lastProject.value = p;
    try { sessionStorage.setItem(LAST_PROJECT_KEY, p); } catch { /* 隐私模式忽略 */ }
  }
}, { immediate: true });

const initial = computed(() => (s.account || '?').trim().slice(0, 1).toUpperCase());
</script>

<template>
  <div class="wb">
    <div class="shell">
      <header class="topbar">
        <a class="brand" @click="router.push('/')">
          <img class="brand-logo" :src="BRAND.logo" :alt="BRAND.name" />
          <span class="brand-name">{{ BRAND.name }}</span>
        </a>
        <select class="nav-select" :value="inProject ? '' : (NAV.find(i => isOn(i))?.path ?? '/')"
                @change="navSelect">
          <option v-if="inProject" value="">制作流程</option>
          <option v-if="!inProject && lastProject" value="__last">返回制作</option>
          <option v-for="it in NAV" :key="it.path" :value="it.path">{{ it.title }}</option>
        </select>
        <!-- 窄屏侧栏隐藏时的显式返回入口，避免从声音/素材页回不到制作流程 -->
        <button v-if="!inProject && lastProject" class="ghost-btn back-inline"
                @click="router.push(lastProject)">← 返回制作</button>
        <span class="spacer" />
        <button v-if="s.role === 'admin'" class="ghost-btn" @click="router.push('/admin')">售卖管理</button>
        <!-- 头像即入口：点一下直接进「我的」，账号与账单都在那一页，不再单独占一个菜单 -->
        <div class="avatar-wrap">
          <button class="avatar" :title="`${s.account || '账号'} · 我的`"
                  @click="router.push('/me')">
            <img v-if="s.avatar" :src="`/media-avatars/${s.avatar}`" alt="头像" />
            <span v-else>{{ initial }}</span>
          </button>
        </div>
      </header>

      <div class="body">
        <aside class="side">
          <template v-if="inProject">
            <button class="nav-item back" @click="router.push('/')">
              <svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6"
                   stroke-linecap="round" stroke-linejoin="round"><path d="M14 6l-6 6 6 6" /></svg>
              <span class="nav-txt">返回</span>
            </button>
            <div class="nav-cap">制作流程</div>
            <button v-for="(st, i) in CHAPTERS" :key="st.name" class="nav-item"
                    :class="stepClass(i)" :title="chapterState(i)" @click="goStep(i + 1)">
              <span class="nav-idx">{{ i + 1 }}</span>
              <span class="nav-txt">{{ st.name }}</span>
              <span class="dot" :class="stateDot(i)" />
            </button>
          </template>

          <template v-else>
            <!-- ADR-0104：素材/声音/形象等独立页没有制作流程侧栏，
                 保留一条「返回制作」回到最近一次所在章节，避免进得去出不来。 -->
            <button v-if="lastProject" class="nav-item back" @click="router.push(lastProject)">
              <svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6"
                   stroke-linecap="round" stroke-linejoin="round"><path d="M14 6l-6 6 6 6" /></svg>
              <span class="nav-txt">返回制作</span>
            </button>
            <button v-for="it in NAV" :key="it.path" class="nav-item" :class="{ on: isOn(it) }"
                    :data-guide="it.guide || null" @click="router.push(it.path)">
              <svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor"
                   stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">
                <path :d="ICONS[it.icon]" />
              </svg>
              <span class="nav-txt">{{ it.title }}</span>
            </button>
          </template>
        </aside>

        <main class="canvas"><router-view /></main>
      </div>

      <StepStatusBar v-if="inProject" />
      <GuideOverlay />
    </div>
  </div>
</template>

<style scoped>
.wb{height:100vh;height:100dvh;padding:12px;background:transparent;color:var(--tx);display:flex;overflow:hidden}
.shell{
  flex:1;min-height:0;position:relative;display:flex;flex-direction:column;overflow:hidden;
  border:1px solid var(--glass-line);border-radius:20px;
  background:rgba(255,255,255,.045);
  backdrop-filter:var(--glass-blur);-webkit-backdrop-filter:var(--glass-blur);
  box-shadow:var(--shell-shadow);
}

/* 顶栏：品牌 + 管理员 + 头像 */
.topbar{height:56px;flex:none;display:flex;align-items:center;gap:14px;padding:0 18px}
.brand{display:flex;align-items:center;gap:9px;cursor:pointer;color:var(--tx);width:186px;flex:none}
.brand-logo{width:26px;height:26px;flex:none}
.brand-name{font-size:15px;font-weight:600}
.spacer{flex:1}
.nav-select{display:none;width:auto;padding:6px 26px 6px 10px;font-size:13px}
/* 宽屏由左侧栏「返回制作」承担，窄屏才显示顶栏返回按钮 */
.back-inline{display:none;white-space:nowrap}
.ghost-btn{font-size:12.5px;color:var(--ink2);padding:6px 12px;border-radius:999px;transition:.18s ease}
.ghost-btn:hover{background:rgba(255,255,255,.08);color:var(--tx)}
.avatar{
  width:30px;height:30px;flex:none;border-radius:50%;cursor:pointer;padding:0;overflow:hidden;
  background:rgba(255,255,255,.10);border:1px solid var(--glass-line);color:var(--tx);
  display:flex;align-items:center;justify-content:center;font-size:12.5px;font-weight:600;
}
.avatar img{width:100%;height:100%;object-fit:cover;display:block}
.avatar-wrap{position:relative;flex:none}
.avatar-mask{position:fixed;inset:0;z-index:40}
.avatar-menu{
  position:absolute;right:0;top:38px;z-index:41;width:196px;padding:8px;
  border:1px solid var(--glass-line);border-radius:12px;
  background:var(--sheet);backdrop-filter:var(--glass-blur);box-shadow:var(--shell-shadow);
}
.am-head{display:flex;flex-direction:column;gap:1px;padding:4px 8px 8px;border-bottom:1px solid var(--rule)}
.am-head b{font-size:13px;color:var(--tx)}
.am-head span{font-size:11px;color:var(--ink3)}
.am-item{
  width:100%;text-align:left;padding:8px;border:0;border-radius:8px;background:none;
  color:var(--tx);font-size:12.5px;cursor:pointer;
}
.am-item:hover{background:rgba(255,255,255,.06)}
.am-hint{margin:6px 8px 2px;font-size:10.5px;line-height:1.6;color:var(--ink3)}

/* 主体：左窄导航 + 画布 */
.body{flex:1;display:flex;min-height:0;width:100%;overflow:hidden}
.side{
  width:168px;flex:none;display:flex;flex-direction:column;gap:2px;
  padding:6px 10px 14px;overflow-y:auto;border-right:1px solid var(--rule);
}
.nav-item{
  display:flex;align-items:center;gap:9px;width:100%;padding:9px 10px;border-radius:12px;
  color:var(--ink2);font-size:13px;text-align:left;transition:background .16s ease,color .16s ease;
}
.nav-item:hover{background:rgba(255,255,255,.07);color:var(--tx)}
.nav-item.on{background:rgba(255,255,255,.12);color:var(--tx);font-weight:500}
.nav-item.on .ico{color:var(--seal)}
.nav-item.back{margin-bottom:6px;color:var(--ink3)}
.ico{width:15px;height:15px;flex:none;opacity:.9}
.nav-txt{flex:1;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.nav-idx{width:14px;flex:none;font-size:11px;font-variant-numeric:tabular-nums;color:var(--ink3);text-align:center}
.nav-item.on .nav-idx{color:var(--seal)}
.nav-cap{font-size:10.5px;color:var(--ink3);letter-spacing:.08em;padding:10px 10px 4px}
.dot{width:6px;height:6px;border-radius:50%;flex:none;background:transparent}
.dot.ok{background:var(--ok)}
.dot.run{background:var(--seal)}
.dot.bad{background:var(--bad)}

.canvas{
  flex:1;min-width:0;overflow-y:auto;overscroll-behavior:contain;
  padding:14px 22px 26px;display:flex;flex-direction:column;gap:var(--gap);
  animation:canvas-in .18s ease both;
}
@keyframes canvas-in{from{opacity:0}to{opacity:1}}

@media (max-width:1100px){ .canvas > *{flex:0 0 auto} }
@media (max-width:980px){
  .brand{width:auto}
  .side{display:none}
  .nav-select{display:block}
  .back-inline{display:inline-flex}
  .canvas{padding:12px 16px 22px}
}
@media (max-width:620px){
  .wb{padding:6px}
  .shell{border-radius:16px}
  .topbar{padding:0 12px;gap:10px}
  .canvas{padding:10px 12px 18px}
}
</style>
