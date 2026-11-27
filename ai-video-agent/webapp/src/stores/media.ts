/** 素材与配置中心（ADR-0005）：真实素材目录 + 可写状态 + CRUD。 */
import { defineStore } from 'pinia';
import { del, get, post } from '../api/http';

export interface Asset {
  id: string; group: string; name: string; file: string; ext: string;
  size: number; url: string; orientation?: string; editable?: boolean; rel?: string;
}
export interface Entity { id: string; name: string; [k: string]: any }

export const useMedia = defineStore('media', {
  state: () => ({
    loaded: false,
    catalog: {
      count: 0, groups: {} as Record<string, Asset[]>, items: [] as Asset[],
      fonts: [] as Asset[], cover_templates: [] as Asset[], voices: [] as Asset[],
      bgm: [] as Asset[], pip: [] as Asset[], subtitles: [] as Asset[], icons: [] as Asset[],
    },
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
  },
  actions: {
    async boot() {
      if (this.loaded) return;
      const [c, st] = await Promise.all([
        get<any>('/api/media/catalog'), get<any>('/api/media/state'),
      ]);
      this.catalog = c;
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
    },
    async delAvatar(id: string) {
      const r = await del<any>(`/api/media/avatars/${encodeURIComponent(id)}`);
      this.state.avatars = r.avatars;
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
