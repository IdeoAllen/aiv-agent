/** 全局状态：画布数据 / 历史 / 页面 / 主题 / 授权 / 运行进度。 */
import { create } from 'zustand';
import {
  applyNodeChanges, applyEdgeChanges, type Connection,
  type EdgeChange, type NodeChange, type Viewport,
} from '@xyflow/react';
import type {
  AivNodeData, CanvasEdge, CanvasNode, GraphJSON, PageName, ProgressEvent,
  ThemeName, ValidationIssue,
} from '../types';
import { api } from '../api/client';
import { subscribeProgress } from '../api/ws';
import { createNodeData, NODE_DEFS, portColor } from '../canvas/nodeRegistry';
import {
  canConnect, validateGraph, errorsOf, dirtyDownstream,
} from '../canvas/graph/validate';
import { fromRF, toRF, downloadGraph, readGraphFile } from '../canvas/graph/serialize';
import { migrate, MigrationError } from '../canvas/graph/migrate';
import { History, type CanvasSnapshot } from '../canvas/graph/history';
import {
  align as alignNodes, distribute as distributeNodes, autoLayout as autoLayoutFn,
} from '../canvas/graph/layout';
import fallbackPreset from '../../../data/presets/default_pipeline.aivcanvas.json';

const history = new History();
const uid = (p: string) => `${p}_${Math.random().toString(36).slice(2, 10)}`;

export interface Toast { msg: string; kind: 'info' | 'ok' | 'warn' | 'err' }

interface State {
  nodes: CanvasNode[];
  edges: CanvasEdge[];
  graphId: string | null;
  graphName: string;
  isExample: boolean;
  selectedNodeId: string | null;
  viewport: Viewport;
  dirty: boolean;
  issues: ValidationIssue[];
  theme: ThemeName;
  page: PageName;
  licenseActivated: boolean;
  wsConnected: boolean;
  backendOk: boolean;
  jobId: string | null;
  canUndo: boolean;
  canRedo: boolean;
  toast: Toast | null;
  saving: boolean;
  running: boolean;

  init: () => Promise<void>;
  setPage: (p: PageName) => void;
  setTheme: (t: ThemeName) => void;
  notify: (msg: string, kind?: Toast['kind']) => void;
  setLicense: (v: boolean) => void;

  onNodesChange: (c: NodeChange<CanvasNode>[]) => void;
  onEdgesChange: (c: EdgeChange<CanvasEdge>[]) => void;
  onConnect: (c: Connection) => void;
  setViewport: (v: Viewport) => void;
  selectNode: (id: string | null) => void;

  beginChange: () => void;
  undo: () => void;
  redo: () => void;
  addNode: (type: string, position?: { x: number; y: number }) => void;
  deleteSelected: () => void;
  groupSelected: () => void;
  updateNodeData: (id: string, patch: Partial<AivNodeData>) => void;
  updateParam: (id: string, key: string, value: unknown) => void;
  setEdgeColor: (id: string, color: string) => void;
  alignSelected: (mode: 'left' | 'right' | 'top' | 'bottom' | 'centerX') => void;
  distributeSelected: (axis: 'h' | 'v') => void;
  autoLayout: () => void;

  loadGraph: (g: GraphJSON, meta?: { graphId?: string | null; name?: string }) => void;
  newFromPreset: (key: string) => Promise<void>;
  loadExample: () => Promise<void>;
  saveGraph: () => Promise<void>;
  importFile: (file: File) => Promise<void>;
  exportFile: () => void;
  runGraph: (mode?: 'full' | 'example') => Promise<void>;
  retryNode: (nodeId: string) => Promise<void>;
  applyProgress: (e: ProgressEvent) => void;
  refreshValidation: () => ValidationIssue[];
}

function snapshot(nodes: CanvasNode[], edges: CanvasEdge[]): CanvasSnapshot {
  return { nodes: nodes as unknown[], edges: edges as unknown[] };
}

