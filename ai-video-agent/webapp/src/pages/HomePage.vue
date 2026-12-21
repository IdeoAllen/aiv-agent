<script setup lang="ts">
/** 工作台 · 只留「画面 + 标题」的项目卡片。
 *  删除仍二次确认并先备份（ADR-0104）；复制/删除收进卡片悬停态，常态不出现文字。 */
import { onMounted, ref } from 'vue';
import { useRouter } from 'vue-router';
import { get, post, del } from '../api/http';
import { useJobs } from '../stores/jobs';
import { useSession } from '../stores/session';
import { CHAPTERS } from '../brand';

const router = useRouter();
const jobs = useJobs();
const s = useSession();
const projects = ref<any[]>([]);
const creating = ref(false);
const confirmDel = ref<any>(null);
/** 产物文件被清理后封面会 404：记下来回落到占位，不显示裂图。 */
const broken = ref<Record<string, boolean>>({});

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
    const r = await post('/api/projects', { title: '未命名项目' }, 5000);
    router.push(`/project/${r.id}/step/1`);
  } catch (e: any) {
    s.say(`新建失败：${e?.message || '本地服务未连接'}`);
  } finally { creating.value = false; }
}
/** 已有项目再次进入 = 二次编辑：
 *  - 已经走到剪辑（第 4 步）或更后面的，直接落到第 4 步预览成片；
 *  - 还没到剪辑的，落到第一个未完成步，接着往下做。
 *  前面 1–3 步的内容仍可回头改（各步数据由服务端回填）。 */
function openProject(p: any) {
  const states = CHAPTERS.map((st: any) => stateOf(p, st.stages));
  const clip = states[3];
  const done = states.filter((x: string) => x === '已完成').length;
  if (clip === '已完成' || clip === '进行中' || clip === '需检查' || done >= 4) {
    router.push(`/project/${p.id}/step/4`);
    return;
  }
  const first = states.findIndex((x: string) => x !== '已完成');
  router.push(`/project/${p.id}/step/${(first < 0 ? 4 : first) + 1}`);
}
async function duplicate(p: any) {
  try {
    await post(`/api/projects/${p.id}/duplicate`, {}, 5000);
    await load();
    s.say('已复制');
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
    await del(`/api/projects/${p.id}`);
    await load();
    s.say('已删除');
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
function progressText(p: any): string {
  const done = CHAPTERS.filter(st => stateOf(p, st.stages) === '已完成').length;
  if (done === CHAPTERS.length) return '已完成';
  const cur = CHAPTERS.find(st => stateOf(p, st.stages) !== '已完成');
  return `${done}/${CHAPTERS.length} · ${cur?.name ?? '发布'}`;
}
onMounted(() => { load(); jobs.connect(); });
</script>

<template>
  <div class="home">
    <div class="head">
      <h1>工作台<span class="cnt">{{ projects.length }}</span></h1>
      <span class="spacer" />
      <button class="btn primary" data-guide="video-workflow" :disabled="creating" @click="newProject">+ 新建项目</button>
    </div>

    <div v-if="!projects.length" class="empty">还没有项目</div>

    <div v-else class="grid">
      <div v-for="p in projects" :key="p.id" class="pcard" @click="openProject(p)">
        <div class="pcover">
          <template v-if="p._thumb && !broken[p.id]">
            <img v-if="p._thumb.kind === 'img'" :src="p._thumb.url" :alt="p.title" loading="lazy"
                 @error="broken[p.id] = true" />
            <video v-else :src="p._thumb.url + '#t=0.1'" preload="metadata" muted playsinline
                   @error="broken[p.id] = true" />
          </template>
          <div v-else class="pcover-ph">暂无画面</div>
          <div class="pops">
            <button title="复制" @click.stop="duplicate(p)">⧉</button>
            <button title="删除" class="danger" @click.stop="askDelete(p)">×</button>
          </div>
        </div>
        <div class="ptitle">{{ p.title }}</div>
        <div class="pmeta">{{ progressText(p) }}</div>
      </div>
    </div>

    <div v-if="confirmDel" class="u-mask" @click.self="confirmDel = null">
      <div class="u-modal" style="width:min(360px,100%)">
        <div class="u-modal-h"><h3>删除项目</h3><button @click="confirmDel = null">×</button></div>
        <div class="u-modal-b">
          <p style="margin:0;font-size:13px">删除前自动备份，不可撤销。</p>
        </div>
        <div class="u-modal-f">
          <button class="btn" @click="confirmDel = null">取消</button>
          <button class="btn primary" @click="doDelete()">删除</button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.head{display:flex;align-items:center;gap:14px;margin-bottom:16px}
.head h1{margin:0;font-size:20px;font-weight:600;display:flex;align-items:center;gap:8px}
.cnt{font-size:12px;font-weight:400;color:var(--ink3)}

.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(248px,1fr));gap:14px;align-items:start}
.pcard{
  position:relative;cursor:pointer;border-radius:var(--radius);overflow:hidden;
  background:var(--sheet);border:1px solid var(--glass-line);
  backdrop-filter:var(--glass-blur);-webkit-backdrop-filter:var(--glass-blur);
  padding:8px;transition:border-color .18s ease,transform .18s ease,background .18s ease;
}
.pcard:hover{border-color:var(--seal-line);transform:translateY(-2px);background:rgba(255,255,255,.10)}
.pcover{position:relative;border-radius:12px;overflow:hidden;background:rgba(0,0,0,.20);height:0;padding-bottom:56.25%}
.pcover img,.pcover video{position:absolute;inset:0;width:100%;height:100%;object-fit:contain;display:block}
.pcover-ph{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;font-size:11.5px;color:var(--ink3)}
.ptitle{margin:9px 4px 0;font-size:13px;font-weight:500;color:var(--tx);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.pmeta{margin:2px 4px 3px;font-size:11px;color:var(--ink3)}
.pops{
  position:absolute;right:8px;top:8px;display:flex;gap:6px;opacity:0;transition:opacity .16s ease;
}
.pcard:hover .pops{opacity:1}
.pops button{
  width:24px;height:24px;border-radius:6px;font-size:13px;line-height:1;
  background:rgba(20,12,34,.62);border:1px solid var(--glass-line);color:var(--tx);
  backdrop-filter:blur(8px);-webkit-backdrop-filter:blur(8px);
}
.pops button:hover{background:rgba(255,255,255,.16)}
.pops .danger:hover{color:var(--bad);border-color:var(--st-bad-ln)}

.empty{padding:60px 0;text-align:center;color:var(--ink3);font-size:13px}
@media (max-width:620px){
  .head h1{font-size:18px}
  .grid{grid-template-columns:1fr}
}
</style>
