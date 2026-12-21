/** 素材与配置中心（ADR-0005）：真实素材目录 + 可写状态 + CRUD。 */
import { defineStore } from 'pinia';
import { del, get, post } from '../api/http';

export interface Asset {
  id: string; group: string; name: string; file: string; ext: string;
  size: number; url: string; orientation?: string; editable?: boolean; rel?: string;
}
export interface Entity { id: string; name: string; [k: string]: any }

/** ADR-0093：模板插件契约。前后端唯一真源是后端 GET /api/media/templates；
 *  此处仅保留「旧包 / 契约不可达」时的历史回落，保证零配置包不白屏。 */
const FB_KINDS = ['二字标题', '四字标题', '短句短标题', '长句长标题'];
const FB_LAYOUTS: Record<string, any> = {
  '二字标题':   { size: 250, lines: 1, y: [800], x: [0], split: 'single2' },
  '四字标题':   { size: 250, lines: 2, y: [645, 944], x: [-14, 0], split: 'four2x2' },
  '短句短标题': { size: 130, lines: 2, y: [748, 920], x: [-14, 0], split: 'twoLine' },
  '长句长标题': { size: 115, lines: 2, y: [748, 896], x: [-14, 0], split: 'twoLine' },
};
export const FALLBACK_CONTRACT: any = {
  schema: 'v1', source: 'fallback',
  defaults: { clipId: 'sys-1', titleKind: '四字标题' },
  canvas: { w: 1080, h: 1920 },
  clip: [], clipVisible: [], cover: [],
  titleKinds: FB_KINDS, layouts: FB_LAYOUTS,
  previews: Object.fromEntries(FB_KINDS.map(k => [k, { fs: FB_LAYOUTS[k].size, ys: FB_LAYOUTS[k].y }])),
  designBgs: {}, count: { clip: 0, clipVisible: 0, cover: 0 },
};

export const useMedia = defineStore('media', {
  state: () => ({
    loaded: false,
    catalog: {
      count: 0, groups: {} as Record<string, Asset[]>, items: [] as Asset[],
      fonts: [] as Asset[], cover_templates: [] as Asset[], voices: [] as Asset[],
      bgm: [] as Asset[], pip: [] as Asset[], subtitles: [] as Asset[], icons: [] as Asset[],
    },
    // ADR-0093：随 catalog 一次下发的模板插件契约（含 clip/cover 全部参数）
    contractData: null as any,
    state: {
      guide_done: false,
      config: {} as Record<string, any>,
      watermark: {} as Record<string, any>,
      templates: [] as Entity[],
      voices: [] as Entity[],
      avatars: [] as Entity[],
    },
  }),
  getters: {
    of: (s) => (group: string): Asset[] => s.catalog.groups[group] ?? [],
    /** 契约（含回落）；后端不可达时返回历史 4 档，界面不白屏。 */
    templates: (s): any => s.contractData || FALLBACK_CONTRACT,
    titleKinds: (s): string[] => {
      const t: any = s.contractData || FALLBACK_CONTRACT;
      return Array.isArray(t.titleKinds) && t.titleKinds.length
        ? t.titleKinds : FALLBACK_CONTRACT.titleKinds;
    },
    /** 剪辑模板可见 id（4.0 isHiddenTemplate 由插件 visible 字段决定）。 */
    clipVisibleIds: (s): string[] => {
      const t: any = s.contractData || FALLBACK_CONTRACT;
      const ids = (t.clipVisible || t.clip || []).map((x: any) => String(x.id));
      return ids.length ? ids : ['sys-1', 'sys-2', 'sys-4'];
    },
    /** 封面模板卡：优先插件（带版式/预览/样张），回落素材目录。 */
    coverPlugins: (s): any[] => {
      const t: any = s.contractData || FALLBACK_CONTRACT;
      if (t.source === 'plugins' && Array.isArray(t.cover) && t.cover.length) return t.cover;
      return (s.catalog.groups['cover_templates'] || []).map((a, i) => ({
        id: a.id, name: a.name, titleKind: FALLBACK_CONTRACT.titleKinds[i] || a.name,
        desc: '', order: i + 1, cardUrl: a.url, url: a.url,
      }));
    },
    layoutOf: (s) => (kind: string): any =>
      (s.contractData?.layouts || FALLBACK_CONTRACT.layouts)[kind] || null,
    previewOf: (s) => (kind: string): any =>
      (s.contractData?.previews || FALLBACK_CONTRACT.previews)[kind] || null,
  },
  actions: {
    async boot() {
      if (this.loaded) return;
      const [c, st] = await Promise.all([
        get<any>('/api/media/catalog'), get<any>('/api/media/state'),
      ]);
      this.catalog = c;
      // ADR-0093：契约随 catalog 下发；旧包无该字段时保持 null → 组件走回落
      this.contractData = c?.templates || null;
      this.state = st;
      this.loaded = true;
    },
    async reload() { this.loaded = false; await this.boot(); },
    async save() {
      await post('/api/media/state', { state: JSON.parse(JSON.stringify(this.state)) });
    },
    async patchConfig(patch: Record<string, any>) {
      Object.assign(this.state.config, patch);
      await this.save();
    },
    async addTemplate(name: string, extra: Record<string, any> = {}) {
      const r = await post<any>('/api/media/templates', { name, extra });
      this.state.templates = r.templates;
    },
    async delTemplate(id: string) {
      const r = await del<any>(`/api/media/templates/${encodeURIComponent(id)}`);
      this.state.templates = r.templates;
    },
    async addVoice(name: string, extra: Record<string, any> = {}) {
      const r = await post<any>('/api/media/voices', { name, extra });
      this.state.voices = r.voices;
    },
    async delVoice(id: string) {
      const r = await del<any>(`/api/media/voices/${encodeURIComponent(id)}`);
      this.state.voices = r.voices;
    },
    async addAvatar(name: string, extra: Record<string, any> = {}) {
      const r = await post<any>('/api/media/avatars', { name, extra });
      this.state.avatars = r.avatars;
      return this.state.avatars[this.state.avatars.length - 1] || null;
    },
    async delAvatar(id: string) {
      const r = await del<any>(`/api/media/avatars/${encodeURIComponent(id)}`);
      this.state.avatars = r.avatars;
    },
    /** 形象性别：显式设置后后端不再按名称推断覆盖（男脸配女声的根源修复）。 */
    async setAvatarGender(id: string, gender: string) {
      const r = await post<any>(
        `/api/media/avatars/${encodeURIComponent(id)}/gender`, { gender });
      this.state.avatars = r.avatars;
      return this.state.avatars;
    },
    async importFile(file: File): Promise<Asset> {
      const b64 = await new Promise<string>((resolve, reject) => {
        const fr = new FileReader();
        fr.onload = () => resolve(String(fr.result).split(',')[1] ?? '');
        fr.onerror = () => reject(new Error('读取文件失败'));
        fr.readAsDataURL(file);
      });
      const r = await post<any>('/api/media/import', {
        name: file.name, data_b64: b64, group: 'uploads',
      });
      await this.reload();
      return r.item;
    },
    async rename(rel: string, name: string) {
      await post('/api/media/rename', { rel, name });
      await this.reload();
    },
    async remove(rel: string) {
      await del(`/api/media/asset?rel=${encodeURIComponent(rel)}`);
      await this.reload();
    },
    async subtitle(file: string) {
      return get<any>(`/api/media/subtitle?file=${encodeURIComponent(file)}`);
    },
  },
});
