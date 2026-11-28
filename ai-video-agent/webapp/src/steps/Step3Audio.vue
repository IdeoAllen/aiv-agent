<script setup lang="ts">
/** ③ 成声（一次一事 · 渐进披露）
 *  常驻只留关键动作；声音参数收进「高级参数」弹层；服务配置统一去 /models。 */
import { computed, onMounted, onUnmounted, ref } from 'vue';
import { useRouter } from 'vue-router';
import { EMOTIONS, useFlow } from '../stores/flow';
import { useMedia } from '../stores/media';
import MediaPlayer from '../components/MediaPlayer.vue';
import {
  getAlgorithmStatus, getAudioProgress, getVideoProgress,
  WORD_RUNNING, WORD_PROGRESS,
  SVC_AUDIO, SVC_VIDEO, SVC_STARTED, SVC_STOPPED, SVC_STARTING,
} from '../api/m40';

const f = useFlow();

/** 4.0 home_service 页服务状态 + audio 页真实进度（ADR-0033）。 */
const svcAudio = ref(SVC_STOPPED);
const svcVideo = ref(SVC_STOPPED);
const genPct = ref(0);
let pollTimer = 0;

function svcWord(v: string): string {
  if (v === 'open') return SVC_STARTED;
  if (v === 'opening' || v === 'loading') return SVC_STARTING;
  return SVC_STOPPED;
}
onMounted(() => {
  void getAlgorithmStatus().then(s => {
    svcAudio.value = svcWord(String(s.v2_voice_status || ''));
    svcVideo.value = svcWord(String(s.video_sync_status || ''));
  }).catch(() => { /* 状态不可达时保持「未启动」，不伪装成功 */ });
  pollTimer = window.setInterval(() => {
    if (!f.busy) return;
    void Promise.all([getAudioProgress(), getVideoProgress()]).then(([a, v]) => {
      const active = a.status === 'generating' ? a : (v.status === 'generating' ? v : null);
      if (active) genPct.value = Math.min(100, Number(active.data || 0));
    }).catch(() => { /* 进度查询失败保持上次值 */ });
  }, 800);
});
onUnmounted(() => window.clearInterval(pollTimer));
const m = useMedia();
const router = useRouter();
const player = ref<HTMLAudioElement | null>(null);
const fileInput = ref<HTMLInputElement | null>(null);
const videoInput = ref<HTMLInputElement | null>(null);

const voices = computed(() => m.state.voices || []);
const selectedVoice = computed(() => voices.value.find(v => v.id === f.voiceId) || voices.value[0]);
const avatars = computed(() => (m.state.avatars || []).filter(a =>
  !f.avatarQuery || a.name.includes(f.avatarQuery)));
const PAGE = 4;
const paged = computed(() => avatars.value.slice(f.avatarPage * PAGE, f.avatarPage * PAGE + PAGE));
const maxPage = computed(() => Math.max(0, Math.ceil(avatars.value.length / PAGE) - 1));
const selectedAvatar = computed(() => (m.state.avatars || []).find(a => a.id === f.avatarId));

function listen(url: string) {
  if (!url) { f.say('当前音色暂无可播放音频'); return; }
  if (player.value) { player.value.src = url; void player.value.play(); }
}
function refreshVoices() { void m.reload().then(() => f.say('音色列表已刷新')); }
function refreshAvatars() { void m.reload().then(() => f.say('形象列表已刷新')); }
async function onAudioFile(e: Event) {
  const file = (e.target as HTMLInputElement).files?.[0];
  if (!file) return;
  if (!/\.(wav|mp3|m4a)$/i.test(file.name)) { f.say('仅支持 wav / mp3 / m4a 格式的音频文件'); return; }
  const it = await m.importFile(file);
  f.audioUrl = it.url; f.say('音频已选择');
}
async function onVideoFile(e: Event) {
  const file = (e.target as HTMLInputElement).files?.[0];
  if (!file) return;
  if (!/\.(mp4|mov|mkv)$/i.test(file.name)) { f.say('只能上传视频文件（mp4 / mov / mkv）'); return; }
  const it = await m.importFile(file);
  f.clip.videoUrl = it.url; f.say('视频已选择');
}
function downloadAudio() {
  if (!f.audioUrl) { f.say('没有可下载的音频文件'); return; }
  const a = document.createElement('a'); a.href = f.audioUrl; a.download = '口播音频.wav'; a.click();
  f.say('音频文件下载开始');
}
function toggleVideoService() {
  const c = m.state.config;
  c.video_service = c.video_service === '免训练数字人视频服务' ? '训练数字人视频服务' : '免训练数字人视频服务';
  void m.save(); f.say(`已切换为 ${c.video_service}`);
}
</script>

