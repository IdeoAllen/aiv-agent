/** 图 JSON <-> ReactFlow 双向序列化（*.aivcanvas.json 版本化格式）。 */
import type { CanvasEdge, CanvasNode, GraphGroup, GraphJSON } from '../../types';
import { NODE_DEFS, createNodeData, portColor } from '../nodeRegistry';
import { groupBounds } from './layout';
import type { Viewport } from '@xyflow/react';

const DEFAULT_VIEWPORT: Viewport = { x: 0, y: 0, zoom: 0.75 };

export function toRF(graph: GraphJSON): { nodes: CanvasNode[]; edges: CanvasEdge[] } {
  const nodes: CanvasNode[] = graph.nodes.map((n) => {
    const def = NODE_DEFS[n.node_type];
    const data = createNodeData(n.node_type, !!graph.is_example);
    data.label = n.label || def?.label || n.node_type;
    data.params = { ...(def?.defaults || {}), ...(n.params || {}) };
    data.profileOverride = n.profile_override ?? null;
    data.providerOverride = n.provider_override ?? def?.defaultProvider ?? null;
    data.modelKey = n.model_key ?? null;
    data.groupId = n.group_id ?? null;
    data.effectiveProfile = data.profileOverride ?? def?.defaultProfile ?? 'local';
    data.provider = data.providerOverride;
    return {
      id: n.id,
      type: 'aivNode',
      position: { x: n.position?.x ?? 0, y: n.position?.y ?? 0 },
      style: { width: n.size?.width ?? 200, height: n.size?.height ?? 100 },
      data,
    };
  });

  // 编组框 = UI-only 节点，不写回 graph.nodes（后端调度器不见它）。
  // 预设里 groups 通常只有 node_ids：按成员实际位置算包围盒，避免框与节点错位。
  for (const g of graph.groups || []) {
    const data = createNodeData('group.frame');
    data.uiOnly = true;
    data.groupLabel = g.label;
    data.label = g.label;
    const members = nodes.filter((n) => (g.node_ids || []).includes(n.id));
    const bounds = members.length ? groupBounds(members) : { x: 20, y: 20, width: 520, height: 420 };
    nodes.push({
      id: g.id,
      type: 'aivGroup',
      position: g.position ?? { x: bounds.x, y: bounds.y },
      style: {
        width: g.size?.width ?? bounds.width,
        height: g.size?.height ?? bounds.height,
        zIndex: -1,
      },
      data,
      selectable: true,
      draggable: true,
    });
  }

  const edges: CanvasEdge[] = (graph.edges || []).map((e) => {
    const srcType = graph.nodes.find((n) => n.id === e.source)?.node_type;
    const outPort = NODE_DEFS[srcType || '']?.ports.outputs
      .find((p) => p.id === e.sourceHandle);
    const color = e.color || portColor(outPort?.type || 'any');
    return {
      id: e.id,
      source: e.source, target: e.target,
      sourceHandle: e.sourceHandle || 'out',
      targetHandle: e.targetHandle || 'in',
      type: 'aivEdge',
      label: e.label || '',
      data: { color },
      style: { stroke: color, strokeWidth: 2 },
    };
  });

  return { nodes, edges };
}

export function fromRF(
  nodes: CanvasNode[], edges: CanvasEdge[],
  base?: Partial<GraphJSON>, viewport?: Viewport,
): GraphJSON {
  const real = nodes.filter((n) => !n.data.uiOnly);
  const groupNodes = nodes.filter((n) => n.data.uiOnly);
  const graphNodes = real.map((n) => ({
    id: n.id,
    node_type: n.data.nodeType,
    label: n.data.label,
    impl_key: n.data.nodeType.startsWith('process.') ? n.data.nodeType.split('.')[1] : null,
    params: n.data.params,
    profile_override: n.data.profileOverride,
    provider_override: n.data.providerOverride,
    model_key: n.data.modelKey,
    position: { x: Math.round(n.position.x), y: Math.round(n.position.y) },
    size: {
      width: Number(n.style?.width || n.measured?.width || 200),
      height: Number(n.style?.height || n.measured?.height || 100),
    },
    group_id: n.data.groupId,
    ports: {},
  }));
  const groups: GraphGroup[] = groupNodes.map((g) => ({
    id: g.id,
    label: g.data.groupLabel || '分组',
    node_ids: real.filter((n) => n.data.groupId === g.id).map((n) => n.id),
    style: { color: String(g.data.def?.color || '#94a3b8') },
    position: { x: Math.round(g.position.x), y: Math.round(g.position.y) },
    size: {
      width: Number(g.style?.width || g.measured?.width || 520),
      height: Number(g.style?.height || g.measured?.height || 420),
    },
  }));
  const graphEdges = edges.map((e) => ({
    id: e.id,
    source: e.source, target: e.target,
    sourceHandle: e.sourceHandle || 'out',
    targetHandle: e.targetHandle || 'in',
    label: typeof e.label === 'string' ? e.label : '',
    color: (e.data?.color as string) || '#94a3b8',
  }));

  return {
    schema_version: base?.schema_version || '1.0',
    graph_id: base?.graph_id || '',
    name: base?.name || '未命名画布',
    preset_key: base?.preset_key ?? null,
    is_example: base?.is_example ?? false,
    nodes: graphNodes,
    edges: graphEdges,
    groups,
    viewport: viewport || base?.viewport || DEFAULT_VIEWPORT,
    presets: base?.presets || [],
    assets: base?.assets || [],
    drafts: base?.drafts || [],
    role_snapshots: base?.role_snapshots || [],
    meta: { ...(base?.meta || {}), updated_at: new Date().toISOString() },
  };
}

export function downloadGraph(graph: GraphJSON, filename?: string): void {
  const blob = new Blob([JSON.stringify(graph, null, 2)],
    { type: 'application/json;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename || `${graph.name || 'canvas'}.aivcanvas.json`;
  a.click();
  URL.revokeObjectURL(url);
}

export async function readGraphFile(file: File): Promise<GraphJSON> {
  const text = await file.text();
  return JSON.parse(text) as GraphJSON;
}
