<script setup lang="ts">
/** 服务与模型配置 · 按「云端版 / 本地版」两大版本方向分层
 *  一级 = 版本方向（只读真值，取自 /api/models/capability 的 editions）
 *  二级 = 服务分组（复刻 4.0 三段网格 config-grid--top / --services / --bottom）
 *  三级 = 6 张配置卡（4.0 原文、控件、文案逐字不动）
 *  四级 = 卡内「系统自带(本地) / 云 API」选择（4.0 原生设计）
 *  ADR-0045 条件渲染、ADR-0056 单一下拉、自动保存逻辑均保持不变。 */
import { computed, onMounted, ref } from 'vue';
import { useMedia } from '../stores/media';
import { useSession } from '../stores/session';
import { get, post } from '../api/http';

const m = useMedia();
const s = useSession();
const c = m.state.config;
const saving = ref(false);

/** 本地权重下载进度：key = local_models 能力（tts / lipsync）。 */
const dl = ref<Record<string, any>>({});
const dlTimers: Record<string, number> = {};

async function pollDownload(kind: string) {
  try {
    const st = await get<any>(`/api/models/download/${kind}/status`);
    dl.value[kind] = st;
    if (st?.status === 'running') {
      dlTimers[kind] = window.setTimeout(() => pollDownload(kind), 1500);
    }
  } catch { /* 后端未连接时不轮询 */ }
}

async function downloadLocal(kind: string, svc: any) {
  if (!svc || svc.model_installed) return;
  if (dl.value[kind]?.status === 'running') return;
  try {
    await post(`/api/models/download/${kind}`);
  } catch { /* 启动失败由进度态如实反映 */ }
  pollDownload(kind);
}

/** 下载按钮文案：已就位 / 下载中进度 / 失败重试 / 待下载。 */
function dlLabel(kind: string, svc: any): string {
  const d = dl.value[kind];
  if (!svc || svc.model_installed) return '本地模型已就位';
  if (d?.status === 'running') return `下载中 ${d.pct ?? 0}%`;
  if (d?.status === 'error') return '下载失败 · 重试';
  return '下载本地模型';
}
function dlBusy(kind: string): boolean {
  return dl.value[kind]?.status === 'running';
}

/** 只读模型真值：仅 GET，不发写请求、不落明文 Key。拿不到就不渲染方向层数值。 */
const cap = ref<any>(null);
const llm = ref<any>(null);
/** 声音复刻 / 真唇形外部服务健康快照（门面 {code,message,data}）。 */
const audioSvc = ref<any>(null);
const videoSvc = ref<any>(null);
onMounted(async () => {
  try { cap.value = await get<any>('/api/models/capability'); } catch { /* 服务未连接时留空 */ }
  try { llm.value = await get<any>('/api/models/llm-status'); } catch { /* 同上 */ }
  try { audioSvc.value = (await get<any>('/audio/health'))?.data; } catch { /* 未配置则离线兜底 */ }
  try { videoSvc.value = (await get<any>('/video/meta_human_video/health'))?.data; } catch { /* 同上 */ }
  // 刷新后恢复本地权重下载进度（若正在跑则继续轮询）
  for (const kind of ['tts', 'lipsync']) { try { await pollDownload(kind); } catch { /* 忽略 */ } }
});

/** 外部服务状态文案：已接通 / 已配置待在线 / 离线兜底，不冒充在线。 */
function svcState(s: any): string {
  if (!s) return '服务未连接';
  if (!s.enabled) return '离线兜底（本地合成）';
  return s.online ? '已接通' : '已配置 · 待在线';
}
function svcTone(s: any): string {
  if (!s || !s.enabled) return 'warn';
  return s.online ? 'ok' : 'run';
}

/** ADR-0138：本地引擎门控状态。gate=passed 才可选；pending/blocked 标灰可见。 */
function lmGate(s: any): string { return s?.quality_gate || ''; }
function lmDisabled(s: any): boolean { return lmGate(s) !== 'passed'; }
function lmSize(s: any): string {
  const mb = Number(s?.size_mb || 0);
  return mb > 1024 ? (mb / 1024).toFixed(2) + ' GB' : Math.round(mb) + ' MB';
}

