/** 五章制作流程共享状态（ADR-0005 · 设计宗旨：单一数据源、不堆砌、不重复造轮子）。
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

const PERSONA_DEFAULT = '身份：【女】，【小吃店老板兼主厨】，【擅长制作地方特色美食】，性格【开朗热情】，喜欢【分享烹饪技巧和食材故事】。\n类型：【个人IP】型商家，【团购型】业务，主要经营【小吃、甜点和地方菜肴】。\n标签：【地方美食达人】【美食创业者】【手艺人】。\n目标：通过短视频【吸引本地食客及线上团购用户，展示菜品制作过程与口味特色，提升门店知名度和销量】。';

export const EMOTIONS = ['中性', '正常', '高兴', '平静', '伤心', '生气'];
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
    videoUrl: '', coverUrl: '', publishInfo: null as any,
    // Step2
    titles: [] as string[], topics: [] as string[], newTopic: '', titleKind: '四字标题',
    // Step3
    voiceId: '', avatarId: '', avatarQuery: '', avatarPage: 0,
    // 默认值与兼容引擎调用保持一致（speed=1 / 无额外停顿 / 不超分），
    // 保证「默认行为完全不变」；只有用户显式调整才透传生效。
    audio: { speed: 1.0, volume: 1.0, emotion: '中性', lang: '普通话', mode: '自动',
             model: 'MiniMax', pauseIn: 0, pauseBetween: 0, repair: false },
    audioUrl: '', subtitleText: '', subtitleOriginal: '', subtitleOn: true,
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
            bgmOn: true, bgmUrl: '', bgmName: '', bgmVol: 25, voiceVol: 100,
            percent: 0, clipping: false, previewOpen: false, advancedOpen: false },
    // Step4 封面
    cover: { template: '', bgSource: '形象封面', customBg: '', title1: '', title2: '',
             url: '', generated: false },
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
    say(t: string) { useSession().say(t); },
    copy(t: string) { void navigator.clipboard?.writeText(t); this.say('已复制'); },
    async load(pid: string) {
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
      this.coverUrl = p.cover_url || '';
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
      const vs = this.media.state.voices, avs = this.media.state.avatars;
      this.voiceId = p.voice_id || vs[0]?.id || '';
      this.avatarId = p.avatar_id || avs[0]?.id || '';
      // 兜底只取 44.1kHz 高清音色示例：audio_outputs 里那份 22.05kHz / 310s 的
      // 开发期遗留 TTS 产物高频上限仅 11kHz，听感发闷，不能当默认试听源（ADR-0027）。
      if (!this.audioUrl) {
        const vs = this.media.of('voices');
        const hi = vs.find(v => /\.wav$/i.test(v.url)) || vs.find(v => /\.mp3$/i.test(v.url));
        this.audioUrl = hi?.url || '';
      }
      if (this.videoUrl) { this.clip.videoUrl = this.videoUrl; this.clip.percent = 100; }
      if (!this.clip.videoUrl) this.clip.videoUrl = avs[0]?.video || '';
      if (this.coverUrl) { this.cover.url = this.coverUrl; this.cover.generated = true; }
      if (!this.cover.template) this.cover.template = this.media.of('cover_templates')[0]?.url || '';
      if (!this.cover.title1) this.cover.title1 = this.titles[0] || '';
      if (!this.clip.title1) this.clip.title1 = this.titles[0] || '';
      if (!this.style.font) this.style.font = this.media.of('fonts')[0]?.name || '';
      if (!this.clip.bgmUrl) {
        const b = this.media.of('bgm')[0];
        if (b) { this.clip.bgmUrl = b.url; this.clip.bgmName = b.name; }
      }
    },
    async save(fields: Record<string, unknown>) {
      await patch(`/api/projects/${this.pid}`, fields);
      Object.assign(this.proj, fields);
      this.persist();
    },
    /** 等待本次提交的任务链跑到终态（真实 ASR/TTS 需数秒，示意回放有节奏）。
     *  后端 POST /api/jobs 立即返回、job 由后台线程建链，故先给一点建链时间；
     *  全程有超时保护，绝不无限等待。 */
    async waitDone(timeoutMs = 120000) {
      const t0 = Date.now();
      await new Promise(r => window.setTimeout(r, 800));
      let sawActive = false;
      while (Date.now() - t0 < timeoutMs) {
        const r = await get<any>(`/api/jobs?project_id=${encodeURIComponent(this.pid)}`);
        const items: any[] = r.items || [];
        const active = items.filter(j => j.state === 'queued' || j.state === 'generating');
        if (active.length) sawActive = true;
        else if (sawActive || items.length) {
          // ADR-0015：示意占位不静默。缺输入时后端会标 placeholder=True，
          // 这里把「本次是示意、不是真实产物」直接告知用户，避免看起来成功。
          const ph = items.find((j: any) => {
            try {
              const d = typeof j.result_json === 'string'
                ? JSON.parse(j.result_json || '{}') : (j.result_json || {});
              return d?.payload?.placeholder === true;
            } catch { return false; }
          });
          if (ph) this.say('本次为示意占位（未提供必要输入）：请上传口播音频或粘贴原文案后重跑');
          return;
        }
        await new Promise(res => window.setTimeout(res, 500));
      }
    },
    async runTo(stage: string, mode = 'normal') {
      this.busy = true;
      try {
        await useJobs().run(this.pid, mode, stage);
        this.say(mode === 'example' ? '离线示例运行中…' : '任务已提交');
        // 真实链路耗时按起点估：LLM 改写/全链最久；发布含登录等待最长
        const budget: Record<string, number> = {
          asr: 900000, rewrite: 900000, title: 600000, tts: 600000,
          avatar: 900000, editor: 900000, cover: 300000, publisher: 2100000,
        };
        await this.waitDone(budget[stage] || 600000);   // 等真实推理跑完，再回填产物
        await this.load(this.pid);
      } finally { this.busy = false; }
    },
    async cancelRun() {
      const r = await get<any>(`/api/jobs?project_id=${this.pid}`);
      const act = (r.items ?? []).find((j: any) => j.state === 'generating' || j.state === 'queued');
      if (act) { await useJobs().cancel(act.id); this.autoRunning = false; this.say('已取消'); }
    },
    async auto() {
      if (this.autoRunning) { await this.cancelRun(); return; }
      this.autoRunning = true;
      await this.runTo('asr');
      this.say('全自动执行中（点击取消全自动）');
    },
    /** Step1 唯一动作 · 1:1 复刻 4.0 getLink()（ADR-0032）。
     *  extractTheVideo → getLink → requestDouyinTextWithFallback
     *  主路径 /text/douyin/ → 失败两步兜底 parse + transcribe；
     *  返回的纯文本直接覆盖「文案内容」编辑器，清空改写对比，界面零新增元素。 */
    async extractText() {
      const linkInput = (this.douyinUrl || '').trim();
      if (!linkInput) { this.say(ERR_EMPTY_LINK); return; }
      this.extracting = true;
      this.say(LOADING_EXTRACT);
      try {
        const videoText = await requestDouyinTextWithFallback(getLinkParams(linkInput));
        this.sourceText = videoText;          // 4.0: this.videoText = o
        this.rewritten = '';                  // 4.0: clearRewriteComparison()
        await this.save({ douyin_url: linkInput, source_text: videoText });
        this.say('文案已确认');               // 4.0: confirmCompareDialog 成功提示
      } catch (e: any) {
        console.log(e);
        this.say(e?.message || ERR_OPERATION);
      } finally {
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
      await this.runTo('rewrite');
    },
    resetRewrite() { this.rewritten = ''; this.say('已重置改写结果'); },
    async genTitles() {
      // ADR-0036：4.0 标题类型（二字/四字/短句/长句）随 meta 提交
      const meta = { ...this.metaObj(), titleKind: this.titleKind };
      await this.save({ rewritten_text: this.rewritten,
                        meta: JSON.stringify(meta) });
      await this.runTo('title');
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
      // ADR-0015 补充：Step3「声音参数」的情感/停顿/生成方式此前只写
      // localStorage，后端零接收，属于控件空转。随 meta 提交，scheduler
      // 的 tts/avatar 按此透传给兼容引擎；兼容引擎离线时这些参数不生效（SAPI 无情感），
      // 但会写进 payload 如实标注，不伪装成已生效。
      const meta = { ...this.metaObj(), audio: { ...this.audio } };
      await this.save({ voice_id: this.voiceId, avatar_id: this.avatarId,
                        rewritten_text: this.rewritten,
                        meta: JSON.stringify(meta) });
      await this.runTo(stage);
    },
    async loadSubtitle() {
      // 优先使用真实 ASR 产出的 SRT（ADR-0007），没有才回落到素材库示意字幕
      if (this.srtUrl) {
        try {
          const res = await fetch(this.srtUrl);
          if (res.ok) {
            this.subtitleText = await res.text();
            this.subtitleOriginal = this.subtitleText;
            this.say('已载入真实识别字幕 SRT'); return;
          }
        } catch { /* 落到示意字幕 */ }
      }
      const f = this.media.of('subtitles')[0];
      if (!f) { this.say('暂无字幕素材'); return; }
      const r = await this.media.subtitle(f.file);
      this.subtitleText = r.text;
      this.subtitleOriginal = this.subtitleText;
      this.say('已载入字幕 SRT');
    },
    async startClip() {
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
        // ADR-0018：Step4 控件全量提交（字幕开关 / 样式 / 画质 / 音量）。
        // 样式只在偏离默认时提交，未改动时 editor 回落默认 ASS，
        // 默认产物逐字不变；不接实的控件见 capabilities.json。
        const styleChanged = JSON.stringify(this.style) !== JSON.stringify(STYLE_DEFAULTS);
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
          subtitleStyle: styleChanged ? { ...this.style } : null,
          subtitleTemplate: '',
          // 仅当用户确实改过 SRT 才提交全文，默认仍用 ASR 原件
          subtitleText: this.subtitleText !== this.subtitleOriginal
            ? this.subtitleText : '',
          tab: this.clip.tab,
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
          pipUrl: this.clip.pipUrl || '',
          pipX: this.clip.pipX, pipY: this.clip.pipY,
          pipW: this.clip.pipW, pipH: this.clip.pipH,
        } };
        await this.save({ titles_json: JSON.stringify(this.titles),
                          meta: JSON.stringify(meta) });
        await this.runTo('editor');
        this.clip.percent = 100;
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
      const meta = { ...this.metaObj(), cover: {
        title1: this.cover.title1, title2: this.cover.title2,
        template: this.cover.template || '',
        bgSource: this.cover.bgSource || '形象封面',
        customBg: this.cover.customBg || '',
        style: { ...this.style },
      } };
      await this.save({ titles_json: JSON.stringify(this.titles),
                        meta: JSON.stringify(meta) });
      await this.runTo('cover');
      if (this.coverUrl) {
        this.cover.generated = true;
        this.cover.url = this.coverUrl;
        this.say('封面已生成');
      } else this.say('封面生成失败，请先完成标题');
    },
    async publish() {
      await this.save({ titles_json: JSON.stringify(this.titles),
                        topics_json: JSON.stringify(this.topics) });
      // 真实发布：meta.auto_publish=true → publisher stage 打开持久化浏览器，
      // 按 4.0 for(e){ publish(C) } 逐平台自动上传（登录一次后免扫码）。
      // ADR-0042：抖音/视频号已接通，其余如实记录未接通；完成后关掉开关。
      const meta = { ...(this.proj.meta ? JSON.parse(this.proj.meta) : {}),
                     auto_publish: true,
                     platforms: this.platforms.filter(x => x.on)
                       .map(x => ({ id: x.id, name: x.name })) };
      await this.save({ meta: JSON.stringify(meta) });
      for (const p of this.platforms.filter(x => x.on)) p.state = '发布中…';
      try {
        await this.runTo('publisher');
      } finally {
        for (const p of this.platforms) p.state = '未提交';
        const meta2 = { ...(this.proj.meta ? JSON.parse(this.proj.meta) : {}),
                        auto_publish: false };
        await this.save({ meta: JSON.stringify(meta2) });
      }
      const done = (this.publishInfo?.platforms || []).join('、') || '所选平台';
      this.say(this.publishInfo?.published
        ? `已发布到 ${done}` : `发布未完成，可重试（${done}）`);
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
      if (st.some((x: string) => x === 'generating' || x === 'queued')) return '进行中';
      if (st.every((x: string) => x === 'succeeded')) return '已完成';
      return '待处理';
    },
  },
});
