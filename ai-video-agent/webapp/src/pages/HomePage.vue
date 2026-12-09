<script setup lang="ts">
/** 工作台 · 项目双视图（卡片 / 列表），默认卡片，选择本地记忆。
 *  ADR-0104（owner 拍板「二次确认 + 备份」）：卡片可复制 / 删除；删除前
 *  二次确认，后端先把项目行与 jobs/publishes 备份成 JSON 再清库。
 *  ADR-0104（owner 要求「等比例调小、横竖等大，只是方向不同」）：所有卡片
 *  统一同一个 4/3 画面盒，素材按自身横竖方向 contain 显示、不裁切不拉伸，
 *  不再让卡片高度随素材真实比例各自撑开。 */
import { onMounted, ref } from 'vue';
import { useRouter } from 'vue-router';
import { get, post, del } from '../api/http';
import { useJobs } from '../stores/jobs';
import { useSession } from '../stores/session';
import { BRAND, CHAPTERS } from '../brand';

const router = useRouter();
const jobs = useJobs();
const s = useSession();
const projects = ref<any[]>([]);
const creating = ref(false);
const confirmDel = ref<any>(null);
const VIEW_KEY = 'aiv-home-view';
const view = ref<'card' | 'list'>(
  (localStorage.getItem(VIEW_KEY) === 'list' ? 'list' : 'card') as 'card' | 'list'
);
function setView(v: 'card' | 'list') {
  view.value = v;
  try { localStorage.setItem(VIEW_KEY, v); } catch { /* 隐私模式下忽略 */ }
}

/** 画面真值（前端派生，不新增后端字段）：有封面用封面、无封面用成片第一帧、都没有留空。
 *  与 4.0 videoClip 的 poster/previewUrl/coverPath 多字段归一化同口径。 */
async function load() {
  try {
    const r = await get('/api/projects', 5000);
    projects.value = (r.items ?? []).map((p: any) => ({
      ...p,
      _thumb: p.cover_url ? { kind: 'img', url: p.cover_url }
        : p.video_url ? { kind: 'video', url: p.video_url } : null,
    }));
  } catch (e: any) {
    s.say(`项目列表加载失败：${e?.message || '本地服务未连接'}`);
  }
}
async function newProject() {
  creating.value = true;
  try {
    // 5s 超时：本机 8765 正常响应 <100ms，掉线/挂起时快速反馈，按钮不会永久禁用。
    const r = await post('/api/projects', { title: '未命名项目' }, 5000);
    router.push(`/project/${r.id}/step/1`);
  } catch (e: any) {
    s.say(`新建失败：${e?.message || '本地服务未连接'}`);
  } finally { creating.value = false; }
}
function openProject(p: any) { router.push(`/project/${p.id}/step/1`); }
/** ADR-0104：复制项目 = 后端按原列复制一行（新 id / 标题加「（副本）」），
 *  不复制 jobs（产物文件按引用共享，二次编辑会各自生成新成片）。 */
async function duplicate(p: any) {
  try {
    const r: any = await post(`/api/projects/${p.id}/duplicate`, {}, 5000);
    await load();
    s.say(`已复制为「${r.title}」`);
  } catch (e: any) {
    s.say(`复制失败：${e?.message || '本地服务未连接'}`);
  }
}
function askDelete(p: any) { confirmDel.value = p; }
async function doDelete() {
  const p = confirmDel.value;
  if (!p) return;
  confirmDel.value = null;
  try {
    const r: any = await del(`/api/projects/${p.id}`);
    await load();
    s.say(r?.backup ? `项目已删除，已备份：${r.backup}` : '项目已删除（本次未生成备份文件）');
  } catch (e: any) {
    s.say(`删除失败：${e?.message || '本地服务未连接'}`);
  }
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
  if (done === CHAPTERS.length) return '六章已完成';
  const cur = CHAPTERS.find(st => stateOf(p, st.stages) !== '已完成');
  return `已完成 ${done}/${CHAPTERS.length} · 当前：${cur?.name ?? '发布'}`;
}
onMounted(() => { load(); jobs.connect(); });
</script>

