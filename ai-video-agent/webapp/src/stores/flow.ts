/** 六章制作流程共享状态（ADR-0005 · 设计宗旨：单一数据源、不堆砌、不重复造轮子）。
 *  项目字段走 /api/projects；制作参数本地持久化；全局配置/资产/模板/水印走 media store。
 *  字幕、顶部标题、封面共用一套 `style`，避免三份几乎相同的样式字段形成屎山。
 *  8-stage 契约与调度器不变。 */
import { defineStore } from 'pinia';
import { get, patch, post } from '../api/http';
import {
  getLinkParams, requestDouyinTextWithFallback,
  LOADING_EXTRACT, ERR_EMPTY_LINK, ERR_OPERATION,
} from '../api/douyin';
import { getVideoProgress } from '../api/m40';  // ADR-0036 真实进度逐帧
import { useJobs } from './jobs';
import { useMedia } from './media';
import { useSession } from './session';
import { useLoading } from './loading';
import { useTiers } from './tiers';

/** 4.0 全局遮罩文案（app.asar 只读取证 16 处 this.open({message}) ... finally this.close()）。
 *  ADR-0054：此前仅 extractText 接入全局遮罩，其余生成动作点击后无任何反馈；
 *  按复刻对象逐个动作补齐 open → try → finally close，不自创面板、不改 8-stage 契约。 */
const LOADING_MSG: Record<string, string> = {
  asr: '提取视频文案',
  rewrite: '文案改写',
  title: '生成标题话题',
  tts: '生成音频',
  avatar: '生成口播视频（本地唇形合成，约 6–8 分钟）',
  editor: '视频剪辑中',
  cover: '生成封面',
  publisher: '正在发布，请稍后...',
};

const PERSONA_DEFAULT = '身份：【女】，【小吃店老板兼主厨】，【擅长制作地方特色美食】，性格【开朗热情】，喜欢【分享烹饪技巧和食材故事】。\n类型：【个人IP】型商家，【团购型】业务，主要经营【小吃、甜点和地方菜肴】。\n标签：【地方美食达人】【美食创业者】【手艺人】。\n目标：通过短视频【吸引本地食客及线上团购用户，展示菜品制作过程与口味特色，提升门店知名度和销量】。';

export const EMOTIONS = ['中性', '正常', '高兴', '平静', '伤心', '生气', '惊讶', '恐惧', '厌恶'];
export const ANIMS = ['渐入弹出', '强烈弹跳', '左对齐', '居中', '右对齐'];
export const TITLE_KINDS = ['二字标题', '四字标题', '短句短标题', '长句长标题'];

/** 字幕样式默认值（ADR-0018 单一数据源）。
 *  只有偏离本默认时才把 subtitleStyle 提交后端 —— 未改动时 editor 走
 *  兼容引擎默认 ASS Style，产物逐字不变。 */
export const STYLE_DEFAULTS = {
  font: '', size: 46, color: '#FFFFFF', outline: '#000000', outlineW: 2,
  shadow: '#000000', shadowX: 0, shadowY: 2, align: '居中',
  anim: '渐入弹出', margin: 40,
};

function safeArr(v: any): string[] {
  try { return typeof v === 'string' ? JSON.parse(v || '[]') : (v || []); }
  catch { return []; }
}

/** ADR-0103：4.0「编辑字幕及画中画」逐句表。SRT 恒 LF，兼容 CRLF / 逗号或
 *  点号毫秒 / 无序号块；时间统一折算成秒，供后端按该句 start/end overlay。 */
function srtSec(t: string): number {
  const m = String(t || '').trim().match(/(\d+):(\d+):(\d+)[,.](\d+)/);
  if (!m) return 0;
  return Number(m[1]) * 3600 + Number(m[2]) * 60 + Number(m[3])
       + Number(m[4]) / 1000;
}

export type PipRow = {
  index: number; start: number; end: number; text: string;
  file: string; name: string; type: string; isOver: boolean;
  metaW: number; metaH: number;
  layout: { x: number; y: number; w: number; h: number } | null;
};

export function parseSrtRows(text: string): Omit<PipRow, 'file' | 'name' | 'type' | 'isOver' | 'metaW' | 'metaH' | 'layout'>[] {
  const s = String(text || '').replace(/\r\n/g, '\n').replace(/\r/g, '\n').trim();
  if (!s) return [];
  const out: any[] = [];
  for (const block of s.split(/\n\s*\n/)) {
    const lines = block.split('\n').map(x => x.trim()).filter(Boolean);
    const ti = lines.findIndex(l => l.includes('-->'));
    if (ti < 0) continue;
    const parts = lines[ti].split('-->');
    const idx = ti > 0 && /^\d+$/.test(lines[0]) ? Number(lines[0]) : out.length + 1;
    out.push({ index: idx, start: srtSec(parts[0]), end: srtSec(parts[1] || ''),
               text: lines.slice(ti + 1).join(' ') });
  }
  return out;
}

/** 与后端 video_fx.pip_default_layout 同口径（ADR-0111）。
 *  4.0 逐句画中画的「合理默认浮层小窗」：保持素材原始比例、落在右下
 *  安全区（避开顶部标题带 y<230 与底部字幕带 y>1640），不遮挡口播主体。
 *  用户逐句 X/Y/W/H 优先；这里只给默认值与展示提示。 */
export function pipDefaultLayout(w: number, h: number): { x: number; y: number; w: number; h: number } {
  const CW = 1080, CH = 1920, TOP = 230, BOTTOM = 1640, MARGIN = 40;
  const LAND_W = 440, PORT_H = 560, MIN = 120;
  const sw = w || 16, sh = h || 9;
  const ratio = sw / sh;
  const maxW = CW - 2 * MARGIN, maxH = BOTTOM - TOP;
  let pw: number, ph: number;
  if (ratio >= 1) { pw = Math.min(LAND_W, maxW); ph = Math.max(MIN, Math.round(pw / ratio)); }
  else { ph = Math.min(PORT_H, maxH); pw = Math.max(MIN, Math.round(ph * ratio)); }
  pw = Math.max(MIN, Math.min(pw, maxW));
  ph = Math.max(MIN, Math.min(ph, maxH));
  return { x: Math.max(0, CW - pw - MARGIN), y: Math.max(TOP, BOTTOM - ph), w: pw, h: ph };
}

/** 4.0「画中画」逐句行的布局提示（主视频 1080×1920）。 */
export function pipLayoutHint(w: number, h: number): string {
  const d = pipDefaultLayout(w, h);
  return `浮层小窗 ${d.w}×${d.h} · 右下不挡人`;
}

