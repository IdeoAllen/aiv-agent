/** 编组框节点：UI-only，不写回 graph.nodes，后端调度器不可见。 */
import type { NodeProps } from '@xyflow/react';
import type { CanvasNode } from '../types';

export function GroupNode({ data, selected }: NodeProps<CanvasNode>) {
  return (
    <div className={`aiv-group ${selected ? 'selected' : ''}`}
      style={{ borderColor: selected ? 'var(--accent)' : undefined }}>
      <span className="group-label">{data.groupLabel || '分组'}</span>
    </div>
  );
}
