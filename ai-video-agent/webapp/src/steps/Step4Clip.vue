<script setup lang="ts">
/** ④ 视频剪辑（ADR-0053 逐帧重排；ADR-0060 按 4.0 收敛到极简）
 *  ADR-0076：先后合理顺序四段——①选剪辑模板 ②生成字幕 ③选背景音乐
 *  ④成品预览；BGM 下拉旁原生 audio 播放器（4.0 clip-audio-player）。
 *  ADR-0096（成哥拍板「全套修」）：
 *  - 两栏重排：左=①②③+页内「高级参数」折叠区，右=④成品预览，
 *    模板卡限高压缩占比，页面结构更简洁；
 *  - 「自定义剪辑」tab 真实生效：切到该 tab 隐藏模板卡、自动展开高级
 *    参数折叠区（此前 setTab 只写状态、模板区不受 tab 控制＝死 tab）；
 *  - 取消 30+ 控件的大弹窗（u-modal 超高遮挡），全部下沉为页内
 *    details 折叠区，控件/字段零删除；
 *  - 选模板卡时把插件 params（anim/quality/subtitleOn/showTitle）同步
 *    进界面设定，后端不再覆盖，所见即所得。
 *  SRT 恒 LF；章号随六章重排（ADR-0062），能力与参数链不变。 */
import { computed, nextTick, ref } from 'vue';
import { ANIMS, useFlow, pipLayoutHint, pipEffectiveLayout } from '../stores/flow';
import { WORD_RUNNING, WORD_PROGRESS, WORD_DONE } from '../api/m40';
import { useMedia } from '../stores/media';
import { useRouter } from 'vue-router';
import MediaPlayer from '../components/MediaPlayer.vue';

const f = useFlow();
const m = useMedia();
const router = useRouter();
const videoInput = ref<HTMLInputElement | null>(null);
const pipInput = ref<HTMLInputElement | null>(null);
const rowPipInput = ref<HTMLInputElement | null>(null);
const bgmPlayer = ref<HTMLAudioElement | null>(null);
/** ADR-0103：当前正在给哪一句字幕选画中画素材（-1 = 高级参数里的兼容单素材入口）。 */
const activePipRow = ref(-1);

const fonts = computed(() => m.of('fonts'));
/** 4.0「画中画素材库」是用户自备目录，随包为空；用户上传过的图片/视频
 *  也应能复用，故把 uploads 分组里可用的媒体一并列出，不新增界面元素。 */
const PIP_IMG = ['jpg', 'jpeg', 'png', 'gif', 'webp', 'bmp'];
const PIP_VID = ['mp4', 'mov', 'mkv', 'avi', 'webm', 'flv', 'wmv', 'm4v'];
const pips = computed(() => {
  const lib = m.of('pip');
  const own = (m.catalog.items || []).filter((a: any) =>
    a.group === 'uploads' && [...PIP_IMG, ...PIP_VID].includes(String(a.ext || '').toLowerCase()));
  const seen = new Set(lib.map((x: any) => x.url));
  return [...lib, ...own.filter((x: any) => !seen.has(x.url))];
});
const AUD_EXT = ['mp3', 'wav', 'm4a', 'aac', 'flac', 'ogg'];
/** 4.0 getMusic()：背景音乐独立目录。我方 = 随包 bgm + 用户导入音频，
 *  在「素材 · 背景音乐」分区单独维护，本页只直接选用。 */
const bgms = computed(() => {
  const own = (m.catalog.items || []).filter((a: any) =>
    a.group === 'uploads' && AUD_EXT.includes(a.ext));
  return [...m.of('bgm'), ...own];
});
/** 4.0 isHiddenTemplate：可见性由剪辑模板插件的 visible 字段决定（缺省
 *  回落 1/2/4）。ADR-0093：增删插件目录后卡片数量/顺序自动适配，零改码。 */
const templates = computed(() => (m.state.templates || [])
  .filter((t: any) => !t.preset || m.clipVisibleIds.includes(t.id)));
const clipGridCols = computed(() => Math.min(Math.max(templates.value.length, 1), 3));
const activeTemplate = computed(() => templates.value.find(t => t.id === f.clip.template));
/** 高级参数折叠区开合：接管原 advancedOpen（弹窗→页内 details）。
 *  @toggle 双向同步，用户手点 summary 也会写回状态。 */
const advOpen = ref(!!f.clip.advancedOpen);
function onAdvToggle(e: Event) {
  advOpen.value = (e.target as HTMLDetailsElement).open;
  f.clip.advancedOpen = advOpen.value;
  f.persist();
}
/** 成品预览优先真实成片，回落本章主视频；与后端 cover 底图同源。
 *  ADR-0100：带 clip.rev 版本号，重出成片后立刻换源，不再显示浏览器
 *  缓存里的旧片（此前「重剪了但预览没变」正是模板不起作用的观感之一）。 */
