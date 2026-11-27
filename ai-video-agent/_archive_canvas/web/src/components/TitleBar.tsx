/** 顶栏：品牌 / 四页导航 / 主题 / 后端·WS·授权状态。 */
import { useGraphStore } from '../store/useGraphStore';
import type { PageName, ThemeName } from '../types';

const PAGES: { id: PageName; label: string }[] = [
  { id: 'canvas', label: '节点画布' },
  { id: 'models', label: '模型管理' },
  { id: 'license', label: '授权激活' },
  { id: 'history', label: '运行记录' },
];
const THEMES: { id: ThemeName; label: string }[] = [
  { id: 'deep', label: '深' }, { id: 'light', label: '浅' }, { id: 'brand', label: '品牌' },
];

export function TitleBar() {
  const st = useGraphStore();
  return (
    <header className="titlebar">
      <div className="brand">
        <span className="brand-mark">AI</span>
        <span>爆款智能体 <span className="brand-sub">· 节点画布 v1.0</span></span>
      </div>
      <nav className="nav">
        {PAGES.map((p) => (
          <button key={p.id} className={st.page === p.id ? 'active' : ''}
            onClick={() => st.setPage(p.id)}>{p.label}</button>
        ))}
      </nav>
      <div className="titlebar-right">
        <span className="pill"><i className={`dot ${st.backendOk ? 'ok' : 'err'}`} />后端</span>
        <span className="pill"><i className={`dot ${st.wsConnected ? 'ok' : 'warn'}`} />WS</span>
        <span className="pill"><i className={`dot ${st.licenseActivated ? 'ok' : 'warn'}`} />
          {st.licenseActivated ? '已激活' : '未激活'}</span>
        <div className="theme-seg">
          {THEMES.map((t) => (
            <button key={t.id} className={st.theme === t.id ? 'on' : ''}
              onClick={() => st.setTheme(t.id)} title={`${t.label}色主题`}>{t.label}</button>
          ))}
        </div>
      </div>
    </header>
  );
}