<template>
  <div class="u-grid2">
    <div class="u-col">
      <section class="card u-card">
        <div class="u-h"><span class="bar" /><h2>音频生成</h2>
          <span class="state" :class="f.audioUrl ? 'ok' : (f.busy ? 'run' : '')">{{ f.busy ? '音频生成中' : (f.audioUrl ? '已生成口播音频' : '待生成') }}</span></div>
        <div class="u-mini" style="margin-bottom:8px">{{ SVC_AUDIO }} {{ svcAudio }} · {{ SVC_VIDEO }} {{ svcVideo }}</div>
        <div class="u-progress" v-if="f.busy && genPct > 0"><i :style="{ width: genPct + '%' }" /></div>
        <div v-if="f.busy && genPct > 0" class="u-meta"><span>{{ WORD_RUNNING }} · {{ WORD_PROGRESS }}</span><span>{{ genPct }}%</span></div>

        <div class="u-field"><label>选择音色</label>
          <div class="u-row tight">
            <select v-model="f.voiceId" class="u-inp" style="flex:1">
              <option value="" disabled>选择音色</option>
              <option v-for="v in voices" :key="v.id" :value="v.id">{{ v.name }}（{{ v.kind || v.source }}）</option>
            </select>
            <button class="btn sm" @click="refreshVoices">刷新音色</button>
            <button class="btn sm" @click="listen(selectedVoice?.url || '')">试听</button>
            <button class="btn ghost sm" @click="router.push('/voices')">声音克隆 →</button>
          </div>
        </div>
        <audio ref="player" class="u-audio" controls preload="none" :src="f.audioUrl || selectedVoice?.url || ''" />
        <div class="u-mini" style="margin-bottom:12px">本地声音 {{ voices.filter(v => v.source === '本地声音').length }} 个 · 复刻音色 {{ voices.filter(v => v.source !== '本地声音').length }} 个</div>

        <div class="u-btns">
          <button class="btn primary" :disabled="f.busy || !f.voiceId" @click="f.genVideo('tts')">生成音频</button>
          <button class="btn" @click="downloadAudio">下载音频</button>
          <button class="btn" @click="fileInput?.click()">点击上传音频</button>
          <input ref="fileInput" type="file" accept=".wav,.mp3,.m4a" hidden @change="onAudioFile" />
          <button class="btn" @click="f.audioAdvancedOpen = true">声音参数</button>
          <button class="btn ghost sm" @click="f.cancelRun()">取消任务</button>
        </div>

        <div class="u-sec" style="margin-top:14px">字幕</div>
        <div class="u-btns">
          <button class="btn" @click="f.loadSubtitle()">生成字幕</button>
          <button class="btn" @click="f.subPickerOpen = true">编辑字幕</button>
          <label class="u-check"><input v-model="f.subtitleOn" type="checkbox" @change="f.persist()" />显示字幕</label>
          <span class="u-badge" :class="f.subtitleText ? 'ok' : ''">{{ f.subtitleText ? '已有字幕' : '暂无字幕' }}</span>
        </div>
        <div v-if="f.subtitleText" class="u-mini u-scroll" style="margin-top:8px;white-space:pre-line;max-height:80px">{{ f.subtitleText.slice(0, 300) }}</div>
      </section>
    </div>

    <div class="u-col">
      <section class="card u-card">
        <div class="u-h"><span class="bar" /><h2>数字人形象</h2>
          <button class="act" @click="router.push('/avatars')">管理 →</button></div>
        <div class="u-row tight" style="margin-bottom:12px">
          <input v-model="f.avatarQuery" class="u-inp" type="text" style="flex:1" placeholder="搜索数字人形象" />
          <button class="btn sm" @click="refreshAvatars">刷新形象</button>
        </div>
        <div class="u-thumbs c3">
          <div v-for="a in paged" :key="a.id" class="u-thumb" :class="{ on: f.avatarId === a.id }" @click="f.avatarId = a.id">
            <img v-if="a.cover" :src="a.cover" :alt="a.name" />
            <div v-else class="ph">🧑</div>
            <div class="cap">{{ a.name }}</div>
          </div>
          <div v-if="!paged.length" class="u-empty" style="grid-column:1/-1">无匹配形象</div>
        </div>
        <div class="u-pager">
          <button class="btn ghost sm" :disabled="f.avatarPage <= 0" @click="f.avatarPage--">上一页</button>
          第 {{ f.avatarPage + 1 }} / {{ maxPage + 1 }} 页
          <button class="btn ghost sm" :disabled="f.avatarPage >= maxPage" @click="f.avatarPage++">下一页</button>
        </div>

        <div class="u-row tight" style="margin:12px 0">
          <span class="u-badge ok">{{ m.state.config.video_service || '免训练数字人视频服务' }}</span>
          <button class="btn ghost sm" @click="toggleVideoService">切换服务</button>
          <button class="btn ghost sm" @click="router.push('/models')">服务配置</button>
        </div>
        <div class="u-btns">
          <button class="btn primary" :disabled="f.busy || !f.avatarId" @click="f.genVideo('avatar')">生成口播视频</button>
          <button class="btn" @click="videoInput?.click()">上传视频</button>
          <input ref="videoInput" type="file" accept=".mp4,.mov,.mkv" hidden @change="onVideoFile" />
          <button class="btn ghost sm" @click="f.clip.videoUrl = ''">清除当前视频</button>
        </div>
        <div v-if="f.clip.videoUrl" class="step-player">
          <MediaPlayer :src="f.clip.videoUrl" label="口播视频预览" />
        </div>
      </section>
    </div>
  </div>

  <!-- 声音参数（本次生成参数，服务配置不在这里重复） -->
  <div v-if="f.audioAdvancedOpen" class="u-mask" @click.self="f.audioAdvancedOpen = false">
    <div class="u-modal">
      <div class="u-modal-h"><h3>声音参数</h3><button @click="f.audioAdvancedOpen = false">×</button></div>
      <div class="u-modal-b">
        <div class="u-row2">
          <div class="u-kv"><label>大模型</label><select v-model="f.audio.model" class="u-inp" @change="f.persist()"><option>MiniMax</option><option>本地声音算法 V1</option><option>本地声音算法 V2</option></select></div>
          <div class="u-kv"><label>情感</label><select v-model="f.audio.emotion" class="u-inp" @change="f.persist()"><option v-for="e in EMOTIONS" :key="e">{{ e }}</option></select></div>
          <div class="u-kv"><label>语言</label><select v-model="f.audio.lang" class="u-inp" @change="f.persist()"><option>普通话</option><option>粤语</option><option>English</option></select></div>
          <div class="u-kv"><label>生成方式</label><select v-model="f.audio.mode" class="u-inp" @change="f.persist()"><option>自动</option><option>整段生成</option><option>逐句生成</option></select></div>
        </div>
        <div class="u-kv"><label>语速</label><input v-model.number="f.audio.speed" class="u-range" type="range" min="0.5" max="2" step="0.1" @change="f.persist()" /><span class="val">{{ f.audio.speed.toFixed(1) }}×</span></div>
        <div class="u-kv"><label>音量</label><input v-model.number="f.audio.volume" class="u-range" type="range" min="0" max="2" step="0.1" @change="f.persist()" /><span class="val">{{ f.audio.volume.toFixed(1) }}×</span></div>
        <div class="u-row2">
          <div class="u-kv"><label>句中停顿</label><input v-model.number="f.audio.pauseIn" class="u-inp" type="number" step="0.1" min="0" @change="f.persist()" /></div>
          <div class="u-kv"><label>句间停顿</label><input v-model.number="f.audio.pauseBetween" class="u-inp" type="number" step="0.1" min="0" @change="f.persist()" /></div>
        </div>
        <div style="font-size:11px;opacity:.6;line-height:1.6;margin-top:8px">
          参与出片：情感、生成方式、语速、音量、句中/句间停顿（离线 SAPI 下情感与停顿不生效，会如实标注）。
          界面保留项（暂不生效）：大模型、语言——选择已如实写入产物参数，本机 SAPI/IndexTTS2 不按该维度分派。
        </div>
      </div>
      <div class="u-modal-f"><button class="btn" @click="router.push('/models')">去服务配置</button><button class="btn primary" @click="f.audioAdvancedOpen = false; f.persist()">完成</button></div>
    </div>
  </div>

  <!-- 编辑字幕 SRT -->
  <div v-if="f.subPickerOpen" class="u-mask" @click.self="f.subPickerOpen = false">
    <div class="u-modal wide">
      <div class="u-modal-h"><h3>编辑字幕及画中画 · 字幕 SRT</h3><button @click="f.subPickerOpen = false">×</button></div>
      <div class="u-modal-b">
        <textarea v-model="f.subtitleText" class="u-inp" style="min-height:300px;font-family:monospace;font-size:12px" />
      </div>
      <div class="u-modal-f"><button class="btn" @click="f.subPickerOpen = false">关闭</button><button class="btn primary" @click="f.subPickerOpen = false; f.persist(); f.say('字幕已保存')">确定</button></div>
    </div>
  </div>
</template>