/** 方向层 = editions 真值的摘要展示，每个字段都能在 capability.json 找到出处。 */
const dirs = computed(() => {
  const e = cap.value?.editions || {};
  const cloud = e.cloud, local = e.local;
  if (!cloud || !local) return null;
  const vendor = cap.value?.providers?.[cloud.primary_provider]?.name || cloud.primary_provider;
  return {
    cloud: {
      name: cloud.name,
      rows: [
        ['算力来源', vendor + '（一家）'],
        ['改写模型', cloud.models?.rewrite],
        ['支持终端', (cloud.terminals || []).join(' · ')],
        ['单条成本', '¥' + cloud.cost_per_clip_cny + ' / 条'],
      ],
    },
    local: {
      name: local.name,
      rows: [
        ['算力来源', '本地大模型（零联网）'],
        ['改写模型', local.models?.rewrite],
        ['支持终端', (local.terminals || []).join(' · ')],
        ['单条成本', '¥' + local.cost_per_clip_cny + ' / 条'],
      ],
    },
    localOnly: cloud.local_only || [],
  };
});

/** 当前发行态：优先读后端 edition；未指定时如实回落到 profile.default（本地优先）。 */
const editionLabel = computed(() => {
  const ed = llm.value?.edition;
  if (ed === 'cloud') return '当前发行态：云端版';
  if (ed === 'local') return '当前发行态：本地版';
  const d = cap.value?.profile?.default;
  return d ? `当前发行态：默认（${d === 'local' ? '本地优先' : d}）· 版本由发行包注入`
           : '当前发行态：默认 · 版本由发行包注入';
});

/** 云端链路状态：只在真的解析出 active 配置时才说「已接通」。 */
const cloudLink = computed(() => {
  const a = llm.value?.active;
  if (!a?.provider) return '';
  const name = cap.value?.providers?.[a.provider]?.name || a.provider;
  return `云端链路已接通：${name}${a.model ? ' · ' + a.model : ''}`;
});

const localOnlyLabel = computed(() => {
  const d = dirs.value;
  return d && d.localOnly.length ? `剪辑 / 封面 / 发布恒本地（${d.localOnly.join(' / ')}）` : '';
});

/** 凭证按所选服务分组：系统自带不需任何 Key；阿里云 4 项；ElevenLabs 只 1 项。 */
const showElevenLabs = computed(() => c.copy_service === 'ElevenLabs');
const showAliyun = computed(() => c.copy_service === '阿里云');
/** 云音色只需云 Key；本地算法才显示本地 TTS 开关。
 *  ADR-0056：4.0 仅 voiceModelType 一个声音模型下拉（1.0/2.0/MiniMax 三档），
 *  local_algo 后端零消费 —— 删除重复的「本地算法」下拉，字段与数据零删除。 */
