/** 前端图校验：与 app/services/dag.py validate 1:1 对齐（8 项）。 */
import { NODE_DEFS } from '../nodeRegistry';
import type {
  AivNodeData, CanvasEdge, CanvasNode, GraphEdge, GraphNode, ValidationIssue,
} from '../../types';

type Issue = ValidationIssue;

function portDef(nodeType: string, direction: 'inputs' | 'outputs', portId: string) {
  const d = NODE_DEFS[nodeType];
  if (!d) return undefined;
  return d.ports[direction].find((p) => p.id === portId);
}

export function compatible(src: string, dst: string): boolean {
  return src === dst || src === 'any' || dst === 'any';
}

/** 单条连线是否可建立（供 ReactFlow isValidConnection 实时拦截）。 */
export function canConnect(
  source: string, sourceHandle: string | null,
  target: string, targetHandle: string | null,
  nodes: CanvasNode[], edges: CanvasEdge[],
): { ok: boolean; reason?: string } {
  const s = nodes.find((n) => n.id === source);
  const t = nodes.find((n) => n.id === target);
  if (!s || !t) return { ok: false, reason: '连线端点不存在' };
  if (s.data.uiOnly || t.data.uiOnly) return { ok: false, reason: '编组框不参与连线' };
  if (source === target) return { ok: false, reason: '不能连接自身' };
  const sh = sourceHandle || 'out';
  const th = targetHandle || 'in';
  const sp = portDef(s.data.nodeType, 'outputs', sh);
  const tp = portDef(t.data.nodeType, 'inputs', th);
  if (!sp) return { ok: false, reason: `源节点无输出端口 ${sh}` };
  if (!tp) return { ok: false, reason: `目标节点无输入端口 ${th}` };
  if (!compatible(sp.type, tp.type)) {
    return { ok: false, reason: `端口类型不匹配：${sp.type} → ${tp.type}` };
  }
  const dup = edges.some((e) => e.source === source && e.sourceHandle === sh &&
    e.target === target && e.targetHandle === th);
  if (dup) return { ok: false, reason: '该连线已存在' };
  if (!tp.multiple) {
    const occupied = edges.some((e) => e.target === target && e.targetHandle === th);
    if (occupied) return { ok: false, reason: `输入端口 ${th} 不允许汇聚` };
  }
  // 预检成环：从 target 能否走回 source
  const adj = new Map<string, string[]>();
  for (const e of edges) {
    if (!adj.has(e.source)) adj.set(e.source, []);
    adj.get(e.source)!.push(e.target);
  }
  const stack = [target];
  const seen = new Set<string>();
  while (stack.length) {
    const cur = stack.pop()!;
    if (cur === source) return { ok: false, reason: '该连线会形成环' };
    if (seen.has(cur)) continue;
    seen.add(cur);
    for (const nx of adj.get(cur) || []) stack.push(nx);
  }
  return { ok: true };
}

function toGraphNodes(nodes: CanvasNode[]): GraphNode[] {
  return nodes.filter((n) => !n.data.uiOnly).map((n) => ({
    id: n.id,
    node_type: n.data.nodeType,
    label: n.data.label,
    impl_key: n.data.def.type.startsWith('process.') ? n.data.nodeType.split('.')[1] : null,
    params: n.data.params,
    profile_override: n.data.profileOverride,
    provider_override: n.data.providerOverride,
    model_key: n.data.modelKey,
    position: { x: n.position.x, y: n.position.y },
    size: { width: Number(n.style?.width || n.measured?.width || 200),
            height: Number(n.style?.height || n.measured?.height || 100) },
    group_id: n.data.groupId,
    ports: {},
  }));
}

function toGraphEdges(edges: CanvasEdge[]): GraphEdge[] {
  return edges.map((e) => ({
    id: e.id,
    source: e.source,
    sourceHandle: e.sourceHandle || 'out',
    target: e.target,
    targetHandle: e.targetHandle || 'in',
    label: typeof e.label === 'string' ? e.label : '',
    color: (e.data?.color as string) || '#94a3b8',
  }));
}

