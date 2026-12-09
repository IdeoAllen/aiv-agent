<script setup lang="ts">
/** ③ 音频视频（ADR-0053 按复刻对象逐帧重排）
 *  音色 + 生成音频 + 试听 + 数字人形象 + 口播视频，本章不含字幕；
 *  字幕与背景音乐归第④章「视频剪辑」。服务配置统一去 /models。
 *  ADR-0062：章号随六章重排更新，能力与参数链不变。
 *  ADR-0069：按 4.0 audio-M5JlDauT.js 拆开两条 audio 链路——
 *  「试听」= voice-preview-player（音色样本），「生成结果」= generated-audio
 *  （audioAddress 存在才出现）。此前两者共用一个常驻 <audio>，生成完像卡住不动；
 *  并补 4.0 generation-progress-dialog 的确定进度与结果反馈。 */
import { computed, nextTick, onMounted, onUnmounted, ref } from 'vue';
import { useRouter } from 'vue-router';
import { EMOTIONS, useFlow } from '../stores/flow';
import { useMedia } from '../stores/media';
import MediaPlayer from '../components/MediaPlayer.vue';
import {
  getAlgorithmStatus, getAudioProgress,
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
  // ADR-0069：只在本章音频生成期间轮询 4.0 /audio/progress/ 的真实 percent，
  // 不再顺带读视频进度（那会把口播视频的旧 100% 误显示成音频进度）。
  pollTimer = window.setInterval(() => {
    if (!f.audioBusy) return;
    void getAudioProgress().then(a => {
      if (a.status === 'generating' || a.status === 'done') {
        genPct.value = Math.min(100, Math.max(0, Number(a.data || 0)));
      }
    }).catch(() => { /* 进度查询失败保持上次值 */ });
  }, 800);
});
onUnmounted(() => window.clearInterval(pollTimer));
const m = useMedia();
const router = useRouter();
const previewPlayer = ref<HTMLAudioElement | null>(null);
const fileInput = ref<HTMLInputElement | null>(null);
const videoInput = ref<HTMLInputElement | null>(null);

const voices = computed(() => m.state.voices || []);
const selectedVoice = computed(() => voices.value.find(v => v.id === f.voiceId) || voices.value[0]);
/** 4.0 selectedVoicePreviewSrc：所选音色的本地样本，选中即可试听。 */
const voicePreviewSrc = computed(() => selectedVoice.value?.url || '');
const previewName = computed(() => selectedVoice.value?.name || '');
/** ADR-0106：生成结果 wav 是固定路径 …/tts/tts.wav，后端重生成只覆盖磁盘
 *  文件、URL 不变，浏览器会一直播缓存里的旧音（表现为「重新生成了还是旧
 *  声音」）。按 ADR-0096 封面「同 URL 显旧图」的同款口径给播放源加版本
 *  参数并用 :key 重建 audio 元素；f.audioUrl 本体（下载/落库/剪辑）原样保留。 */
const audioPlaySrc = computed(() => {
  const u = f.audioUrl;
  if (!u) return '';
  return u + (u.includes('?') ? '&' : '?') + 'v=' + f.audioRev;
});
const avatars = computed(() => (m.state.avatars || []).filter(a =>
  !f.avatarQuery || a.name.includes(f.avatarQuery)));
const PAGE = 4;
const paged = computed(() => avatars.value.slice(f.avatarPage * PAGE, f.avatarPage * PAGE + PAGE));
const maxPage = computed(() => Math.max(0, Math.ceil(avatars.value.length / PAGE) - 1));

/** 4.0 voice-preview-player：播放所选音色样本（不是弹窗、不是现场合成）。
 *  ADR-0104（owner 拍板「删两个，选中即试听」）：音色区不再有
 *  「刷新音色 / 试听」两个按钮，选中即自动播放样本，与 BGM「直接选用」
 *  同口径；同时把选择落库，避免二次打开项目时「选 A 用 B」。 */
function listen() {
  if (!voicePreviewSrc.value) { f.say('当前音色暂无可播放音频'); return; }
  const a = previewPlayer.value;
  if (!a) return;
  try { a.currentTime = 0; void a.play(); } catch { /* 浏览器拦截时由用户点播放器 */ }
}
async function onVoiceChange() {
  await nextTick();
  listen();
  try { await f.save({ voice_id: f.voiceId }); } catch { /* 落库失败不打断试听 */ }
}
/** ADR-0104：形象选中即落库，保证「数字人形象选哪个就用哪个形象驱动」。 */
function selectAvatar(id: string) {
  f.avatarId = id;
  f.persist();
  void f.save({ avatar_id: id }).catch(() => { /* 落库失败不打断选择 */ });
}
function refreshAvatars() { void m.reload().then(() => f.say('形象列表已刷新')); }
/** 4.0 防重复：generatingAudioRequest 时提示「音频生成中，请勿重复点击」。 */
function onGenAudio() {
  if (f.busy) { f.say('音频生成中，请勿重复点击'); return; }
  void f.genVideo('tts');
}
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
/** ADR-0065：形象缩略图与管理页 AvatarsPage 同源，一律显示视频第一帧，不再读取历史 cover。 */
function avatarFrame(a: any) { return a.video ? a.video + '#t=0.1' : ''; }
function onAvatarFrame(e: Event) {
  const v = e.target as HTMLVideoElement;
  try { if (v.readyState >= 1 && v.currentTime < 0.05) v.currentTime = 0.1; } catch { /* 忽略 */ }
}
</script>

