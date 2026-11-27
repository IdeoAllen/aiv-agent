/** 运行记录与交付台账：历史任务 + 节点级明细 + 49 项验收清单。 */
import { useEffect, useState } from 'react';
import { api } from '../api/client';
import auditRaw from '../data/fields.audit.json';
import { useGraphStore } from '../store/useGraphStore';

interface AuditItem {
  id: number; name: string; origin: string; serves: string;
  verdict: string; status: 'mapped' | 'adapted' | 'phase2'; mappedTo: string;
}
const audit = auditRaw as unknown as {
  title: string; source: string; note: string;
  statusLabels: Record<string, string>; items: AuditItem[];
};

interface JobRow { id: string; graph_id: string; trigger_mode: string;
  aggregate_state: string; state: string; created_at: string; finished_at?: string }

export function PublishHistoryPage() {
  const st = useGraphStore();
  const [jobs, setJobs] = useState<JobRow[]>([]);
  const [detail, setDetail] = useState<{
    job: Record<string, unknown>;
    node_runs: Record<string, unknown>[];
    events: Record<string, unknown>[];
  } | null>(null);
  const [filter, setFilter] = useState<'all' | AuditItem['status']>('all');

  const refresh = async () => {
    try { const r = await api.listJobs(); setJobs(r.items as unknown as JobRow[]); }
    catch { st.notify('后端离线，运行记录暂不可用', 'warn'); }
  };
  useEffect(() => { void refresh(); }, []);

  const open = async (id: string) => {
    try { setDetail(await api.jobStatus(id) as unknown as typeof detail); }
    catch (e) { st.notify(`读取详情失败：${String(e)}`, 'err'); }
  };

  const counts = {
    mapped: audit.items.filter((i) => i.status === 'mapped').length,
    adapted: audit.items.filter((i) => i.status === 'adapted').length,
    phase2: audit.items.filter((i) => i.status === 'phase2').length,
  };
  const shown = filter === 'all' ? audit.items : audit.items.filter((i) => i.status === filter);

  return (
    <div className="page">
      <div className="page-head">
        <h2>运行记录与交付台账</h2>
        <p>离线示例回放同样会落库，方便逐节点核对六态、缓存命中与失败重试。</p>
      </div>

      <div className="cards">
        <div className="card ok"><div className="k">一期已承接字段</div><div className="v">{counts.mapped}</div>
          <div className="d">由节点画布 / 配置面板 / 授权门直接承接</div></div>
        <div className="card"><div className="k">适配画布语义</div><div className="v">{counts.adapted}</div>
          <div className="d">保留能力但按 DAG 节点语义重做</div></div>
        <div className="card warn"><div className="k">明确推到二期</div><div className="v">{counts.phase2}</div>
          <div className="d">真实出片链路 / 产物预览 / Electron 安装包 / 小程序伴侣端</div></div>
        <div className="card"><div className="k">台账总数</div><div className="v">{audit.items.length}</div>
          <div className="d">{audit.source}</div></div>
      </div>

      <div className="panel">
        <h3>运行任务</h3>
        <div className="desc">
          <button className="btn sm" onClick={() => void refresh()}>刷新</button>
          <span style={{ marginLeft: 10 }}>共 {jobs.length} 条（最多 50 条）</span>
        </div>
        <table>
          <thead><tr><th>任务 ID</th><th>图 ID</th><th>触发模式</th><th>聚合状态</th><th>创建时间</th><th>操作</th></tr></thead>
          <tbody>
            {jobs.map((j) => (
              <tr key={j.id}>
                <td style={{ fontFamily: 'ui-monospace, Consolas, monospace', fontSize: 11 }}>{j.id}</td>
                <td style={{ fontSize: 11 }}>{j.graph_id}</td>
                <td>{j.trigger_mode}</td>
                <td style={{ color: j.aggregate_state === 'succeeded' ? 'var(--ok)' : 'var(--muted)' }}>
                  {j.aggregate_state}</td>
                <td style={{ fontSize: 11 }}>{j.created_at}</td>
                <td><button className="btn ghost sm" onClick={() => void open(j.id)}>节点明细</button></td>
              </tr>
            ))}
            {!jobs.length && <tr><td colSpan={6} style={{ color: 'var(--faint)' }}>
              暂无运行记录。回到画布点「离线回放」即可生成一条（零网络请求）。
            </td></tr>}
          </tbody>
        </table>
        {detail && (
          <div className="section">
            <h4>节点明细 · {String(detail.job.id || '')}</h4>
            <table>
              <thead><tr><th>节点</th><th>状态</th><th>次数</th><th>算力</th><th>服务商</th><th>缓存</th><th>错误码</th></tr></thead>
              <tbody>
                {detail.node_runs.map((r, i) => (
                  <tr key={i}>
                    <td style={{ fontSize: 11 }}>{String(r.node_id)}</td>
                    <td style={{ color: ['succeeded', 'cached'].includes(String(r.state)) ? 'var(--ok)' : 'var(--muted)' }}>{String(r.state)}</td>
                    <td>{String(r.attempt)}</td><td>{String(r.profile_source || '—')}</td>
                    <td>{String(r.provider || '—')}</td>
                    <td>{r.cache_hit ? '命中' : '—'}</td>
                    <td style={{ color: 'var(--err)' }}>{String(r.error_code || '—')}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <div className="panel">
        <h3>{audit.title}</h3>
        <div className="desc">{audit.note}</div>
        <div className="seg" style={{ marginBottom: 14, maxWidth: 480 }}>
          {(['all', 'mapped', 'adapted', 'phase2'] as const).map((f) => (
            <button key={f} className={filter === f ? 'on' : ''} onClick={() => setFilter(f)}>
              {f === 'all' ? `全部 ${audit.items.length}` : `${audit.statusLabels[f]} ${counts[f]}`}
            </button>
          ))}
        </div>
        <div className="audit-grid">
          {shown.map((i) => (
            <div className="audit-item" key={i.id}>
              <span className="tick" style={{ color:
                i.status === 'phase2' ? 'var(--warn)' : i.status === 'adapted' ? 'var(--accent)' : 'var(--ok)' }}>
                {i.status === 'phase2' ? '○' : i.status === 'adapted' ? '◐' : '●'}
              </span>
              <div>
                <strong>#{i.id} {i.name}</strong>
                <div style={{ color: 'var(--muted)', marginTop: 3, fontSize: 11 }}>{i.mappedTo}</div>
                <div style={{ color: 'var(--faint)', marginTop: 3, fontSize: 10 }}>
                  {audit.statusLabels[i.status]} · {i.origin}
                </div>
              </div>
            </div>
          ))}
        </div>
      </div>

      <div className="panel">
        <h3>交付闭环 · 一期边界</h3>
        <div className="desc">
          一期 = 配置灵活度优先：节点编排、Provider 自由切换、模型管理、授权门、离线示例回放全部可验收；
          端到端真实出片用离线示意素材占位。以下能力按用户拍板推到二期：
        </div>
        <ul className="err-list">
          <li>真实最简出片链路（本地 ollama Qwen 改写 + edge-tts 配音，或云 API 真实调用）</li>
          <li>Electron 安装包（下载即用）；一期为本机 FastAPI :8765 + 浏览器访问</li>
          <li>依附 Windows 的小程序伴侣端（pure API client，永不加载本地模型）</li>
          <li>成片预览 / 下载另存为 / 打开文件所在位置 / 真实发布执行</li>
        </ul>
      </div>
    </div>
  );
}
