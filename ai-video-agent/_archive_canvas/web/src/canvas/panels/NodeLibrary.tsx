/** 左侧节点库：23 种节点按类别分组，点击添加；与 node_ports.schema.json 同源。 */
import { CATEGORY_LABELS, CATEGORY_ORDER, ICONS, NODE_DEFS_LIST } from '../nodeRegistry';
import { useGraphStore } from '../../store/useGraphStore';

export function NodeLibrary() {
  const addNode = useGraphStore((s) => s.addNode);
  return (
    <aside className="library">
      <h4>节点库 · {NODE_DEFS_LIST.length} 种</h4>
      {CATEGORY_ORDER.map((cat) => {
        const items = NODE_DEFS_LIST.filter((d) => d.category === cat);
        if (!items.length) return null;
        return (
          <div className="lib-group" key={cat}>
            <div className="lib-group-title">
              <span>{CATEGORY_LABELS[cat] || cat}</span><span>{items.length}</span>
            </div>
            {items.map((d) => (
              <button key={d.type} className="lib-item" onClick={() => addNode(d.type)}
                title={`${d.type} · 双击画布空白处也可快速添加`}>
                <span className="lib-icon">{ICONS[d.icon] || '◆'}</span>
                <span>{d.label}</span>
                <i className="lib-swatch" style={{ background: d.color }} />
              </button>
            ))}
          </div>
        );
      })}
      <div className="lib-hint">
        拖拽节点排布 · 从右侧圆点拉出连线 · 双击画布空白快速建节点 · 框选后对齐/编组。
        端口类型不匹配或成环会被实时拦截。
      </div>
    </aside>
  );
}
