/** 画布工具栏：预设 / 示例 / 保存 / 导入导出 / 运行 / 撤销重做 / 布局 / 编组。 */
import { useRef, useState } from 'react';
import { api } from '../../api/client';
import { useGraphStore } from '../../store/useGraphStore';

export function GraphToolbar() {
  const st = useGraphStore();
  const fileRef = useRef<HTMLInputElement>(null);
  const [presetOpen, setPresetOpen] = useState(false);
  const [presets, setPresets] = useState<string[]>([]);

  const openPresets = async () => {
    if (!presets.length) {
      try {
        const r = await api.presets();
        setPresets(r.items.length ? r.items : ['default_pipeline']);
      } catch { setPresets(['default_pipeline']); }
    }
    setPresetOpen((v) => !v);
  };

  return (
    <div className="toolbar">
      <input
        className="graph-name" value={st.graphName}
        onChange={(e) => useGraphStore.setState({ graphName: e.target.value, dirty: true })}
        title="画布名称"
      />
      {st.dirty && <span className="pill" style={{ color: 'var(--warn)' }}>未保存</span>}
      <span className="sep" />

      <div style={{ position: 'relative' }}>
        <button className="btn ghost sm" onClick={openPresets}>预设管线 ▾</button>
        {presetOpen && (
          <div className="popover" style={{ top: 34, left: 0 }}>
            <h5>从预设新建</h5>
            {presets.map((p) => (
              <button key={p} className="lib-item" onClick={() => {
                setPresetOpen(false); void st.newFromPreset(p);
              }}>
                <span className="lib-icon">▤</span>{p}
              </button>
            ))}
          </div>
        )}
      </div>
      <button className="btn ghost sm" onClick={() => void st.loadExample()}>离线示例</button>
      <span className="sep" />

      <button className="btn sm" onClick={() => void st.saveGraph()} disabled={st.saving}>
        {st.saving ? '保存中…' : '保存'}
      </button>
      <button className="btn ghost sm" onClick={() => fileRef.current?.click()}>导入</button>
      <button className="btn ghost sm" onClick={st.exportFile}>导出</button>
      <input
        ref={fileRef} type="file" accept=".json,.aivcanvas.json" hidden
        onChange={(e) => {
          const f = e.target.files?.[0];
          if (f) void st.importFile(f);
          e.target.value = '';
        }}
      />
      <span className="sep" />

      <button className="btn ghost sm" onClick={st.undo} disabled={!st.canUndo} title="Ctrl+Z">↶ 撤销</button>
      <button className="btn ghost sm" onClick={st.redo} disabled={!st.canRedo} title="Ctrl+Y">↷ 重做</button>
      <button className="btn ghost sm" onClick={st.autoLayout}>自动布局</button>
      <button className="btn ghost sm" onClick={st.groupSelected}>编组</button>
      <button className="btn ghost sm" onClick={() => st.alignSelected('left')}>左对齐</button>
      <button className="btn ghost sm" onClick={() => st.distributeSelected('v')}>纵向等距</button>
      <button className="btn ghost sm danger" onClick={st.deleteSelected}>删除选中</button>

      <span className="spacer" style={{ marginLeft: 'auto' }} />
      <button className="btn sm" onClick={() => void st.runGraph('example')} disabled={st.running}>
        离线回放
      </button>
      <button className="btn primary sm" onClick={() => void st.runGraph('full')} disabled={st.running}>
        {st.running ? '运行中…' : '▶ 一键运行'}
      </button>
    </div>
  );
}
