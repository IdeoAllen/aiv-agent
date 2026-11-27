/** 图 JSON 版本迁移与字段补全。高版本拒绝，低版本补齐默认值。 */
import type { GraphJSON } from '../../types';

export const CURRENT_VERSION = '1.0';

export class MigrationError extends Error {}

export function migrate(raw: unknown): GraphJSON {
  if (!raw || typeof raw !== 'object') throw new MigrationError('文件不是合法的图 JSON');
  const g = { ...(raw as Record<string, unknown>) } as unknown as GraphJSON;
  const ver = String(g.schema_version || '');
  if (ver && ver !== CURRENT_VERSION) {
    throw new MigrationError(
      `图版本 ${ver} 与当前 ${CURRENT_VERSION} 不匹配，请升级后再导入`);
  }
  g.schema_version = CURRENT_VERSION;
  g.graph_id = g.graph_id || '';
  g.name = g.name || '导入画布';
  g.nodes = Array.isArray(g.nodes) ? g.nodes : [];
  g.edges = Array.isArray(g.edges) ? g.edges : [];
  g.groups = Array.isArray(g.groups) ? g.groups : [];
  g.presets = Array.isArray(g.presets) ? g.presets : [];
  g.assets = Array.isArray(g.assets) ? g.assets : [];
  g.drafts = Array.isArray(g.drafts) ? g.drafts : [];
  g.role_snapshots = Array.isArray(g.role_snapshots) ? g.role_snapshots : [];
  g.meta = g.meta || {};
  g.viewport = g.viewport || { x: 0, y: 0, zoom: 0.75 };
  g.is_example = !!g.is_example;
  // 字段级兼容：老图可能缺 size / params / position
  g.nodes = g.nodes.map((n) => ({
    ...n,
    params: n.params || {},
    position: n.position || { x: 0, y: 0 },
    size: n.size || { width: 200, height: 100 },
    ports: n.ports || {},
  }));
  g.edges = g.edges.map((e) => ({
    ...e,
    sourceHandle: e.sourceHandle || 'out',
    targetHandle: e.targetHandle || 'in',
    label: e.label || '',
    color: e.color || '#94a3b8',
  }));
  return g;
}
