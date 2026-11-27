/** 模型管理：服务商集中配置 / Key 加密存储 / 声明式测试连接 / 本机模型探测。 */
import { useEffect, useState } from 'react';
import { api } from '../api/client';
import type { ProviderInfo } from '../types';
import { ServiceStatusCards } from '../components/ServiceStatusCards';
import { useGraphStore } from '../store/useGraphStore';

interface Draft { key: string; endpoint: string; msg: string; kind: 'ok' | 'warn' | 'info' }

export function ModelManagerPage() {
  const st = useGraphStore();
  const [providers, setProviders] = useState<ProviderInfo[]>([]);
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  const [probe, setProbe] = useState<Record<string, unknown>>({});
  const [models, setModels] = useState<Record<string, unknown>[]>([]);
  const [policy, setPolicy] = useState('连接和余额按需检测，切换平台不会发送请求');

  const refresh = async () => {
    try {
      const r = await api.providers();
      setProviders(r.items);
      setPolicy(r.check_policy || policy);
      setDrafts((d) => {
        const next = { ...d };
        for (const p of r.items) if (!next[p.id])
          next[p.id] = { key: '', endpoint: p.base || '', msg: '', kind: 'info' };
        return next;
      });
    } catch { st.notify('后端不可用，无法读取服务商配置', 'warn'); }
  };

  useEffect(() => {
    void refresh();
    api.localProbe().then(setProbe).catch(() => {});
    api.modelList().then((r) => setModels(r.items)).catch(() => {});
  }, []);

  const patch = (id: string, p: Partial<Draft>) =>
    setDrafts((d) => ({ ...d, [id]: { ...(d[id] || { key: '', endpoint: '', msg: '', kind: 'info' }), ...p } }));

  const save = async (p: ProviderInfo) => {
    const d = drafts[p.id] || { key: '', endpoint: '' };
    try {
      const r = await api.saveProviderConfig(p.id, d.key, d.endpoint);
      patch(p.id, { msg: r.message, kind: 'ok', key: '' });
      st.notify(r.message, r.key_configured ? 'ok' : 'info');
      await refresh();
    } catch (e) { patch(p.id, { msg: String(e), kind: 'warn' }); }
  };

  const test = async (p: ProviderInfo) => {
    try {
      const r = await api.testConnection(p.id);
      patch(p.id, {
        msg: `${r.message}｜${r.sent_request ? '已发请求' : '未发任何请求'}｜端点 ${r.endpoint || '默认'}`,
        kind: r.ok ? 'ok' : 'warn',
      });
      st.notify(r.message, r.ok ? 'ok' : 'warn');
    } catch (e) { patch(p.id, { msg: String(e), kind: 'warn' }); }
  };

  return (
    <div className="page">
      <div className="page-head">
        <h2>模型管理</h2>
        <p>集中配置服务商、接口与密钥；节点画布里每个节点再单独选「本地模型 / 云 API → 服务商 → 模型」。切换平台不会发送请求。</p>
      </div>

      <ServiceStatusCards />

      <div className="panel">
        <h3>服务商与接口配置</h3>
        <div className="desc">
          {policy}。API Key 保存在本机加密存储中（Fernet，密钥由机器码派生）；
          <strong>留空表示保留已保存的凭证</strong>，不会覆盖、不会上传。
        </div>
        <table>
          <thead><tr>
            <th style={{ width: '17%' }}>服务商</th>
            <th style={{ width: '24%' }}>接入点 Endpoint</th>
            <th style={{ width: '22%' }}>API Key</th>
            <th style={{ width: '12%' }}>状态</th>
            <th>操作 / 回报</th>
          </tr></thead>
          <tbody>
            {providers.map((p) => {
              const d = drafts[p.id] || { key: '', endpoint: p.base || '', msg: '', kind: 'info' };
              return (
                <tr key={p.id}>
                  <td>
                    <strong>{p.name}</strong>
                    <div style={{ color: 'var(--faint)', fontSize: 10.5 }}>{p.id}</div>
                  </td>
                  <td><input className="inp" type="text" value={d.endpoint}
                    placeholder="留空使用默认接入点"
                    onChange={(e) => patch(p.id, { endpoint: e.target.value })} /></td>
                  <td><input className="inp" type="password" value={d.key}
                    placeholder={p.key_configured ? '已保存 · 留空保留' : '输入自己的密钥'}
                    onChange={(e) => patch(p.id, { key: e.target.value })} /></td>
                  <td>
                    <span className={`pill ${p.key_configured ? '' : 'warn'}`}
                      style={{ color: p.key_configured ? 'var(--ok)' : 'var(--warn)' }}>
                      <i className={`dot ${p.key_configured ? 'ok' : 'warn'}`} />
                      {p.key_configured ? '已配置' : '未配置'}
                    </span>
                  </td>
                  <td>
                    <div style={{ display: 'flex', gap: 6, marginBottom: 5 }}>
                      <button className="btn sm" onClick={() => void save(p)}>保存</button>
                      <button className="btn ghost sm" onClick={() => void test(p)}>测试连接</button>
                    </div>
                    {d.msg && <div style={{ fontSize: 10.5,
                      color: d.kind === 'ok' ? 'var(--ok)' : d.kind === 'warn' ? 'var(--warn)' : 'var(--muted)' }}>
                      {d.msg}</div>}
                  </td>
                </tr>
              );
            })}
            {!providers.length && <tr><td colSpan={5} style={{ color: 'var(--faint)' }}>
              未读取到服务商清单（后端离线时可用内置离线示例画布继续体验）。
            </td></tr>}
          </tbody>
        </table>
      </div>

      <div className="panel">
        <h3>本机模型探测</h3>
        <div className="desc">
          一期为<strong>声明式检测</strong>：只展示配置要求与推荐档位，不真的读显卡/显存/模型目录；
          真实硬件探测在二期 Electron 壳接入独立检测工具。
        </div>
        <div className="kv">
          <span className="k">推荐档位</span><span>{String(probe.recommended_tier || 'RTX 2060 / 6G / 16G 内存以上')}</span>
          <span className="k">最低档位</span><span>{String(probe.minimum_tier || 'GTX 1660 / 4G（可跑但慢，建议直接走云）')}</span>
          <span className="k">检测项</span>
          <span>{Object.entries((probe.requirements as Record<string, unknown>) || {
            gpu_vendor: 'nvidia', vram_gb_min: 8, ffmpeg_ok: true, ollama_ok: true,
          }).map(([k, v]) => `${k}=${String(v)}`).join(' · ')}</span>
        </div>
      </div>

      <div className="panel">
        <h3>按节点类型的可选实现</h3>
        <div className="desc">节点参数面板里的 Provider 下拉即来自这张表；本地/云能力与 capability.json 同源。</div>
        <table>
          <thead><tr><th>节点类型</th><th>实现键</th><th>本地</th><th>云 API</th><th>云服务商</th></tr></thead>
          <tbody>
            {models.map((m, i) => (
              <tr key={i}>
                <td style={{ fontFamily: 'ui-monospace, Consolas, monospace', fontSize: 11 }}>
                  {String(m.node_type)}</td>
                <td>{String(m.impl_key || '—')}</td>
                <td style={{ color: m.local ? 'var(--ok)' : 'var(--faint)' }}>{m.local ? '可用' : '—'}</td>
                <td style={{ color: m.cloud ? 'var(--accent)' : 'var(--faint)' }}>{m.cloud ? '可用' : '强制本地'}</td>
                <td style={{ color: 'var(--muted)', fontSize: 11 }}>
                  {(m.providers as string[] || []).join(' / ') || '—'}</td>
              </tr>
            ))}
            {!models.length && <tr><td colSpan={5} style={{ color: 'var(--faint)' }}>后端离线，清单暂不可用。</td></tr>}
          </tbody>
        </table>
      </div>
    </div>
  );
}