const showMiniMaxKey = computed(() => c.audio_model === 'MiniMax');
const showLocalAudio = computed(() => c.audio_model !== 'MiniMax');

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

    <!-- 一级：版本方向（只读，来自 editions 真值；无自创控件） -->
    <section v-if="dirs" class="dir-layer">
      <div class="dir-head"><span class="dir-cap">版本方向</span>
        <span class="dir-sub">同一套界面与流程，打包时由发行包选择算力来源</span></div>
      <div class="dir-grid">
        <div class="dir-card">
          <div class="dir-name"><span class="dir-dot cloud" />{{ dirs.cloud.name }}</div>
          <div v-for="r in dirs.cloud.rows" :key="r[0]" class="dir-row"><label>{{ r[0] }}</label><span>{{ r[1] }}</span></div>
        </div>
        <div class="dir-card">
          <div class="dir-name"><span class="dir-dot local" />{{ dirs.local.name }}</div>
          <div v-for="r in dirs.local.rows" :key="r[0]" class="dir-row"><label>{{ r[0] }}</label><span>{{ r[1] }}</span></div>
        </div>
      </div>
      <div class="dir-foot">
        <span>{{ editionLabel }}</span>
        <span v-if="cloudLink">{{ cloudLink }}</span>
        <span v-if="localOnlyLabel">{{ localOnlyLabel }}</span>
      </div>
    </section>

    <!-- 二级：服务与模型明细（4.0 三段网格显式化） -->
    <div class="sec-head"><span class="bar" /><h3>服务与模型明细</h3>
      <span class="sec-sub">逐项在「系统自带（本地）」与「云 API」之间选择</span></div>

    <div class="cfg-group">
      <div class="cfg-cap">文案与标题服务</div>
      <div class="cfg-grid">
        <section class="card u-card">
          <h3>文案生成与改写</h3>
          <p class="u-hint">选择文案提取与改写所用的云服务。</p>
          <div class="u-kv"><label>云服务选择</label><select v-model="c.copy_service" class="u-inp" @change="save"><option>系统自带</option><option>阿里云</option><option>ElevenLabs</option></select></div>
          <div v-if="showElevenLabs || showAliyun" class="u-row2">
            <div v-if="showElevenLabs" class="u-kv"><label>ElevenLabs Key</label><input v-model="c.elevenlabs_key" class="u-inp" type="text" @change="save" /></div>
            <div v-if="showAliyun" class="u-kv"><label>APP_ID</label><input v-model="c.aliyun_app_id" class="u-inp" type="text" @change="save" /></div>
          </div>
          <div v-if="showAliyun" class="u-row2">
            <div class="u-kv"><label>APP_KEY</label><input v-model="c.aliyun_app_key" class="u-inp" type="text" @change="save" /></div>
            <div class="u-kv"><label>业务空间 ID</label><input v-model="c.aliyun_workspace" class="u-inp" type="text" @change="save" /></div>
          </div>
          <div v-if="showAliyun" class="u-kv"><label>API Host</label><input v-model="c.aliyun_host" class="u-inp" type="text" @change="save" /></div>
        </section>

        <section class="card u-card">
          <h3>标题话题生成</h3>
          <p class="u-hint">配置标题、话题生成的服务来源。</p>
          <div class="u-kv"><label>服务来源</label><select v-model="c.title_service" class="u-inp" @change="save"><option>系统自带</option><option>阿里云</option></select></div>
        </section>
      </div>
    </div>

    <div class="cfg-group">
      <div class="cfg-cap">音视频服务</div>
      <div class="cfg-grid">
        <section class="card u-card">
          <h3>音频服务配置</h3>
          <p class="u-hint">选择声音模型并管理本地音频服务。</p>
          <div class="u-kv"><label>声音模型</label><select v-model="c.audio_model" class="u-inp" @change="save"><option>MiniMax</option><option>本地声音算法 V1</option><option>本地声音算法 V2</option></select></div>
          <div v-if="showMiniMaxKey" class="u-kv"><label>MiniMax API_KEY</label><input v-model="c.minimax_key" class="u-inp" type="text" @change="save" /></div>
          <template v-if="showLocalAudio">
            <div class="u-kv svc">
              <label>本地 TTS 服务</label>
              <span class="u-badge" :class="c.tts_started ? 'ok' : 'warn'">{{ c.tts_started ? '已启动' : '未启动' }}</span>
              <button class="btn sm" @click="c.tts_started = !c.tts_started; save()">{{ c.tts_started ? '关闭' : '启动' }}</button>
            </div>
          </template>

          <div class="svc-box">
            <div class="u-kv svc">
              <label>声音复刻服务</label>
              <span class="u-badge" :class="svcTone(audioSvc)">{{ svcState(audioSvc) }}</span>
            </div>
            <div class="u-kv"><label>接入方式</label>
              <select v-model="c.tts_clone_provider" class="u-inp" @change="save">
                <option value="">自动（有 Key 走云 API）</option>
                <option value="local">自部署开源服务</option>
                <option value="api">云 API（自费）</option>
                <option value="local-engine" :disabled="lmDisabled(audioSvc)">本地引擎（离线）</option>
              </select>
            </div>
            <div v-if="audioSvc && lmDisabled(audioSvc)" class="u-hint local-note">
              本地引擎 · {{ lmSize(audioSvc) }}：{{ audioSvc.gate_note }}
              <button class="btn sm" :disabled="dlBusy('tts')" @click="downloadLocal('tts', audioSvc)">{{ dlLabel('tts', audioSvc) }}</button>
            </div>
            <div class="u-kv"><label>服务地址</label><input v-model="c.tts_clone_url" class="u-inp" type="text" placeholder="https://你的克隆服务/v1" @change="save" /></div>
            <div class="u-kv"><label>API Key</label><input v-model="c.tts_clone_key" class="u-inp" type="text" placeholder="自部署可留空" @change="save" /></div>
            <p class="u-hint">未配置时按所选音色做本地兜底合成，不做声音复刻；配置后按参考音频 1:1 复刻。</p>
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

          <div class="svc-box">
            <div class="u-kv svc">
              <label>真唇形服务</label>
              <span class="u-badge" :class="svcTone(videoSvc)">{{ svcState(videoSvc) }}</span>
            </div>
            <div class="u-kv"><label>接入方式</label>
              <select v-model="c.lipsync_provider" class="u-inp" @change="save">
                <option value="">自动</option>
                <option value="comfy">自部署 ComfyUI 服务</option>
                <option value="api">标准 REST 云 API（自费）</option>
                <option value="dashscope">阿里百炼 VideoRetalk（自费）</option>
                <option value="local" :disabled="lmDisabled(videoSvc)">本地引擎（离线）</option>
              </select>
            </div>
            <div v-if="videoSvc && lmDisabled(videoSvc)" class="u-hint local-note">
              本地引擎 · {{ lmSize(videoSvc) }}：{{ videoSvc.gate_note }}
              <button class="btn sm" :disabled="dlBusy('lipsync')" @click="downloadLocal('lipsync', videoSvc)">{{ dlLabel('lipsync', videoSvc) }}</button>
            </div>
            <div class="u-kv"><label>服务地址</label><input v-model="c.lipsync_url" class="u-inp" type="text" placeholder="https://你的唇形服务" @change="save" /></div>
            <div class="u-kv"><label>API Key</label><input v-model="c.lipsync_key" class="u-inp" type="text" placeholder="自部署可留空" @change="save" /></div>
            <p class="u-hint">未配置时数字人为静态底片合成，不对口型；配置后提交形象视频 + 配音生成真唇形成片。</p>
          </div>
        </section>
      </div>
    </div>

    <div class="cfg-group">
      <div class="cfg-cap">本地渲染与剪辑</div>
      <div class="cfg-grid">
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
  </div>
