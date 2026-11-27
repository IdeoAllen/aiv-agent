/** 管理员激活门：机器码 / 填码 / Ed25519 离线验签 / E1–E5 / 发码 SOP。 */
import { useEffect, useState } from 'react';
import { api, type ActivateOut, type LicenseStatus } from '../api/client';
import { useGraphStore } from '../store/useGraphStore';

const ERRORS = [
  { code: 'E1', name: '格式不正确', cause: '激活码不是 payload.signature 两段，或缺少必填字段 / 有效期格式错误' },
  { code: 'E2', name: '签名无效', cause: '被篡改、公钥未注入（占位）、或密钥对不匹配' },
  { code: 'E3', name: '已绑定其他设备', cause: '机器码与本机 CIM 指纹不一致（含已废止的 * 万能码）' },
  { code: 'E4', name: '已过期', cause: 'expire_at 早于本机当前时间（本地时钟校验，不联网对时）' },
  { code: 'E5', name: '需要管理员激活码', cause: 'payload.role != admin' },
];

export function LicenseGatePage() {
  const st = useGraphStore();
  const [machine, setMachine] = useState<{ machine_fp: string; source: string } | null>(null);
  const [status, setStatus] = useState<LicenseStatus | null>(null);
  const [code, setCode] = useState('');
  const [result, setResult] = useState<ActivateOut | null>(null);
  const [busy, setBusy] = useState(false);

  const refresh = async () => {
    try {
      setMachine(await api.machineId());
      const s = await api.licenseStatus();
      setStatus(s);
      st.setLicense(s.activated);
    } catch {
      st.notify('后端不可用，无法读取机器码（激活门需要本机 :8765）', 'warn');
    }
  };
  useEffect(() => { void refresh(); }, []);

  const activate = async () => {
    if (!code.trim()) { st.notify('请先粘贴管理员发来的激活码', 'warn'); return; }
    setBusy(true);
    try {
      const r = await api.activate(code.trim());
      setResult(r);
      st.notify(r.message, r.ok ? 'ok' : 'err');
      if (r.ok) { await refresh(); setCode(''); }
    } catch (e) { st.notify(`激活请求失败：${String(e)}`, 'err'); }
    finally { setBusy(false); }
  };

  const copy = async () => {
    if (!machine) return;
    try { await navigator.clipboard.writeText(machine.machine_fp); st.notify('机器码已复制', 'ok'); }
    catch { st.notify('复制失败，请手动选中机器码复制', 'warn'); }
  };

  return (
    <div className="page">
      <div className="page-head">
        <h2>授权激活</h2>
        <p>一机一码 · 买断授权 · Ed25519 离线验签。全程不联网、不发心跳、不联网对时；断网可激活、可继续使用。</p>
      </div>

      <div className="cards">
        <div className={`card ${status?.activated ? 'ok' : 'warn'}`}>
          <div className="k">当前状态</div>
          <div className="v">{status?.activated ? '已激活' : '未激活'}</div>
          <div className="d">{status?.activated
            ? `档位 ${status.tier || 'buyout'} · 角色 ${status.role || 'admin'}`
            : '填写管理员发来的激活码后即可运行画布'}</div>
        </div>
        <div className="card">
          <div className="k">有效期</div>
          <div className="v" style={{ fontSize: 14 }}>{status?.expire_at || '—'}</div>
          <div className="d">本地时钟校验，不依赖网络时间</div>
        </div>
        <div className="card">
          <div className="k">机器码来源</div>
          <div className="v" style={{ fontSize: 14 }}>{machine?.source === 'cim' ? 'CIM 硬件三元组' : '稳定降级'}</div>
          <div className="d">主板 UUID + 磁盘序列号 + CPU ID，SHA256 取 32 位</div>
        </div>
        <div className="card">
          <div className="k">验签方式</div>
          <div className="v" style={{ fontSize: 14 }}>Ed25519 离线</div>
          <div className="d">公钥构建期注入；私钥只在管理员机器，不进客户端产物</div>
        </div>
      </div>

      <div className="panel">
        <h3>① 复制机器码，微信发给管理员</h3>
        <div className="desc">本机指纹自动生成、只读；换用户名或主机名不会漂移。</div>
        <div style={{ display: 'flex', gap: 10, alignItems: 'center' }}>
          <div className="code-box" style={{ flex: 1 }}>
            {machine?.machine_fp || '正在读取本机硬件指纹…'}
          </div>
          <button className="btn" onClick={() => void copy()} disabled={!machine}>复制机器码</button>
        </div>
      </div>

      <div className="panel">
        <h3>② 粘贴管理员签发的激活码</h3>
        <div className="desc">激活码形如 <code>eyJsaWNlbnNlX2lkIjoi….&lt;signature&gt;</code>，一次性填写，之后不再出现。</div>
        <textarea className="inp" style={{ width: '100%', minHeight: 92, resize: 'vertical' }}
          placeholder="在此粘贴激活码" value={code}
          onChange={(e) => setCode(e.target.value)} />
        <div style={{ display: 'flex', gap: 10, alignItems: 'center', marginTop: 12 }}>
          <button className="btn primary" onClick={() => void activate()} disabled={busy}>
            {busy ? '验证中…' : '激活'}
          </button>
          <button className="btn ghost" onClick={() => { setCode(''); setResult(null); }}>清空</button>
          {result && (
            <span style={{ color: result.ok ? 'var(--ok)' : 'var(--err)', fontSize: 12.5 }}>
              {result.ok ? '✓ ' : `✗ [${result.error_code}] `}{result.message}
            </span>
          )}
        </div>
      </div>

      <div className="panel">
        <h3>错误码对照</h3>
        <table>
          <thead><tr><th style={{ width: '8%' }}>码</th><th style={{ width: '22%' }}>含义</th><th>触发条件</th></tr></thead>
          <tbody>
            {ERRORS.map((e) => (
              <tr key={e.code}>
                <td style={{ fontFamily: 'ui-monospace, Consolas, monospace', color: 'var(--warn)' }}>{e.code}</td>
                <td>{e.name}</td><td style={{ color: 'var(--muted)' }}>{e.cause}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="panel">
        <h3>管理员侧发码 SOP（私域人工闭环）</h3>
        <div className="desc">在你自己的管理员机器上执行；私钥 <code>data/admin/ed25519_private.pem</code> 切勿打包进客户端。</div>
        <div className="code-box" style={{ marginBottom: 10 }}>
          {`# 1) 生成密钥对并把公钥注入客户端（仅一次）\npython scripts\\build_public_key.py\n\n# 2) 按用户机器码签发（微信发回给用户）\npython scripts\\issue_code.py --machine <32位机器码> --id LIC-001\n\n# 3) 查看发码台账 / 换机补发\npython scripts\\issue_code.py --list\npython scripts\\issue_code.py --revoke LIC-001 --machine <新机器码> --id LIC-001`}
        </div>
        <ul className="err-list">
          <li>买断授权，默认 3650 天；<code>features_json</code> 记录 profile 白名单与 buyout 标记。</li>
          <li>换机：先 <code>--revoke</code> 作废旧码，再用新机器码补发；台账保留 revoked 记录。</li>
          <li>一期不做平台额度代付、不做运行期心跳、不做每 5 秒联网复核。</li>
        </ul>
      </div>
    </div>
  );
}
