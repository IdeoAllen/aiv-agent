/** 应用外壳：顶栏 + 激活横幅 + 四页 + 全局 Toast。 */
import { useEffect } from 'react';
import type { PageName } from './types';
import { TitleBar } from './components/TitleBar';
import { CanvasPage } from './canvas/CanvasPage';
import { ModelManagerPage } from './pages/ModelManagerPage';
import { LicenseGatePage } from './pages/LicenseGatePage';
import { PublishHistoryPage } from './pages/PublishHistoryPage';
import { useGraphStore } from './store/useGraphStore';

let booted = false;

export function App() {
  const st = useGraphStore();

  useEffect(() => {
    if (booted) return;
    booted = true;
    void useGraphStore.getState().init();
  }, []);

  useEffect(() => {
    const pages: PageName[] = ['canvas', 'models', 'license', 'history'];
    const onHash = () => {
      const p = location.hash.replace('#', '');
      if (pages.includes(p as PageName)) {
        useGraphStore.setState({ page: p as PageName });
      }
    };
    window.addEventListener('hashchange', onHash);
    return () => window.removeEventListener('hashchange', onHash);
  }, []);

  return (
    <div className="app">
      <TitleBar />
      {!st.licenseActivated && (
        <div className="gate-banner">
          <span>⚠</span>
          <span><strong>管理员激活门</strong>：复制机器码发给管理员 → 拿到激活码填入即可运行。
            离线验签、断网可用；未激活时仍可自由编辑与体验画布。</span>
          <button className="btn sm" onClick={() => st.setPage('license')}>去激活 →</button>
        </div>
      )}
      {st.page === 'canvas' && <CanvasPage />}
      {st.page === 'models' && <ModelManagerPage />}
      {st.page === 'license' && <LicenseGatePage />}
      {st.page === 'history' && <PublishHistoryPage />}
      {st.toast && (
        <div className={`toast ${st.toast.kind}`} onClick={() =>
          useGraphStore.setState({ toast: null })}>
          {st.toast.msg}
        </div>
      )}
    </div>
  );
}
