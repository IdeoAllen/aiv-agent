/**
 * 授权 / 启动过渡层状态机 · ADR-0024。
 *
 * 设计原则（不影响性能与体验）：
 * 1. 纯视觉层：pointer-events:none，绝不拦截点击、不阻断交互与自动化验收。
 * 2. 不依赖真实网络时序：playTransition 按固定节奏播放阶段提示，结束自动淡出。
 * 3. 挂在 App.vue 根组件，路由 / 模式切换时不重建，可盖住跳转瞬间的白屏。
 * 4. 6 主题全部走 CSS 变量，无硬编码颜色。
 */
import { reactive } from 'vue';

export interface TransitionState {
  visible: boolean;
  title: string;
  label: string;
  note: string;
  progress: number;
  steps: string[];
  active: number;
}

export const transition = reactive<TransitionState>({
  visible: false,
  title: '正在为你准备本地视频工作台',
  label: '正在校验本机运行环境…',
  note: '本地运行 · 数据不出本机',
  progress: 0,
  steps: [],
  active: 0,
});

export interface PlayOpts {
  title?: string;
  label?: string;
  note?: string;
  steps: string[];
  stepMs?: number;
  doneLabel?: string;
}

let crawlTimer: ReturnType<typeof setInterval> | null = null;
let hideTimer: ReturnType<typeof setTimeout> | null = null;
let seqTimers: ReturnType<typeof setTimeout>[] = [];
let resolvePlay: (() => void) | null = null;

function clearAll() {
  if (crawlTimer) { clearInterval(crawlTimer); crawlTimer = null; }
  if (hideTimer) { clearTimeout(hideTimer); hideTimer = null; }
  seqTimers.forEach(clearTimeout);
  seqTimers = [];
  // 被打断的播放也要 resolve，避免调用方 await 永久悬挂。
  if (resolvePlay) { const r = resolvePlay; resolvePlay = null; r(); }
}

function show(o: PlayOpts) {
  clearAll();
  transition.visible = true;
  transition.title = o.title ?? '正在为你准备本地视频工作台';
  transition.note = o.note ?? '本地运行 · 数据不出本机';
  transition.steps = o.steps.length ? o.steps : ['校验本机环境', '载入界面', '准备就绪'];
  transition.active = 0;
  transition.progress = 6;
  transition.label = o.label ?? `${transition.steps[0]}…`;
  crawlTimer = setInterval(() => {
    if (transition.progress < 86) {
      transition.progress = Math.min(86, transition.progress + 2.5 + Math.random() * 3);
    }
  }, 170);
}

/**
 * 播放一段过渡并返回 Promise。阶段按 stepMs 递进，结束冲到 100% 后淡出。
 * Promise 在「进度完成」时 resolve（此时覆盖层仍在 320ms 淡出中），
 * 调用方可在此刻切换路由 / 模式，由覆盖层继续遮住白屏。
 */
export function playTransition(o: PlayOpts): Promise<void> {
  show(o);
  const stepMs = o.stepMs ?? 230;
  const total = transition.steps.length;
  return new Promise<void>((resolve) => {
    resolvePlay = resolve;
    transition.steps.forEach((label, i) => {
      seqTimers.push(setTimeout(() => {
        transition.active = i;
        transition.label = `${label}…`;
        transition.progress = Math.max(transition.progress, Math.round(((i + 1) / (total + 1)) * 88));
      }, i * stepMs));
    });
    seqTimers.push(setTimeout(() => {
      if (crawlTimer) { clearInterval(crawlTimer); crawlTimer = null; }
      transition.progress = 100;
      transition.active = total - 1;
      transition.label = o.doneLabel ?? '准备就绪，正在进入…';
      resolvePlay = null;
      resolve();
      hideTimer = setTimeout(() => { transition.visible = false; hideTimer = null; }, 320);
    }, total * stepMs));
  });
}

/** 立即收起（异常或主动取消时用，不等待动画）。 */
export function hideTransition() {
  clearAll();
  transition.visible = false;
}