const previewVideo = computed(() => {
  const u = f.videoUrl || f.clip.videoUrl || '';
  if (!u) return '';
  return u + (u.includes('?') ? '&' : '?') + 'v=' + f.clip.rev;
});

function tplLabel(t: any, i: number) { return t.preset ? `模板${i + 1}` : t.name; }
/** 「这个模板代表做什么」——全部取自 SYSTEM_TEMPLATES 真实参数，不编造。 */
function tplDesc(t: any) {
  if (!t.preset) return '自定义模板 · 按你保存的参数出片';
  // ADR-0103（按 4.0 口径回改）：模板只管字幕动效与顶部标题排版，
  // 不带画中画预设；逐句画中画在②「编辑字幕及画中画」里自备素材。
  const a = ['字幕', '顶部标题'];
  if (t.bgm) a.push('背景音乐');
  return `${a.join(' + ')} · ${t.anim || '渐入弹出'}`;
}
/** ADR-0096：tab 真实切换——自定义剪辑隐藏模板卡并自动展开高级参数。 */
function setTab(t: '模板剪辑' | '自定义剪辑') {
  f.clip.tab = t;
  if (t === '自定义剪辑') { advOpen.value = true; f.clip.advancedOpen = true; }
  f.persist();
}
/** ADR-0096：选模板＝把插件参数同步进界面设定（后端不再覆盖，所见即所得）。
 *  ADR-0100：owner 点头「全套按配方修」——选完立即按新配方重出成片，
 *  右栏预览同步刷新；无配音时只提示前置，不空跑剪辑。 */
function pickTpl(t: any) {
  if (f.clip.clipping) return;
  f.applyTemplate(t);
  if (f.audioUrl || f.videoUrl) void f.startClip();
  else f.say('已按模板套用配方：请先完成第③章配音，再点「开始剪辑」', 'error');
}
function toggleAdv() {
  advOpen.value = !advOpen.value;
  f.clip.advancedOpen = advOpen.value;
  f.persist();
}
function pickFont(name: string) { f.applyFont(name); f.persist(); }
function pickBgm(url: string) {
  f.clip.bgmUrl = url;
  // ADR-0100：手选 BGM 时同步开关，避免「选了音乐但模板配方把它关着」
  f.clip.bgmOn = !!url;
  f.clip.bgmName = bgms.value.find(b => b.url === url)?.name || '';
  f.persist();
  // 4.0 clip-audio-player：选完直接能听见；:key 换源 + 用户手势内自动播放，
  // 浏览器拦截时播放器仍可见可点，绝不吞掉失败。
  if (url) {
    void nextTick(() => {
      const a = bgmPlayer.value;
      if (a) { try { a.currentTime = 0; void a.play(); } catch { /* 由用户点播放器 */ } }
    });
  }
}
async function onVideo(e: Event) {
  const file = (e.target as HTMLInputElement).files?.[0];
  if (!file) return;
  if (!/\.(mp4|mov|mkv|avi)$/i.test(file.name)) { f.say('请上传视频文件，支持 mp4 / mov / mkv'); return; }
  const it = await m.importFile(file);
  f.clip.videoUrl = it.url; f.clip.videoFile = it.name; f.say('视频已选择'); f.persist();
}
/** ADR-0103：逐句素材选择。activePipRow>=0 时写入该句 pipRows；-1 时
 *  保留高级参数里的兼容单素材入口（pipUrl），字段零删除。 */
