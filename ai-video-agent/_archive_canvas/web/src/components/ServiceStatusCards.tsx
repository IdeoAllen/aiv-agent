/** 服务状态卡 ×5：未检测 / 检测中 / 已就绪 / 未配置 四态动态聚合。 */
import { useCallback, useEffect, useState } from 'react';
import { api } from '../api/client';

type CardState = 'unchecked' | 'checking' | 'ready' | 'unconfigured' | 'offline';
interface Card { key: string; name: string; desc: string; state: CardState; hint: string }

const INITIAL: Card[] = [
  { key: 'parse', name: '抖音解析', desc: '链接 / 素材输入', state: 'unchecked', hint: '内置能力，无需配置' },
  { key: 'rewrite', name: '改写模型', desc: '口播改写 / 标题话题', state: 'unchecked', hint: '本地 Qwen 或云 API' },
  { key: 'audio', name: '音频服务', desc: '配音 / 声音克隆', state: 'unchecked', hint: '本地 TTS/RVC 或云 API' },
  { key: 'video', name: '视频服务', desc: '数字人 / 画面生成', state: 'unchecked', hint: '本地 MuseTalk 或云 API' },
  { key: 'editor', name: '剪辑导出', desc: '字幕 / 封面 / 成片', state: 'unchecked', hint: '本机 ffmpeg，强制本地' },
];

const LABEL: Record<CardState, string> = {
  unchecked: '未检测', checking: '检测中…', ready: '已就绪',
  unconfigured: '未配置 · 去配置 →', offline: '后端离线',
};

export function ServiceStatusCards({ onConfig }: { onConfig?: () => void }) {
  const [cards, setCards] = useState<Card[]>(INITIAL);
  const [at, setAt] = useState<string>('');

  const detect = useCallback(async () => {
    setCards((cs) => cs.map((c) => ({ ...c, state: 'checking' })));
    let configured: Record<string, boolean> = {};
    let backendOk = false;
    try {
      const r = await api.providers();
      configured = Object.fromEntries(r.items.map((p) => [p.id, p.key_configured]));
      backendOk = true;
      await api.localProbe();
    } catch { backendOk = false; }
    const anyKey = Object.values(configured).some(Boolean);
    setCards(INITIAL.map((c) => {
      if (!backendOk) return { ...c, state: 'offline' };
      if (c.key === 'parse' || c.key === 'editor') return { ...c, state: 'ready' };
      return { ...c, state: anyKey ? 'ready' : 'unconfigured' };
    }));
    setAt(new Date().toLocaleTimeString('zh-CN'));
  }, []);

  useEffect(() => { void detect(); }, [detect]);

  return (
    <div className="cards">
      {cards.map((c) => (
        <div key={c.key} className={`card ${
          c.state === 'ready' ? 'ok' : c.state === 'unconfigured' ? 'warn'
            : c.state === 'offline' ? 'err' : ''}`}>
          <div className="k">{c.name} · {c.desc}</div>
          <div className="v" style={{ fontSize: c.state === 'unconfigured' ? 13 : 17 }}>
            {LABEL[c.state]}
          </div>
          <div className="d">
            {c.hint}
            {c.state === 'unconfigured' && onConfig && (
              <button className="btn ghost sm" style={{ marginTop: 7 }}
                onClick={onConfig}>去模型管理配置 →</button>
            )}
          </div>
        </div>
      ))}
      <div className="card">
        <div className="k">检测策略</div>
        <div className="v" style={{ fontSize: 13 }}>按需检测</div>
        <div className="d">
          连接和余额按需检测，切换平台不会发送请求。
          {at && <span style={{ display: 'block', marginTop: 4 }}>最近检测 {at}</span>}
          <button className="btn ghost sm" style={{ marginTop: 7 }}
            onClick={() => void detect()}>重新检测</button>
        </div>
      </div>
    </div>
  );
}
