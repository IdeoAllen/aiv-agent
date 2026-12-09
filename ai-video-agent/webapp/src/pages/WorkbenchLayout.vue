<script setup lang="ts">
/**
 * 应用骨架 · ADR-0019 / ADR-0020 / ADR-0022。
 *
 * 信息架构：保留竖向五步流程树 + 顶部品牌条 + 底部状态栏的密度，
 * 让六章推进、当前位置、真实阶段状态一眼可见。
 * 视觉语言由 data-theme 决定：留白叙事系（纸白 / 墨夜 / 竹青）为纸墨朱砂、
 * 细线、衬线编号、近直角；经典工具台系（深空蓝 / 浅色专业工具 / 品牌化商务）
 * 为渐变、大圆角与无衬线。
 * 两套界面语言共 6 主题，由 session 切换，换肤不动接口。
 * 路由语义、8-stage 分组、调度器、控件链路一律不变；章节名集中在 brand.ts。
 */
import { computed, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { useSession } from '../stores/session';
import { useJobs } from '../stores/jobs';
import { BRAND, CHAPTERS, THEMES } from '../brand';
import GuideOverlay from '../components/GuideOverlay.vue';
import StepStatusBar from '../components/StepStatusBar.vue';

const route = useRoute();
const router = useRouter();
const s = useSession();
const jobs = useJobs();

/** ADR-0113：引导锚点挂在真实导航控件上，位置由 getBoundingClientRect 实时跟踪。 */
const NAV: { path: string; title: string; guide?: string }[] = [
  { path: '/', title: '工作台' },
  { path: '/assets', title: '素材' },
  { path: '/voices', title: '声音', guide: 'voice-menu' },
  { path: '/avatars', title: '形象', guide: 'human-menu' },
  { path: '/models', title: '模型' },
  { path: '/history', title: '记录' },
  { path: '/settings', title: '设置' },
];
function isOn(it: { path: string }) {
  const p = route.path;
  if (it.path === '/') return p === '/' || p.startsWith('/project');
  return p.startsWith(it.path);
}
function navSelect(e: Event) {
  const v = (e.target as HTMLSelectElement).value;
  if (v) router.push(v);
}
/** 窄屏下拉的选中值：项目页归到「工作台」，避免在 select 里出现无匹配项。 */
const navValue = computed(() => {
  const p = route.path;
  if (p.startsWith('/project')) return '/';
  return NAV.find(it => p.startsWith(it.path))?.path ?? '/';
});

const inProject = computed(() => !!route.params.id && !!route.params.n);
const curN = computed(() => Number(route.params.n) || 0);

/** 每章真实状态：直接读 8-stage 的 job 状态，不写死、不造假。 */
function chapterState(i: number): string {
  const stages = CHAPTERS[i].stages as readonly string[];
  const st = stages.map(x => jobs.stateOf(x));
  if (st.some(x => x === 'failed')) return '需检查';
  if (st.every(x => x === 'succeeded')) return '已完成';
  // ADR-0064：已有产物但未全部完成 → 4.0 status.current「进行中」，不再误报「待处理」
  if (st.some(x => x === 'succeeded' || x === 'generating' || x === 'queued')) return '进行中';
  return '待处理';
}
function stepClass(i: number) {
  if (curN.value === i + 1) return 'on';
  if (curN.value > i + 1) return 'done';
  return '';
}
function goStep(i: number) {
  const id = route.params.id;
  if (id) router.push(`/project/${id}/step/${i}`);
  else { router.push('/'); s.say('请先新建项目，再进入制作流程'); }
}
/** ADR-0104「多个地方跳出去回不来」：进入项目时记住最近的项目路径，
 *  从项目跳到「声音克隆 / 形象管理 / 服务配置 / 素材 / 记录 / 设置」后，
 *  顶栏出现「← 返回项目」，一键回到原来的章节。跳转入口全部保留不删，
 *  不新增后端字段 / 表，仅用会话级缓存记住来路。 */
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
const backProject = computed(() =>
  (!inProject.value && lastProject.value) ? lastProject.value : '');
function goBackProject() { if (backProject.value) router.push(backProject.value); }

const themeName = computed(() => THEMES.find(t => t.id === s.theme)?.name ?? '纸白');
</script>

<template>
  <div class="wb">
    <div class="app-shell">
      <header class="topbar">
        <a class="brand" @click="router.push('/')">
          <img class="brand-logo" :src="BRAND.logo" :alt="BRAND.name" />
          <span class="brand-name">{{ BRAND.name }}</span>
          <span class="brand-latin">{{ BRAND.latin }}</span>
        </a>
        <!-- ADR-0104：从项目跳去管理页后一键回到原来的章节（跳转入口全部保留） -->
        <button v-if="backProject" class="back-btn" @click="goBackProject">← 返回项目</button>
        <span class="shell-tag"><i />本地工作台</span>

        <nav class="mainnav">
          <a v-for="it in NAV" :key="it.path" :class="{ on: isOn(it) }"
             :data-guide="it.guide || null" @click="router.push(it.path)">{{ it.title }}</a>
        </nav>
        <select class="nav-select" :value="navValue" @change="navSelect">
          <option v-for="it in NAV" :key="it.path" :value="it.path">{{ it.title }}</option>
        </select>

        <span class="spacer" />
        <span class="status" :class="{ off: !s.licensed }">
          <i />{{ s.licensed ? '本机已授权' : '本机未激活' }}
        </span>
        <button class="theme-btn" :title="'切换外观（当前：' + themeName + '）'" @click="s.cycleTheme()">
          {{ themeName }}
        </button>
        <span v-if="s.account" class="account">{{ s.account }}</span>
      </header>

      <div class="wb-body">
        <aside v-if="inProject" class="rail">
          <div class="rail-cap">
            <span class="rail-cap-t">制作流程</span>
            <span class="rail-cap-n">共 {{ CHAPTERS.length }} 章</span>
          </div>
          <div class="steps">
            <div v-for="(st, i) in CHAPTERS" :key="st.name" class="step" :class="stepClass(i)"
                 @click="goStep(i + 1)">
              <span class="step-num">{{ String(i + 1).padStart(2, '0') }}</span>
              <span class="step-line" />
              <div class="step-text">
                <div class="step-name">{{ st.name }}</div>
                <div class="step-hint">{{ st.hint }}</div>
                <div class="step-state" :class="{ ok: chapterState(i) === '已完成', run: chapterState(i) === '进行中', bad: chapterState(i) === '需检查' }">
                  {{ chapterState(i) }}
                </div>
              </div>
            </div>
          </div>
          <div class="rail-foot">{{ BRAND.tagline }}<br /><span>本机优先 · 离线可出片</span></div>
        </aside>

        <main class="canvas"><router-view /></main>
      </div>

      <!-- 章节操作条属于壳层固定末项，不放在滚动画布内，避免与章节内容重叠 -->
      <StepStatusBar v-if="inProject" />

      <footer class="footline">
        <span class="foot-dot"><i />{{ BRAND.fullName }}</span>
        <span class="foot-rule" />
        <span class="foot-brand">{{ BRAND.name }} · {{ BRAND.latin }}</span>
      </footer>
    </div>
    <GuideOverlay />
  </div>
</template>

<style scoped>
/* 应用壳层：桌面底色包一层圆角细边容器，内容全部在壳内，画布独立滚动。
   不设伪窗口按钮 / 最小化最大化关闭 —— 只做装裱，不做窗口拟态。 */
.wb{height:100vh;height:100dvh;background:var(--desk);padding:14px;display:flex;flex-direction:column;color:var(--tx);overflow:hidden}
.app-shell{
  flex:1;min-height:0;display:flex;flex-direction:column;position:relative;
  background:var(--paper);border:1px solid var(--shell-line);
  border-radius:8px;box-shadow:var(--shell-shadow);overflow:hidden;
}
.app-shell::before{content:"";position:absolute;top:0;left:0;right:0;height:2px;background:var(--seal);z-index:5}

/* 顶部品牌条：紧凑、细线、无伪窗口控件 */
.topbar{
  height:60px;flex:none;display:flex;align-items:center;gap:24px;padding:0 26px;
  background:var(--sheet);border-bottom:1px solid var(--rule);
}
.brand{display:flex;align-items:baseline;gap:9px;cursor:pointer;text-decoration:none;color:var(--tx);flex:none}
.brand-logo{width:23px;height:23px;align-self:center;color:var(--tx)}
.brand-name{font-family:var(--serif);font-size:19px;font-weight:600;letter-spacing:.08em}
.brand-latin{font-family:var(--num);font-size:10px;letter-spacing:.24em;color:var(--ink3)}
.shell-tag{
  display:flex;align-items:center;gap:6px;flex:none;margin-left:2px;padding:3px 9px;
  border:1px solid var(--rule2);border-radius:2px;font-size:10.5px;letter-spacing:.08em;color:var(--ink3);
}
.shell-tag i{width:5px;height:5px;background:var(--seal);border-radius:1px}
/* ADR-0104：跳去管理页后回到原项目章节的闭环按钮 */
.back-btn{flex:none;font-size:11.5px;color:var(--seal);border:1px solid var(--seal-line);
  background:var(--seal-soft);padding:4px 10px;border-radius:2px;white-space:nowrap;transition:.18s ease}
.back-btn:hover{background:var(--seal);color:var(--solid-tx)}
.mainnav{display:flex;gap:20px;margin-left:12px}
.mainnav a{font-size:13px;color:var(--ink3);cursor:pointer;padding:6px 0;border-bottom:2px solid transparent;transition:color .18s ease}
.mainnav a:hover{color:var(--tx)}
.mainnav a.on{color:var(--seal);border-bottom-color:var(--seal)}
.nav-select{display:none;width:auto;min-width:96px;padding:6px 26px 6px 9px;font-size:13px}
.spacer{flex:1}
.status{display:flex;align-items:center;gap:7px;font-size:12px;color:var(--ok);white-space:nowrap}
.status i{width:5px;height:5px;border-radius:50%;background:currentColor}
.status.off{color:var(--warn)}
.theme-btn{font-size:12px;color:var(--ink2);border:1px solid var(--rule2);padding:5px 11px;border-radius:2px;white-space:nowrap;transition:.18s ease}
.theme-btn:hover{border-color:var(--seal);color:var(--seal)}
.account{font-size:12px;color:var(--ink3);max-width:120px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}

/* 主体：左侧竖向五步树 + 右侧画布；画布独占滚动，壳与顶栏固定 */
.wb-body{flex:1;display:flex;min-height:0;width:100%;overflow:hidden}
.rail{
  width:222px;flex:none;background:var(--sheet);border-right:1px solid var(--rule);
  padding:22px 16px 18px;display:flex;flex-direction:column;gap:0;overflow-y:auto;
}
.rail-cap{display:flex;align-items:baseline;justify-content:space-between;padding:0 8px 14px;border-bottom:1px solid var(--rule);margin-bottom:8px}
.rail-cap-t{font-family:var(--serif);font-size:14px;font-weight:600;letter-spacing:.06em}
.rail-cap-n{font-family:var(--num);font-size:10.5px;color:var(--ink3);letter-spacing:.12em}
.steps{display:flex;flex-direction:column}
.step{display:flex;align-items:flex-start;gap:12px;padding:13px 8px 13px 6px;cursor:pointer;position:relative;transition:background .18s ease}
.step:hover{background:var(--panel2)}
.step-num{
  width:28px;height:28px;flex:none;border:1px solid var(--rule2);border-radius:50%;
  display:flex;align-items:center;justify-content:center;
  font-family:var(--num);font-size:11.5px;color:var(--ink3);
  background:var(--sheet);position:relative;z-index:2;transition:.18s ease;
}
.step.on .step-num{border-color:var(--seal);background:var(--seal);color:var(--solid-tx)}
.step.done .step-num{border-color:var(--seal-line);color:var(--seal)}
/* 竖向连接细线：当前章之前为朱砂，之后为浅墨 */
.step-line{position:absolute;left:19.5px;top:41px;bottom:-13px;width:1px;background:var(--rule)}
.step:last-child .step-line{display:none}
.step.done .step-line{background:var(--seal-line)}
.step-text{min-width:0;padding-top:1px}
.step-name{font-family:var(--serif);font-size:14.5px;font-weight:600;color:var(--ink3);line-height:1.35}
.step.on .step-name{color:var(--tx)}
.step.done .step-name{color:var(--tx2)}
.step-hint{font-size:11.5px;color:var(--ink3);margin-top:2px;line-height:1.5}
.step-state{font-size:10.5px;color:var(--ink3);margin-top:5px;display:inline-block;padding:0 6px;border:1px solid var(--rule2);border-radius:1px}
.step-state.ok{color:var(--ok);border-color:var(--st-ok-ln);background:var(--st-ok-bg)}
.step-state.run{color:var(--seal);border-color:var(--st-run-ln);background:var(--st-run-bg)}
.step-state.bad{color:var(--bad);border-color:var(--st-bad-ln);background:var(--st-bad-bg)}
.rail-foot{margin-top:auto;padding:16px 8px 0;border-top:1px solid var(--rule);font-size:11.5px;color:var(--ink2);line-height:1.7}
.rail-foot span{color:var(--ink3);font-size:11px}

.canvas{
  flex:1;min-width:0;width:100%;max-width:none;overflow-y:auto;overscroll-behavior:contain;
  padding:28px 30px 40px;display:flex;flex-direction:column;gap:var(--gap);
  animation:canvas-in .18s ease both;
}
/* ADR-0096：入场动画只用透明度。此前 keyframes 结尾 transform:translateY(0)
   配合 fill-mode:both 会常驻一个「单位矩阵 transform」，使 .canvas 成为
   position:fixed 的包含块——所有 .u-mask 弹层相对画布定位，画布一滚动
   弹窗就跑到视口上方/被裁（成哥反馈图③「弹窗显示不全或在上部遮挡」）。
   去掉 transform 后 fixed 重新相对视口，交互不再错位。 */
@keyframes canvas-in{from{opacity:0}to{opacity:1}}

/* 底部状态栏 */
.footline{
  flex:none;border-top:1px solid var(--rule);background:var(--sheet);padding:9px 26px;
  display:flex;align-items:center;gap:14px;font-size:11px;color:var(--ink3);
}
.foot-dot{display:flex;align-items:center;gap:7px}
.foot-dot i{width:5px;height:5px;border-radius:50%;background:var(--ok)}
.foot-rule{flex:1;height:1px;background:var(--rule)}
.foot-brand{font-family:var(--num);letter-spacing:.12em}

/* 窄屏所有画布子页面一律不参与 flex 压缩，避免内容被压扁后互相覆盖 */
@media (max-width:1100px){
  .canvas > *{flex:0 0 auto}
}
@media (max-width:980px){
  .wb{padding:8px}
  .topbar{gap:14px;padding:0 18px}
  .mainnav{display:none}
  .nav-select{display:block}
  .brand-latin,.shell-tag{display:none}
  .canvas{padding:22px 18px 32px}
  .rail{width:186px}
  .footline{padding:8px 18px}
}
@media (max-width:620px){
  .wb{padding:5px 5px max(5px, env(safe-area-inset-bottom))}
  .app-shell{border-radius:5px}
  .topbar{gap:10px;padding:0 12px}
  .status,.account{display:none}
  /* 图标化步骤栏：整块隐藏标题区（否则只剩一条无内容的横线），
     取消内部滚动条，连接线按容器居中而不是写死 left:31px */
  .rail{width:64px;padding:12px 8px;overflow:visible}
  .rail-cap{display:none}
  .rail-cap-t,.rail-cap-n,.step-text,.rail-foot{display:none}
  .step{justify-content:center;padding:10px 0}
  .step-line{left:50%;transform:translateX(-50%)}
  .canvas{padding:18px 12px 28px}
  .footline{display:none}
}
</style>
