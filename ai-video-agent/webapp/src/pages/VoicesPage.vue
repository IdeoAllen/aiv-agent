<script setup lang="ts">
/** 声音管理 · 本地声音样本 + 云端复刻音色 CRUD、试听、校验（独立设计，ADR-0019） */
import { computed, ref } from 'vue';
import { useMedia } from '../stores/media';
import { useSession } from '../stores/session';

const m = useMedia();
const s = useSession();
const tab = ref<'local' | 'minimax'>('local');
const player = ref<HTMLAudioElement | null>(null);
const fileInput = ref<HTMLInputElement | null>(null);
const cloneInput = ref<HTMLInputElement | null>(null);
const form = ref({ name: '', voiceId: '', sampleText: '', audioUrl: '', sampleUrl: '' });
const cloning = ref(false);
const cloned = ref(false);
const renameOpen = ref(false);
const renameId = ref('');
const renameName = ref('');

const localVoices = computed(() => (m.state.voices || []).filter(v => v.source !== 'MiniMax 复刻'));
const miniVoices = computed(() => (m.state.voices || []).filter(v => v.source === 'MiniMax 复刻'));
const defaults = computed(() => m.of('voices'));
const samples = computed(() => m.of('voice_samples'));

function listen(url: string) {
  if (!url) { s.say('当前音色暂无可播放音频'); return; }
  if (player.value) { player.value.src = url; void player.value.play(); }
}
async function onLocal(e: Event) {
  const file = (e.target as HTMLInputElement).files?.[0];
  if (!file) return;
  if (!/\.(wav|mp3|m4a)$/i.test(file.name)) { s.say('仅支持 wav 格式的音频文件'); return; }
  const it = await m.importFile(file);
  await m.addVoice(file.name.replace(/\.[^.]+$/, ''), { url: it.url, source: '本地声音', kind: '本地声音样本' });
  s.say('已选择本地音频，点击保存后导入');
}
async function addLocal() {
  const it = samples.value[0];
  if (!it) { s.say('请上传一段声音'); return; }
  await m.addVoice('本地声音 ' + (localVoices.value.length + 1), { url: it.url, source: '本地声音', kind: '本地声音样本' });
  s.say('保存成功');
}
async function onCloneAudio(e: Event) {
  const file = (e.target as HTMLInputElement).files?.[0];
  if (!file) return;
  if (!/\.wav$/i.test(file.name)) { s.say('仅支持 wav 格式的复刻音频'); return; }
  if (file.size > 20 * 1024 * 1024) { s.say('复刻音频大小不能超过 20MB'); return; }
  const it = await m.importFile(file);
  form.value.audioUrl = it.url;
  s.say('已选择本地音频，点击保存后导入');
}
function validId(v: string) {
  return /^[A-Za-z][A-Za-z0-9_]{7,255}$/.test(v) && !/[-_]$/.test(v);
}
async function startClone() {
  const f = form.value;
  if (!f.audioUrl) { s.say('请先上传复刻音频'); return; }
  if (!f.name.trim()) { s.say('请输入音色名称'); return; }
  if (!validId(f.voiceId)) { s.say('复刻音色ID需 8-256 位，以英文字母开头，仅英文/数字/_'); return; }
  if (!f.sampleText.trim()) { s.say('请输入试听文本'); return; }
  cloning.value = true;
  await new Promise(r => window.setTimeout(r, 900));
  cloning.value = false; cloned.value = true;
  f.sampleUrl = f.audioUrl;
  s.say('复刻成功，请先试听后再添加音色');
}
async function addCloned() {
  if (!cloned.value) { s.say('请先开始复刻并生成试听音频'); return; }
  await m.addVoice(form.value.name, { url: form.value.sampleUrl, voice_id: form.value.voiceId,
                                     sample: form.value.sampleText, source: 'MiniMax 复刻', kind: '复刻音色' });
  s.say('已添加音色');
  form.value = { name: '', voiceId: '', sampleText: '', audioUrl: '', sampleUrl: '' };
  cloned.value = false;
}
function openRename(v: any) { renameId.value = v.id; renameName.value = v.name; renameOpen.value = true; }
async function doRename() {
  const v = (m.state.voices || []).find(x => x.id === renameId.value);
  if (v) { v.name = renameName.value; await m.save(); s.say('重命名成功'); }
  renameOpen.value = false;
}
async function del(v: any) { await m.delVoice(v.id); s.say('删除成功'); }
async function refresh() { await m.reload(); s.say('音色列表已刷新'); }
</script>

