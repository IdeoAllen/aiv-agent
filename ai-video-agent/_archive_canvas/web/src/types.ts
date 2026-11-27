/** 全局 TS 类型。与 adapters/contracts/*.schema.json 及 app/schemas 对齐。 */
import type { Edge, Node, Viewport } from '@xyflow/react';

export type PortType = 'text' | 'srt' | 'json' | 'audio' | 'video' | 'image' | 'url' | 'any';
export type Profile = 'local' | 'cloud' | 'builtin' | 'example';

export interface PortDef {
  id: string;
  type: PortType;
  required?: boolean;
  multiple?: boolean;
  display?: string;
}

export interface NodeDef {
  type: string;
  category: 'input' | 'process' | 'asset' | 'prompt' | 'control' | 'group' | 'example';
  label: string;
  icon: string;
  color: string;
  multiInstance: boolean;
  defaultProfile: Profile;
  defaultProvider: string | null;
  forceLocal?: boolean;
  defaults: Record<string, unknown>;
  ports: { inputs: PortDef[]; outputs: PortDef[] };
}

export interface GraphNode {
  id: string;
  node_type: string;
  label: string;
  impl_key?: string | null;
  params: Record<string, unknown>;
  profile_override?: Profile | null;
  provider_override?: string | null;
  model_key?: string | null;
  position: { x: number; y: number };
  size?: { width: number; height: number };
  group_id?: string | null;
  ports?: Record<string, unknown>;
}

export interface GraphEdge {
  id: string;
  source: string;
  sourceHandle: string;
  target: string;
  targetHandle: string;
  label?: string;
  color?: string;
}

export interface GraphGroup {
  id: string;
  label: string;
  node_ids: string[];
  style?: { color?: string };
  position?: { x: number; y: number };
  size?: { width: number; height: number };
}

export interface GraphJSON {
  schema_version: string;
  graph_id: string;
  name: string;
  preset_key?: string | null;
  is_example?: boolean;
  nodes: GraphNode[];
  edges: GraphEdge[];
  groups: GraphGroup[];
  viewport: Viewport;
  presets: unknown[];
  assets: unknown[];
  drafts: unknown[];
  role_snapshots: unknown[];
  meta: Record<string, unknown>;
}

/** ReactFlow 节点 data（必须满足 Record<string, unknown>）。 */
export interface AivNodeData extends Record<string, unknown> {
  nodeType: string;
  label: string;
  params: Record<string, unknown>;
  profileOverride: Profile | null;
  providerOverride: string | null;
  modelKey: string | null;
  def: NodeDef;
  groupId: string | null;
  uiOnly?: boolean;
  groupLabel?: string;
  runState?: NodeRunStateName;
  percent?: number;
  errorCode?: string;
  cacheHit?: boolean;
  isExample?: boolean;
  provider?: string | null;
  effectiveProfile?: Profile;
}

export type CanvasNode = Node<AivNodeData, 'aivNode' | 'aivGroup'>;
export type CanvasEdge = Edge;

export type NodeRunStateName =
  | 'queued' | 'running' | 'succeeded' | 'failed' | 'blocked_config'
  | 'skipped' | 'cancelled' | 'cached';

export interface ProgressEvent {
  type: string;
  job_id?: string;
  graph_id?: string;
  node_id?: string;
  run_id?: string;
  state?: NodeRunStateName;
  node_type?: string;
  percent?: number;
  profile?: Profile;
  provider?: string | null;
  error_code?: string;
  message?: string;
  cache_hit?: boolean;
  issues?: ValidationIssue[];
}

export interface ValidationIssue {
  level: 'error' | 'warn' | 'warning';
  code: string;
  node_id?: string;
  node_ids?: string[];
  message: string;
}

export interface ProviderInfo {
  id: string;
  name: string;
  base: string;
  capabilities: Record<string, unknown>;
  key_configured: boolean;
}

export interface NodeDefsResponse {
  items: Record<string, NodeDef>;
  portTypeColors: Record<PortType, string>;
  edgePalette: string[];
}

export type ThemeName = 'deep' | 'light' | 'brand';
export type PageName = 'canvas' | 'models' | 'license' | 'history';
