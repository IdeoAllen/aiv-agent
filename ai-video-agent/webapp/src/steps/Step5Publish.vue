<script setup lang="ts">
/**
 * ⑤ 发布 · 发布信息（视频/封面/标题/话题/平台）+ 发布检查 + 成片预览。
 * 检查清单直接读 8-stage 真实状态，不写死完成度；每项可跳回对应章节。
 * 控件链路与 ADR-0018 对账一致（默认 dry_run，不真发）。
 */
import { computed, ref } from 'vue';
import { useRouter } from 'vue-router';
import { PUBLISH_RULES, PUBLISH_LOADING, PUBLISH_BG } from '../api/m40';
import { useFlow } from '../stores/flow';
import { useJobs } from '../stores/jobs';
import { useMedia } from '../stores/media';
import MediaPlayer from '../components/MediaPlayer.vue';

const f = useFlow();
const jobs = useJobs();
const m = useMedia();
const router = useRouter();
const fileInput = ref<HTMLInputElement | null>(null);
// 真实产物（本次流水线生成）优先作为首选项，否则 <select> 因找不到匹配
// option 会退回占位项，出现「下方已成片、上方仍显示请选择」的不一致。
const videos = computed(() => [
  ...(f.videoUrl ? [{ id: 'real', name: '本次成片', url: f.videoUrl }] : []),
  ...m.of('avatars').filter(a => a.ext === 'mp4'),
  ...m.of('pip').filter(a => a.ext === 'mp4').slice(0, 4),
]);
const covers = computed(() => [
  ...(f.coverUrl ? [{ id: 'real', name: '本次封面', url: f.coverUrl }] : []),
  ...m.of('covers'), ...m.of('cover_templates'),
]);

/** 发布检查：5 项各自对应真实 stage，完成度按真实状态计算，不造假。 */
const CHECKS = [
  { label: '文案已改写', stage: 'rewrite', step: 1 },
  { label: '配音已生成', stage: 'tts', step: 3 },
  { label: '出镜画面就绪', stage: 'avatar', step: 3 },
  { label: '成片已合成', stage: 'editor', step: 4 },
  { label: '封面已生成', stage: 'cover', step: 4 },
] as const;
function stOf(stage: string): string {
  const s = jobs.stateOf(stage);
  if (s === 'succeeded') return 'ok';
  if (s === 'generating' || s === 'queued') return 'run';
  if (s === 'failed') return 'bad';
  return 'wait';
}
const checks = computed(() => CHECKS.map(c => ({ ...c, state: stOf(c.stage) })));
const doneCount = computed(() => checks.value.filter(c => c.state === 'ok').length);
const pct = computed(() => Math.round(doneCount.value / CHECKS.length * 100));
const ready = computed(() => doneCount.value === CHECKS.length && !!f.videoUrl);
const ringOffset = computed(() => 2 * Math.PI * 42 * (1 - pct.value / 100));
function goStep(n: number) { router.push(`/project/${f.pid}/step/${n}`); }

function toggle(p: any) { if (!p.open) { f.say(`${p.name} 暂未开放`); return; } p.on = !p.on; }
async function onFile(e: Event) {
  const file = (e.target as HTMLInputElement).files?.[0];
  if (!file) return;
  const it = await m.importFile(file);
  f.clip.videoUrl = it.url; f.say('视频已选择'); f.persist();
}
function onTitleInput(e: Event) {
  f.titles[0] = (e.target as HTMLInputElement).value;
  void f.save({ titles_json: JSON.stringify(f.titles) });
}
</script>

