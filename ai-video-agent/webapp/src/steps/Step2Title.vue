<script setup lang="ts">
/** ② 命题 · 生成发布标题话题、标题类型、话题增删、配置校验 */
import { TITLE_KINDS, useFlow } from '../stores/flow';

const f = useFlow();
const PRESET_TOPICS = ['本地生活', '实体店获客', '老板娘日常', '小吃创业', '短视频运营',
                       'AI 获客', '同城流量', '门店经营', '个人 IP', '干货分享'];
function addTitle() { f.titles.push(`新标题 ${f.titles.length + 1}`); void f.save({ titles_json: JSON.stringify(f.titles) }); }
function removeTitle(i: number) { f.titles.splice(i, 1); void f.save({ titles_json: JSON.stringify(f.titles) }); }
function addPreset(t: string) {
  if (f.topics.includes(t) || f.topics.length >= 10) return;
  f.topics.push(t); void f.save({ topics_json: JSON.stringify(f.topics) });
}
function removeTopic(i: number) { f.topics.splice(i, 1); void f.save({ topics_json: JSON.stringify(f.topics) }); }
async function gen() {
  await f.genTitles();
  f.cover.title1 = f.titles[0] || '';
  f.clip.title1 = f.titles[0] || '';
  f.persist();
}
</script>

<template>
  <div class="u-grid2">
    <div class="u-col">
      <section class="card u-card">
        <div class="u-h"><span class="bar" /><h2>发布标题</h2>
          <span class="state" :class="f.titles.length ? 'ok' : ''">{{ f.titles.length ? `${f.titles.length} 条` : '待生成' }}</span></div>
        <div class="u-btns" style="margin-bottom:12px">
          <button class="btn primary" :disabled="f.busy" @click="gen">生成发布标题话题</button>
          <select v-model="f.titleKind" class="u-inp" style="width:130px;flex:none" @change="f.persist()">
            <option v-for="k in TITLE_KINDS" :key="k">{{ k }}</option>
          </select>
          <button class="btn sm" @click="addTitle">添加一条</button>
        </div>
        <div v-for="(t, i) in f.titles" :key="i" class="u-row tight" style="margin-bottom:8px">
          <span class="u-mini" style="width:18px;flex:none">{{ i + 1 }}</span>
          <input v-model="f.titles[i]" class="u-inp" type="text" style="flex:1" placeholder="输入或自动生成发布标题" />
          <button class="btn sm" @click="f.copy(f.titles[i])">复制</button>
          <button class="btn ghost sm" @click="removeTitle(i)">删除</button>
        </div>
        <div v-if="!f.titles.length" class="u-empty">暂无标题</div>
      </section>
    </div>

    <div class="u-col">
      <section class="card u-card">
        <div class="u-h"><span class="bar" /><h2>话题（最多 10 个）</h2>
          <span class="state">{{ f.topics.length }} / 10</span></div>
        <div class="u-sec">已选话题</div>
        <div class="u-chips" style="margin-bottom:12px;min-height:28px">
          <span v-for="(t, i) in f.topics" :key="t" class="u-chip solid" @click="removeTopic(i)">#{{ t }} ✕</span>
          <span v-if="!f.topics.length" class="u-mini">暂无话题</span>
        </div>
        <div class="u-sec">推荐话题</div>
        <div class="u-chips" style="margin-bottom:12px">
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