<template>
  <div class="u-grid2">
    <div class="u-col">
      <section class="card u-card">
        <div class="u-h"><span class="bar" /><h2>音频生成</h2>
          <span class="state" :class="f.audioUrl ? 'ok' : (f.audioBusy ? 'run' : '')">{{ f.audioBusy ? '音频生成中' : (f.audioUrl ? '已生成口播音频' : '待生成') }}</span></div>
        <div class="u-mini" style="margin-bottom:8px">{{ SVC_AUDIO }} {{ svcAudio }} · {{ SVC_VIDEO }} {{ svcVideo }}</div>

        <!-- ADR-0069 / 4.0 generation-progress-dialog：确定进度 + 保持页面提示 -->
        <div class="u-progress" v-if="f.audioBusy" role="progressbar"
             :aria-valuenow="genPct" aria-valuemin="0" aria-valuemax="100">
          <i :style="{ width: genPct + '%' }" />
        </div>
        <div v-if="f.audioBusy" class="u-meta">
          <span>音频生成中 · 正在处理素材并合成结果，请保持当前页面打开</span>
          <span>当前进度 {{ genPct }}%</span>
        </div>

        <!-- ADR-0104：与 ③ 背景音乐「直接选用」同口径——选中即试听、选中即
             落库；「刷新音色 / 试听」两个按钮按 owner 拍板删除。 -->
        <div class="u-field"><label>选择音色</label>
          <div class="u-row tight">
            <select v-model="f.voiceId" class="u-inp voice-select" style="flex:1" @change="onVoiceChange">
              <option value="" disabled>选择音色</option>
              <option v-for="v in voices" :key="v.id" :value="v.id">{{ v.name }}（{{ v.kind || v.source }}）</option>
            </select>
            <button class="btn ghost sm" @click="router.push('/voices')">声音克隆 →</button>
          </div>
        </div>

        <!-- 4.0 voice-preview-player：音色样本，选中音色后即可播放 -->
        <audio v-if="voicePreviewSrc" ref="previewPlayer" class="u-audio" controls
               preload="metadata" :src="voicePreviewSrc" />
        <div v-else class="u-mini">选择音色后可试听</div>
        <div v-if="voicePreviewSrc" class="u-mini" style="margin-top:2px">试听样本：{{ previewName }}</div>

        <!-- 4.0 generated-audio：audioAddress 存在才出现，生成中显示文字占位 -->
        <div class="u-sec" style="margin-top:12px">生成结果</div>
        <div v-if="f.audioBusy" class="u-mini">正在准备音频，请稍候...</div>
        <template v-else-if="f.audioUrl">
          <div class="u-row tight">
            <strong>已生成口播音频</strong>
            <button class="act" @click="fileInput?.click()">点击可替换音频</button>
          </div>
          <audio class="u-audio" controls preload="metadata"
                 :key="audioPlaySrc" :src="audioPlaySrc" />
        </template>
        <div v-else class="u-mini">尚未生成口播音频，点「生成音频」后此处出现可播放音频</div>

        <div class="u-mini" style="margin:10px 0">本地声音 {{ voices.filter(v => v.source === '本地声音').length }} 个 · 复刻音色 {{ voices.filter(v => v.source !== '本地声音').length }} 个<br/>选中音色即自动试听样本、并随项目保存；「生成音频」按所选音色与「声音参数」合成，联网时用中文多音色、断网回落本机语音，实际发音人随产物落库可查。</div>

        <div class="u-btns">
          <button class="btn primary" :disabled="!f.voiceId" @click="onGenAudio">生成音频</button>
          <button class="btn" @click="downloadAudio">下载音频</button>
          <button class="btn" @click="fileInput?.click()">点击上传音频</button>
          <input ref="fileInput" type="file" accept=".wav,.mp3,.m4a" hidden @change="onAudioFile" />
          <button class="btn" @click="f.audioAdvancedOpen = true">声音参数</button>
          <button v-if="f.busy" class="btn ghost sm" @click="f.cancelRun()">取消任务</button>
        </div>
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
          <div v-for="a in paged" :key="a.id" class="u-thumb" :class="{ on: f.avatarId === a.id }" @click="selectAvatar(a.id)">
            <video v-if="avatarFrame(a)" :src="avatarFrame(a)" preload="metadata" muted playsinline
                   @loadedmetadata="onAvatarFrame" @loadeddata="onAvatarFrame"></video>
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
          <button class="btn primary" :disabled="!f.avatarId" @click="f.genVideo('avatar')">生成口播视频</button>
          <button class="btn" @click="videoInput?.click()">上传视频</button>
          <input ref="videoInput" type="file" accept=".mp4,.mov,.mkv" hidden @change="onVideoFile" />
          <button class="btn ghost sm" @click="f.clip.videoUrl = ''">清除当前视频</button>
        </div>
        <div class="step-player">
          <MediaPlayer v-if="f.clip.videoUrl" :src="f.clip.videoUrl" label="口播视频预览" />
          <div v-else class="u-empty" style="min-height:120px">暂无口播视频预览</div>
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
          真实生效：语速、音量、句中/句间停顿、逐句生成（对应 4.0 speed / vol / pause / tts_type，参数随本次配音写入产物）。
          所选音色：联网时映射到对应中文发音人在线合成；断网回落本机 SAPI（本机仅 1 个中文语音，无法复刻所选音色，实际发音人如实回报），不做声音克隆。
          界面保留项（暂不生效）：大模型、语言、情感——选择已写入产物参数，本机语音不按该维度分派（4.0 IndexTTS2 在线时才有情感）。
        </div>
      </div>
      <div class="u-modal-f"><button class="btn" @click="router.push('/models')">去服务配置</button><button class="btn primary" @click="f.audioAdvancedOpen = false; f.persist()">完成</button></div>
    </div>
  </div>
</template>