</template>

<style scoped>
.pg-head h2{font-size:19px}

/* 一级：版本方向 */
.dir-layer{margin:0 0 20px;padding:14px 16px;border:1px solid var(--line);border-radius:var(--radius);background:var(--panel)}
.dir-head{display:flex;align-items:baseline;gap:12px;flex-wrap:wrap;margin-bottom:12px}
.dir-cap{font-size:13px;font-weight:600;color:var(--tx)}
.dir-sub{font-size:12px;color:var(--tx2)}
.dir-grid{display:grid;grid-template-columns:1fr 1fr;gap:var(--gap)}
.dir-card{border:1px solid var(--line);border-radius:var(--radius2);background:var(--sheet);padding:11px 14px;min-width:0}
.dir-name{display:flex;align-items:center;gap:8px;font-size:13px;font-weight:600;color:var(--tx);margin-bottom:8px;padding-bottom:8px;border-bottom:1px solid var(--line)}
.dir-dot{width:7px;height:7px;border-radius:50%;flex:none}
.dir-dot.cloud{background:var(--seal)}
.dir-dot.local{background:var(--ok)}
.dir-row{display:flex;align-items:baseline;gap:10px;font-size:12.5px;line-height:1.9;min-width:0}
.dir-row label{width:64px;flex:none;color:var(--tx2)}
.dir-row span{color:var(--tx);min-width:0;word-break:break-word}
.dir-foot{display:flex;flex-wrap:wrap;gap:6px 18px;margin-top:11px;padding-top:10px;border-top:1px solid var(--line);font-size:11.5px;color:var(--tx2)}
.dir-foot span:first-child{color:var(--tx)}

/* 二级：服务明细 */
.sec-head{display:flex;align-items:center;gap:10px;margin:0 0 14px;flex-wrap:wrap}
.sec-head h3{font-size:14px;font-weight:600;margin:0;color:var(--tx)}
.sec-head .bar{width:14px;height:2px;background:var(--seal);flex:none}
.sec-sub{font-size:12px;color:var(--tx2)}
.cfg-group{margin-bottom:18px}
.cfg-cap{font-size:12px;color:var(--tx2);margin:0 0 9px;padding-left:9px;border-left:2px solid var(--line2)}
.cfg-grid{display:grid;grid-template-columns:1fr 1fr;gap:var(--gap);align-items:start}
.cfg-grid .u-card h3{font-size:14px;font-weight:500;margin:0 0 4px}
.cfg-grid .u-card .u-hint{margin:0 0 14px}
.cfg-grid .u-kv{margin-bottom:10px}
.cfg-grid .u-kv.svc{display:flex;flex-direction:row;align-items:center;gap:10px;flex-wrap:wrap}
.cfg-grid .u-kv.svc>label:first-child{min-width:100px}
.svc-box{margin-top:14px;padding-top:12px;border-top:1px dashed var(--line2)}
.svc-box .u-kv{margin-bottom:10px}
.local-note{color:var(--tx2);font-size:12px;line-height:1.7;margin:-2px 0 10px;padding:8px 10px;border:1px dashed var(--line2);border-radius:var(--radius2);background:var(--sheet)}
.local-note .btn{margin-left:8px}
@media (max-width:1000px){.cfg-grid{grid-template-columns:1fr}}
@media (max-width:720px){.dir-grid{grid-template-columns:1fr}.dir-row label{width:60px}}
</style>
