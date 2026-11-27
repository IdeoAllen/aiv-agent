/** 画布主页面：ReactFlow 装配 + 双击建节点 + 实时连线校验 + 状态栏。 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  ReactFlow, Background, BackgroundVariant, Controls, MiniMap,
  ReactFlowProvider, useReactFlow, type Connection, type Edge,
  type NodeTypes, type EdgeTypes,
} from '@xyflow/react';
import '@xyflow/react/dist/style.css';
import { useGraphStore } from '../store/useGraphStore';
import { canConnect } from './graph/validate';
import { BaseNode } from './BaseNode';
import { GroupNode } from './GroupNode';
import { TypedEdge } from './TypedEdge';
import { ExampleBadge } from './ExampleBadge';
import { GraphToolbar } from './panels/GraphToolbar';
import { NodeLibrary } from './panels/NodeLibrary';
import { NodeParamPanel } from './panels/NodeParamPanel';
import { CATEGORY_ORDER, CATEGORY_LABELS, ICONS, NODE_DEFS_LIST } from './nodeRegistry';

// xyflow 的 NodeTypes 索引签名用通用 Node<Record<string, unknown>>；
// 组件内保留强类型 AivNodeData，故在此做一次边界 cast。
const nodeTypes = { aivNode: BaseNode, aivGroup: GroupNode } as unknown as NodeTypes;
const edgeTypes = { aivEdge: TypedEdge } as unknown as EdgeTypes;

function CanvasInner() {
  const st = useGraphStore();
  const { screenToFlowPosition, fitView } = useReactFlow();
  const hostRef = useRef<HTMLDivElement>(null);
  const lastPaneClick = useRef(0);
  const [menu, setMenu] = useState<{ x: number; y: number; flow: { x: number; y: number } } | null>(null);

  const isValidConnection = useCallback((c: Connection | Edge) => {
    const conn = c as Connection;
    return canConnect(conn.source, conn.sourceHandle ?? null,
      conn.target, conn.targetHandle ?? null,
      useGraphStore.getState().nodes, useGraphStore.getState().edges).ok;
  }, []);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement)?.tagName;
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
      const s = useGraphStore.getState();
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z') {
        e.preventDefault(); e.shiftKey ? s.redo() : s.undo();
      } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'y') {
        e.preventDefault(); s.redo();
      } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') {
        e.preventDefault(); void s.saveGraph();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  const errs = st.issues.filter((i) => i.level === 'error');
  const warns = st.issues.filter((i) => i.level !== 'error');

  const nodeMenu = useMemo(() => (
    <div className="popover" style={{ left: menu?.x, top: menu?.y }}
      onMouseLeave={() => setMenu(null)}>
      <h5>双击建节点 · 选择类型</h5>
      {CATEGORY_ORDER.slice(0, 5).map((cat) => (
        <div key={cat}>
          <h5 style={{ color: 'var(--accent)' }}>{CATEGORY_LABELS[cat]}</h5>
          {NODE_DEFS_LIST.filter((d) => d.category === cat).map((d) => (
            <button key={d.type} className="lib-item"
              onClick={() => {
                if (menu) st.addNode(d.type, menu.flow);
                setMenu(null);
              }}>
              <span className="lib-icon">{ICONS[d.icon] || '◆'}</span>{d.label}
            </button>
          ))}
        </div>
      ))}
    </div>
  ), [menu, st]);

  return (
    <div className="workspace">
      <NodeLibrary />
      <div className="canvas-wrap">
        <GraphToolbar />
        <div className="rf-host" ref={hostRef}>
          <ReactFlow
            nodes={st.nodes} edges={st.edges}
            nodeTypes={nodeTypes} edgeTypes={edgeTypes}
            onNodesChange={st.onNodesChange}
            onEdgesChange={st.onEdgesChange}
            onConnect={st.onConnect}
            isValidConnection={isValidConnection}
            onNodeClick={(_, n) => st.selectNode(n.id)}
            onEdgeClick={(_, e) => useGraphStore.setState({
              edges: st.edges.map((x) => ({ ...x, selected: x.id === e.id })),
              nodes: st.nodes.map((x) => ({ ...x, selected: false })),
              selectedNodeId: null,
            })}
            onNodeDragStart={() => st.beginChange()}
            onPaneClick={(e) => {
              st.selectNode(null);
              const now = Date.now();
              if (now - lastPaneClick.current < 320 && hostRef.current) {
                const rect = hostRef.current.getBoundingClientRect();
                setMenu({
                  x: Math.min(e.clientX - rect.left, rect.width - 250),
                  y: Math.min(e.clientY - rect.top, rect.height - 350),
                  flow: screenToFlowPosition({ x: e.clientX, y: e.clientY }),
                });
              }
              lastPaneClick.current = now;
            }}
            onMoveEnd={(_, vp) => st.setViewport(vp)}
            defaultViewport={st.viewport}
            fitView
            fitViewOptions={{ padding: 0.1, maxZoom: 1 }}
            minZoom={0.2} maxZoom={1.8}
            deleteKeyCode={['Backspace', 'Delete']}
            proOptions={{ hideAttribution: true }}
          >
            <Background variant={BackgroundVariant.Dots} gap={18} size={1}
              color="var(--border)" />
            <Controls showInteractive={false} />
            <MiniMap
              pannable zoomable
              maskColor="rgba(8,12,20,0.72)"
              nodeStrokeWidth={0}
              nodeColor={(n) => {
                const d = n.data as { uiOnly?: boolean; def?: { color?: string } };
                // 编组框不抢镜：半透明灰，避免盖住彩色节点
                return d?.uiOnly ? 'rgba(148,163,184,0.16)' : d?.def?.color || '#4f8cff';
              }}
            />
          </ReactFlow>

          {st.isExample && (
            <div style={{ position: 'absolute', top: 10, right: 12, zIndex: 20 }}
              title="离线示例画布：本地示意素材回放整条管线，不是模型生成结果">
              <ExampleBadge compact />
            </div>
          )}
          {menu && nodeMenu}
        </div>

        <div className="issues-bar">
          {st.issues.length === 0
            ? <div className="issue clean">✓ 图结构合法（端口类型 / 必填输入 / 环 / 汇聚 / 孤立节点均已校验）</div>
            : st.issues.slice(0, 20).map((i, idx) => (
              <div key={idx} className={`issue ${i.level === 'error' ? 'error' : 'warn'}`}>
                <span className="code">{i.code}</span><span>{i.message}</span>
              </div>
            ))}
        </div>

        <div className="statusbar">
          <span>节点 <b>{st.nodes.filter((n) => !n.data.uiOnly).length}</b></span>
          <span>连线 <b>{st.edges.length}</b></span>
          <span>编组 <b>{st.nodes.filter((n) => n.data.uiOnly).length}</b></span>
          <span style={{ color: errs.length ? 'var(--err)' : 'var(--ok)' }}>
            错误 <b>{errs.length}</b>
          </span>
          <span style={{ color: warns.length ? 'var(--warn)' : 'var(--muted)' }}>提示 {warns.length}</span>
          <span className="spacer" />
          <span className="pill">
            <i className={`dot ${st.backendOk ? 'ok' : 'err'}`} />
            {st.backendOk ? '后端 :8765' : '后端离线（内置示例）'}
          </span>
          <span className="pill">
            <i className={`dot ${st.wsConnected ? 'ok' : 'warn'}`} />
            WS {st.wsConnected ? '已连接' : '重连中'}
          </span>
          <span className="pill">
            <i className={`dot ${st.licenseActivated ? 'ok' : 'warn'}`} />
            {st.licenseActivated ? '已激活' : '未激活'}
          </span>
          <button className="btn ghost sm" onClick={() => void fitView({ padding: 0.1 })}>适应画布</button>
        </div>
      </div>
      <NodeParamPanel />
    </div>
  );
}

export function CanvasPage() {
  return <ReactFlowProvider><CanvasInner /></ReactFlowProvider>;
}
