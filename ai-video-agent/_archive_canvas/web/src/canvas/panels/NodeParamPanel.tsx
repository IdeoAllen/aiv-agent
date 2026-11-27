/** 右侧检查器：节点四级 Provider 切换 / 参数面板 / 六态重试 / 18 色连线。 */
import { useEffect, useMemo, useState } from 'react';
import { api } from '../../api/client';
import { useGraphStore } from '../../store/useGraphStore';
import {
  EDGE_PALETTE, PROVIDER_IDS, PROVIDER_NAMES, nodeCapabilities,
} from '../nodeRegistry';
import type { AivNodeData, Profile } from '../../types';

interface Draft {
  label: string;
  params: Record<string, unknown>;
  profile: Profile | null;
  provider: string | null;
  modelKey: string | null;
}

const SELECT_FIELDS: Record<string, string[]> = {
  lang: ['zh', 'en', 'auto'],
  model: ['default', 'ggml-tiny', 'ggml-small', 'ggml-medium', 'paraformer', 'sensevoice'],
  engine: ['musetalk', 'echomimic', 'wav2lip', 'h3'],
  resolution: ['1080x1920', '720x1280', '480x864'],
  platform: ['douyin', 'kuaishou', 'shipinhao', 'xiaohongshu'],
  cover_ratio: ['3:4', '9:16', '1:1'],
  subtitle_style: ['default', 'bold', 'outline', 'karaoke'],
  video_type: ['口播', '带货', '知识', '剧情'],
  cookie_profile: ['default', 'profile1', 'profile2'],
  strategy: ['concat', 'first', 'last'],
};
const LONG_TEXT = new Set(['prompt', 'rules', 'template', 'body', 'expr', 'url',
  'disclaimer', 'note', 'bgm', 'rvc_ref', 'persona']);
const MODEL_OPTIONS: Record<string, string[]> = {
  volcengine: ['默认', 'doubao-pro-32k', 'doubao-seed', 'seedance-1.0', 'paraformer-v2'],
  dashscope: ['默认', 'qwen-plus', 'qwen-max', 'qwen-tts', 'cosyvoice-v2', 'wanx2.1'],
  minimax: ['默认', 'abab6.5s', 'speech-02', 'video-01'],
  gemini: ['默认', 'gemini-2.0-flash', 'gemini-1.5-pro'],
  elevenlabs: ['默认', 'eleven_multilingual_v2'],
};

function ParamField({ k, v, onChange }: {
  k: string; v: unknown; onChange: (v: unknown) => void;
}) {
  if (typeof v === 'boolean') {
    return (
      <div className="field">
        <label>{k}</label>
        <div className="seg">
          <button className={v ? 'on' : ''} onClick={() => onChange(true)}>是</button>
          <button className={!v ? 'on' : ''} onClick={() => onChange(false)}>否</button>
        </div>
      </div>
    );
  }
  if (typeof v === 'number') {
    return (
      <div className="field">
        <label>{k}</label>
        <input type="number" step="any" value={v}
          onChange={(e) => onChange(Number(e.target.value))} />
      </div>
    );
  }
  if (v && typeof v === 'object') {
    return (
      <div className="field">
        <label>{k}（JSON）</label>
        <textarea defaultValue={JSON.stringify(v, null, 2)}
          onBlur={(e) => { try { onChange(JSON.parse(e.target.value)); } catch { /* 保留原值 */ } }} />
      </div>
    );
  }
  if (SELECT_FIELDS[k]) {
    return (
      <div className="field">
        <label>{k}</label>
        <select value={String(v ?? '')} onChange={(e) => onChange(e.target.value)}>
          {SELECT_FIELDS[k].map((o) => <option key={o} value={o}>{o}</option>)}
        </select>
      </div>
    );
  }
  if (LONG_TEXT.has(k)) {
    return (
      <div className="field">
        <label>{k}</label>
        <textarea value={String(v ?? '')} onChange={(e) => onChange(e.target.value)} />
      </div>
    );
  }
  return (
    <div className="field">
      <label>{k}</label>
      <input type="text" value={String(v ?? '')} onChange={(e) => onChange(e.target.value)} />
    </div>
  );
}