function openRowPip(row: number, from: 'local' | 'lib') {
  activePipRow.value = row;
  if (from === 'local') rowPipInput.value?.click();
  else f.pipPickerOpen = true;
}
async function uploadPip(e: Event, row = -1) {
  const input = e.target as HTMLInputElement;
  const file = input.files?.[0];
  if (!file) return;
  const ext = (file.name.split('.').pop() || '').toLowerCase();
  if (![...PIP_IMG, ...PIP_VID].includes(ext)) {
    f.say('画中画只能上传图片或视频文件', 'error'); input.value = ''; return;
  }
  const it = await m.importFile(file);
  applyPip(row, it.url, it.name || it.file, ext);
  input.value = '';
}
function pickPip(a: any) {
  const ext = String(a.ext || (a.url || '').split('.').pop() || '').toLowerCase();
  applyPip(activePipRow.value, a.url, a.name, ext);
}
function applyPip(row: number, url: string, name: string, ext: string) {
  const type = PIP_VID.includes(ext) ? 'video' : 'image';
  if (row >= 0) {
    f.setPipRow(row, { file: url, name, type });
    probePipMeta(row, url, type);
    f.say(`第 ${row} 句画中画素材已添加`);
  } else {
    f.clip.pipUrl = url; f.clip.pipName = name;
    f.say('素材添加成功');
  }
  f.pipPickerOpen = false;
  activePipRow.value = -1;
  f.persist();
}
/** 4.0 pipSourceMeta：前端读素材原始宽高，后端仍会 ffprobe 复核。 */
function probePipMeta(row: number, url: string, type: string) {
  const done = (w: number, h: number) => { if (w && h) f.setPipRow(row, { metaW: w, metaH: h }); };
  if (type === 'video') {
    const v = document.createElement('video');
    v.preload = 'metadata'; v.muted = true;
    v.onloadedmetadata = () => done(v.videoWidth, v.videoHeight);
    v.src = url;
  } else {
    const im = new Image();
    im.onload = () => done(im.naturalWidth, im.naturalHeight);
    im.src = url;
  }
}
function isVideo(url: string) { return /\.(mp4|mov|mkv|webm|avi|flv|wmv|m4v)$/i.test(url); }
function fmtSec(t: number) { return Number(t || 0).toFixed(2) + 's'; }
function openSubEditor() { f.syncPipRows(); f.subPickerOpen = true; }
function delTemplate(id: string) { void m.delTemplate(id).catch(() => f.say('系统模板不能删除')); }
</script>

