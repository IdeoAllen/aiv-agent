/** 画布布局：多选对齐 / 等距分布 / 按拓扑层级自动排布。 */
import type { CanvasEdge, CanvasNode } from '../../types';
import { getDef } from '../nodeRegistry';

const W = 220, HGAP = 90, VGAP = 130, X0 = 40, Y0 = 60;

export function align(nodes: CanvasNode[], mode: 'left' | 'right' | 'top' | 'bottom' | 'centerX'): CanvasNode[] {
  if (nodes.length < 2) return nodes;
  const xs = nodes.map((n) => n.position.x);
  const ys = nodes.map((n) => n.position.y);
  const width = (n: CanvasNode) => Number(n.style?.width || n.measured?.width || 200);
  const height = (n: CanvasNode) => Number(n.style?.height || n.measured?.height || 100);
  switch (mode) {
    case 'left': { const v = Math.min(...xs); return nodes.map((n) => ({ ...n, position: { ...n.position, x: v } })); }
    case 'right': { const v = Math.max(...xs.map((x, i) => x + width(nodes[i])));
      return nodes.map((n) => ({ ...n, position: { ...n.position, x: v - width(n) } })); }
    case 'top': { const v = Math.min(...ys); return nodes.map((n) => ({ ...n, position: { ...n.position, y: v } })); }
    case 'bottom': { const v = Math.max(...ys.map((y, i) => y + height(nodes[i])));
      return nodes.map((n) => ({ ...n, position: { ...n.position, y: v - height(n) } })); }
    case 'centerX': { const c = (Math.min(...xs) + Math.max(...xs.map((x, i) => x + width(nodes[i])))) / 2;
      return nodes.map((n) => ({ ...n, position: { ...n.position, x: c - width(n) / 2 } })); }
  }
}

export function distribute(nodes: CanvasNode[], axis: 'h' | 'v'): CanvasNode[] {
  if (nodes.length < 3) return nodes;
  const sorted = [...nodes].sort((a, b) =>
    axis === 'h' ? a.position.x - b.position.x : a.position.y - b.position.y);
  const first = sorted[0], last = sorted[sorted.length - 1];
  const total = axis === 'h'
    ? last.position.x - first.position.x
    : last.position.y - first.position.y;
  const step = total / (sorted.length - 1);
  const pos = new Map(sorted.map((n, i) => [n.id,
    axis === 'h' ? first.position.x + step * i : first.position.y + step * i]));
  return nodes.map((n) => ({
    ...n,
    position: axis === 'h'
      ? { ...n.position, x: pos.get(n.id)! }
      : { ...n.position, y: pos.get(n.id)! },
  }));
}

/** 按 DAG 层级自动布局（输入层在最左，逐层右移）。 */
export function autoLayout(nodes: CanvasNode[], edges: CanvasEdge[]): CanvasNode[] {
  const real = nodes.filter((n) => !n.data.uiOnly);
  const ids = new Set(real.map((n) => n.id));
  const indeg = new Map<string, number>(real.map((n) => [n.id, 0]));
  const succ = new Map<string, string[]>(real.map((n) => [n.id, []]));
  for (const e of edges) {
    if (ids.has(e.source) && ids.has(e.target)) {
      succ.get(e.source)!.push(e.target);
      indeg.set(e.target, (indeg.get(e.target) || 0) + 1);
    }
  }
  const level = new Map<string, number>();
  const queue = real.filter((n) => indeg.get(n.id) === 0).map((n) => n.id);
  for (const id of queue) level.set(id, 0);
  let guard = 0;
  while (queue.length && guard++ < 10000) {
    const cur = queue.shift()!;
    for (const nx of succ.get(cur) || []) {
      level.set(nx, Math.max(level.get(nx) || 0, (level.get(cur) || 0) + 1));
      indeg.set(nx, indeg.get(nx)! - 1);
      if (indeg.get(nx) === 0) queue.push(nx);
    }
  }
  for (const n of real) if (!level.has(n.id)) level.set(n.id, 0);

  const byLevel = new Map<number, CanvasNode[]>();
  for (const n of real) {
    const lv = level.get(n.id) || 0;
    if (!byLevel.has(lv)) byLevel.set(lv, []);
    byLevel.get(lv)!.push(n);
  }
  const pos = new Map<string, { x: number; y: number }>();
  for (const [lv, list] of [...byLevel.entries()].sort((a, b) => a[0] - b[0])) {
    list.sort((a, b) => a.position.y - b.position.y);
    list.forEach((n, i) => {
      pos.set(n.id, { x: X0 + lv * (W + HGAP), y: Y0 + i * VGAP });
    });
  }
  return nodes.map((n) => n.data.uiOnly
    ? n
    : { ...n, position: pos.get(n.id) || n.position });
}

/** 新建节点默认位置（避开已有节点）。 */
export function nextPosition(nodes: CanvasNode[]): { x: number; y: number } {
  if (!nodes.length) return { x: 120, y: 120 };
  const maxX = Math.max(...nodes.map((n) => n.position.x));
  return { x: maxX + W + HGAP, y: Y0 + 40 };
}

/** 编组框建议尺寸（包住成员节点）。 */
export function groupBounds(members: CanvasNode[]): { x: number; y: number; width: number; height: number } {
  if (!members.length) return { x: 40, y: 40, width: 520, height: 320 };
  const xs = members.map((n) => n.position.x);
  const ys = members.map((n) => n.position.y);
  const x = Math.min(...xs) - 30, y = Math.min(...ys) - 46;
  const width = Math.max(...members.map((n) => n.position.x + Number(n.style?.width || 200))) - x + 30;
  const height = Math.max(...members.map((n) => n.position.y + Number(n.style?.height || 100))) - y + 30;
  return { x, y, width, height };
}

export function nodeHeight(nodeType: string): number {
  const d = getDef(nodeType);
  const ports = Math.max(d.ports.inputs.length, d.ports.outputs.length);
  return Math.max(96, 68 + ports * 20);
}
