/** 自定义边：18 色连线 + 标签 + 选中态。 */
import { BaseEdge, EdgeLabelRenderer, getBezierPath, type EdgeProps } from '@xyflow/react';
import type { CanvasEdge } from '../types';

export function TypedEdge({
  id, sourceX, sourceY, targetX, targetY, sourcePosition, targetPosition,
  label, data, selected, markerEnd,
}: EdgeProps<CanvasEdge>) {
  const [path, labelX, labelY] = getBezierPath({
    sourceX, sourceY, targetX, targetY, sourcePosition, targetPosition,
  });
  const color = (data?.color as string) || '#94a3b8';
  return (
    <>
      <BaseEdge
        id={id} path={path} markerEnd={markerEnd}
        style={{ stroke: color, strokeWidth: selected ? 3 : 2 }}
      />
      {label && (
        <EdgeLabelRenderer>
          <div
            style={{
              position: 'absolute', transform: `translate(-50%,-50%) translate(${labelX}px,${labelY}px)`,
              background: 'var(--panel)', border: `1px solid ${color}`, color: 'var(--text)',
              borderRadius: 5, padding: '2px 7px', fontSize: 10, pointerEvents: 'all',
              whiteSpace: 'nowrap',
            }}
            className="nodrag nopan"
          >
            {label}
          </div>
        </EdgeLabelRenderer>
      )}
    </>
  );
}
