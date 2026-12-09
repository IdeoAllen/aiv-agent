/** 4.0 `project-layout` provide() 的 open/close 全局 loading 遮罩（ADR-0048）。
 *  1:1 复刻：open({message}) → 全屏遮罩；finally close() → 关闭。
 *  4.0 原实现见 app.asar 解包 index-BIv-nh2h.js / index-CJDPZBG_.css。
 *  不新增后端字段、接口、控件；仅补齐复刻对象已有的全局加载层。 */
import { defineStore } from 'pinia';

export const useLoading = defineStore('loading', {
  state: () => ({
    isShow: false,
    message: '加载中...',
    percent: 0,   // ADR-0069: real percent from jobs, 0 = indeterminate
    progressMode: false,  // long task -> show 4.0 determinate progressbar
    closable: true,
    cancelling: false,
  }),
  actions: {
    open(o?: string | { message?: string; closable?: boolean }) {
      const opt = typeof o === 'string' ? { message: o } : (o || {});
      this.cancelling = false;
      this.percent = 0;
      this.progressMode = false;
      this.message = opt.message ?? '加载中...';
      this.closable = opt.closable !== false;
      this.isShow = true;
      document.body.style.overflow = 'hidden';
    },
    close() {
      this.cancelling = false;
      this.closable = true;
      this.percent = 0;
      this.progressMode = false;
      this.isShow = false;
      document.body.style.overflow = '';
    },
    /** 4.0 closeMask()：仅隐藏遮罩，不中断在途请求。 */
    closeMask() {
      if (!this.closable || this.cancelling) return;
      this.close();
    },
    /** 4.0 setLoadingMessage()：长任务按阶段更新文案。 */
    setLoadingMessage(m?: string) { this.message = m ?? '加载中...'; },
    /** ADR-0069 / 4.0 generation-progress-dialog：真实 percent 驱动确定进度条。 */
    setPercent(v?: number) {
      const n = Number(v);
      this.percent = Number.isFinite(n) ? Math.min(100, Math.max(0, Math.round(n))) : 0;
    },
  },
});
