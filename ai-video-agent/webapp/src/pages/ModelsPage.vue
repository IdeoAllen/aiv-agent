<script setup lang="ts">
/** 服务与模型配置 · 双列条目：每卡标题 + 一行说明 + 控件 + 状态，自动保存 */
import { ref } from 'vue';
import { useMedia } from '../stores/media';
import { useSession } from '../stores/session';

const m = useMedia();
const s = useSession();
const c = m.state.config;
const saving = ref(false);

async function save() {
  saving.value = true;
  try { await m.save(); s.say('配置已自动保存'); }
  finally { window.setTimeout(() => { saving.value = false; }, 400); }
}
async function toggleVideo(kind: 'free' | 'trained') {
  if (kind === 'free') {
    c.video_started = !c.video_started;
    if (c.video_started) c.video_trained_started = false;
    c.video_service = '免训练数字人视频服务';
  } else {
    c.video_trained_started = !c.video_trained_started;
    if (c.video_trained_started) c.video_started = false;
    c.video_service = '训练数字人视频服务';
  }
  await save();
}
</script>

<template>
  <div class="u-col">
    <div class="u-h pg-head"><span class="bar" /><h2>服务与模型配置</h2>
      <span class="state" :class="saving ? 'run' : 'ok'">{{ saving ? '保存中…' : '配置会自动保存' }}</span></div>

    <div class="cfg-grid">
      <section class="card u-card">
        <h3>文案生成与改写</h3>
        <p class="u-hint">选择文案提取与改写所用的云服务。</p>
        <div class="u-kv"><label>云服务选择</label><select v-model="c.copy_service" class="u-inp" @change="save"><option>系统自带</option><option>阿里云</option><option>ElevenLabs</option></select></div>
        <div class="u-row2">
          <div class="u-kv"><label>ElevenLabs Key</label><input v-model="c.elevenlabs_key" class="u-inp" type="text" @change="save" /></div>
          <div class="u-kv"><label>APP_ID</label><input v-model="c.aliyun_app_id" class="u-inp" type="text" @change="save" /></div>
        </div>
        <div class="u-row2">
          <div class="u-kv"><label>APP_KEY</label><input v-model="c.aliyun_app_key" class="u-inp" type="text" @change="save" /></div>
          <div class="u-kv"><label>业务空间 ID</label><input v-model="c.aliyun_workspace" class="u-inp" type="text" @change="save" /></div>
        </div>
        <div class="u-kv"><label>API Host</label><input v-model="c.aliyun_host" class="u-inp" type="text" @change="save" /></div>
      </section>

      <section class="card u-card">
        <h3>标题话题生成</h3>
        <p class="u-hint">配置标题、话题生成的服务来源。</p>
        <div class="u-kv"><label>服务来源</label><select v-model="c.title_service" class="u-inp" @change="save"><option>系统自带</option><option>阿里云</option></select></div>
      </section>

      <section class="card u-card">
        <h3>音频服务配置</h3>
        <p class="u-hint">选择声音模型并管理本地音频服务。</p>
        <div class="u-kv"><label>声音模型</label><select v-model="c.audio_model" class="u-inp" @change="save"><option>MiniMax</option><option>本地声音算法 V1</option><option>本地声音算法 V2</option></select></div>
        <div class="u-kv"><label>MiniMax API_KEY</label><input v-model="c.minimax_key" class="u-inp" type="text" @change="save" /></div>
        <div class="u-kv"><label>本地算法</label><select v-model="c.local_algo" class="u-inp" @change="save"><option>本地声音算法 V1</option><option>本地声音算法 V2</option></select></div>
        <div class="u-kv svc">
          <label>本地 TTS 服务</label>
          <span class="u-badge" :class="c.tts_started ? 'ok' : 'warn'">{{ c.tts_started ? '已启动' : '未启动' }}</span>
          <button class="btn sm" @click="c.tts_started = !c.tts_started; save()">{{ c.tts_started ? '关闭' : '启动' }}</button>
        </div>
      </section>

      <section class="card u-card">
        <h3>视频服务配置</h3>
        <p class="u-hint">免训练与训练服务互斥启动。</p>
        <div class="u-kv svc">
          <label>免训练数字人</label>
          <span class="u-badge" :class="c.video_started ? 'ok' : ''">{{ c.video_started ? '已启动' : '未启动' }}</span>
          <button class="btn sm" @click="toggleVideo('free')">{{ c.video_started ? '关闭' : '启动' }}</button>
        </div>
        <div class="u-kv svc">
          <label>训练数字人</label>
          <span class="u-badge" :class="c.video_trained_started ? 'ok' : ''">{{ c.video_trained_started ? '已启动' : '未启动' }}</span>
          <button class="btn sm" @click="toggleVideo('trained')">{{ c.video_trained_started ? '关闭' : '启动' }}</button>
        </div>
      </section>

      <section class="card u-card">
        <h3>数字人视频服务</h3>
        <p class="u-hint">根据显存大小调整批处理数。</p>
        <div class="u-kv"><label>批处理数</label><input v-model.number="c.gpu_batch" class="u-inp" type="number" min="1" max="16" @change="save" /></div>
        <div class="u-kv"><label class="u-check"><input v-model="c.quality_repair" type="checkbox" @change="save" />启用画质修复</label></div>
      </section>

      <section class="card u-card">
        <h3>视频剪辑配置</h3>
        <p class="u-hint">选择 CPU 普通剪辑或 GPU 快速剪辑。</p>
        <div class="u-kv"><label>剪辑方式</label><select v-model="c.clip_mode" class="u-inp" @change="save"><option>普通剪辑</option><option>快速剪辑</option></select></div>
        <div class="u-kv"><label>视频质量</label><select v-model="c.clip_quality" class="u-inp" @change="save"><option>低档</option><option>中档</option><option>高档</option></select></div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.pg-head h2{font-size:19px}
.cfg-grid{display:grid;grid-template-columns:1fr 1fr;gap:var(--gap);align-items:start}
.cfg-grid .u-card h3{font-size:14px;font-weight:500;margin:0 0 4px}
.cfg-grid .u-card .u-hint{margin:0 0 14px}
.cfg-grid .u-kv{margin-bottom:10px}
.cfg-grid .u-kv.svc{display:flex;flex-direction:row;align-items:center;gap:10px;flex-wrap:wrap}
.cfg-grid .u-kv.svc>label:first-child{min-width:100px}
@media (max-width:1000px){.cfg-grid{grid-template-columns:1fr}}
</style>
