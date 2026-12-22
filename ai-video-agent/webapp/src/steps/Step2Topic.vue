<script setup lang="ts">
/** ② 标题话题 · ADR-0062 按产品定义独立成章。
 *  4.0 把「生成标题话题」并入文案仿写（copywriting.description），本章只做拆分不改能力：
 *  数据源仍是 title stage 真实产出 titles + topics，由 scheduler 回填
 *  projects.titles_json / topics_json；本页只做生成与人工微调，不新增字段与接口。 */
import { computed } from 'vue';
import { useFlow } from '../stores/flow';
import { useJobs } from '../stores/jobs';
import { useMedia } from '../stores/media';

const f = useFlow();
const jobs = useJobs();
const m = useMedia();
/** ADR-0093：标题档位由封面模板插件契约下发，增删模板自动适配。 */
const titleKinds = computed(() => m.titleKinds);

const PRESET_TOPICS = ['本地生活', '实体店获客', '老板娘日常', '小吃创业', '短视频运营',
                       'AI 获客', '同城流量', '门店经营', '个人 IP', '干货分享'];

const titleState = computed(() => {
  const st = jobs.stateOf('title');
  if (st === 'generating' || st === 'queued') return { text: '生成中', cls: 'run' };
  if (st === 'failed') return { text: '需重试', cls: 'bad' };
  if (st === 'succeeded' || f.titles.length) return { text: '已生成', cls: 'ok' };
  return { text: '待生成', cls: '' };
});

function saveTitles() { void f.save({ titles_json: JSON.stringify(f.titles) }); }
function addTitle() { f.titles.push(`新标题 ${f.titles.length + 1}`); saveTitles(); }
function removeTitle(i: number) { f.titles.splice(i, 1); saveTitles(); }
function addPreset(t: string) {
  if (f.topics.includes(t) || f.topics.length >= 10) return;
  f.topics.push(t); void f.save({ topics_json: JSON.stringify(f.topics) });
}
function removeTopic(i: number) { f.topics.splice(i, 1); void f.save({ topics_json: JSON.stringify(f.topics) }); }

/** 生成标题和话题：真跑 title stage，标题第一行顺带填入视频顶部标题与封面文字，
 *  只在用户没手写过时填，不覆盖已编辑内容。
 *  ADR-0101：kindChange=true 表示由下拉框切档位触发，提示带上当前档位。 */
async function gen(kindChange = false) {
  await f.genTitles();
  await f.load(f.pid);
  if (f.titles[0]) {
    if (!String(f.clip.title1 || '').trim()) f.clip.title1 = f.titles[0];
    if (!String(f.cover.title1 || '').trim()) f.cover.title1 = f.titles[0];
    if (f.titles[1] && !String(f.cover.title2 || '').trim()) f.cover.title2 = f.titles[1];
    f.persist();
  }
  const ok = f.titles.length > 0;
  f.say(ok
    ? (kindChange ? `已按「${f.titleKind}」重新生成 ${f.titles.length} 条标题、${f.topics.length} 个话题`
                  : `已生成 ${f.titles.length} 条标题、${f.topics.length} 个话题`)
    : '标题生成未返回结果，请确认第①章已完成改写',
    ok ? '' : 'error');
}

/** ADR-0101：下拉框选哪个就配置哪个 —— 选完立即按新档位真重跑 title stage，
 *  不用再手点「生成标题和话题」。连续快切时会在上一轮结束后补跑最后一次，
 *  保证最终界面档位、库内配置与标题字数三者一致。 */
let kindBusy = false;
async function onKindChange() {
  f.persist();
  if (kindBusy) return;
  kindBusy = true;
  try {
    let last = '';
    while (last !== f.titleKind) {
      last = f.titleKind;
      f.say(`正在按「${last}」重新生成标题…`);
      await gen(true);
    }
  } finally { kindBusy = false; }
}
</script>

<template>
  <div class="u-grid2">
    <div class="u-col">
      <section class="card u-card">
        <div class="u-h"><span class="bar" /><h2>发布标题</h2>
          <span class="state" :class="titleState.cls">{{ titleState.text }}</span></div>

        <div class="u-btns" style="margin-bottom:12px">
          <button class="btn primary" @click="gen()">生成标题和话题</button>
          <select v-model="f.titleKind" class="u-inp" style="width:130px;flex:none" @change="onKindChange">
            <option v-for="k in titleKinds" :key="k">{{ k }}</option>
          </select>
          <button class="btn sm" @click="addTitle">添加一条</button>
        </div>
        <div v-for="(t, i) in f.titles" :key="i" class="u-row tight" style="margin-bottom:8px">
          <span class="u-mini" style="width:18px;flex:none">{{ i + 1 }}</span>
          <input v-model="f.titles[i]" class="u-inp" type="text" style="flex:1" placeholder="输入或自动生成" @change="saveTitles" />
          <button class="ico-btn" title="复制" @click="f.copy(f.titles[i])">⧉</button>
          <button class="ico-btn" title="删除" @click="removeTitle(i)">×</button>
        </div>
        <div v-if="!f.titles.length" class="u-empty">暂无标题</div>
      </section>
    </div>

    <div class="u-col">
      <section class="card u-card">
        <div class="u-h"><span class="bar" /><h2>话题（最多 10 个）</h2>
          <span class="state" :class="f.topics.length ? 'ok' : ''">{{ f.topics.length }} 个</span></div>

        <div class="u-chips" style="margin-bottom:10px;min-height:28px">
          <span v-for="(t, i) in f.topics" :key="t" class="u-chip solid" @click="removeTopic(i)">#{{ t }} ✕</span>
          <span v-if="!f.topics.length" class="u-mini">暂无话题</span>
        </div>
        <div class="u-chips" style="margin-bottom:10px">
          <span v-for="t in PRESET_TOPICS" :key="t" class="u-chip" @click="addPreset(t)">#{{ t }} ＋</span>
        </div>
        <div class="u-row">
          <input v-model="f.newTopic" class="u-inp" type="text" style="flex:1" placeholder="选择或输入话题" @keyup.enter="f.addTopic()" />
          <button class="btn sm" @click="f.addTopic()">添加</button>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
/* 每行标题只留两个小图标：复制 / 删除（常态淡显，悬停加深） */
.ico-btn{
  width:26px;height:26px;flex:none;border-radius:2px;font-size:13px;line-height:1;
  color:var(--ink3);border:1px solid transparent;background:transparent;cursor:pointer;
  transition:color .16s ease,background .16s ease;
}
.ico-btn:hover{color:var(--tx);background:rgba(255,255,255,.08)}
</style>
