<script setup lang="ts">
/** 工作台 · 项目双视图（卡片 / 列表），默认卡片，选择本地记忆。 */
import { onMounted, ref } from 'vue';
import { useRouter } from 'vue-router';
import { get, post } from '../api/http';
import { useJobs } from '../stores/jobs';
import { BRAND, CHAPTERS } from '../brand';

const router = useRouter();
const jobs = useJobs();
const projects = ref<any[]>([]);
const creating = ref(false);
const VIEW_KEY = 'aiv-home-view';
const view = ref<'card' | 'list'>(
  (localStorage.getItem(VIEW_KEY) === 'list' ? 'list' : 'card') as 'card' | 'list'
);
function setView(v: 'card' | 'list') {
  view.value = v;
  try { localStorage.setItem(VIEW_KEY, v); } catch { /* 隐私模式下忽略 */ }
}

async function load() {
  const r = await get('/api/projects');
  projects.value = r.items ?? [];
}
async function newProject() {
  creating.value = true;
  try {
    const r = await post('/api/projects', { title: '未命名项目' });
    router.push(`/project/${r.id}/step/1`);
  } finally { creating.value = false; }
}
function stateOf(p: any, stages: readonly string[]): string {
  const rows = (p.stages ?? []).filter((x: any) => stages.includes(x.stage));
  const states = rows.map((x: any) => x.state);
  if (states.includes('failed')) return '需检查';
  if (states.includes('generating') || states.includes('queued')) return '进行中';
  if (rows.length === stages.length && states.every((x: string) => x === 'succeeded')) return '已完成';
  return '待处理';
}
function chapterStates(p: any) { return CHAPTERS.map(st => stateOf(p, st.stages)); }
function doneCount(p: any) { return chapterStates(p).filter(x => x === '已完成').length; }
function progressText(p: any): string {
  const done = doneCount(p);
  if (done === CHAPTERS.length) return '五章已完成';
  const cur = CHAPTERS.find(st => stateOf(p, st.stages) !== '已完成');
  return `已完成 ${done}/5 · 当前：${cur?.name ?? '发布'}`;
}
function overall(p: any): string {
  const st = chapterStates(p);
  if (st.includes('需检查')) return '需检查';
  if (st.includes('进行中')) return '进行中';
  if (st.every(x => x === '已完成')) return '已完成';
  return '待处理';
}
onMounted(() => { load(); jobs.connect(); });
</script>