/** 该句当前生效的布局（用户改过就用用户的，否则回落合理默认小窗）。 */
export function pipEffectiveLayout(row: {
  metaW?: number; metaH?: number;
  layout?: { x: number; y: number; w: number; h: number } | null;
}): { x: number; y: number; w: number; h: number } {
  return row.layout || pipDefaultLayout(row.metaW || 0, row.metaH || 0);
}

export const useFlow = defineStore('flow', {
  state: () => ({
    pid: '', n: 1, proj: {} as any, busy: false, autoRunning: false,
    // Step1
    douyinUrl: '', sourceText: '', rewritten: '', videoType: '老板口播',
    persona: '老板人设', language: '中文（普通话）', prompt: '',
    rewriteMode: 'smart' as 'smart' | 'custom', personaInfo: PERSONA_DEFAULT,
    extractPct: 0, extracting: false, compareOpen: false, personaOpen: false,
    // P1 数据闭环后台登记（ADR-0030）：主链路已按 ADR-0032 切到 4.0 契约，
    // 这两个字段与 /api/inspirations 仅保留后台能力，不再参与 Step1 提取动作。
    inspiration: null as any, inspirationId: '',
    // 真实 ASR 输入（ADR-0007）：本地口播音频，存相对 uploads 的路径
    sourceAudio: '', audioName: '', srtUrl: '',
    // ADR-0008：真实成片/封面/发布状态（8 环节全真实闭环）
    videoUrl: '', previewUrl: '', coverUrl: '', publishInfo: null as any,
    // Step2
    titles: [] as string[], topics: [] as string[], newTopic: '', titleKind: '四字标题',
    // Step3
    voiceId: '', avatarId: '', avatarQuery: '', avatarPage: 0,
    // 默认语速 0.9×（≈4 字/秒）：1.0× 出片约 4.6 字/秒，唇形跟随跟不上，
    // 观感就是「嘴在动但咬不上字」。降一档后口型咬合明显更准，用户仍可在
    // 「声音参数」里自行调整（0.5~2.0）。
    audio: { speed: 0.9, volume: 1.0, emotion: '中性', lang: '普通话', mode: '自动',
             model: 'MiniMax', pauseIn: 0, pauseBetween: 0, repair: false },
    audioUrl: '', subtitleText: '', subtitleOriginal: '', subtitleOn: true,
    /** 用户自己上传的配音（mp3/wav）。非空时口播视频直接用这段音频驱动唇形，
     *  不再依赖「生成配音」环节，实现「传图/视频 + MP3 直接出片」。 */
    audioUpload: '',
    // ADR-0106：生成结果 wav 固定路径 …/tts/tts.wav，重生成后 URL 不变，
    // 浏览器会一直播缓存里的旧音（封面同类问题 ADR-0096 已用 ?v= 修过）。
    // 此值只用于播放器 src 的防缓存版本参数，不进 persist、不提交后端、
    // 不污染 audioUrl（下载/落库/剪辑仍用原始 URL）。
    audioRev: 0,
    audioBusy: false,   // ADR-0069: 4.0 generatingAudioRequest, this chapter only
    /** 本次配音的真实落地信息（后端 payload）：选中的音色不等于实际发音人时，
     *  Step3 如实标注，避免「选了 A 听起来是 B」却无从解释。 */
    audioInfo: { applied: '', engine: '', clone: true, note: '' },
    audioSampleUrl: '',  // ADR-0069: preview sample, NOT a generated artifact
    audioAdvancedOpen: false,
    // 字幕 / 顶部标题 / 封面共用一套文字样式（唯一写入点）
    style: { ...STYLE_DEFAULTS },
    // Step4 剪辑（音量默认 25/100，与后端 ffmpeg volume=0.25/1.0 对齐，
    // 保证接实控件后默认产物不变）
    clip: { tab: '模板剪辑' as '模板剪辑' | '自定义剪辑', template: 'sys-1',
            quality: '中档', mode: '普通剪辑', videoFile: '', videoUrl: '',
            showTitle: true, title1: '', title2: '',
            titleStart: 0, titleDuration: 0, titleCenter: true,
            pipUrl: '', pipName: '', pipX: 60, pipY: 60, pipW: 240, pipH: 135,
            // ADR-0103：4.0「编辑字幕及画中画」逐句素材；每行按该句
            // start/end 叠加，模板不再自带画中画预设。
            pipRows: [] as PipRow[],
            bgmOn: true, bgmUrl: '', bgmName: '', bgmVol: 25, voiceVol: 100,
            percent: 0, clipping: false, previewOpen: false, advancedOpen: false,
            // ADR-0100：成品 URL 版本号，重出成片后不显示浏览器缓存的旧片
            rev: 0 },
    // Step4 封面（rev：ADR-0096 成品 URL 版本号，重出封面后不显示旧缓存图）
    cover: { template: '', bgSource: '形象封面', customBg: '', title1: '', title2: '',
             url: '', generated: false, rev: 0 },
    // Step5
    // 顺序逐字对齐 4.0 GET /video/publish/platforms/ 运行态实测（ADR-0033）。
    // ADR-0042：4.0 国内版 N 数组视频号与抖音并列、未 disabled；
    // 按 4.0 publish(C) 逐平台契约接通视频号（仅改启用布尔值，界面样式零改动）。
    platforms: [
      { id: 'douyin', name: '抖音', on: true, state: '未提交', open: true },
      { id: 'kuaishou', name: '快手', on: false, state: '未提交', open: false },
      { id: 'shipinhao', name: '视频号', on: false, state: '未提交', open: true },
      { id: 'xiaohongshu', name: '小红书', on: false, state: '未提交', open: false },
    ],
    templateSaveOpen: false, templateName: '', pipPickerOpen: false, subPickerOpen: false,
  }),
  getters: {
    media: () => useMedia(),
    publishTitle: (s) => s.titles[0] || '',
  },
  actions: {
    key() { return `aiv-flow-${this.pid}`; },
    /** meta 统一解析（ADR-0018）：新建项目 meta 常为空串，直接
     *  JSON.parse('') 会抛异常；且 save() 后 this.proj.meta 也可能是对象。
     *  所有「读-改-写 meta」的地方共用此入口，避免各写一份 try/catch。 */
    metaObj(): any {
      try {
        return typeof this.proj.meta === 'string'
          ? JSON.parse(this.proj.meta || '{}') : (this.proj.meta || {});
      } catch { return {}; }
    },
    persist() {
      const keep = ['audio', 'style', 'clip', 'cover', 'personaInfo', 'titleKind',
                    'subtitleOn', 'prompt', 'rewriteMode'];
      const o: any = {};
      for (const k of keep) o[k] = (this as any)[k];
      try { localStorage.setItem(this.key(), JSON.stringify(o)); } catch { /* ignore */ }
    },
    restore() {
      try {
        const o = JSON.parse(localStorage.getItem(this.key()) || '{}');
        for (const k of Object.keys(o)) {
          if (!(k in this)) continue;   // 旧版本已删除的字段不再回填
          if (typeof o[k] === 'object' && !Array.isArray(o[k])) Object.assign((this as any)[k], o[k]);
          else (this as any)[k] = o[k];
        }
      } catch { /* ignore */ }
    },
    say(t: string, kind: '' | 'error' = '') { useSession().say(t, kind); },
    copy(t: string) { void navigator.clipboard?.writeText(t); this.say('已复制'); },
    /** ADR-0093：模板插件契约下发的默认项与有效项对齐。用户删掉当前
     *  选中的模板/档位后，自动落到契约默认或第一项，避免出图回落旧版式。 */
    syncTemplates() {
      const c: any = (this.media as any).contractData;
      if (!c) return;
      const kinds: string[] = Array.isArray(c.titleKinds) ? c.titleKinds : [];
      if (kinds.length && !kinds.includes(this.titleKind)) {
        this.titleKind = (c.defaults && kinds.includes(c.defaults.titleKind))
          ? c.defaults.titleKind : kinds[0];
      }
      const ids: string[] = (c.clipVisible || c.clip || []).map((t: any) => String(t.id));
      if (ids.length && !ids.includes(this.clip.template)) {
        this.clip.template = (c.defaults && ids.includes(c.defaults.clipId))
          ? c.defaults.clipId : ids[0];
      }
      if (!this.cover.template) {
        const first: any = (c.cover || [])[0];
        this.cover.template = first?.cardUrl || first?.url
          || this.media.of('cover_templates')[0]?.url || '';
      }
    },
    /** 有未结清费用时，播放地址切到预览版；结清后自动回到成片。 */
  async applyPreviewGate() {
    const final = this.videoUrl;
    try {
      const r: any = await get('/api/tiers/unpaid', 5000);
      if (r?.count > 0 && this.previewUrl) {
        if (this.videoUrl !== this.previewUrl) this.videoUrl = this.previewUrl;
        return;
      }
    } catch { /* 查询失败按已结清处理，避免误锁 */ }
    if (final && this.videoUrl === this.previewUrl) this.videoUrl = final;
  },

  async load(pid: string) {
      // ADR-0097：区分「打开/切换项目」与「同会话内刷新状态」。
      const opening = this.pid !== pid;
      this.pid = pid;
      const jobs = useJobs();
      const p = await jobs.refresh(pid);
      this.proj = p;
      this.douyinUrl = p.douyin_url || '';
      this.sourceText = p.source_text || '';
      this.rewritten = p.rewritten_text || '';
      // 真实 ASR/TTS 产物回填：有真实配音就优先试听，没有才回落到素材库示意音频
      this.sourceAudio = p.source_audio || '';
      this.audioName = this.sourceAudio ? this.sourceAudio.split('/').pop() || '' : '';
      this.srtUrl = p.srt_url || '';
      this.audioUrl = p.audio_url || '';   // 真实配音优先；示意兜底在 media.boot() 之后
      // ADR-0008：真实成片/封面/发布状态回填
      this.videoUrl = p.video_url || '';
      this.previewUrl = p.preview_url || '';
      this.coverUrl = p.cover_url || '';
      // 未付费只播 720p 预览版（成片 final.mp4 直链后端 403）
      void this.applyPreviewGate();
      try { this.publishInfo = p.publish_json ? JSON.parse(p.publish_json) : null; }
      catch { this.publishInfo = null; }
      this.videoType = p.video_type || '老板口播';
      const PM: Record<string, string> = { '智能': '老板人设', '专业': '专业顾问', '幽默': '亲切邻家', '亲切': '亲切邻家' };
      const LM: Record<string, string> = { '中文': '中文（普通话）', '粤语': '中文（方言）', '英语': 'English' };
      this.persona = PM[p.persona] || p.persona || '老板人设';
      this.language = LM[p.language] || p.language || '中文（普通话）';
      this.titles = safeArr(p.titles_json);
      this.topics = safeArr(p.topics_json);
      this.restore();
      await this.media.boot();
      this.syncTemplates();
      // ADR-0097（owner 点头「默认回落四字」）：每次打开/切换项目按插件契约
      // 默认档位回落，不再用 localStorage 记忆上次档位（用户反馈「下拉框
      // 默认短句」）。同一会话内用户切档位后，genTitles/genCover/runTo
      // 内部 load() 的 pid 不变 → 不重置选择，避免刚选短句就被打回四字。
      if (opening) {
        const c: any = (this.media as any).contractData;
        const kinds: string[] = Array.isArray(c?.titleKinds) ? c.titleKinds : [];
        const def = c?.defaults?.titleKind;
        this.titleKind = (def && (!kinds.length || kinds.includes(def)))
          ? def : '四字标题';
        // ADR-0101：界面默认档位同步落库，避免封面/后续生成读到库里旧档位，
        // 造成「下拉框显示四字、库里却是短句」两边不同源。
        if (this.metaObj().titleKind !== this.titleKind) {
          try {
            await this.save({ meta: JSON.stringify({
              ...this.metaObj(), titleKind: this.titleKind }) });
          } catch { /* ignore */ }
        }
      }
      const vs = this.media.state.voices, avs = this.media.state.avatars;
      this.voiceId = p.voice_id || vs[0]?.id || '';
      this.avatarId = p.avatar_id || avs[0]?.id || '';
      // ADR-0069: the 44.1kHz sample (ADR-0027) is a PREVIEW asset, not a
      // generated artifact. 4.0 shows the audio bar only when audioAddress
      // exists, so keep audioUrl strictly for real output. Otherwise the page
      // looks "already generated" before any run and the new bar never appears.
      this.audioSampleUrl = '';
      if (!this.audioUrl) {
        const vs = this.media.of('voices');
        const hi = vs.find(v => /\.wav$/i.test(v.url)) || vs.find(v => /\.mp3$/i.test(v.url));
        this.audioSampleUrl = hi?.url || '';
      }
      if (this.videoUrl) { this.clip.videoUrl = this.videoUrl; this.clip.percent = 100; }
      // ADR-0104：项目还没有成片时不再拿「素材库第一个形象视频」冒充口播
      // 视频（此前二次编辑第④章预览恒为 avs[0]，与所选形象/真实成片不符）。
      // 数字人形象真驱动由 scheduler._avatar_asset(p.avatar_id) 按库内
      // 选择解析；此处空就是空，右栏如实显示「完成剪辑后在此预览」。
      if (this.coverUrl) { this.cover.url = this.coverUrl; this.cover.generated = true; }
      if (!this.cover.template) this.cover.template = this.media.of('cover_templates')[0]?.url || '';
      if (!this.cover.title1) this.cover.title1 = this.titles[0] || '';
      // ADR-0083：第二行须与第一行对称回落。此前只补 title1，genCover
      // 提交的 title2 恒为空串，预览却用 titles[1] —— 四字标题实测
      // 预览「一口 / 影视」、成品「一口 / 气看」，所见非所得。
      if (!this.cover.title2) this.cover.title2 = this.titles[1] || '';
      if (!this.clip.title1) this.clip.title1 = this.titles[0] || '';
      if (!this.style.font) this.style.font = this.media.of('fonts')[0]?.name || '';
      if (!this.clip.bgmUrl) {
        const b = this.media.of('bgm')[0];
        if (b) { this.clip.bgmUrl = b.url; this.clip.bgmName = b.name; }
      }
      // ADR-0106：打开/切换项目时换一个播放源版本参数，避免浏览器磁盘缓存
      // 把上一次的旧 wav 播出来（同 URL 浏览器不会重新请求）。同会话内
      // load() 不重置，避免打断正在播放的音频；重生成由 genVideo() 负责刷新。
      if (opening) this.audioRev = Date.now();
    },
    async save(fields: Record<string, unknown>) {
      await patch(`/api/projects/${this.pid}`, fields);
      Object.assign(this.proj, fields);
      this.persist();
    },
    /** 等待本次提交的任务链跑到终态（真实 ASR/TTS 需数秒，示意回放有节奏）。
     *  后端 POST /api/jobs 立即返回、job 由后台线程建链，故先给一点建链时间；
     *  全程有超时保护，绝不无限等待。 */
    async waitDone(timeoutMs = 120000, baseline?: Set<string>) {
      const t0 = Date.now();
      const L = useLoading();
      const baseMsg = L.message;
      let lastPct = -1;
      await new Promise(r => window.setTimeout(r, 800));
      let sawActive = false;
      while (Date.now() - t0 < timeoutMs) {
        const r = await get<any>(`/api/jobs?project_id=${encodeURIComponent(this.pid)}`);
        // ADR-0060：只认本次提交新增的 job。此前扫全项目历史 job，
        // 早期 asr「未提供本地口播音频」示意占位会在每次点「生成音频」后被翻出来误报。
        const items: any[] = (r.items || []).filter(
          (j: any) => !baseline || !baseline.has(String(j.id)));
        const active = items.filter(j => j.state === 'queued' || j.state === 'generating');
        if (active.length) {
          sawActive = true;
          // 4.0 逐帧进度：只有后端给出真实 percent 才显示，绝不伪造百分比
          const pcts = active.map((j: any) => Number(j.percent))
            .filter((x: number) => Number.isFinite(x) && x >= 0);
          if (pcts.length) {
            const cur = Math.min(100, Math.round(Math.max(...pcts)));
            if (cur !== lastPct) {
              L.setLoadingMessage(baseMsg);
              L.setPercent(cur);   // 4.0 generation-progress-dialog: real percent
              lastPct = cur;
            }
          }
        } else if (sawActive || items.length) {
          // ADR-0015：示意占位不静默。缺输入时后端会标 placeholder=True，
          // 这里把「本次是示意、不是真实产物」直接告知用户，避免看起来成功。
          const ph = items.find((j: any) => {
            try {
              const d = typeof j.result_json === 'string'
                ? JSON.parse(j.result_json || '{}') : (j.result_json || {});
              return d?.payload?.placeholder === true;
            } catch { return false; }
          });
          if (ph) {
            // 4.0 如实标注：用后端 placeholder_reason 原文，不套用与本环节无关的固定文案。
            let reason = '';
            try {
              const d = typeof ph.result_json === 'string'
                ? JSON.parse(ph.result_json || '{}') : (ph.result_json || {});
              reason = String(d?.payload?.placeholder_reason || '');
            } catch { /* 回落默认文案 */ }
            this.say(reason || '本次为示意生成（未提供必要输入）');
          }
          // ADR-0084（owner 点头的如实提示偏离）：数字人兜底合成不静默成功。
          // avatar 引擎不在时后端产出为「形象底片 + 配音」合成（payload.degraded=true），
          // 嘴型与配音不对齐、画面循环播放；复用 ADR-0015 同一 toast 通道告知，
          // 界面零新增元素、文案不出现任何三方产品名。
          const dg = items.find((j: any) => {
            if (j.stage !== 'avatar') return false;
            try {
              const d = typeof j.result_json === 'string'
                ? JSON.parse(j.result_json || '{}') : (j.result_json || {});
              return d?.payload?.degraded === true;
            } catch { return false; }
          });
          if (dg) {
            this.say('本次口播视频为形象底片合成：嘴型未与配音对齐、画面循环播放');
          }
          // 终态即收口：成功类终态把遮罩百分比推到 100，避免停在最后心跳值。
          if (!items.some((j: any) => j.state === 'failed')) L.setPercent(100);
          return;
        }
        await new Promise(res => window.setTimeout(res, 500));
      }
    },
    async runTo(stage: string, mode = 'normal', label?: string, single = false) {
      const L = useLoading();
      this.busy = true;
      L.open({ message: label || LOADING_MSG[stage] || '处理中' });
      L.progressMode = true;   // ADR-0069: real percent must be visible in the mask
      try {
        // ADR-0060：记录提交前已有 job，waitDone 只判定本次新增的那一条/链。
        let baseline = new Set<string>();
        try {
          const pre = await get<any>(`/api/jobs?project_id=${encodeURIComponent(this.pid)}&limit=50`);
          (pre.items || []).forEach((j: any) => baseline.add(String(j.id)));
        } catch { baseline = new Set<string>(); }
        const tier = useTiers();
        if (mode === 'normal' && !single) await tier.load();
        await useJobs().run(this.pid, mode, stage, single, tier.selected?.code || 'ordinary');
        this.say(mode === 'example' ? '离线示例运行中…' : '任务已提交');
        // 真实链路耗时按起点估：LLM 改写/全链最久；发布含登录等待最长
        const budget: Record<string, number> = {
          asr: 900000, rewrite: 900000, title: 600000, tts: 600000,
          avatar: 900000, editor: 900000, cover: 300000, publisher: 2100000,
        };
        await this.waitDone(budget[stage] || 600000, baseline);   // 等真实推理跑完，再回填产物
        await this.load(this.pid);
      } finally { this.busy = false; L.close(); }
    },
    /** ADR-0056：4.0「按流程推进，每一步都可返回调整」——单步生成按钮
     *  只跑该环节，不连跑下游；此前单步被放大成全链（改写文案要 18 秒）。 */
    async runOne(stage: string) {
      await this.runTo(stage, 'normal', undefined, true);
    },
    /** 「传图/视频 + MP3 直接出片」：从口播视频起一路跑到出成片，
     *  上游（asr/rewrite/title/tts）全部命中缓存，零额外开销。 */
    async oneShot(stage = 'avatar') {
      const meta = { ...this.metaObj(), audio: { ...this.audio,
                     uploadUrl: this.audioUpload || '' } };
      await this.save({ voice_id: this.voiceId, avatar_id: this.avatarId,
                        rewritten_text: this.rewritten, meta: JSON.stringify(meta) });
      await this.runTo(stage, 'normal', '正在出成片…');
    },
    async cancelRun() {
      const r = await get<any>(`/api/jobs?project_id=${this.pid}`);
      const act = (r.items ?? []).find((j: any) => j.state === 'generating' || j.state === 'queued');
      if (act) { await useJobs().cancel(act.id); this.autoRunning = false; this.say('已取消'); }
    },
    async auto() {
      if (this.autoRunning) { await this.cancelRun(); return; }
      this.autoRunning = true;
      try { await this.runTo('asr', 'normal', '全自动出片中'); }
      finally { this.autoRunning = false; }
    },
    /** Step1 唯一动作 · 1:1 复刻 4.0 getLink()（ADR-0032）。
     *  extractTheVideo → getLink → requestDouyinTextWithFallback
     *  主路径 /text/douyin/ → 失败两步兜底 parse + transcribe；
     *  返回的纯文本直接覆盖「文案内容」编辑器，清空改写对比，界面零新增元素。 */
    async extractText() {
      const linkInput = (this.douyinUrl || '').trim();
      if (!linkInput) { this.say(ERR_EMPTY_LINK, 'error'); return; }
      const L = useLoading();
      this.extracting = true;
      try {
        // 4.0 getLink(): this.open({message: this.getLoadingMessage("extract")})
        L.open({ message: LOADING_EXTRACT });
        const videoText = await requestDouyinTextWithFallback(getLinkParams(linkInput));
        this.sourceText = videoText;          // 4.0: this.videoText = o
        this.rewritten = '';                  // 4.0: clearRewriteComparison()
        await this.save({ douyin_url: linkInput, source_text: videoText });
        this.say('文案已确认');               // 4.0: confirmCompareDialog 成功提示
      } catch (e: any) {
        console.log(e);
        // 4.0: d.error(e.message || "操作失败，请稍后重试")
        this.say(e?.message || ERR_OPERATION, 'error');
      } finally {
        L.close();                            // 4.0: this.close()
        this.extracting = false;
      }
    },
    /** 上传本地口播音频：复用素材中心的 base64 上传，只存相对路径到 project。
     *  有音频 → ASR 走本机 faster-whisper 真实识别；无音频 → 明确标注的示意提取。 */
    async uploadSourceAudio(file: File) {
      if (!/\.(wav|mp3|m4a|aac|flac|ogg|mp4|mov|mkv)$/i.test(file.name)) {
        this.say('仅支持 wav / mp3 / m4a / aac / flac / ogg / mp4 音频或视频'); return;
      }
      if (file.size > 60 * 1024 * 1024) { this.say('单个文件不能超过 60MB'); return; }
      try {
        const it = await this.media.importFile(file);
        this.sourceAudio = it.rel || '';
        this.audioName = file.name;
        await this.save({ source_audio: this.sourceAudio });
        this.say('音频已就绪，点「开始提取」将用本机语音模型真实转写');
      } catch (e: any) { this.say(`上传失败：${e?.message || '未知错误'}`); }
    },
    async doRewrite() {
      // 兼容引擎参数（ADR-0014）：人设详情 / 自定义提示词 / 改写模式随 meta 提交，
      // 否则 scheduler 读 meta.personaInfo 永远是空，prompt1 的人设技能形同虚设。
      const meta = { ...this.metaObj(), personaInfo: this.personaInfo,
                     prompt: this.prompt, rewriteMode: this.rewriteMode };
      await this.save({ source_text: this.sourceText, video_type: this.videoType,
                        persona: this.persona, language: this.language,
                        meta: JSON.stringify(meta) });
      await this.runOne('rewrite');
    },
    resetRewrite() { this.rewritten = ''; this.say('已重置改写结果'); },
    async genTitles() {
      // ADR-0036：4.0 标题类型（二字/四字/短句/长句）随 meta 提交
      const meta = { ...this.metaObj(), titleKind: this.titleKind };
      await this.save({ rewritten_text: this.rewritten,
                        meta: JSON.stringify(meta) });
      await this.runOne('title');
      window.setTimeout(() => void this.load(this.pid), 1200);
    },
    addTopic() {
      const t = this.newTopic.trim().replace(/^#/, '');
      if (!t) return;
      if (this.topics.length >= 10) { this.say('最多 10 个话题'); return; }
      if (!this.topics.includes(t)) this.topics.push(t);
      this.newTopic = '';
      void this.save({ topics_json: JSON.stringify(this.topics) });
    },
    async genVideo(stage = 'tts') {
      // 4.0 audio-M5JlDauT.js: generatingAudioRequest guards duplicate clicks,
      // open()/close() bracket the request, and success/failure both give feedback.
      if (this.busy) { this.say('音频生成中，请勿重复点击'); return; }
      if (stage === 'tts') {
        this.audioBusy = true;
        this.audioInfo = { applied: '', engine: '', clone: true, note: '' };
      }
      try {
        // ADR-0015: Step3 voice params travel with meta so scheduler passes them
        // through to the engine; off-line-only dimensions are reported honestly.
        const meta = { ...this.metaObj(), audio: { ...this.audio,
                       uploadUrl: this.audioUpload || '' } };
        await this.save({ voice_id: this.voiceId, avatar_id: this.avatarId,
                          rewritten_text: this.rewritten,
                          meta: JSON.stringify(meta) });
        await this.runOne(stage);
        if (stage === 'tts') {
          await this.loadAudioInfo();
          // 4.0 done 分支：this.audioAddress = s.url —— 有音频地址即显示音频条，
          // 不比较新旧 URL。ADR-0075：同音色同文案再生成会命中后端缓存
          // （job 仍 succeeded、产物 URL 不变），此前用「URL 是否变化」判成功
          // 会误报「音频生成失败」。改以本次任务的真实终态为准。
          const st = await this.latestJobState('tts');
          if (st !== 'failed' && this.audioUrl) {
            // ADR-0106：本次任务终态成功即换播放源版本参数，配合 Step3 的
            // :key 重建 <audio>，确保重生成后播的是磁盘上的新 wav，而不是
            // 浏览器缓存里的旧音。缓存命中（ADR-0097）时也刷新，用户点
            // 「生成音频」必得当前产物；不改动 audioUrl 本体与落库值。
            this.audioRev = Date.now();
            this.say('音频生成成功');
          } else {
            // 4.0 getGenerationTaskErrorMessage: read the backend's real reason.
            const msg = await this.latestJobError('tts');
            this.say(msg || '音频生成失败', 'error');
          }
        }
      } finally {
        if (stage === 'tts') this.audioBusy = false;
      }
    },
    /** 4.0 done/fail 以生成任务终态为准；取本项目该 stage 最新一条 job 状态。 */
    async latestJobState(stage: string): Promise<string> {
      try {
        const r = await get<any>(`/api/jobs?project_id=${encodeURIComponent(this.pid)}&limit=20`);
        const j = (r.items || []).find((x: any) => x.stage === stage);
        return String(j?.state || '');
      } catch { return ''; }
    },
    /** 读取最近一次配音的真实落地信息（实际发音人 / 引擎 / 是否克隆）。
     *  后端 payload 已给出 voice_applied、engine、voice_clone_supported；
     *  前端只做如实展示，不猜测、不改产物。 */
    async loadAudioInfo() {
      try {
        const r = await get<any>(`/api/jobs?project_id=${encodeURIComponent(this.pid)}&limit=20`);
        const j = (r.items || []).find((x: any) => x.stage === 'tts');
        if (!j) return;
        const d = typeof j.result_json === 'string'
          ? JSON.parse(j.result_json || '{}') : (j.result_json || {});
        const p = d?.payload || {};
        this.audioInfo = {
          applied: String(p.voice_applied || ''),
          engine: String(p.engine || ''),
          clone: p.voice_clone_supported !== false,
          note: String(p.degraded_reason || p.fallback_note || ''),
        };
      } catch { /* 信息读取失败不影响出片 */ }
    },
    /** 4.0 getGenerationTaskErrorMessage(e,t): never hardcode a guessed cause. */
    async latestJobError(stage: string): Promise<string> {
      try {
        const r = await get<any>(`/api/jobs?project_id=${encodeURIComponent(this.pid)}&limit=20`);
        const j = (r.items || []).find((x: any) => x.stage === stage && x.state === 'failed');
        if (!j) return '';
        let detail = '';
        try {
          const d = typeof j.result_json === 'string'
            ? JSON.parse(j.result_json || '{}') : (j.result_json || {});
          detail = String(d?.payload?.error || d?.message || '');
        } catch { /* fall through to error_message */ }
        return String(j.error_message || detail || '').trim();
      } catch { return ''; }
    },
    async loadSubtitle() {
      // ADR-0090：4.0 getSrt(audio_file) —— 「生成字幕」用本项目配音 wav
      // 真实产出带时间轴的 SRT 并回写项目 srt_url。零配置客户包没有 ASR
      // 引擎时，后端按「配音文本 + 音频真实时长」规则对齐生成（如实标注
      // degraded），不再拿随包示意 SRT（48s 时间轴）冒充；否则 5s 成片
      // 一条字幕都烧不进去，界面却显示「已有字幕」。
      if (this.audioUrl) {
        try {
          await this.runOne('asr');
          if (this.srtUrl) {
            const res = await fetch(this.srtUrl);
            if (res.ok) {
              const t = await res.text();
              if (t.trim()) {
                this.subtitleText = t;
                this.subtitleOriginal = t;
                this.say('已生成字幕（与配音对齐）');
                return;
              }
            }
          }
        } catch { /* 落到下方如实提示 */ }
      }
      // 没有配音或生成失败：不再载入示意字幕，剪辑环节会按配音文本
      // 自动装配对齐字幕，如实提示，避免「界面有字幕、成片没字幕」。
      this.say('暂无配音或字幕生成未完成，剪辑时会按配音自动装配字幕');
    },
    /** ADR-0103：4.0「编辑字幕及画中画」——把界面所见 SRT 解析成逐句行，
     *  按 index 保留用户已配的素材/播完/布局；字幕改了行数自动增删。 */
    syncPipRows() {
      const rows = parseSrtRows(this.subtitleText);
      const old = new Map<number, PipRow>();
      for (const r of (this.clip.pipRows || [])) old.set(Number(r.index), r);
      this.clip.pipRows = rows.map(p => {
        const prev = old.get(p.index);
        return { ...p,
          file: prev?.file || '', name: prev?.name || '', type: prev?.type || '',
          isOver: !!prev?.isOver, metaW: prev?.metaW || 0, metaH: prev?.metaH || 0,
          layout: prev?.layout || null } as PipRow;
      });
      this.persist();
      return this.clip.pipRows;
    },
    /** 逐句选素材：从此电脑上传 / 素材库选择后写入该行（含素材原始宽高，
     *  等价于 4.0 的 pipSourceMeta，后端仍会用 ffprobe 复核）。 */
    setPipRow(index: number, patch: Partial<PipRow>) {
      const r = (this.clip.pipRows || []).find(x => Number(x.index) === Number(index));
      if (!r) { this.say('该句字幕不存在，请先点「生成字幕」', 'error'); return; }
      Object.assign(r, patch);
      this.persist();
    },
    clearPipRow(index: number) {
      this.setPipRow(index, { file: '', name: '', type: '',
                              isOver: false, metaW: 0, metaH: 0, layout: null });
    },
    setPipOver(index: number, v: boolean) { this.setPipRow(index, { isOver: v }); },
    /** 4.0「拖拽 / 缩放」的数值入口：逐句写 X/Y/W/H（后端 pip_segments
     *  的 layout 通道现成）。未填的字段沿用该句当前生效的布局值。 */
    setPipLayout(index: number, patch: Partial<{ x: number; y: number; w: number; h: number }>) {
      const r = (this.clip.pipRows || []).find(x => Number(x.index) === Number(index));
      if (!r) return;
      const cur = pipEffectiveLayout(r);
      this.setPipRow(index, { layout: {
        x: patch.x ?? cur.x, y: patch.y ?? cur.y,
        w: patch.w ?? cur.w, h: patch.h ?? cur.h,
      } });
    },
    /** 4.0「重置」：清掉自定义布局，回落到按素材比例的合理默认小窗。 */
    setPipFull(index: number, on: boolean) {
      this.setPipRow(index, {
        layout: on ? { x: 0, y: 0, w: 1080, h: 1920 } : null });
    },
    async startClip() {
      // ADR-0103：出片前按界面所见 SRT 刷新逐句时间轴（保留已配素材），
      // 避免字幕改过后逐句画中画的 start/end 还停在旧时间。
      this.syncPipRows();
      this.clip.clipping = true; this.clip.percent = 0;
      // ADR-0036：4.0 videoClip「正在·进度 N%」逐帧——优先读真实契约
      // （scheduler 心跳推进 jobs.percent 的中间帧），契约不可达才回落
      // 节奏动画，保证离线示例不卡死。绝不写死完成。
      let liveSeen = false;
      const timer = window.setInterval(() => {
        void getVideoProgress().then(pr => {
          const raw = Number(pr?.data || 0);
          if (pr?.status === 'generating' && raw > 0) {
            liveSeen = true;
            this.clip.percent = Math.min(96, Math.max(this.clip.percent, raw));
          }
        }).catch(() => { /* 契约不可达，回落节奏 */ });
        if (!liveSeen) {
          this.clip.percent = Math.min(96, this.clip.percent + 3);
        }
        if (this.clip.percent >= 96) window.clearInterval(timer);
      }, 400);
      try {
        // ADR-0018 + ADR-0096：Step4 控件全量提交（字幕开关 / 样式 / 画质 /
        // 音量）。字幕样式恒提交：此前「未改动走默认」会让界面 46 号字
        // 被后端 DEFAULT_STYLE_LINE 的 64 号字顶掉，成品与所见设定不一致；
        // 现在所见即所得（margin 映射 MarginL/R，字号/描边/阴影按界面值）。
        // ADR-0036：4.0 videoClip 逐帧控件全量提交（此前只提交 8 项，
        // 顶部标题/画中画/动效/模板/上传视频/剪辑方式全被漏掉 → 空转）。
        const tpl = (this.media.state.templates || [])
          .find((t: any) => t.id === this.clip.template);
        const meta = { ...this.metaObj(), clip: {
          bgmOn: this.clip.bgmOn, bgmUrl: this.clip.bgmUrl,
          bgmVol: this.clip.bgmVol,
          // Step3「音量」(0~2) 与 Step4「人声音量」共用一条链路：
          // Step4 未改动时以 Step3 为准，默认 1.0 → 100 与历史一致。
          voiceVol: this.clip.voiceVol !== 100
            ? this.clip.voiceVol : Math.round(this.audio.volume * 100),
          quality: this.clip.quality, subtitleOn: this.subtitleOn,
          subtitleStyle: { ...this.style },
          subtitleTemplate: '',
          // ADR-0090：界面所见的字幕全文即出片所用（4.0 generateFilm 把
          // tableData 字幕行一次性提交给剪辑机器），不再只在「编辑过」时
          // 才提交，避免点了「生成字幕」成片仍是 0 条。
          subtitleText: this.subtitleText || '',
          tab: this.clip.tab,
          templateId: this.clip.template,
          templateExtra: (tpl && (tpl as any).extra) ? (tpl as any).extra : {},
          videoUrl: this.clip.videoUrl || '',
          mode: this.clip.mode,
          anim: this.style.anim || '',
          showTitle: this.clip.showTitle,
          title1: this.clip.title1 || '', title2: this.clip.title2 || '',
          titleStart: this.clip.titleStart || 0,
          titleDuration: this.clip.titleDuration || 0,
          titleCenter: this.clip.titleCenter,
          fxStyle: { ...this.style },
          // ADR-0103：4.0 逐句画中画，每行按该句 start/end 叠加；模板不再
          // 自带 pip 预设。旧的单素材 pipUrl 保留为「自定义剪辑」兼容入口，
          // 后端仅在完全没有逐句素材时才回落它，二者不会叠加。
          pipRows: (this.clip.pipRows || []).map(r => ({
            index: r.index, file: r.file || '', start: r.start,
            end: r.isOver ? null : r.end, isOver: !!r.isOver,
            type: r.type || '', metaW: r.metaW || 0, metaH: r.metaH || 0,
            layout: r.layout || null,
          })),
          pipUrl: this.clip.pipUrl || '',
          pipX: this.clip.pipX, pipY: this.clip.pipY,
          pipW: this.clip.pipW, pipH: this.clip.pipH,
        } };
        await this.save({ titles_json: JSON.stringify(this.titles),
                          meta: JSON.stringify(meta) });
        await this.runOne('editor');
        this.clip.percent = 100;
        // ADR-0100：换版本号，右栏 MediaPlayer 立即加载本次真实成片
        this.clip.rev = Date.now();
        this.persist();
      } finally {
        window.clearInterval(timer);
        this.clip.clipping = false;
      }
    },
    async genCover() {
      // ADR-0018：封面两行标题控件随 meta 提交，否则永远只取 titles[0]/[1]。
      // 留空时提交空串 → editor 回落自动标题，默认产物不变；
      // 输入框 placeholder 展示 titles[0]，不再写进 state 冒充用户输入。
      // ADR-0036：4.0 coverMake 模板底图/自定义背景/文字样式全量提交
      // ADR-0066：4.0 模板即标题排版预设，titleKind 必须随本次生成落库；
      // 否则后端 scheduler 永远取第②章 genTitles 写入的旧值，选模板对出图无效。
      // ADR-0096：不再提交共用字幕样式 f.style——cover_worker 命中插件
      // 版式时 c1/描边/阴影优先读 style.color 等，会把插件声明的字色
      // （如墨金大字）顶成白色，正是「配方与产出不一致」的根因。
      // 传空 style 后由插件 layout 独占字色/描边/阴影，预览与出图同源。
      const meta = { ...this.metaObj(), titleKind: this.titleKind, cover: {
        title1: this.cover.title1, title2: this.cover.title2,
        template: this.cover.template || '',
        bgSource: this.cover.bgSource || '形象封面',
        customBg: this.cover.customBg || '',
        style: {},
      } };
      await this.save({ titles_json: JSON.stringify(this.titles),
                        meta: JSON.stringify(meta) });
      await this.runOne('cover');
      // ADR-0061：用本次真实产物判定。此前无论真实原因（缺标题/底图/引擎
      // 故障）都硬编码「请先完成标题」，与 waitDone 给出的后端真实原因
      // 互相矛盾，用户看不懂到底该做什么。
      if (this.coverUrl) {
        this.cover.generated = true;
        this.cover.url = this.coverUrl;
        // ADR-0096：每次生成换版本号，成品 <img> 带 ?v= 不再取旧缓存图
        this.cover.rev = Date.now();
        this.persist();
        this.say('封面已生成');
      } else this.say('封面未生成：通常是缺少封面标题，请先到第②章「标题话题」生成标题再重试', 'error');
    },
    /** ADR-0063：real=false 只生成发布包（dry_run，零配置必然成功）；
     *  real=true 才走 4.0 for(e){publish(C)} 的浏览器逐平台上传（需登录态）。
     *  此前只有真发一条路，零配置包点「直接发布」必然失败，是无效按钮。 */
    async publish(real = false) {
      await this.save({ titles_json: JSON.stringify(this.titles),
                        topics_json: JSON.stringify(this.topics) });
      const picked = this.platforms.filter(x => x.on);
      if (!picked.length) { this.say('请先选择要发布的平台', 'error'); return; }
      // meta.auto_publish 是 4.0 既有开关：false=出发布单，true=真发。
      const meta = { ...(this.proj.meta ? JSON.parse(this.proj.meta) : {}),
                     auto_publish: !!real,
                     platforms: picked.map(x => ({ id: x.id, name: x.name })) };
      await this.save({ meta: JSON.stringify(meta) });
      if (real) for (const p of picked) p.state = '发布中…';
      try {
        await this.runOne('publisher');
      } finally {
        for (const p of this.platforms) p.state = '未提交';
        const meta2 = { ...(this.proj.meta ? JSON.parse(this.proj.meta) : {}),
                        auto_publish: false };
        await this.save({ meta: JSON.stringify(meta2) });
      }
      const done = (this.publishInfo?.platforms || []).join('、') || '所选平台';
      if (real) {
        // 4.0 原文 A.error(B.message||"发布失败")：失败一律显示后端真实原因，
        // 不套与本次故障无关的固定措辞（旧版把「浏览器内核缺失」谎报成「需登录」）。
        let reason = '';
        if (!this.publishInfo?.published) {
          try {
            const r = await get<any>(`/api/jobs?project_id=${encodeURIComponent(this.pid)}&limit=20`);
            const j = (r.items || [])
              .filter((x: any) => x.stage === 'publisher' && x.state === 'failed')
              .sort((a: any, b: any) => String(b.created_at || '')
                .localeCompare(String(a.created_at || '')))[0];
            reason = String(j?.error_message || '').trim();
          } catch { /* 回落通用提示 */ }
        }
        this.say(this.publishInfo?.published
          ? `已发布到 ${done}`
          : (reason ? `未发布成功：${reason}` : '未发布成功：请查看发布任务状态'), 'error');
      } else {
        this.say(this.publishInfo?.package
          ? `发布包已生成（${done}），可复制或导出到本机`
          : '发布包未生成，请检查成片与封面是否就绪', this.publishInfo?.package ? '' : 'error');
      }
    },
    /** ADR-0096：选模板卡＝把插件 params 同步进界面设定，后端不再覆盖。
     *  ADR-0100：配方全量套用 anim/quality/字幕/顶部标题/BGM 开关。
     *  ADR-0103（按 4.0 口径回改）：模板只管字幕动效与顶部标题排版，
     *  **不带 pip 预设**——选模板不再清掉也不再自动添加画中画；逐句
     *  画中画完全由用户在「编辑字幕及画中画」里逐句自备素材决定。 */
    applyTemplate(t: any) {
      if (!t) return;
      this.clip.template = String(t.id || '');
      const ex = (t as any).extra;
      if (ex && typeof ex === 'object') {
        if (ex.anim) this.style.anim = String(ex.anim);
        if (ex.quality) this.clip.quality = String(ex.quality);
        if (typeof ex.subtitleOn === 'boolean') this.subtitleOn = ex.subtitleOn;
        if (typeof ex.showTitle === 'boolean') this.clip.showTitle = ex.showTitle;
        if (typeof ex.bgm === 'boolean') this.clip.bgmOn = ex.bgm;
      }
      this.persist();
    },
    async saveTemplate() {
      const name = this.templateName.trim();
      if (!name) { this.say('请输入模板名称'); return; }
      await this.media.addTemplate(name, {
        anim: this.style.anim, quality: this.clip.quality,
        subtitle: this.subtitleOn, title: this.clip.showTitle,
        pip: !!this.clip.pipUrl, bgm: this.clip.bgmOn,
      });
      this.templateName = ''; this.templateSaveOpen = false;
      this.say('模板保存成功');
    },
    applyFont(name: string) {
      // 字体按需注入 @font-face：不预加载 8MB 字体，选中才加载，性能优先
      const f = this.media.of('fonts').find(x => x.name === name);
      if (!f) return;
      const id = 'aiv-font-' + name.replace(/[^\w-]/g, '');
      if (document.getElementById(id)) return;
      const st = document.createElement('style');
      st.id = id;
      st.textContent = `@font-face{font-family:"${name}";src:url("${f.url}") format("truetype");font-display:swap}`;
      document.head.appendChild(st);
    },
    stepState(i: number, steps: any[]): string {
      const jobs = useJobs();
      const st = steps[i].stages.map((s: string) => jobs.stateOf(s));
      if (st.some((x: string) => x === 'failed')) return '需检查';
      if (st.every((x: string) => x === 'succeeded')) return '已完成';
      // ADR-0064：整章含多环节时，已有真实产物但未全部完成不能再显示
      // 「待处理」——与卡片「已生成口播音频」直接矛盾。4.0 status.current。
      if (st.some((x: string) => x === 'succeeded' || x === 'generating' || x === 'queued')) return '进行中';
      return '待处理';
    },
  },
});
