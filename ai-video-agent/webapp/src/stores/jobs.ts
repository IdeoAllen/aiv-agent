import { defineStore } from 'pinia';
import { get, post, openWs } from '../api/http';

export interface StageState {
  stage: string;
  state: string;
  percent: number | null;
  profile_source: string | null;
  provider: string | null;
  cache_hit: number;
  error_code: string | null;
  upstream_dirty: number;
}

export const STAGES = ['asr', 'rewrite', 'title', 'tts', 'avatar', 'editor', 'cover', 'publisher'] as const;
export const STAGE_ZH: Record<string, string> = {
  asr: '提取文案', rewrite: '文案仿写', title: '标题话题', tts: '配音',
  avatar: '数字人', editor: '视频剪辑', cover: '封面制作', publisher: '发布',
};

export const useJobs = defineStore('jobs', {
  state: () => ({
    stages: {} as Record<string, StageState>,   // 当前项目
    events: [] as any[],
    _ws: null as WebSocket | null,
    _project: '',
  }),
  actions: {
    connect() {
      if (this._ws) return;
      this._ws = openWs((e) => {
        // ADR-0117：多用户下后端已按 uid 分桶，这里再按 project_id 兜底过滤，
        // 避免同一账号多项目并行时 A 项目的进度被 B 项目的事件覆盖。
        const belongs = !e?.project_id || !this._project || e.project_id === this._project;
        if (e?.type === 'ProgressEvent' && e.project_ok !== false && belongs) {
          const st = this.stages[e.stage];
          if (st) {
            st.state = e.state;
            if (e.percent != null) st.percent = e.percent;
            if (e.profile) st.profile_source = e.profile;
            if (e.provider) st.provider = e.provider;
            st.cache_hit = e.cache_hit ? 1 : 0;
          }
        }
        this.events.push(e);
        if (this.events.length > 200) this.events.shift();
      });
    },
    async refresh(projectId: string) {
      if (this._project !== projectId) {
        this.stages = {};
        this._project = projectId;
      }
      const r = await get<any>(`/api/projects/${projectId}`);
      for (const s of r.stages ?? []) this.stages[s.stage] = s;
      return r;
    },
    async run(projectId: string, mode = 'normal', fromStage?: string, single = false,
              tierCode = 'ordinary') {
      return post('/api/jobs', { project_id: projectId, mode, from_stage: fromStage, single,
                                 tier_code: tierCode });
    },
    async retry(jobId: string) { return post(`/api/jobs/${jobId}/retry`); },
    async cancel(jobId: string) { return post(`/api/jobs/${jobId}/cancel`); },
    stateOf(stage: string): string {
      return this.stages[stage]?.state ?? 'not_started';
    },
    isDirty(stage: string): boolean {
      return !!this.stages[stage]?.upstream_dirty;
    },
  },
});