<template>
  <div class="home">
    <div class="head">
      <div>
        <span class="eyebrow">{{ BRAND.latin }} · WORKBENCH</span>
        <h1>工作台</h1>
        <p class="lede">{{ BRAND.tagline }}。每个项目沿五章推进，从一段想法到一条成片。</p>
      </div>
      <span class="spacer" />
      <button class="btn primary" :disabled="creating" @click="newProject">+ 新建项目</button>
    </div>

    <div class="section-cap">
      <span>我的项目</span><i /><span class="cnt">{{ projects.length }}</span>
      <div class="view-toggle" role="group" aria-label="项目视图">
        <button :class="{ on: view === 'card' }" @click="setView('card')" title="卡片视图">
          <span class="gi gi-card" />卡片
        </button>
        <button :class="{ on: view === 'list' }" @click="setView('list')" title="列表视图">
          <span class="gi gi-list" />列表
        </button>
      </div>
    </div>

    <div v-if="!projects.length" class="empty">
      <div class="empty-num">00</div>
      <b>还没有项目</b>
      <p class="muted">点「新建项目」，从「立意」开始。</p>
    </div>

    <!-- 卡片视图（默认） -->
    <div v-else-if="view === 'card'" class="grid">
      <div v-for="(p, i) in projects" :key="p.id" class="pcard"
           @click="router.push(`/project/${p.id}/step/1`)">
        <div class="pcover">
          <img v-if="p.cover_url" :src="p.cover_url" :alt="p.title" loading="lazy" />
          <div v-else class="pcover-ph"><span>{{ String(i + 1).padStart(2, '0') }}</span></div>
          <span class="pcover-state" :class="overall(p)">{{ overall(p) }}</span>
          <span v-if="p.is_example" class="pcover-tag">离线示意</span>
        </div>
        <div class="pbody">
          <div class="pmeta"><span class="pidx">{{ String(i + 1).padStart(2, '0') }}</span><span>{{ (p.updated_at || '').slice(0, 10) }}</span></div>
          <div class="ptitle">{{ p.title }}</div>
          <div class="pprog">
            <div class="pcells">
              <i v-for="(st, k) in chapterStates(p)" :key="k"
                 :class="{ done: st === '已完成', run: st === '进行中', bad: st === '需检查' }"
                 :title="`${CHAPTERS[k].name}：${st}`" />
            </div>
            <span>{{ progressText(p) }}</span>
          </div>
        </div>
        <div class="pfoot"><span>进入项目</span><span class="arrow">→</span></div>
      </div>
    </div>

    <!-- 列表视图 -->
    <div v-else class="list">
      <div v-for="(p, i) in projects" :key="p.id" class="item"
           @click="router.push(`/project/${p.id}/step/1`)">
        <span class="idx">{{ String(i + 1).padStart(2, '0') }}</span>
        <div class="body">
          <div class="title">{{ p.title }} <span v-if="p.is_example" class="tag">离线示意</span></div>
          <div class="prog">{{ progressText(p) }}</div>
        </div>
        <span class="date">{{ (p.updated_at || '').slice(0, 10) }}</span>
        <span class="arrow">→</span>
      </div>
    </div>
  </div>
</template>

<style scoped>
/* 留白叙事：衬线大标题 + 细线；卡片与列表双视图共用一套纸墨朱砂 token。 */
.head{display:flex;align-items:flex-end;gap:24px;margin-bottom:34px}
.eyebrow{display:block;font-size:11px;letter-spacing:.2em;color:var(--ink3);margin-bottom:10px;font-family:var(--num)}
.head h1{margin:0;font-size:38px;font-family:var(--serif);font-weight:600;line-height:1.25}
.lede{margin:12px 0 0;color:var(--ink2);font-size:13.5px;line-height:1.8}
.section-cap{display:flex;align-items:center;gap:14px;font-size:12px;color:var(--ink3);margin-bottom:16px}
.section-cap i{flex:1;height:1px;background:var(--rule)}
.cnt{font-family:var(--num);color:var(--seal)}
.view-toggle{display:flex;border:1px solid var(--rule2);border-radius:2px;overflow:hidden;flex:none}
.view-toggle button{display:flex;align-items:center;gap:6px;padding:5px 11px;font-size:11.5px;color:var(--ink3);transition:.18s ease}
.view-toggle button:hover{color:var(--tx);background:var(--panel2)}
.view-toggle button.on{background:var(--solid);color:var(--solid-tx)}
.gi{display:inline-block;width:10px;height:10px;position:relative;opacity:.85;flex:none}
.gi-card{border:1px solid currentColor}
.gi-card::after{content:"";position:absolute;left:1px;right:1px;top:4px;height:1px;background:currentColor}
.gi-list{height:7px;border-top:1px solid currentColor;border-bottom:1px solid currentColor;box-shadow:0 3px 0 -2px currentColor}

/* 卡片视图 */
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:16px}
.pcard{
  display:flex;flex-direction:column;background:var(--sheet);border:1px solid var(--rule);
  border-radius:var(--radius);cursor:pointer;overflow:hidden;
  transition:border-color .18s ease,box-shadow .18s ease,transform .18s ease;
}
.pcard:hover{border-color:var(--rule2);box-shadow:var(--shadow-card);transform:translateY(-2px)}
.pcover{position:relative;aspect-ratio:16/9;background:var(--bg2);overflow:hidden;border-bottom:1px solid var(--rule)}
.pcover img{width:100%;height:100%;object-fit:cover;display:block;transition:transform .3s ease}
.pcard:hover .pcover img{transform:scale(1.03)}
.pcover-ph{width:100%;height:100%;display:flex;align-items:center;justify-content:center;
  background:repeating-linear-gradient(135deg,transparent 0 12px,var(--rule) 12px 13px),var(--bg2)}