export function NodeParamPanel() {
  const st = useGraphStore();
  const node = st.nodes.find((n) => n.id === st.selectedNodeId && !n.data.uiOnly);
  const selectedEdge = st.edges.find((e) => e.selected);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [keyConfigured, setKeyConfigured] = useState<Record<string, boolean>>({});

  useEffect(() => {
    api.providers().then((r) => {
      setKeyConfigured(Object.fromEntries(r.items.map((p) => [p.id, p.key_configured])));
    }).catch(() => { /* 后端不可用：全部按未配置提示 */ });
  }, []);

  useEffect(() => {
    if (!node) { setDraft(null); return; }
    const d = node.data;
    setDraft({
      label: d.label, params: { ...d.params },
      profile: d.profileOverride, provider: d.providerOverride, modelKey: d.modelKey,
    });
    // 仅在切换节点时重置草稿
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [st.selectedNodeId]);

  const caps = useMemo(
    () => node ? nodeCapabilities(node.data.nodeType) : { local: false, cloud: false, providers: [] },
    [node?.data.nodeType],
  );

  if (selectedEdge) {
    const color = (selectedEdge.data?.color as string) || EDGE_PALETTE[17];
    return (
      <aside className="inspector">
        <h3>连线设置</h3>
        <div className="sub">{selectedEdge.source} → {selectedEdge.target}</div>
        <div className="section">
          <h4>端口</h4>
          <div className="kv">
            <span className="k">源端口</span><span>{selectedEdge.sourceHandle}</span>
            <span className="k">目标端口</span><span>{selectedEdge.targetHandle}</span>
          </div>
        </div>
        <div className="section">
          <h4>连线标签</h4>
          <input className="inp" type="text" value={String(selectedEdge.label ?? '')}
            placeholder="如：分支：标题"
            onChange={(e) => {
              const val = e.target.value;
              useGraphStore.setState({
                edges: st.edges.map((x) => x.id === selectedEdge.id ? { ...x, label: val } : x),
                dirty: true,
              });
            }} />
        </div>
        <div className="section">
          <h4>18 色连线</h4>
          <div className="palette">
            {EDGE_PALETTE.map((c) => (
              <button key={c} title={c} style={{ background: c }}
                className={c === color ? 'on' : ''}
                onClick={() => st.setEdgeColor(selectedEdge.id, c)} />
            ))}
          </div>
        </div>
        <div className="section">
          <button className="btn danger sm" onClick={() =>
            st.onEdgesChange([{ id: selectedEdge.id, type: 'remove' }])}>删除该连线</button>
        </div>
      </aside>
    );
  }

  if (!node || !draft) {
    const errs = st.issues.filter((i) => i.level === 'error');
    const warns = st.issues.filter((i) => i.level !== 'error');
    return (
      <aside className="inspector">
        <h3>画布检查器</h3>
        <div className="sub">选中节点或连线以编辑配置</div>
        <div className="empty-inspector">
          点击任意节点，可切换「本地模型 / 云 API」、选择服务商与模型、编辑提示词与参数。
          <br /><br />点击连线可更换颜色与标签。
        </div>
        <div className="section">
          <h4>图校验 · {errs.length} 错误 / {warns.length} 提示</h4>
          {st.issues.length === 0 && <div className="callout info">图结构合法，可保存与运行。</div>}
          {st.issues.slice(0, 12).map((i, idx) => (
            <div key={idx} className={`callout ${i.level === 'error' ? 'err' : ''}`}
              style={{ marginBottom: 6 }}>
              <strong>[{i.code}]</strong> {i.message}
            </div>
          ))}
        </div>
      </aside>
    );
  }

  const def = node.data.def;
  const profile: Profile = draft.profile ?? def.defaultProfile;
  const isCloud = profile === 'cloud';
  const needKey = isCloud && draft.provider && keyConfigured[draft.provider] === false;
  const patchDraft = (p: Partial<Draft>) => setDraft((d) => d ? { ...d, ...p } : d);

  const apply = () => {
    st.updateNodeData(node.id, {
      label: draft.label,
      params: draft.params,
      profileOverride: draft.profile,
      providerOverride: draft.provider,
      modelKey: draft.modelKey,
      effectiveProfile: draft.profile ?? def.defaultProfile,
      provider: draft.provider,
    } as Partial<AivNodeData>);
  };

  return (
    <aside className="inspector">
      <h3>{draft.label}</h3>
      <div className="sub">{node.data.nodeType} · {node.id}</div>

      <div className="section">
        <h4>节点名称</h4>
        <input className="inp" type="text" value={draft.label}
          onChange={(e) => patchDraft({ label: e.target.value })} />
      </div>

      <div className="section">
        <h4>算力来源 · 节点级切换</h4>
        {def.defaultProfile === 'builtin' || def.defaultProfile === 'example' || !caps.local && !caps.cloud ? (
          <div className="callout info">
            该节点为「{def.defaultProfile === 'example' ? '离线示例回放' : '内置能力'}」，
            不经过本地/云模型网关，无需配置 Provider。
          </div>
        ) : (
          <>
            <div className="seg" style={{ marginBottom: 10 }}>
              {caps.local && (
                <button className={profile === 'local' ? 'on' : ''}
                  onClick={() => patchDraft({ profile: 'local', provider: null })}>本地模型</button>
              )}
              {caps.cloud && (
                <button className={profile === 'cloud' ? 'on' : ''}
                  onClick={() => patchDraft({ profile: 'cloud',
                    provider: draft.provider || (caps.providers[0] || 'volcengine') })}>云 API</button>
              )}
              <button className={profile === null ? 'on' : ''}
                onClick={() => patchDraft({ profile: null, provider: def.defaultProvider })}>跟随默认</button>
            </div>
            {isCloud && (
              <>
                <div className="field">
                  <label>服务商 provider</label>
                  <select value={draft.provider || ''}
                    onChange={(e) => patchDraft({ provider: e.target.value })}>
                    {PROVIDER_IDS.map((p) => (
                      <option key={p} value={p}>{PROVIDER_NAMES[p] || p}</option>
                    ))}
                  </select>
                  <div className="hint">切换平台不会发送请求；Key 存本机加密存储。</div>
                </div>
                <div className="field">
                  <label>具体模型 model</label>
                  <select value={draft.modelKey || '默认'}
                    onChange={(e) => patchDraft({ modelKey: e.target.value === '默认' ? null : e.target.value })}>
                    {(MODEL_OPTIONS[draft.provider || ''] || ['默认']).map((m) => (
                      <option key={m} value={m}>{m}</option>
                    ))}
                  </select>
                </div>
                <div className="field">
                  <label>model_key（可选，精确指定）</label>
                  <input type="text" value={draft.modelKey || ''}
                    placeholder="留空则用上一步模型"
                    onChange={(e) => patchDraft({ modelKey: e.target.value || null })} />
                </div>
                {needKey && (
                  <div className="callout">
                    尚未配置「{PROVIDER_NAMES[draft.provider!] || draft.provider}」的 API Key。
                    运行时该节点会进入「待配置」态并引导你去配置，不会自动重试、不报错。
                    <div style={{ marginTop: 8 }}>
                      <button className="btn sm" onClick={() => st.setPage('models')}>去模型管理配置 →</button>
                    </div>
                  </div>
                )}
                {!needKey && isCloud && (
                  <div className="callout info">该服务商 Key 已配置；切换/测试平台均不发请求。</div>
                )}
              </>
            )}
            {profile === 'local' && (
              <div className="callout info">
                本机 GPU 满足时走本地模型（Qwen / MuseTalk / tiny / RVC）；
                配置不足时可在「模型管理」页改云 API 托底。
              </div>
            )}
          </>
        )}
      </div>

      <div className="section">
        <h4>节点参数 · {Object.keys(draft.params).length} 项</h4>
        {Object.keys(draft.params).length === 0 && (
          <div className="callout info">该节点无可配置参数。</div>
        )}
        {Object.entries(draft.params).map(([k, v]) => (
          <ParamField key={k} k={k} v={v}
            onChange={(nv) => patchDraft({ params: { ...draft.params, [k]: nv } })} />
        ))}
      </div>

      <div className="section">
        <h4>运行状态</h4>
        <div className="kv">
          <span className="k">当前状态</span>
          <span>{node.data.runState || '未运行'}</span>
          <span className="k">进度</span><span>{node.data.percent ?? 0}%</span>
          {node.data.errorCode && <><span className="k">错误码</span><span>{node.data.errorCode}</span></>}
        </div>
        <div style={{ display: 'flex', gap: 6, marginTop: 10 }}>
          <button className="btn sm" onClick={() => void st.retryNode(node.id)}>重跑该节点及下游</button>
          <button className="btn danger sm" onClick={() => {
            st.beginChange();
            useGraphStore.setState({
              nodes: st.nodes.filter((n) => n.id !== node.id),
              edges: st.edges.filter((e) => e.source !== node.id && e.target !== node.id),
              selectedNodeId: null, dirty: true,
            });
          }}>删除节点</button>
        </div>
      </div>

      <div className="section" style={{ display: 'flex', gap: 8 }}>
        <button className="btn primary" style={{ flex: 1 }} onClick={apply}>应用修改</button>
        <button className="btn ghost" onClick={() => setDraft({
          label: node.data.label, params: { ...node.data.params },
          profile: node.data.profileOverride, provider: node.data.providerOverride,
          modelKey: node.data.modelKey,
        })}>重置</button>
      </div>
    </aside>
  );
}
