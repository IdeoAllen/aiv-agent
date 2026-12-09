<script setup lang="ts">
/**
 * ⑥ 发布 · 核心平台入口（ADR-0063 收紧）。
 * 用户反馈：这一页把第②章标题话题、第③④章成片封面、上传视频又重复显示一遍。
 * 现只保留两件事：
 *   左：发布检查——圆环 + 仅列未完成项（全绿时一行摘要）；
 *   右：平台入口 + 就绪摘要（成片/封面/标题只读一行，不做二次选择）+ 发布动作。
 * 零配置默认「生成发布包」（dry_run，必然成功、落库可查）；
 * 「发布到平台」才走 4.0 for(e){publish(C)} 真发，需先登录创作者后台，失败如实提示。
 * 控件链路仍与 ADR-0018 对账一致，未新增任何字段/接口/表。
 */
import { computed } from 'vue';
import { useRouter } from 'vue-router';
import { PUBLISH_RULES, PUBLISH_LOADING } from '../api/m40';
import { useFlow } from '../stores/flow';
import { useJobs } from '../stores/jobs';

const f = useFlow();
const jobs = useJobs();
const router = useRouter();

/** 发布检查：6 项各自对应真实 stage，完成度按真实状态算，不造假。 */
const CHECKS = [
  { label: '文案已改写', stage: 'rewrite', step: 1 },
  { label: '标题话题已生成', stage: 'title', step: 2 },
  { label: '配音已生成', stage: 'tts', step: 3 },
  { label: '出镜画面就绪', stage: 'avatar', step: 3 },
  { label: '成片已合成', stage: 'editor', step: 4 },
  { label: '封面已生成', stage: 'cover', step: 5 },
] as const;

function stOf(stage: string): string {
  const s = jobs.stateOf(stage);
  if (s === 'succeeded') return 'ok';
  if (s === 'generating' || s === 'queued') return 'run';
  if (s === 'failed') return 'bad';
  return 'wait';
}
const checks = computed(() => CHECKS.map(c => ({ ...c, state: stOf(c.stage) })));
const pending = computed(() => checks.value.filter(c => c.state !== 'ok'));
const doneCount = computed(() => checks.value.filter(c => c.state === 'ok').length);
const pct = computed(() => Math.round(doneCount.value / CHECKS.length * 100));
const ready = computed(() => doneCount.value === CHECKS.length && !!f.videoUrl);
const ringOffset = computed(() => 2 * Math.PI * 42 * (1 - pct.value / 100));
const pickedNames = computed(() => f.platforms.filter(p => p.on).map(p => p.name).join('、') || '未选择');
const pubState = computed(() => {
  if (f.publishInfo?.published) return '已发布';
  if (f.publishInfo?.dry_run) return '发布包就绪';
  return '待发布';
});
function goStep(n: number) { router.push(`/project/${f.pid}/step/${n}`); }
function toggle(p: any) {
  if (!p.open) { f.say(`${p.name} 暂未开放`); return; }
  p.on = !p.on;
  f.persist();
}
</script>