.pcover-ph span{font-family:var(--num);font-size:44px;color:var(--rule2)}
.pcover-state{position:absolute;right:9px;top:9px;padding:2px 8px;font-size:10.5px;border-radius:1px;
  background:var(--sheet);border:1px solid var(--rule2);color:var(--ink3)}
.pcover-state.已完成{color:var(--ok);border-color:var(--st-ok-ln);background:var(--st-ok-bg)}
.pcover-state.进行中{color:var(--seal);border-color:var(--st-run-ln);background:var(--st-run-bg)}
.pcover-state.需检查{color:var(--bad);border-color:var(--st-bad-ln);background:var(--st-bad-bg)}
.pcover-tag{position:absolute;left:9px;top:9px;padding:2px 8px;font-size:10.5px;border-radius:1px;
  background:var(--sheet);border:1px solid var(--seal-line);color:var(--seal)}
.pbody{padding:13px 15px 12px;flex:1}
.pmeta{display:flex;justify-content:space-between;align-items:center;font-family:var(--num);font-size:10.5px;color:var(--ink3);letter-spacing:.08em}
.pidx{color:var(--seal);font-size:12px}
.ptitle{font-family:var(--serif);font-size:16px;font-weight:600;color:var(--tx);margin:7px 0 11px;
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.pprog{display:flex;align-items:center;gap:10px;font-size:11.5px;color:var(--ink3);min-width:0}
.pprog>span{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.pcells{display:flex;gap:3px;flex:none}
.pcells i{width:13px;height:4px;background:var(--rule);border-radius:1px}
.pcells i.done{background:var(--ok)}
.pcells i.run{background:var(--seal)}
.pcells i.bad{background:var(--bad)}
.pfoot{display:flex;align-items:center;justify-content:space-between;padding:9px 15px;
  border-top:1px solid var(--rule);font-size:11.5px;color:var(--ink3)}
.pcard:hover .pfoot{color:var(--seal)}
.pfoot .arrow{transition:transform .18s ease}
.pcard:hover .pfoot .arrow{transform:translateX(4px)}

.empty{padding:72px 0;text-align:center;border-bottom:1px solid var(--rule)}
.empty-num{font-family:var(--num);font-size:52px;color:var(--rule2);line-height:1;margin-bottom:14px}
.empty b{display:block;font-family:var(--serif);font-size:19px;font-weight:600}
.empty p{margin-top:8px}

/* 列表视图 */
.list{display:flex;flex-direction:column}
.item{display:flex;align-items:center;gap:20px;padding:20px 4px;border-bottom:1px solid var(--rule);cursor:pointer;transition:background .18s ease}
.item:hover{background:var(--panel2)}
.idx{font-family:var(--num);font-size:22px;color:var(--rule2);width:38px;flex:none}
.item:hover .idx{color:var(--seal)}
.body{flex:1;min-width:0}
.title{font-family:var(--serif);font-size:17px;font-weight:600;color:var(--tx)}
.prog{margin-top:3px;color:var(--ink3);font-size:12.5px}
.date{font-family:var(--num);font-size:12px;color:var(--ink3);white-space:nowrap}
.arrow{color:var(--ink3);font-size:17px;transition:transform .18s ease,color .18s ease}
.item:hover .arrow{color:var(--seal);transform:translateX(4px)}
@media (max-width:620px){.head{flex-direction:column;align-items:flex-start;gap:16px}.head h1{font-size:30px}.date{display:none}.grid{grid-template-columns:1fr}}
</style>