<template>
  <!-- ADR-0096：两栏——左=①模板②字幕③音乐+页内高级参数折叠区，右=④成品预览 -->
  <div class="u-grid2">
    <div class="u-col">

      <!-- ① 选剪辑模板 -->
      <section class="card u-card">
        <div class="u-h"><span class="bar" /><h2>① 选剪辑模板</h2>
          <span class="state" :class="f.clip.clipping ? 'run' : (f.videoUrl ? 'ok' : '')">{{ f.clip.clipping ? WORD_RUNNING : (f.videoUrl ? WORD_DONE : '待剪辑') }}</span></div>
        <div class="u-mini" style="margin-bottom:10px">前置：第③章「音频视频」先生成配音与口播画面；本步依次完成模板、字幕、背景音乐，合成成片后进入第⑤章「设置封面」。</div>
        <div class="u-tabs">
          <button :class="{ on: f.clip.tab === '模板剪辑' }" @click="setTab('模板剪辑')">模板剪辑</button>
          <button :class="{ on: f.clip.tab === '自定义剪辑' }" @click="setTab('自定义剪辑')">自定义剪辑</button>
        </div>

        <template v-if="f.clip.tab === '模板剪辑'">
          <div class="u-sec">剪辑模板 <span class="mini">{{ templates.length }} 套 · 预览样片</span></div>
          <div class="tpl-grid" :style="{ '--tpl-cols': clipGridCols }">
            <div v-for="(t, i) in templates" :key="t.id" class="tpl-card"
                 :class="{ on: f.clip.template === t.id }"
                 @click="pickTpl(t)">
              <!-- ADR-0096：卡片限高压缩占比；video contain 保完整画幅
                   （4.0 140x240 portrait + object-fit:contain 同口径）。
                   样片改自动循环静音播放：直接看得到渐入弹出/强烈弹跳，
                   且去掉原生 controls 后点击不再被媒体控件吞掉，
                   .tpl-shot 捕获阶段监听保证点样片任意位置都必选中。 -->
              <div class="tpl-shot" @click.capture="pickTpl(t)">
                <video v-if="t.previewUrl" :src="t.previewUrl"
                       class="clip-template-video-player" autoplay loop muted
                       preload="auto" playsinline></video>
                <div v-else class="u-empty" style="min-height:0;height:100%;border:0">暂无预览</div>
              </div>
              <div class="tpl-name">{{ tplLabel(t, i) }}</div>
              <div class="tpl-desc">{{ tplDesc(t) }}</div>
              <span v-if="!t.preset" class="del" @click.stop="delTemplate(t.id)">×</span>
            </div>
          </div>
          <div class="u-mini" style="margin:8px 0 12px">当前：{{ activeTemplate ? tplLabel(activeTemplate, templates.indexOf(activeTemplate)) : '未选择模板' }}</div>
        </template>
        <div v-else class="u-sub" style="margin-bottom:12px">
          自定义剪辑：不套模板预设，直接按下方字幕样式、顶部标题、画中画与音量参数出片；也可「点击上传视频」替换主视频。
        </div>

        <div class="u-btns">
          <button class="btn primary" :disabled="f.clip.clipping" @click="f.startClip()">开始剪辑</button>
          <button class="btn" @click="f.clip.previewOpen = true">预览成片</button>
          <button class="btn ghost" @click="toggleAdv()">{{ advOpen ? '收起高级参数' : '高级参数' }}</button>
        </div>
        <div class="u-progress" v-if="f.clip.clipping || f.clip.percent > 0"><i :style="{ width: f.clip.percent + '%' }" /></div>
        <div v-if="f.clip.clipping" class="u-meta"><span>{{ WORD_PROGRESS }}</span><span>{{ f.clip.percent }}%</span></div>

        <!-- 高级参数（ADR-0096：原大弹窗整块下沉页内折叠区，控件/字段零删除） -->
        <details class="u-fold" :open="advOpen" @toggle="onAdvToggle">
          <summary>高级参数 · 剪辑 / 文字样式 / 顶部标题 / 画中画 / 模板与视频</summary>
          <div class="fold-body">
            <div class="u-sec">剪辑参数</div>
            <div class="u-row3">
              <div class="u-kv"><label>视频质量</label><select v-model="f.clip.quality" class="u-inp" @change="f.persist()"><option>低档</option><option>中档</option><option>高档</option></select></div>
              <div class="u-kv"><label>剪辑方式</label><select v-model="f.clip.mode" class="u-inp" @change="f.persist()"><option>普通剪辑</option><option>快速剪辑</option></select></div>
              <div class="u-kv"><label>字幕动效</label><select v-model="f.style.anim" class="u-inp" @change="f.persist()"><option v-for="a in ANIMS" :key="a">{{ a }}</option></select></div>
            </div>
            <div class="u-row2" style="margin-top:10px">
              <div class="u-kv"><label>背景音量</label><input v-model.number="f.clip.bgmVol" class="u-range" type="range" min="0" max="100" @change="f.persist()" /><span class="val">{{ f.clip.bgmVol }}%</span></div>
              <div class="u-kv"><label>人声音量</label><input v-model.number="f.clip.voiceVol" class="u-range" type="range" min="0" max="100" @change="f.persist()" /><span class="val">{{ f.clip.voiceVol }}%</span></div>
            </div>
            <div class="u-btns" style="margin-top:10px">
              <label class="u-check"><input v-model="f.clip.showTitle" type="checkbox" @change="f.persist()" />顶部标题</label>
              <label class="u-check"><input v-model="f.subtitleOn" type="checkbox" @change="f.persist()" />字幕</label>
              <label class="u-check"><input v-model="f.clip.bgmOn" type="checkbox" @change="f.persist()" />背景音乐</label>
            </div>
            <div class="u-mini" style="margin-top:8px">视频质量、字幕、字幕样式、背景音乐与音量、顶部标题参与出片；剪辑方式、字幕动效、画中画、模板剪辑、上传视频均真实进入成片。</div>

            <div class="u-sec" style="margin-top:14px">文字样式</div>
            <div class="u-row3">
              <div class="u-kv"><label>字体文件</label><select v-model="f.style.font" class="u-inp" @change="pickFont(f.style.font)"><option value="">系统默认</option><option v-for="x in fonts" :key="x.id" :value="x.name">{{ x.name }}</option></select></div>
              <div class="u-kv"><label>字体大小</label><input v-model.number="f.style.size" class="u-inp" type="number" min="12" @change="f.persist()" /></div>
              <div class="u-kv"><label>对齐方式</label><select v-model="f.style.align" class="u-inp" @change="f.persist()"><option>左对齐</option><option>居中</option><option>右对齐</option></select></div>
            </div>
            <div class="u-row4">
              <div class="u-kv"><label>文字颜色</label><input v-model="f.style.color" class="u-color" type="color" @change="f.persist()" /></div>
              <div class="u-kv"><label>描边颜色</label><input v-model="f.style.outline" class="u-color" type="color" @change="f.persist()" /></div>
              <div class="u-kv"><label>阴影颜色</label><input v-model="f.style.shadow" class="u-color" type="color" @change="f.persist()" /></div>
              <div class="u-kv"><label>描边宽度</label><input v-model.number="f.style.outlineW" class="u-inp" type="number" min="0" @change="f.persist()" /></div>
            </div>
            <div class="u-row4">
              <div class="u-kv"><label>阴影X偏移</label><input v-model.number="f.style.shadowX" class="u-inp" type="number" @change="f.persist()" /></div>
              <div class="u-kv"><label>阴影Y偏移</label><input v-model.number="f.style.shadowY" class="u-inp" type="number" @change="f.persist()" /></div>
              <div class="u-kv"><label>字幕左右边距</label><input v-model.number="f.style.margin" class="u-inp" type="number" min="0" @change="f.persist()" /></div>
              <div class="u-kv"><label>字幕动效</label><select v-model="f.style.anim" class="u-inp" @change="f.persist()"><option v-for="a in ANIMS" :key="a">{{ a }}</option></select></div>
            </div>

            <div class="u-sec" style="margin-top:14px">顶部标题</div>
            <div class="u-row2">
              <div class="u-kv"><label>标题第一行</label><input v-model="f.clip.title1" class="u-inp" type="text" @change="f.persist()" /></div>
              <div class="u-kv"><label>标题第二行</label><input v-model="f.clip.title2" class="u-inp" type="text" @change="f.persist()" /></div>
            </div>
            <div class="u-row4">
              <div class="u-kv"><label>开始时间(秒)</label><input v-model.number="f.clip.titleStart" class="u-inp" type="number" min="0" @change="f.persist()" /></div>
              <div class="u-kv"><label>显示时长(秒)</label><input v-model.number="f.clip.titleDuration" class="u-inp" type="number" min="0" @change="f.persist()" /></div>
              <div class="u-kv"><label>位置方式</label><label class="u-check"><input v-model="f.clip.titleCenter" type="checkbox" @change="f.persist()" />居中</label></div>
            </div>

            <div class="u-sec" style="margin-top:14px">画中画</div>
            <div class="u-mini" style="margin-bottom:8px">逐句画中画请在②「编辑字幕及画中画」里为每句配素材；此处是整段叠加单张素材的兼容入口，二者同时存在时以逐句为准。</div>
            <div class="u-btns" style="margin-bottom:10px">
              <button class="btn sm" @click="activePipRow = -1; f.pipPickerOpen = true">素材库选择画中画</button>
              <button class="btn sm" @click="activePipRow = -1; pipInput?.click()">从此电脑</button>
              <input ref="pipInput" type="file" accept="image/*,video/*" hidden @change="uploadPip($event)" />
              <button class="btn ghost sm" @click="f.clip.pipUrl = ''; f.clip.pipName = ''; f.persist()">清除</button>
              <span class="u-badge" :class="f.clip.pipUrl ? 'ok' : ''">{{ f.clip.pipUrl ? '已加画中画' : '未添加' }}</span>
            </div>
            <div class="u-row4">
              <div class="u-kv"><label>位置 X</label><input v-model.number="f.clip.pipX" class="u-inp" type="number" @change="f.persist()" /></div>
              <div class="u-kv"><label>位置 Y</label><input v-model.number="f.clip.pipY" class="u-inp" type="number" @change="f.persist()" /></div>
              <div class="u-kv"><label>尺寸 W</label><input v-model.number="f.clip.pipW" class="u-inp" type="number" @change="f.persist()" /></div>
              <div class="u-kv"><label>尺寸 H</label><input v-model.number="f.clip.pipH" class="u-inp" type="number" @change="f.persist()" /></div>
            </div>

            <div class="u-sec" style="margin-top:14px">模板与视频</div>
            <div class="u-btns">
              <button class="btn sm" @click="f.templateSaveOpen = true">保存模板</button>
              <button class="btn sm" @click="videoInput?.click()">点击上传视频</button>
              <input ref="videoInput" type="file" accept=".mp4,.mov,.mkv,.avi" hidden @change="onVideo" />
              <button class="btn ghost sm" @click="f.cancelRun()">取消剪辑</button>
            </div>
          </div>
        </details>
      </section>

      <!-- ② 生成字幕 -->
      <section class="card u-card">
        <div class="u-h"><span class="bar" /><h2>② 生成字幕</h2>
          <span class="state" :class="f.subtitleText ? 'ok' : ''">{{ f.subtitleText ? '已有字幕' : '暂无字幕' }}</span></div>
        <div class="u-btns">
          <button class="btn primary" @click="f.loadSubtitle()">生成字幕</button>
          <!-- ADR-0103：4.0 同名入口「编辑字幕及画中画」，逐句自备素材 -->
          <button class="btn" @click="openSubEditor()">编辑字幕及画中画</button>
          <label class="u-check"><input v-model="f.subtitleOn" type="checkbox" @change="f.persist()" />显示字幕</label>
        </div>
        <div v-if="f.subtitleText" class="u-mini u-scroll" style="margin-top:8px;white-space:pre-line;max-height:150px">{{ f.subtitleText.slice(0, 600) }}</div>
        <div v-else class="u-empty" style="min-height:60px">暂无字幕，点「生成字幕」载入识别结果</div>
        <div class="u-mini" style="margin-top:6px">画中画：在「编辑字幕及画中画」里逐句配图片或视频；未配素材的句子不显示画中画，不会拿主画面冒充素材。</div>
      </section>

      <!-- ③ 选择背景音乐：选完直接能听见 -->
      <section class="card u-card">
        <div class="u-h"><span class="bar" /><h2>③ 选择背景音乐</h2>
          <span class="state" :class="f.clip.bgmUrl ? 'ok' : ''">{{ f.clip.bgmUrl ? '已选用' : '未选用' }}</span></div>
        <div class="u-kv"><label>直接选用</label>
          <select class="u-inp" :value="f.clip.bgmUrl" @change="pickBgm(($event.target as HTMLSelectElement).value)">
            <option value="">不使用背景音乐</option>
            <option v-for="b in bgms" :key="b.id" :value="b.url">{{ b.name }}（{{ (b.size / 1024 / 1024).toFixed(1) }}MB）</option>
          </select></div>
        <!-- 4.0 videoClip-Bddc6j5x.js 原生 clip-audio-player：:key 绑定所选 URL，
             切换即换源；ADR-0076 在用户手势内自动起播，满足「选完直接能听见」。 -->
        <audio v-if="f.clip.bgmUrl" :key="f.clip.bgmUrl" ref="bgmPlayer"
               class="u-audio bgm-player" controls preload="metadata"
               :src="f.clip.bgmUrl"></audio>
        <div v-else class="u-mini">选择背景音乐后可在此直接试听</div>
        <button class="act" style="margin-top:6px" @click="router.push('/assets?bgm=1')">背景音乐管理 →</button>
      </section>

    </div>

    <div class="u-col">
      <!-- ④ 成品预览（ADR-0096：右栏常驻，边调参数边看片） -->
      <section class="card u-card">
        <div class="u-h"><span class="bar" /><h2>④ 成品预览</h2>
          <span class="state" :class="previewVideo ? 'ok' : ''">{{ previewVideo ? '可预览' : '待成片' }}</span></div>
        <div v-if="previewVideo" class="final-player">
          <MediaPlayer :src="previewVideo" />
        </div>
        <div v-else class="u-empty">完成剪辑后，成片会在此直接预览</div>
        <div class="u-mini" style="margin-top:8px">优先显示真实成片（含烧录字幕、标题与背景音乐）；未成片时回落口播原片。</div>
      </section>
    </div>
  </div>

  <!-- 保存模板 -->
  <div v-if="f.templateSaveOpen" class="u-mask" @click.self="f.templateSaveOpen = false">
    <div class="u-modal">
      <div class="u-modal-h"><h3>保存模板</h3><button @click="f.templateSaveOpen = false">×</button></div>
      <div class="u-modal-b"><div class="u-field"><label>请输入模板名称</label><input v-model="f.templateName" class="u-inp" type="text" placeholder="例如：我的获客模板" /></div></div>
      <div class="u-modal-f"><button class="btn" @click="f.templateSaveOpen = false">取消</button><button class="btn primary" @click="f.saveTemplate()">保存</button></div>
    </div>
  </div>

  <!-- 画中画素材库（ADR-0103：逐句选择时标题带句号） -->
  <div v-if="f.pipPickerOpen" class="u-mask" @click.self="f.pipPickerOpen = false; activePipRow = -1">
    <div class="u-modal wide">
      <div class="u-modal-h"><h3>{{ activePipRow > 0 ? '第 ' + activePipRow + ' 句' : '素材库' }} · 选择画中画</h3><button @click="f.pipPickerOpen = false; activePipRow = -1">×</button></div>
      <div class="u-modal-b">
        <div class="u-thumbs">
          <div v-for="a in pips" :key="a.id" class="u-thumb" @click="pickPip(a)">
            <div v-if="isVideo(a.url)" class="ph">▶</div>
            <img v-else :src="a.url" :alt="a.name" />
            <div class="cap">{{ a.name }}</div>
          </div>
          <div v-if="!pips.length" class="u-empty" style="grid-column:1/-1">素材库为空</div>
        </div>
      </div>
      <div class="u-modal-f"><button class="btn" @click="f.pipPickerOpen = false">关闭</button></div>
    </div>
  </div>

  <!-- 预览成片（既有弹层，字段零删除） -->
  <div v-if="f.clip.previewOpen" class="u-mask" @click.self="f.clip.previewOpen = false">
    <div class="u-modal wide">
      <div class="u-modal-h"><h3>预览成片</h3><button @click="f.clip.previewOpen = false">×</button></div>
      <div class="u-modal-b">
        <div v-if="f.clip.videoUrl" class="step-player" style="margin-top:0">
          <MediaPlayer :src="f.clip.videoUrl" />
        </div>
        <div v-else class="u-empty">暂无预览</div>
      </div>
      <div class="u-modal-f"><button class="btn" @click="f.clip.previewOpen = false">关闭</button></div>
    </div>
  </div>

  <!-- ADR-0103：4.0 同名「编辑字幕及画中画」——逐句字幕各配一份用户素材，
       按该句 start/end 叠加；不用主画面冒充当素材，模板不带 pip 预设。 -->
  <div v-if="f.subPickerOpen" class="u-mask" @click.self="f.subPickerOpen = false">
    <div class="u-modal wide">
      <div class="u-modal-h"><h3>编辑字幕及画中画</h3><button @click="f.subPickerOpen = false">×</button></div>
      <input ref="rowPipInput" type="file" :accept="'image/*,video/*'" hidden
             @change="uploadPip($event, activePipRow)" />
      <div class="u-modal-b">
        <div class="u-mini" style="margin-bottom:10px">每句字幕可单独配一份图片或视频素材，按该句起止时间显示；大屏始终是同一个数字人在讲，小窗是这句配的补充画面，逐句切换。默认按素材原始比例生成「右下浮层小窗」，不挡人脸、不压字幕和顶部标题；可改下方 X/Y/W/H，或点「全屏 / 重置」。</div>
        <div v-if="!f.clip.pipRows.length" class="u-empty" style="min-height:70px">还没有逐句字幕，请先点「生成字幕」，再回来为每句添加画中画素材</div>
        <div v-else class="pip-tbl">
          <div v-for="r in f.clip.pipRows" :key="r.index" class="pip-row">
            <div class="pip-no">#{{ r.index }}<br /><span class="u-mini">{{ fmtSec(r.start) }}<br />→ {{ fmtSec(r.end) }}</span></div>
            <div class="pip-txt">{{ r.text || '（空字幕）' }}</div>
            <div class="pip-media">
              <div class="pip-thumb">
                <video v-if="r.file && isVideo(r.file)" :src="r.file + '#t=0.1'" muted preload="metadata"></video>
                <img v-else-if="r.file" :src="r.file" :alt="r.name" />
                <span v-else class="pip-none">未添加</span>
              </div>
              <div class="u-mini ellips">{{ r.name || '—' }}</div>
              <div class="u-mini">{{ r.layout ? '自定义布局' : pipLayoutHint(r.metaW, r.metaH) }}</div>
              <div class="pip-xywh">
                <label>X<input class="u-inp" type="number" :value="pipEffectiveLayout(r).x"
                  @change="f.setPipLayout(r.index, { x: +($event.target as HTMLInputElement).value })" /></label>
                <label>Y<input class="u-inp" type="number" :value="pipEffectiveLayout(r).y"
                  @change="f.setPipLayout(r.index, { y: +($event.target as HTMLInputElement).value })" /></label>
                <label>W<input class="u-inp" type="number" :value="pipEffectiveLayout(r).w"
                  @change="f.setPipLayout(r.index, { w: +($event.target as HTMLInputElement).value })" /></label>
                <label>H<input class="u-inp" type="number" :value="pipEffectiveLayout(r).h"
                  @change="f.setPipLayout(r.index, { h: +($event.target as HTMLInputElement).value })" /></label>
              </div>
            </div>
            <div class="pip-ops">
              <button class="btn sm" @click="openRowPip(r.index, 'local')">从此电脑</button>
              <button class="btn sm" @click="openRowPip(r.index, 'lib')">素材库</button>
              <label class="u-check"><input type="checkbox" :checked="r.isOver"
                @change="f.setPipOver(r.index, ($event.target as HTMLInputElement).checked)" />播完</label>
              <button class="btn ghost sm" @click="f.setPipFull(r.index, !r.layout)">{{ r.layout ? '重置' : '全屏' }}</button>
              <button class="btn ghost sm" @click="f.clearPipRow(r.index)">清除</button>
            </div>
          </div>
        </div>
        <details class="u-fold" style="margin-top:14px">
          <summary>字幕 SRT 原文（可编辑）</summary>
          <textarea v-model="f.subtitleText" class="u-inp" style="min-height:180px;font-family:monospace;font-size:12px;margin-top:8px"
                    @change="f.syncPipRows()" />
        </details>
      </div>
      <div class="u-modal-f"><button class="btn" @click="f.subPickerOpen = false">关闭</button><button class="btn primary" @click="f.subPickerOpen = false; f.persist(); f.say('字幕与画中画已保存，点「开始剪辑」出片')">确定</button></div>
    </div>
  </div>