<template>
  <div class="u-grid2">
    <div class="u-col">
      <section class="card u-card">
        <div class="u-h"><span class="bar" /><h2>发布信息</h2>
          <span class="state" :class="f.publishInfo ? 'ok' : ''">{{ f.publishInfo?.published ? '已发布' : (f.publishInfo?.dry_run ? '发布包就绪' : '待发布') }}</span></div>
        <p class="u-hint">确认标题与话题后生成发布单；成片、封面、标题、话题汇总为一份，可一键复制并导出到本机目录。</p>

        <div class="u-field"><label>视频文件</label>
          <select class="u-inp" :value="f.clip.videoUrl" @change="f.clip.videoUrl = ($event.target as HTMLSelectElement).value; f.persist()">
            <option value="">请先选择视频</option>
            <option v-for="v in videos" :key="v.id" :value="v.url">{{ v.name }}</option>
          </select>
          <button class="u-link" style="margin-top:6px" @click="fileInput?.click()">或点击上传视频（mp4）</button>
          <input ref="fileInput" type="file" accept=".mp4,.mov" hidden @change="onFile" />
        </div>

        <div class="u-field"><label>视频标题</label>
          <input class="u-inp" type="text" :value="f.titles[0] || ''" @input="onTitleInput" placeholder="输入或自动生成发布标题" />
        </div>

        <div class="u-field"><label>话题标签（最多 10 个）</label>
          <div class="u-chips">
            <span v-for="t in f.topics" :key="t" class="u-chip">#{{ t }}</span>
            <span v-if="!f.topics.length" class="u-mini">暂无话题，可在「命题」章添加</span>
          </div>
        </div>

        <div class="u-field"><label>封面图片</label>
          <select v-model="f.cover.url" class="u-inp" @change="f.persist()">
            <option value="">请先选择封面</option>
            <option v-for="c in covers" :key="c.id" :value="c.url">{{ c.name }}</option>
          </select></div>
      </section>

      <section class="card u-card">
        <div class="u-h"><span class="bar" /><h2>封面与成片</h2></div>
        <div class="u-row">
          <div v-if="f.clip.videoUrl" class="step-player" style="flex:1;width:auto;min-width:0;height:190px;margin-top:0">
            <MediaPlayer :src="f.clip.videoUrl" :poster="f.coverUrl || undefined" label="成片预览" />
          </div>
          <div v-else class="u-preview" style="flex:1;min-height:150px"><span>未选择视频</span></div>
          <div class="u-preview" style="width:160px;min-height:150px">
            <img v-if="f.cover.url" :src="f.cover.url" alt="封面" />
            <span v-else>未选择封面</span>
          </div>
        </div>
      </section>
    </div>

    <div class="u-col">
      <section class="card u-card">
        <div class="u-h"><span class="bar" /><h2>发布检查</h2>
          <span class="state" :class="ready ? 'ok' : ''">{{ ready ? '已就绪' : '待完成' }}</span></div>

        <div class="check-ring">
          <svg viewBox="0 0 100 100" width="104" height="104" aria-hidden="true">
            <circle cx="50" cy="50" r="42" fill="none" stroke="var(--rule)" stroke-width="6" />
            <circle cx="50" cy="50" r="42" fill="none" stroke="var(--seal)" stroke-width="6"
                    stroke-linecap="butt" :stroke-dasharray="2 * Math.PI * 42"
                    :stroke-dashoffset="ringOffset" transform="rotate(-90 50 50)" />
          </svg>
          <div class="ring-txt"><b>{{ pct }}%</b><span>{{ doneCount }} / {{ CHECKS.length }} 项就绪</span></div>
        </div>
        <p class="u-hint" style="text-align:center;margin-bottom:14px">
          {{ ready ? '成片与封面已就绪，可生成发布包' : '完成左侧全部环节后即可生成发布包' }}
        </p>

        <div class="check-list">
          <div v-for="c in checks" :key="c.label" class="check-item" :class="c.state">
            <span class="ci-mark">{{ c.state === 'ok' ? '✓' : (c.state === 'bad' ? '!' : (c.state === 'run' ? '·' : '○')) }}</span>
            <span class="ci-label">{{ c.label }}</span>
            <span class="ci-state">{{ c.state === 'ok' ? '已完成' : (c.state === 'bad' ? '需检查' : (c.state === 'run' ? '进行中' : '待处理')) }}</span>
            <button class="ci-go" @click="goStep(c.step)">跳转</button>
          </div>
        </div>
      </section>

      <section class="card u-card">
        <div class="u-h"><span class="bar" /><h2>选择同步平台</h2></div>
        <p class="u-hint">可多选。{{ PUBLISH_RULES }}</p>
        <div class="u-row4">
          <div v-for="p in f.platforms" :key="p.id" class="u-thumb" :class="{ on: p.on }" @click="toggle(p)" style="text-align:center;padding:12px">
            <div class="ph" style="height:auto;font-size:20px">▶</div>
            <div class="cap" style="font-size:12px">{{ p.name }}</div>
            <div class="u-mini">{{ p.open ? (p.state === '发布中…' ? '发布中…' : (p.on ? '已选择' : '未选择')) : '暂未开放' }}</div>
          </div>
        </div>
        <div class="u-btns" style="margin-top:16px">
          <button class="btn primary" :disabled="f.busy" @click="f.publish()">直接发布</button>
          <span class="u-mini" v-if="f.busy">{{ PUBLISH_LOADING }}</span>
          <span class="u-mini" v-else>默认生成本地发布包，不自动上传 · {{ PUBLISH_BG }}</span>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.check-ring{position:relative;width:104px;height:104px;margin:6px auto 10px}
.check-ring svg{display:block}
.ring-txt{position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:1px}
.ring-txt b{font-family:var(--num);font-size:23px;font-weight:600;color:var(--tx);line-height:1}
.ring-txt span{font-size:10.5px;color:var(--ink3)}
.check-list{border-top:1px solid var(--rule)}
.check-item{display:flex;align-items:center;gap:10px;padding:10px 2px;border-bottom:1px solid var(--rule);font-size:12.5px}
.check-item:last-child{border-bottom:0}
.ci-mark{width:18px;height:18px;flex:none;border-radius:50%;border:1px solid var(--rule2);display:flex;align-items:center;justify-content:center;font-size:11px;color:var(--ink3)}
.check-item.ok .ci-mark{background:var(--st-ok-bg);border-color:var(--st-ok-ln);color:var(--ok)}
.check-item.run .ci-mark{background:var(--st-run-bg);border-color:var(--st-run-ln);color:var(--seal)}
.check-item.bad .ci-mark{background:var(--st-bad-bg);border-color:var(--st-bad-ln);color:var(--bad)}
.ci-label{flex:1;min-width:0;color:var(--tx2)}
.check-item.ok .ci-label{color:var(--tx)}
.ci-state{font-size:11px;color:var(--ink3)}
.check-item.ok .ci-state{color:var(--ok)}
.check-item.run .ci-state{color:var(--seal)}
.check-item.bad .ci-state{color:var(--bad)}
.ci-go{font-size:11.5px;color:var(--seal);border-bottom:1px solid transparent;padding:0}
.ci-go:hover{border-bottom-color:var(--seal)}
</style>