export const useGraphStore = create<State>((set, get) => ({
  nodes: [], edges: [],
  graphId: null, graphName: '默认管线示例（离线示意）', isExample: true,
  selectedNodeId: null, viewport: { x: 0, y: 0, zoom: 0.75 },
  dirty: false, issues: [], theme: 'deep', page: 'canvas',
  licenseActivated: false, wsConnected: false, backendOk: false,
  jobId: null, canUndo: false, canRedo: false, toast: null,
  saving: false, running: false,

  notify: (msg, kind = 'info') => {
    set({ toast: { msg, kind } });
    window.setTimeout(() => {
      if (get().toast?.msg === msg) set({ toast: null });
    }, 4200);
  },
  setPage: (p) => {
    set({ page: p });
    const h = p === 'canvas' ? '' : `#${p}`;
    if (location.hash !== h) {
      window.history.replaceState(null, '', h || location.pathname);
    }
  },
  setTheme: (t) => {
    set({ theme: t });
    document.documentElement.dataset.theme = t;
    localStorage.setItem('aiv-theme', t);
  },
  setLicense: (v) => set({ licenseActivated: v }),

  init: async () => {
    const t = (localStorage.getItem('aiv-theme') as ThemeName) || 'deep';
    document.documentElement.dataset.theme = t;
    set({ theme: t });

    // 支持 #models / #license / #history 深链（便于直接打开某页）
    const hash = location.hash.replace('#', '');
    const pages: PageName[] = ['canvas', 'models', 'license', 'history'];
    if (pages.includes(hash as PageName)) set({ page: hash as PageName });

    // 首屏：优先离线示例；后端不可用则回退内置预设 JSON（纯前端也能展示）
    let graph: GraphJSON | null = null;
    try {
      const h = await api.health();
      set({ backendOk: !!h.ok });
      const st = await api.licenseStatus();
      set({ licenseActivated: st.activated });
      const ex = await api.examples();
      graph = migrate(ex.items.length
        ? await api.example(ex.items[0])
        : await api.preset('default_pipeline'));
    } catch {
      set({ backendOk: false });
      try { graph = migrate(fallbackPreset); } catch { graph = null; }
    }
    if (graph) get().loadGraph(graph, { graphId: null, name: graph.name });
    set({ issues: get().refreshValidation() });

    subscribeProgress((e) => get().applyProgress(e),
      (connected) => set({ wsConnected: connected }));
  },

  onNodesChange: (changes) => {
    const nodes = applyNodeChanges(changes, get().nodes);
    const changed = changes.some((c) => c.type === 'remove' || c.type === 'position');
    set({ nodes, dirty: get().dirty || changed });
    set({ issues: validateGraph(nodes, get().edges) });
  },
  onEdgesChange: (changes) => {
    const edges = applyEdgeChanges(changes, get().edges);
    set({ edges, dirty: get().dirty || changes.some((c) => c.type === 'remove') });
    set({ issues: validateGraph(get().nodes, edges) });
  },
  onConnect: (c) => {
    const { nodes, edges } = get();
    const verdict = canConnect(c.source, c.sourceHandle ?? null,
      c.target, c.targetHandle ?? null, nodes, edges);
    if (!verdict.ok) { get().notify(verdict.reason || '连线不合法', 'warn'); return; }
    const src = nodes.find((n) => n.id === c.source);
    const outPort = NODE_DEFS[src?.data.nodeType || '']?.ports.outputs
      .find((p) => p.id === (c.sourceHandle || 'out'));
    const color = outPort ? portColor(outPort.type) : '#94a3b8';
    get().beginChange();
    const edge: CanvasEdge = {
      id: uid('e'), source: c.source, target: c.target,
      sourceHandle: c.sourceHandle || 'out', targetHandle: c.targetHandle || 'in',
      type: 'aivEdge', label: '',
      data: { color },
      style: { stroke: color, strokeWidth: 2 },
    };
    const next = [...edges, edge];
    set({ edges: next, dirty: true, issues: validateGraph(nodes, next) });
  },
  setViewport: (v) => set({ viewport: v }),
  selectNode: (id) => set({ selectedNodeId: id }),

  beginChange: () => {
    history.push(snapshot(get().nodes, get().edges));
    set({ canUndo: history.canUndo, canRedo: history.canRedo });
  },
  undo: () => {
    const s = history.undo(snapshot(get().nodes, get().edges));
    if (!s) return;
    const nodes = s.nodes as CanvasNode[], edges = s.edges as CanvasEdge[];
    set({
      nodes, edges, canUndo: history.canUndo, canRedo: history.canRedo, dirty: true,
      issues: validateGraph(nodes, edges),
    });
  },
  redo: () => {
    const s = history.redo(snapshot(get().nodes, get().edges));
    if (!s) return;
    const nodes = s.nodes as CanvasNode[], edges = s.edges as CanvasEdge[];
    set({
      nodes, edges, canUndo: history.canUndo, canRedo: history.canRedo, dirty: true,
      issues: validateGraph(nodes, edges),
    });
  },

  addNode: (type, position) => {
    const def = NODE_DEFS[type];
    if (!def) { get().notify(`未知节点类型 ${type}`, 'err'); return; }
    if (!def.multiInstance && get().nodes.some((n) => n.data.nodeType === type)) {
      get().notify(`${def.label} 只允许一个实例`, 'warn'); return;
    }
    get().beginChange();
    const pos = position || { x: 160 + Math.random() * 160, y: 120 + Math.random() * 200 };
    const node: CanvasNode = {
      id: uid('n'), type: 'aivNode', position: pos,
      style: {
        width: 200,
        height: Math.max(96, 68 + Math.max(def.ports.inputs.length, def.ports.outputs.length) * 20),
      },
      data: createNodeData(type, get().isExample),
    };
    const nodes = [...get().nodes, node];
    set({ nodes, dirty: true, selectedNodeId: node.id,
      issues: validateGraph(nodes, get().edges) });
    get().notify(`已添加节点：${def.label}`, 'ok');
  },

  deleteSelected: () => {
    const selected = new Set(get().nodes.filter((n) => n.selected).map((n) => n.id));
    if (!selected.size) { get().notify('请先选中要删除的节点', 'warn'); return; }
    get().beginChange();
    const nodes = get().nodes.filter((n) => !selected.has(n.id));
    const edges = get().edges.filter((e) => !selected.has(e.source) && !selected.has(e.target));
    set({ nodes, edges, dirty: true, selectedNodeId: null,
      issues: validateGraph(nodes, edges) });
  },

  groupSelected: () => {
    const members = get().nodes.filter((n) => n.selected && !n.data.uiOnly);
    if (members.length < 1) { get().notify('请先选中要编组的节点', 'warn'); return; }
    get().beginChange();
    const gid = uid('grp');
    const xs = members.map((n) => n.position.x), ys = members.map((n) => n.position.y);
    const width = Math.max(...members.map((n) => n.position.x + Number(n.style?.width || 200)))
      - Math.min(...xs) + 60;
    const height = Math.max(...members.map((n) => n.position.y + Number(n.style?.height || 100)))
      - Math.min(...ys) + 80;
    const data = createNodeData('group.frame');
    data.uiOnly = true; data.groupLabel = '新建分组'; data.label = '新建分组';
    const groupNode: CanvasNode = {
      id: gid, type: 'aivGroup',
      position: { x: Math.min(...xs) - 30, y: Math.min(...ys) - 46 },
      style: { width, height, zIndex: -1 }, data, selectable: true, draggable: true,
    };
    const nodes = [
      ...get().nodes.map((n) => n.selected && !n.data.uiOnly
        ? { ...n, data: { ...n.data, groupId: gid }, selected: false } as CanvasNode : n),
      groupNode,
    ];
    set({ nodes, dirty: true });
    get().notify(`已编组 ${members.length} 个节点`, 'ok');
  },

  updateNodeData: (id, patch) => {
    get().beginChange();
    const affected = new Set(dirtyDownstream(id, get().edges));
    const nodes = get().nodes.map((n) => {
      if (n.id === id) return { ...n, data: { ...n.data, ...patch } } as CanvasNode;
      if (affected.has(n.id) && n.data.runState)
        return { ...n, data: { ...n.data, runState: undefined } } as CanvasNode;
      return n;
    });
    set({ nodes, dirty: true, issues: validateGraph(nodes, get().edges) });
    get().notify('配置已更新，该节点及下游需重跑', 'info');
  },
  updateParam: (id, key, value) => {
    const n = get().nodes.find((x) => x.id === id);
    if (!n) return;
    get().updateNodeData(id, { params: { ...n.data.params, [key]: value } });
  },
  setEdgeColor: (id, color) => {
    get().beginChange();
    const edges = get().edges.map((e) => e.id === id
      ? { ...e, data: { ...e.data, color }, style: { ...e.style, stroke: color } } : e);
    set({ edges, dirty: true });
  },
  alignSelected: (mode) => {
    const sel = get().nodes.filter((n) => n.selected);
    if (sel.length < 2) { get().notify('请至少选中 2 个节点', 'warn'); return; }
    get().beginChange();
    const map = new Map(alignNodes(sel, mode).map((n) => [n.id, n]));
    set({ nodes: get().nodes.map((n) => map.get(n.id) || n), dirty: true });
  },
  distributeSelected: (axis) => {
    const sel = get().nodes.filter((n) => n.selected);
    if (sel.length < 3) { get().notify('请至少选中 3 个节点', 'warn'); return; }
    get().beginChange();
    const map = new Map(distributeNodes(sel, axis).map((n) => [n.id, n]));
    set({ nodes: get().nodes.map((n) => map.get(n.id) || n), dirty: true });
  },
  autoLayout: () => {
    get().beginChange();
    set({ nodes: autoLayoutFn(get().nodes, get().edges), dirty: true });
    get().notify('已按拓扑层级自动排布', 'ok');
  },

  loadGraph: (g, meta) => {
    const { nodes, edges } = toRF(g);
    history.clear();
    set({
      nodes, edges,
      graphId: meta?.graphId ?? g.graph_id ?? null,
      graphName: meta?.name || g.name || '未命名画布',
      isExample: !!g.is_example,
      viewport: g.viewport || { x: 0, y: 0, zoom: 0.75 },
      selectedNodeId: null, dirty: false,
      canUndo: false, canRedo: false,
      issues: validateGraph(nodes, edges),
    });
  },

  newFromPreset: async (key) => {
    try {
      const g = migrate(await api.preset(key));
      get().loadGraph(g, { graphId: null, name: g.name });
      get().notify(`已载入预设管线：${g.name}`, 'ok');
    } catch (e) { get().notify(`载入预设失败：${String(e)}`, 'err'); }
  },
  loadExample: async () => {
    try {
      const ex = await api.examples();
      const g = migrate(ex.items.length ? await api.example(ex.items[0]) : fallbackPreset);
      get().loadGraph(g, { graphId: null, name: g.name });
      get().notify('已载入离线示例画布（本地示意素材、非模型生成结果）', 'ok');
    } catch {
      try {
        const g = migrate(fallbackPreset);
        get().loadGraph(g, { graphId: null, name: g.name });
        get().notify('后端不可用，已载入内置离线示例', 'info');
      } catch (e) { get().notify(`载入示例失败：${String(e)}`, 'err'); }
    }
  },

  saveGraph: async () => {
    const { nodes, edges, graphId, graphName, isExample, viewport } = get();
    const all = validateGraph(nodes, edges);
    set({ issues: all });
    if (errorsOf(all).length) {
      get().notify(`图校验未通过（${errorsOf(all).length} 项），请先修复再保存`, 'err');
      return;
    }
    const g = fromRF(nodes, edges, {
      graph_id: graphId || '', name: graphName, is_example: isExample, viewport,
    });
    set({ saving: true });
    try {
      const out = graphId
        ? await api.updateGraph(graphId, { name: graphName, graph: g })
        : await api.createGraph({ name: graphName, graph: g, is_example: isExample });
      set({ graphId: out.id, graphName: out.name, dirty: false, saving: false });
      get().notify(`已保存到本机：${out.name}`, 'ok');
    } catch (e) {
      set({ saving: false });
      get().notify(`保存失败：${String(e)}`, 'err');
    }
  },

  exportFile: () => {
    const { nodes, edges, graphName, isExample, viewport } = get();
    downloadGraph(fromRF(nodes, edges,
      { name: graphName, is_example: isExample, viewport }));
    get().notify('已导出 .aivcanvas.json', 'ok');
  },

  importFile: async (file) => {
    try {
      const g = migrate(await readGraphFile(file));
      const r = toRF(g);
      const errs = errorsOf(validateGraph(r.nodes, r.edges));
      if (errs.length) { get().notify(`导入的图有 ${errs.length} 项校验错误`, 'err'); return; }
      try {
        const out = await api.importGraph(g);
        if (!out.ok) { get().notify(`后端拒绝导入：${out.message}`, 'err'); return; }
        get().loadGraph(g, { graphId: out.graph_id || null, name: g.name });
      } catch {
        get().loadGraph(g, { graphId: null, name: g.name });
      }
      get().notify(`已导入：${g.name}`, 'ok');
    } catch (e) {
      const msg = e instanceof MigrationError ? e.message : String(e);
      get().notify(`导入失败：${msg}`, 'err');
    }
  },

  runGraph: async (mode = 'full') => {
    const { nodes, edges, graphId, isExample } = get();
    const issues = validateGraph(nodes, edges);
    set({ issues });
    if (errorsOf(issues).length) {
      get().notify('图校验未通过，请先修复错误再运行', 'err'); return;
    }
    if (!get().licenseActivated) {
      get().notify('请先完成管理员激活（授权页）', 'warn');
      set({ page: 'license' }); return;
    }
    if (!graphId) await get().saveGraph();
    const gid = get().graphId;
    if (!gid) { get().notify('保存失败，无法运行', 'err'); return; }
    set({ running: true, jobId: null });
    try {
      const r = await api.startRun(gid, mode === 'example' || isExample ? 'example' : 'full');
      set({ running: false });
      get().notify(`已启动运行（${r.mode}），进度实时回写节点`, 'ok');
    } catch (e) {
      set({ running: false });
      get().notify(`运行失败：${String(e)}`, 'err');
    }
  },

  retryNode: async (nodeId) => {
    const jid = get().jobId;
    if (!jid) { get().notify('当前没有可重试的运行任务', 'warn'); return; }
    try {
      await api.retryNode(jid, nodeId);
      get().notify('已重跑该节点及下游', 'ok');
    } catch (e) { get().notify(`重试失败：${String(e)}`, 'err'); }
  },

  applyProgress: (e) => {
    if (e.type === 'GraphError' || e.type === 'RunError') {
      get().notify(e.type === 'GraphError'
        ? `图错误：${JSON.stringify(e.issues || [])}`
        : `运行错误：${e.message || ''}`, 'err');
      set({ running: false });
      return;
    }
    if (e.job_id) set({ jobId: e.job_id });
    if (!e.node_id || !e.state) return;
    const nodes = get().nodes.map((n) => n.id === e.node_id
      ? {
        ...n,
        data: {
          ...n.data,
          runState: e.state,
          percent: e.percent ?? n.data.percent,
          errorCode: e.error_code,
          cacheHit: e.cache_hit,
          effectiveProfile: (e.profile as AivNodeData['effectiveProfile']) || n.data.effectiveProfile,
          provider: e.provider ?? n.data.provider,
        },
      } as CanvasNode : n);
    set({ nodes });
    if (['succeeded', 'cached'].includes(e.state || '')
      && nodes.every((n) => n.data.uiOnly
        || ['succeeded', 'cached'].includes(n.data.runState || ''))) {
      set({ running: false });
      get().notify('全部节点已完成', 'ok');
    }
  },

  refreshValidation: () => {
    const issues = validateGraph(get().nodes, get().edges);
    set({ issues });
    return issues;
  },
}));
