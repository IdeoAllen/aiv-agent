/** 同源 API 客户端；dev 由 vite proxy 转发到 :8765，build 后由 FastAPI 静态托管同域。 */
import type {
  GraphJSON, NodeDefsResponse, ProviderInfo, ValidationIssue, ProgressEvent,
} from '../types';

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    ...init,
    headers: { 'Content-Type': 'application/json', ...(init?.headers || {}) },
  });
  if (!res.ok) {
    let detail: unknown;
    try { detail = await res.json(); } catch { detail = res.statusText; }
    throw new Error(`${res.status} ${typeof detail === 'string' ? detail : JSON.stringify(detail)}`);
  }
  return res.json() as Promise<T>;
}

const post = <T>(p: string, body: unknown) =>
  req<T>(p, { method: 'POST', body: JSON.stringify(body) });
const put = <T>(p: string, body: unknown) =>
  req<T>(p, { method: 'PUT', body: JSON.stringify(body) });

export interface GraphOut {
  id: string; name: string; schema_version: string; preset_key: string | null;
  is_example: boolean; created_at: string; updated_at: string; graph: GraphJSON;
}

export interface ActivateOut {
  ok: boolean; error_code?: string; message: string;
  tier?: string; expire_at?: string;
}

export interface LicenseStatus {
  activated: boolean; role?: string; tier?: string;
  expire_at?: string; machine_fp: string;
}

export const api = {
  health: () => req<{ ok: boolean; service: string; migrations: string[] }>('/api/health'),

  nodeDefs: () => req<NodeDefsResponse>('/api/graphs/node-defs'),
  presets: () => req<{ items: string[] }>('/api/graphs/presets'),
  preset: (key: string) => req<GraphJSON>(`/api/graphs/preset/${encodeURIComponent(key)}`),
  examples: () => req<{ items: string[] }>('/api/graphs/examples'),
  example: (name: string) => req<GraphJSON>(`/api/graphs/example/${encodeURIComponent(name)}`),

  listGraphs: () => req<{ items: GraphOut[] }>('/api/graphs'),
  getGraph: (id: string) => req<GraphOut>(`/api/graphs/${id}`),
  createGraph: (body: { name: string; preset_key?: string; graph?: GraphJSON; is_example?: boolean }) =>
    post<GraphOut>('/api/graphs', body),
  updateGraph: (id: string, body: { name?: string; graph?: GraphJSON; mark_dirty_nodes?: string[] }) =>
    put<GraphOut>(`/api/graphs/${id}`, body),
  deleteGraph: (id: string) => req<{ ok: boolean }>(`/api/graphs/${id}`, { method: 'DELETE' }),
  exportGraph: (id: string) => req<GraphJSON>(`/api/graphs/${id}/export`),
  importGraph: (graph: GraphJSON) =>
    post<{ ok: boolean; graph_id?: string; message: string; issues?: ValidationIssue[] }>(
      '/api/graphs/import', graph),

  startRun: (graph_id: string, mode: 'full' | 'example' = 'full', step_ms = 0) =>
    post<{ ok: boolean; mode: string; issues: ValidationIssue[] }>('/api/runs',
      { graph_id, mode, step_ms }),
  retryNode: (job_id: string, node_id: string) =>
    post<{ ok: boolean }>(`/api/runs/${job_id}/retry`, { node_id }),
  cancel: (job_id: string) => post<{ ok: boolean }>(`/api/runs/${job_id}/cancel`, {}),
  listJobs: () => req<{ items: Record<string, unknown>[] }>('/api/runs/jobs'),
  jobStatus: (id: string) => req<{
    job: Record<string, unknown>;
    node_runs: Record<string, unknown>[];
    events: ProgressEvent[];
  }>(`/api/runs/${id}`),

  providers: () => req<{
    default: string[]; extensible: string[]; items: ProviderInfo[];
    key_storage: string; check_policy: string;
  }>('/api/models/providers'),
  saveProviderConfig: (provider: string, api_key: string, endpoint = '') =>
    post<{ ok: boolean; key_configured: boolean; message: string }>('/api/models/config',
      { provider, api_key, endpoint }),
  testConnection: (provider: string) =>
    post<{ ok: boolean; endpoint: string; sent_request: boolean; message: string;
           action: string | null }>('/api/models/test-connection', { provider }),
  modelList: () => req<{ items: Record<string, unknown>[] }>('/api/models/list'),
  localProbe: () => req<Record<string, unknown>>('/api/models/local-probe'),
  capability: () => req<Record<string, unknown>>('/api/models/capability'),

  machineId: () => req<{ machine_fp: string; source: string }>('/api/license/machine-id'),
  activate: (code: string) => post<ActivateOut>('/api/license/activate', { code }),
  licenseStatus: () => req<LicenseStatus>('/api/license/status'),
};
