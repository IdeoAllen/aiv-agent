/** 基础节点：图标 / 六态徽标 / profile 徽标 / typed 端口 / 进度条。 */
import { Handle, Position, type NodeProps } from '@xyflow/react';
import type { CanvasNode, PortDef } from '../types';
import { ICONS, portColor, PROVIDER_NAMES } from './nodeRegistry';
import { nodeRunBadge } from './graph/validate';

const PORT_TOP = 62;      // 与 theme.css 的 head+meta 高度对齐
const PORT_STEP = 20;

const PROFILE_LABEL: Record<string, string> = {
  local: '本地模型', cloud: '云 API', builtin: '内置', example: '离线示例',
};

export function BaseNode({ data, selected }: NodeProps<CanvasNode>) {
  const def = data.def;
  const badge = nodeRunBadge(data);
  const state = data.runState || '';
  const profile = data.effectiveProfile || def.defaultProfile;
  const inputs = def.ports.inputs;
  const outputs = def.ports.outputs;
  const badgeKind = state === 'succeeded' ? 'ok'
    : (state === 'failed' || state === 'blocked_config') ? 'err'
      : (state === 'cancelled' || state === 'skipped') ? 'warn' : '';

  const portRow = (p: PortDef, i: number, dir: 'in' | 'out') => (
    <div className="port-row" key={`${dir}-${p.id}`}>
      <Handle
        type={dir === 'in' ? 'target' : 'source'}
        position={dir === 'in' ? Position.Left : Position.Right}
        id={p.id}
        style={{ top: PORT_TOP + i * PORT_STEP, background: portColor(p.type) }}
        title={`${p.display || p.id} · ${p.type}${p.required ? ' · 必填' : ''}`}
      />
      {dir === 'out' && <span className="ptype">{p.type}</span>}
      <span>{p.display || p.id}{p.required ? ' *' : ''}</span>
      {dir === 'in' && <span className="ptype">{p.type}</span>}
    </div>
  );

  return (
    <div className={`aiv-node ${selected ? 'selected' : ''} ${state ? `state-${state}` : ''}`}>
      <div className="node-head">
        <span className="ic">{ICONS[def.icon] || '◆'}</span>
        <span className="name">{data.label}</span>
        {badge && <span className={`node-badge ${badgeKind}`}>{badge}</span>}
      </div>
      <div className="node-meta">
        <span className={`tag ${profile === 'local' ? 'local' : profile === 'cloud' ? 'cloud' : profile === 'example' ? 'example' : ''}`}>
          {PROFILE_LABEL[profile] || profile}
        </span>
        {data.provider && <span className="tag">{PROVIDER_NAMES[data.provider] || data.provider}</span>}
        {data.isExample && <span className="tag example">示意</span>}
        {data.cacheHit && <span className="tag">缓存命中</span>}
      </div>
      <div className="node-ports">
        <div className="port-col left">{inputs.map((p, i) => portRow(p, i, 'in'))}</div>
        <div className="port-col right">{outputs.map((p, i) => portRow(p, i, 'out'))}</div>
      </div>
      {state === 'running' && (
        <div className="node-progress"><i style={{ width: `${data.percent ?? 0}%` }} /></div>
      )}
    </div>
  );
}