/** 全量校验，返回 issues（含 warn）。error 级会阻断保存/运行。 */
export function validateGraph(nodes: CanvasNode[], edges: CanvasEdge[]): Issue[] {
  const gn = toGraphNodes(nodes);
  const ge = toGraphEdges(edges);
  const issues: Issue[] = [];
  const add = (level: 'error' | 'warn', code: string, message: string,
               node_ids: string[] = []) =>
    issues.push({ level, code, message, node_ids });

  const byId = new Map(gn.map((n) => [n.id, n]));
  // 1) 重复 id
  const ids = new Set<string>();
  for (const n of gn) {
    if (ids.has(n.id)) add('error', 'DUPLICATE_NODE_ID', `节点 id 重复：${n.id}`, [n.id]);
    ids.add(n.id);
  }
  // 2) 节点类型合法
  for (const n of gn) {
    if (!NODE_DEFS[n.node_type])
      add('error', 'UNKNOWN_NODE_TYPE', `节点 ${n.id} 的类型 ${n.node_type} 未登记`, [n.id]);
  }

  const indegPort = new Map<string, number>();
  const connectedSources = new Set<string>();
  const connectedTargets = new Set<string>();
  // 3) 边端点 / 端口 / 类型 / 汇聚
  for (const e of ge) {
    const s = byId.get(e.source);
    const t = byId.get(e.target);
    if (!s || !t) {
      add('error', 'BAD_EDGE', `连线 ${e.id} 指向不存在的节点`, [e.source, e.target]);
      continue;
    }
    connectedSources.add(e.source);
    connectedTargets.add(e.target);
    const sp = portDef(s.node_type, 'outputs', e.sourceHandle);
    const tp = portDef(t.node_type, 'inputs', e.targetHandle);
    if (!sp) add('error', 'BAD_SOURCE_PORT', `节点 ${e.source} 无输出端口 ${e.sourceHandle}`, [e.source]);
    if (!tp) add('error', 'BAD_TARGET_PORT', `节点 ${e.target} 无输入端口 ${e.targetHandle}`, [e.target]);
    if (sp && tp && !compatible(sp.type, tp.type)) {
      add('error', 'PORT_TYPE_MISMATCH',
        `端口类型不匹配：${e.source}.${e.sourceHandle}(${sp.type}) → ${e.target}.${e.targetHandle}(${tp.type})`,
        [e.source, e.target]);
    }
    const key = `${e.target}|${e.targetHandle}`;
    indegPort.set(key, (indegPort.get(key) || 0) + 1);
    if (tp && !tp.multiple && indegPort.get(key)! > 1) {
      add('error', 'PORT_NOT_MULTIPLE',
        `节点 ${e.target} 的输入端口 ${e.targetHandle} 不允许汇聚（多条入边）`, [e.target]);
    }
  }
  // 4) 必填输入
  for (const n of gn) {
    const d = NODE_DEFS[n.node_type];
    if (!d) continue;
    for (const p of d.ports.inputs) {
      if (!p.required) continue;
      const linked = ge.some((e) => e.target === n.id && e.targetHandle === p.id);
      if (!linked) {
        add('error', 'MISSING_REQUIRED_INPUT',
          `节点 ${n.id}(${n.node_type}) 的必填输入 ${p.id}(${p.display || ''}) 未连接`, [n.id]);
      }
    }
  }
  // 5) 环检测（Kahn）
  const indeg = new Map<string, number>(gn.map((n) => [n.id, 0]));
  const succ = new Map<string, string[]>(gn.map((n) => [n.id, []]));
  for (const e of ge) {
    if (succ.has(e.source) && indeg.has(e.target)) {
      succ.get(e.source)!.push(e.target);
      indeg.set(e.target, (indeg.get(e.target) || 0) + 1);
    }
  }
  const queue = gn.filter((n) => indeg.get(n.id) === 0).map((n) => n.id);
  let visited = 0;
  while (queue.length) {
    const cur = queue.shift()!;
    visited++;
    for (const nx of succ.get(cur) || []) {
      indeg.set(nx, indeg.get(nx)! - 1);
      if (indeg.get(nx) === 0) queue.push(nx);
    }
  }
  if (visited !== gn.length) {
    add('error', 'CYCLE', '图中存在环，无法执行',
      gn.filter((n) => (indeg.get(n.id) || 0) > 0).map((n) => n.id));
  }
  // 6) 孤立节点告警
  for (const n of gn) {
    if (!connectedSources.has(n.id) && !connectedTargets.has(n.id)) {
      const cat = NODE_DEFS[n.node_type]?.category;
      if (cat !== 'group' && cat !== 'asset' && cat !== 'input') {
        add('warn', 'ISOLATED_NODE', `节点 ${n.id} 未连接任何连线`, [n.id]);
      }
    }
  }
  return issues;
}

export function errorsOf(issues: Issue[]): Issue[] {
  return issues.filter((i) => i.level === 'error');
}

/** 节点级 dirty 传播（与后端 dag.dirty_downstream 一致）。 */
export function dirtyDownstream(startId: string, edges: CanvasEdge[]): string[] {
  const adj = new Map<string, string[]>();
  for (const e of edges) {
    if (!adj.has(e.source)) adj.set(e.source, []);
    adj.get(e.source)!.push(e.target);
  }
  const seen = new Set<string>([startId]);
  const queue = [startId];
  const out: string[] = [];
  while (queue.length) {
    const cur = queue.shift()!;
    out.push(cur);
    for (const nx of adj.get(cur) || []) {
      if (!seen.has(nx)) { seen.add(nx); queue.push(nx); }
    }
  }
  return out;
}

export function nodeRunBadge(d: AivNodeData): string {
  switch (d.runState) {
    case 'running': return `${d.percent ?? 0}%`;
    case 'succeeded': return d.cacheHit ? '缓存' : '完成';
    case 'cached': return '缓存';
    case 'failed': return '失败';
    case 'blocked_config': return '待配置';
    case 'skipped': return '跳过';
    case 'cancelled': return '取消';
    case 'queued': return '排队';
    default: return '';
  }
}