<template>
  <div class="home">
    <div class="head">
      <div>
        <span class="eyebrow">{{ BRAND.latin }} · WORKBENCH</span>
        <h1>工作台</h1>
        <p class="lede">{{ BRAND.tagline }}。每个项目沿六章推进，从一段想法到一条成片。</p>
      </div>
      <span class="spacer" />
      <button class="btn primary" data-guide="video-workflow" :disabled="creating" @click="newProject">+ 新建项目</button>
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
      <p class="muted">点「新建项目」，从「文案仿写」开始。</p>
    </div>

    <!-- 卡片视图（默认）：主视觉交给画面，只留 画面 / 标题 / 进入 + 删除复制 -->
    <div v-else-if="view === 'card'" class="grid">
      <div v-for="p in projects" :key="p.id" class="pcard" @click="openProject(p)">
        <div class="pcover">
          <template v-if="p._thumb">
            <img v-if="p._thumb.kind === 'img'" :src="p._thumb.url" :alt="p.title" loading="lazy" />
            <video v-else :src="p._thumb.url + '#t=0.1'" preload="metadata" muted playsinline />
          </template>
          <div v-else class="pcover-ph"><span>暂无画面</span></div>
        </div>
        <div class="pbody">
          <div class="ptitle">{{ p.title }}</div>
        </div>
        <div class="pfoot">
          <span class="enter">进入项目</span>
          <span class="pops">
            <button class="p-op" title="复制项目" @click.stop="duplicate(p)">复制</button>
            <button class="p-op danger" title="删除项目" @click.stop="askDelete(p)">删除</button>
          </span>
          <span class="arrow">→</span>
        </div>
      </div>
    </div>

    <!-- 列表视图 -->
    <div v-else class="list">
      <div v-for="(p, i) in projects" :key="p.id" class="item" @click="openProject(p)">
        <span class="idx">{{ String(i + 1).padStart(2, '0') }}</span>
        <div class="body">
          <div class="title">{{ p.title }} <span v-if="p.is_example" class="tag">离线示意</span></div>
          <div class="prog">{{ progressText(p) }}</div>
        </div>
        <span class="date">{{ (p.updated_at || '').slice(0, 10) }}</span>
        <span class="arrow">→</span>
      </div>
    </div>

    <!-- ADR-0104：删除二次确认（后端删除时先备份） -->
    <div v-if="confirmDel" class="u-mask" @click.self="confirmDel = null">
      <div class="u-modal" style="width:min(420px,100%)">
        <div class="u-modal-h"><h3>删除项目</h3><button @click="confirmDel = null">×</button></div>
        <div class="u-modal-b">
          <p style="margin:0;line-height:1.8;font-size:13px">确定删除「{{ confirmDel.title }}」吗？</p>
          <p class="u-mini" style="margin-top:8px;line-height:1.8">删除前会先把项目数据备份到本地数据目录，界面内不可撤销。</p>
        </div>
        <div class="u-modal-f">
          <button class="btn" @click="confirmDel = null">取消</button>
          <button class="btn primary" @click="doDelete()">确认删除</button>
        </div>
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

/* ADR-0104：卡片整体调小（250px→190px 栅格），所有卡片统一 4/3 画面盒
   （横竖等大，只是盒内素材方向不同），contain 保证不裁切不拉伸。 */
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(190px,1fr));gap:14px;align-items:start}
.pcard{
  display:flex;flex-direction:column;background:var(--sheet);border:1px solid var(--rule);
  border-radius:var(--radius);cursor:pointer;overflow:hidden;
  transition:border-color .18s ease,box-shadow .18s ease,transform .18s ease;
}
.pcard:hover{border-color:var(--rule2);box-shadow:var(--shadow-card);transform:translateY(-2px)}
.pcover{position:relative;background:var(--bg2);overflow:hidden;border-bottom:1px solid var(--rule);aspect-ratio:4/3}
.pcover img,.pcover video{width:100%;height:100%;object-fit:contain;display:block;transition:transform .3s ease}
.pcard:hover .pcover img{transform:scale(1.02)}
.pcover-ph{width:100%;height:100%;display:flex;align-items:center;justify-content:center;background:var(--bg2)}
.pcover-ph span{font-size:12px;color:var(--ink3);letter-spacing:.08em}
.pbody{padding:10px 12px 9px;flex:1}
.ptitle{font-family:var(--serif);font-size:14px;font-weight:600;color:var(--tx);margin:0;
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.pfoot{display:flex;align-items:center;gap:8px;padding:7px 12px;
  border-top:1px solid var(--rule);font-size:11px;color:var(--ink3)}
.pcard:hover .pfoot .enter,.pcard:hover .pfoot .arrow{color:var(--seal)}
.pops{display:flex;gap:5px;margin-left:auto}
.p-op{font-size:10.5px;color:var(--ink3);border:1px solid var(--rule2);background:transparent;
  padding:2px 6px;border-radius:2px;cursor:pointer;line-height:1.5}
.p-op:hover{color:var(--seal);border-color:var(--seal-line)}
.p-op.danger:hover{color:var(--bad);border-color:var(--bad)}
.pfoot .arrow{transition:transform .18s ease}
.pcard:hover .pfoot .arrow{transform:translateX(3px)}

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