<template>
  <div class="u-grid2">
    <div class="u-col">
      <section class="card u-card">
        <div class="u-h"><span class="bar" /><h2>发布检查</h2>
          <span class="state" :class="ready ? 'ok' : ''">{{ ready ? '已就绪' : `${doneCount} / ${CHECKS.length} 项就绪` }}</span></div>

        <div class="check-ring">
          <svg viewBox="0 0 100 100" width="104" height="104" aria-hidden="true">
            <circle cx="50" cy="50" r="42" fill="none" stroke="var(--rule)" stroke-width="6" />
            <circle cx="50" cy="50" r="42" fill="none" stroke="var(--seal)" stroke-width="6"
                    stroke-linecap="butt" :stroke-dasharray="2 * Math.PI * 42"
                    :stroke-dashoffset="ringOffset" transform="rotate(-90 50 50)" />
          </svg>
          <div class="ring-txt"><b>{{ pct }}%</b><span>{{ doneCount }} / {{ CHECKS.length }} 项就绪</span></div>
        </div>

        <!-- 只列未完成项：全绿时不再重复罗列已经做完的 6 行 -->
        <div v-if="pending.length" class="check-list">
          <div v-for="c in pending" :key="c.label" class="check-item" :class="c.state">
            <span class="ci-mark">{{ c.state === 'bad' ? '!' : (c.state === 'run' ? '·' : '○') }}</span>
            <span class="ci-label">{{ c.label }}</span>
            <span class="ci-state">{{ c.state === 'bad' ? '需检查' : (c.state === 'run' ? '进行中' : '待处理') }}</span>
            <button class="ci-go" @click="goStep(c.step)">去第 {{ c.step }} 章</button>
          </div>
        </div>
        <p v-else class="u-hint" style="text-align:center;margin-bottom:0">
          文案、标题话题、配音、出镜画面、成片、封面 6 项全部就绪，可以直接发布。
        </p>
      </section>
    </div>

    <div class="u-col">
      <section class="card u-card">
        <div class="u-h"><span class="bar" /><h2>发布到平台</h2>
          <span class="state" :class="f.publishInfo ? 'ok' : ''">{{ pubState }}</span></div>

        <!-- 就绪摘要：只读一行，不在这里做第二次选择 -->
        <div class="ready-line">
          <span :class="{ ok: !!f.videoUrl }">成片 {{ f.videoUrl ? '已生成' : '待生成' }}</span>
          <span :class="{ ok: !!f.coverUrl }">封面 {{ f.coverUrl ? '已生成' : '待生成' }}</span>
          <span :class="{ ok: !!f.titles[0] }">标题 {{ f.titles[0] ? '已生成' : '待生成' }}</span>
        </div>
        <div class="u-mini" style="margin:2px 0 14px">成片、封面、标题都取自前面章节，此页不再二次选择；要改请回对应章节。</div>

        <div class="u-sec">选择平台 <span class="mini">当前 {{ pickedNames }}</span></div>
        <div class="pf-grid">
          <div v-for="p in f.platforms" :key="p.id" class="pf-card"
               :class="{ on: p.on, off: !p.open }" @click="toggle(p)">
            <span class="pf-ico">▶</span>
            <span class="pf-name">{{ p.name }}</span>
            <span class="pf-note">{{ p.open ? (p.on ? '已选择' : '点击选择') : '暂未开放' }}</span>
          </div>
        </div>

        <div class="u-btns" style="margin-top:18px">
          <button class="btn primary" :disabled="!ready || f.busy" @click="f.publish(false)">生成发布包</button>
          <button class="btn ghost" :disabled="!ready || f.busy" @click="f.publish(true)">发布到平台</button>
          <span class="u-mini" v-if="f.busy">{{ PUBLISH_LOADING }}</span>
        </div>
        <p class="u-hint" style="margin-top:12px">
          生成发布包：把成片、封面、标题、话题打包成一份发布单，可复制并导出到本机，零配置即可完成。
          发布到平台：直接调起浏览器逐平台上传，首次需人工登录创作者后台（{{ PUBLISH_RULES }}）。
        </p>
      </section>
    </div>
  </div>
</template>

<style scoped>
.ready-line{display:flex;gap:14px;flex-wrap:wrap;font-size:12px;color:var(--ink3)}
.ready-line span.ok{color:var(--ok)}
.pf-grid{display:grid;grid-template-columns:repeat(4,1fr);gap:10px}
.pf-card{display:flex;flex-direction:column;align-items:center;gap:4px;padding:14px 6px;
  border:1px solid var(--rule);border-radius:8px;background:var(--panel2);cursor:pointer;
  transition:border-color .18s ease,background-color .18s ease,transform .18s ease}
.pf-card:hover{border-color:var(--seal-line);transform:translateY(-1px)}
.pf-card.on{border-color:var(--seal-line);background:var(--seal-soft)}
.pf-card.off{opacity:.5;cursor:not-allowed}
.pf-ico{font-size:16px;color:var(--seal);line-height:1}
.pf-name{font-size:12.5px;color:var(--tx)}
.pf-note{font-size:10.5px;color:var(--ink3)}
.check-ring{position:relative;width:104px;height:104px;margin:6px auto 10px}
.check-ring svg{display:block}
.ring-txt{position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:1px}
.ring-txt b{font-family:var(--num);font-size:23px;font-weight:600;color:var(--tx);line-height:1}
.ring-txt span{font-size:10.5px;color:var(--ink3)}
.check-list{border-top:1px solid var(--rule)}
.check-item{display:flex;align-items:center;gap:10px;padding:10px 2px;border-bottom:1px solid var(--rule);font-size:12.5px}
.check-item:last-child{border-bottom:0}
.ci-mark{width:18px;height:18px;flex:none;border-radius:50%;border:1px solid var(--rule2);display:flex;align-items:center;justify-content:center;font-size:11px;color:var(--ink3)}
.check-item.run .ci-mark{background:var(--st-run-bg);border-color:var(--st-run-ln);color:var(--seal)}
.check-item.bad .ci-mark{background:var(--st-bad-bg);border-color:var(--st-bad-ln);color:var(--bad)}
.ci-label{flex:1;min-width:0;color:var(--tx2)}
.ci-state{font-size:11px;color:var(--ink3)}
.check-item.run .ci-state{color:var(--seal)}
.check-item.bad .ci-state{color:var(--bad)}
.ci-go{font-size:11.5px;color:var(--seal);border-bottom:1px solid transparent;padding:0}
.ci-go:hover{border-bottom-color:var(--seal)}
@media (max-width:720px){.pf-grid{grid-template-columns:repeat(2,1fr)}}
</style>
