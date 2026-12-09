<script setup lang="ts">
import { onMounted, ref } from 'vue';
import { get, post } from '../api/http';
import { STAGE_ZH } from '../stores/jobs';
import { humanizeError } from '../api/errors';

const jobs = ref<any[]>([]);
const detail = ref<any>(null);
const filter = ref('all');

const ZH_STATE: Record<string, string> = {
  succeeded: '已完成', failed: '失败', generating: '生成中', queued: '排队中',
  cached: '缓存命中', cancelled: '已中断', blocked_config: '去配置',
};

async function load() {
  jobs.value = (await get('/api/jobs')).items ?? [];
}

async function open(id: string) {
  detail.value = await get(`/api/jobs/${id}`);
}

async function retry(id: string) {
  await post(`/api/jobs/${id}/retry`);
  await load();
}

const shown = () => jobs.value.filter((j) =>
  filter.value === 'all' || j.state === filter.value);

onMounted(load);
</script>

<template>
  <div class="page">
    <div class="row" style="margin-bottom:14px">
      <h2 style="font-size:14px;margin:0">运行记录</h2>
      <span class="spacer" />
      <div class="seg">
        <button :class="{ on: filter === 'all' }" @click="filter = 'all'">全部</button>
        <button :class="{ on: filter === 'succeeded' }" @click="filter = 'succeeded'">已完成</button>
        <button :class="{ on: filter === 'failed' }" @click="filter = 'failed'">失败</button>
        <button :class="{ on: filter === 'cached' }" @click="filter = 'cached'">缓存</button>
      </div>
    </div>

    <table class="list">
      <thead><tr><th>时间</th><th>项目</th><th>阶段</th><th>状态</th><th>来源</th><th>耗时</th><th></th></tr></thead>
      <tbody>
        <tr v-for="j in shown()" :key="j.id">
          <td class="muted" data-label="时间">{{ (j.created_at || '').slice(5, 19) }}</td>
          <td data-label="项目">{{ j.project_id?.slice(0, 8) }}</td>
          <td data-label="阶段">{{ STAGE_ZH[j.stage] ?? j.stage }}</td>
          <td>
            <span :style="{ color: j.state === 'succeeded' ? 'var(--ok)' : j.state === 'failed' ? 'var(--bad)' : j.state === 'cached' ? 'var(--warn)' : 'var(--tx2)' }">
              {{ ZH_STATE[j.state] ?? j.state }}
            </span>
          </td>
          <td class="muted" data-label="来源">{{ j.profile_source }}{{ j.provider ? ` / ${j.provider}` : '' }}</td>
          <td class="muted" data-label="耗时">{{ j.elapsed_ms ? (j.elapsed_ms / 1000).toFixed(1) + 's' : '—' }}</td>
          <td class="row">
            <button class="btn ghost sm" @click="open(j.id)">详情</button>
            <button v-if="j.state === 'failed'" class="btn sm" @click="retry(j.id)">重试</button>
          </td>
        </tr>
        <tr v-if="!shown().length"><td colspan="7" class="muted">暂无记录。</td></tr>
      </tbody>
    </table>

    <div v-if="detail" class="card" style="margin-top:14px">
      <div class="row"><h3 style="margin:0">任务详情 {{ detail.job.id.slice(0, 8) }}</h3><span class="spacer" />
        <button class="btn ghost sm" @click="detail = null">关闭</button></div>
      <table class="list" style="margin-top:10px">
        <thead><tr><th>阶段</th><th>状态</th><th>缓存</th><th>错误</th></tr></thead>
        <tbody>
          <tr v-for="st in detail.stages" :key="st.id">
            <td data-label="阶段">{{ STAGE_ZH[st.stage] }}</td>
            <td data-label="状态">{{ ZH_STATE[st.state] ?? st.state }}</td>
            <td data-label="缓存">{{ st.cache_hit ? '命中' : '' }}</td>
            <td class="muted" data-label="错误">{{ humanizeError(st.error_message) || '—' }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>
</template>

<style scoped>
.page h2{font-size:14px}
</style>