</template>

<style scoped>
/* ADR-0096：模板卡限高（原 aspect-ratio 撑满高度过大，压占比）；
   video object-fit:contain 保持 4.0 140x240 竖屏完整画幅口径不裁切。 */
.tpl-grid{display:grid;grid-template-columns:repeat(var(--tpl-cols,3),1fr);gap:11px;margin-bottom:8px;align-items:start}
.tpl-card{border:1px solid var(--rule);border-radius:2px;background:var(--panel2);padding:9px;cursor:pointer;position:relative;transition:border-color .18s ease,background .18s ease}
.tpl-card:hover{border-color:var(--rule2)}
.tpl-card.on{border-color:var(--seal-line);background:var(--seal-soft)}
.tpl-shot{position:relative;height:170px;background:var(--bg2);border:1px solid var(--rule);border-radius:2px;overflow:hidden;display:flex;align-items:center;justify-content:center}
.tpl-shot video{width:100%;height:100%;object-fit:contain;display:block;border:0}
.tpl-name{font-size:12.5px;color:var(--tx);margin-top:7px;text-align:center}
.tpl-desc{font-size:10.5px;color:var(--ink3);text-align:center;line-height:1.5;margin-top:2px}
.tpl-card .del{position:absolute;right:3px;top:3px;background:var(--sheet);color:var(--seal);border:1px solid var(--rule);border-radius:2px;font-size:11px;padding:1px 5px;line-height:1.4}
.bgm-player{width:100%;margin-top:8px}
.final-player{max-width:100%;margin:0 auto}
/* 高级参数折叠区：页内展开不再被视口裁掉 */
.u-fold{border-top:1px solid var(--rule);margin-top:16px;padding-top:12px}
.u-fold>summary{font-size:12.5px}
/* ADR-0103：4.0「编辑字幕及画中画」逐句表 */
.pip-tbl{border:1px solid var(--rule);border-radius:2px;max-height:360px;overflow:auto}
.pip-row{display:grid;grid-template-columns:62px minmax(90px,1fr) 154px 234px;gap:10px;align-items:center;padding:8px 10px;border-bottom:1px solid var(--rule)}
.pip-row:last-child{border-bottom:0}
.pip-no{font-size:12px;color:var(--ink3);line-height:1.5}
.pip-txt{font-size:12.5px;color:var(--tx);line-height:1.5;max-height:56px;overflow:hidden}
.pip-media{min-width:0}
.pip-media .u-mini{line-height:1.4;margin-top:2px}
/* ADR-0111：4.0「拖拽/缩放」的数值入口，复用既有 u-inp，界面零新增弹窗 */
.pip-xywh{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:3px 5px;margin-top:5px}
.pip-xywh label{display:flex;align-items:center;gap:3px;font-size:10.5px;color:var(--ink3);min-width:0}
.pip-xywh label::before{content:''}
.pip-xywh .u-inp{width:100%;min-width:0;flex:1;padding:2px 3px;font-size:11px;line-height:1.3;border-radius:2px}
.pip-thumb{width:100%;height:64px;background:var(--bg2);border:1px solid var(--rule);border-radius:2px;overflow:hidden;display:flex;align-items:center;justify-content:center}
.pip-thumb img,.pip-thumb video{width:100%;height:100%;object-fit:contain;display:block}
.pip-none{font-size:11px;color:var(--ink3)}
.ellips{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.pip-ops{display:flex;flex-wrap:wrap;gap:5px;align-items:center}
.pip-ops .btn{padding:3px 7px;font-size:11px}
.pip-ops .u-check{font-size:11px;margin:0}
@media (max-width:720px){.tpl-grid{grid-template-columns:repeat(2,1fr)}.pip-row{grid-template-columns:60px 1fr;gap:8px}.pip-media,.pip-ops{grid-column:1/-1}}

/* ADR-0104「高级参数这里样式错乱」：折叠区在左栏（约 420px）里沿用
   全局 .u-row3/.u-row4 的 3~4 列 + .u-kv 的「96px 标签 + 弹性输入」横排，
   每列不足 100px，标签与输入互相压叠（成哥截图：颜色块压住文字、
   「阴影X偏移」输入框被挤成一条竖线）。这里只在本折叠区内重排：
   一律 2 列，每格「标签在上、控件在下」纵向排，控件宽度 100%，
   不改任何字段名 / 绑定 / 提交值，也不改其它页面的 .u-kv 语义。 */
.fold-body .u-row2,.fold-body .u-row3,.fold-body .u-row4{
  grid-template-columns:repeat(2,minmax(0,1fr));gap:12px 14px;
}
.fold-body .u-kv{
  display:flex;flex-direction:column;align-items:stretch;gap:5px;
  margin-bottom:0;min-width:0;
}
.fold-body .u-kv>label{width:auto;flex:none;font-size:11.5px;white-space:nowrap}
.fold-body .u-kv .u-inp,.fold-body .u-kv .u-range{width:100%;min-width:0;flex:none}
.fold-body .u-kv .u-color{width:100%;height:34px}
.fold-body .u-kv .val{margin-left:0;text-align:left}
.fold-body .u-check{white-space:normal}
@media (max-width:720px){
  .fold-body .u-row2,.fold-body .u-row3,.fold-body .u-row4{grid-template-columns:1fr}
}
</style>