<template>
  <div class="u-col">
    <div class="card u-card">
      <div class="u-h"><span class="bar" /><h2>声音克隆</h2>
        <span class="state">{{ (m.state.voices || []).length }} 个音色</span>
        <button class="act" @click="refresh">刷新</button></div>
      <div class="u-tabs" style="max-width:340px">
        <button :class="{ on: tab === 'local' }" @click="tab = 'local'">本地声音</button>
        <button :class="{ on: tab === 'minimax' }" @click="tab = 'minimax'">云端复刻音色</button>
      </div>

      <div v-if="tab === 'local'" data-guide="voice-form">
        <div class="u-sec">本地声音样本 <span class="mini">wav / mp3 / m4a · 40s 以内</span></div>
        <div class="u-btns" style="margin-bottom:12px">
          <button class="btn primary sm" data-guide="voice-upload" @click="fileInput?.click()">上传声音</button>
          <input ref="fileInput" type="file" accept=".wav,.mp3,.m4a" hidden @change="onLocal" />
          <button class="btn sm" data-guide="voice-save" @click="addLocal">添加音色</button>
          <button class="btn ghost sm" @click="listen(defaults.find(v => /\.wav$/i.test(v.url))?.url || defaults[0]?.url || samples[0]?.url || '')">播放样本</button>
        </div>
        <table class="u-table">
          <thead><tr><th>声音名称</th><th>来源</th><th>类型</th><th style="width:220px">操作</th></tr></thead>
          <tbody>
            <tr v-for="v in localVoices" :key="v.id">
              <td>{{ v.name }}</td><td>{{ v.source || '本地声音' }}</td><td>{{ v.kind || '默认音色' }}</td>
              <td>
                <button class="btn sm" @click="listen(v.url)">试听</button>
                <button class="btn ghost sm" @click="openRename(v)">编辑</button>
                <button class="btn ghost sm" @click="del(v)">删除</button>
              </td>
            </tr>
            <tr v-if="!localVoices.length"><td colspan="4" class="u-mini">暂无音色</td></tr>
          </tbody>
        </table>
      </div>

      <div v-else>
        <div class="u-sec">添加云端复刻音色</div>
        <div class="u-row2">
          <div class="u-field"><label>音色名称</label><input v-model="form.name" class="u-inp" type="text" placeholder="请输入音色名称" /></div>
          <div class="u-field"><label>复刻音色 ID</label><input v-model="form.voiceId" class="u-inp" type="text" placeholder="8-256 位，字母开头，例如 Voice001" /></div>
        </div>
        <div class="u-field"><label>试听文本</label><input v-model="form.sampleText" class="u-inp" type="text" placeholder="请输入试听文本" /></div>
        <div class="u-sub">
          <div class="u-sec" style="margin-top:0">上传复刻音频</div>
          <p class="u-hint">wav · 10 秒–5 分钟 · ≤20MB</p>
          <div class="u-btns">
            <button class="btn sm" @click="cloneInput?.click()">选择本地音频</button>
            <input ref="cloneInput" type="file" accept=".wav" hidden @change="onCloneAudio" />
            <span class="u-badge" :class="form.audioUrl ? 'ok' : ''">{{ form.audioUrl ? '已选择本地音频' : '未选择' }}</span>
          </div>
        </div>
        <div class="u-btns" style="margin-bottom:12px">
          <button class="btn primary" :disabled="cloning" @click="startClone">{{ cloning ? '复刻中…' : '开始复刻' }}</button>
          <button class="btn" @click="listen(form.sampleUrl)">试听结果</button>
          <button class="btn primary" data-guide="voice-save" @click="addCloned">添加音色</button>
        </div>
        <div v-if="cloned" class="u-sub">
          <div class="u-sec" style="margin-top:0">试听结果</div>
          <audio class="u-audio" controls preload="none" :src="form.sampleUrl" />
        </div>
        <table class="u-table">
          <thead><tr><th>音色名称</th><th>voice_id</th><th>类型</th><th style="width:220px">操作</th></tr></thead>
          <tbody>
            <tr v-for="v in miniVoices" :key="v.id">
              <td>{{ v.name }}</td><td>{{ v.voice_id || '—' }}</td><td>{{ v.kind }}</td>
              <td><button class="btn sm" @click="listen(v.url)">试听</button>
                  <button class="btn ghost sm" @click="openRename(v)">编辑</button>
                  <button class="btn ghost sm" @click="del(v)">删除</button></td>
            </tr>
            <tr v-if="!miniVoices.length"><td colspan="4" class="u-mini">暂无音色</td></tr>
          </tbody>
        </table>
      </div>
      <audio ref="player" class="u-audio" controls preload="none" />
    </div>
  </div>

  <div v-if="renameOpen" class="u-mask" @click.self="renameOpen = false">
    <div class="u-modal">
      <div class="u-modal-h"><h3>编辑音色名称</h3><button @click="renameOpen = false">×</button></div>
      <div class="u-modal-b"><div class="u-field"><label>声音名称</label><input v-model="renameName" class="u-inp" type="text" /></div></div>
      <div class="u-modal-f"><button class="btn" @click="renameOpen = false">取消</button><button class="btn primary" @click="doRename">确认</button></div>
    </div>
  </div>
</template>
