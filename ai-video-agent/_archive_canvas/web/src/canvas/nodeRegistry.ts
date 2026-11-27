/**
 * 节点定义表 —— 单一数据源 = adapters/contracts/node_ports.schema.json。
 * 前端编译期静态 import，离线可用；后端 /api/graphs/node-defs 返回同一份。
 */
import raw from '../../../adapters/contracts/node_ports.schema.json';
import cap from '../../../adapters/contracts/capability.json';
import type { AivNodeData, NodeDef, PortType, Profile } from '../types';

const contract = raw as unknown as {
  nodeDefs: NodeDef[];
  portTypeColors: Record<PortType, string>;
  edgePalette: string[];
};

const capability = cap as unknown as {
  providers: Record<string, unknown> & { default: string[]; extensible: string[] };
  adapters: Record<string, { local?: boolean; cloud?: boolean; cloud_providers?: string[] }>;
};

export const PROVIDER_IDS: string[] = [
  ...capability.providers.default, ...capability.providers.extensible,
];

export const PROVIDER_NAMES: Record<string, string> = Object.fromEntries(
  PROVIDER_IDS.map((id) => {
    const info = capability.providers[id] as { name?: string } | undefined;
    return [id, info?.name || id];
  }),
);

export const ADAPTERS = capability.adapters;

/** 某节点类型是否允许本地 / 云（决定 Provider 下拉的可选项）。 */
export function nodeCapabilities(nodeType: string): { local: boolean; cloud: boolean; providers: string[] } {
  const impl = NODE_DEFS[nodeType]?.type.startsWith('process.')
    ? nodeType.split('.')[1] : '';
  const a = capability.adapters[impl];
  if (!a) return { local: false, cloud: false, providers: [] };
  return {
    local: !!a.local,
    cloud: !!a.cloud,
    providers: a.cloud_providers || [],
  };
}

export const NODE_DEFS: Record<string, NodeDef> = Object.fromEntries(
  contract.nodeDefs.map((d) => [d.type, d]),
);
export const PORT_COLORS = contract.portTypeColors;
export const EDGE_PALETTE = contract.edgePalette;
export const NODE_DEFS_LIST = contract.nodeDefs;

export const PRESET_TYPES = contract.nodeDefs.slice(0, 8).map((d) => d.type);

export const CATEGORY_LABELS: Record<string, string> = {
  input: '输入', process: '处理', asset: '素材', prompt: '文本',
  control: '控制', group: '编组', example: '示例',
};

export const CATEGORY_ORDER = ['input', 'process', 'asset', 'prompt', 'control', 'group', 'example'];

export function getDef(type: string): NodeDef {
  const d = NODE_DEFS[type];
  if (!d) throw new Error(`未知节点类型: ${type}`);
  return d;
}

export function effectiveProfile(d: AivNodeData): Profile {
  return d.profileOverride ?? d.def.defaultProfile;
}

export function createNodeData(type: string, isExample = false): AivNodeData {
  const def = getDef(type);
  return {
    nodeType: type,
    label: def.label,
    params: { ...def.defaults },
    profileOverride: null,
    providerOverride: def.defaultProvider,
    modelKey: null,
    def,
    groupId: null,
    isExample,
    effectiveProfile: def.defaultProfile,
    provider: def.defaultProvider,
  };
}

/** 端口颜色（连线与 Handle 共用）。 */
export function portColor(type: PortType): string {
  return PORT_COLORS[type] || PORT_COLORS.any;
}

/** 图标字符（零依赖，避免引入图标库）。 */
export const ICONS: Record<string, string> = {
  link: '🔗', mic: '🎙', sparkles: '✨', hash: '#', volume: '🔊',
  user: '🧑', film: '🎬', send: '📤', image: '🖼', music: '🎵',
  video: '📹', 'file-text': '📄', portrait: '👤', code: '</>',
  book: '📖', grid: '▦', sticky: '🗒', wand: '🪄',
  'git-branch': '⑂', 'git-merge': '⑃', frame: '▢', message: '💬', play: '▶',
};
