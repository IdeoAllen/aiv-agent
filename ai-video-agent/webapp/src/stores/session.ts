import { defineStore } from 'pinia';
import { get, post } from '../api/http';
import { STORAGE_KEYS, THEMES, THEME_GROUPS, migrateTheme, type ThemeId } from '../brand';
import { humanizeError } from '../api/errors';

export const useSession = defineStore('session', {
  state: () => ({
    booted: false,
    licensed: false,
    license_status: '' as string,
    machine_fp: '',
    logged_in: false,
    token: localStorage.getItem(STORAGE_KEYS.token) || '',
    account: '',
    // ADR-0022：两套界面语言共 6 个主题，localStorage 里的有效值原样保留。
    theme: migrateTheme(localStorage.getItem(STORAGE_KEYS.theme)
      || localStorage.getItem('aiv-theme-v2')),
    toast: '',
    // 4.0 d.error() 为错误提示；失败需显式区分并保持可见，避免长任务结束后一闪而过。
    toastKind: '' as '' | 'error',
  }),
  actions: {
    setTheme(t: ThemeId) {
      this.theme = t;
      document.documentElement.dataset.theme = t;
      localStorage.setItem(STORAGE_KEYS.theme, t);
    },
    /** 顶栏一键循环切换 6 个主题，toast 附带所属界面语言。 */
    cycleTheme() {
      const i = THEMES.findIndex(x => x.id === this.theme);
      const next = THEMES[(i + 1) % THEMES.length];
      const group = THEME_GROUPS.find(g => g.id === next.group)?.name ?? '';
      this.setTheme(next.id);
      this.say(`外观：${next.name} · ${group}`);
    },
    /** 4.0 d.success() / d.error()。error 停留 8s：提取耗时可达数十秒，
     *  失败提示必须让用户看得见，不能沿用 3.2s 一闪而过。
     *  ADR-0099：唯一 toast 出口统一把技术异常收敛成中文人话（纯文案，
     *  界面元素零改动）；后端原始 message 仍存 DB / 日志供排障。 */
    say(msg: string, kind: '' | 'error' = '', ms?: number) {
      const text = humanizeError(msg);
      this.toast = text;
      this.toastKind = kind;
      setTimeout(() => { if (this.toast === text) { this.toast = ''; this.toastKind = ''; } },
        ms ?? (kind === 'error' ? 8000 : 3200));
    },
    async boot() {
      if (this.booted) return;
      this.setTheme(this.theme);
      // 深链/联调：支持 ?token=xxx 直登（写入 localStorage 后从 URL 清除）
      const u = new URL(location.href);
      const t = u.searchParams.get('token');
      if (t) {
        this.token = t;
        localStorage.setItem(STORAGE_KEYS.token, t);
        u.searchParams.delete('token');
        history.replaceState(null, '', u.toString());
      }
      try {
        const r = await get<any>('/api/license/status');
        this.licensed = !!r?.activated;
        this.license_status = r?.status ?? '';
        // machine_fp 由 status 一并返回；不再单独请求 machine-id
        // （该接口冷启动需一次 CIM 查询，串行等待会造成首屏白屏）
        this.machine_fp = r?.machine_fp ?? '';
        // 探测成功后才置位：服务启动瞬间请求失败时，路由守卫可重试，
        // 避免 licensed=false 被永久缓存、把用户锁在登录页。
        this.booted = true;
      } catch { this.licensed = false; }
      await this.whoami();
    },
    async whoami() {
      if (!this.token) { this.logged_in = false; return; }
      try {
        const r = await get<any>(`/api/auth/me?token=${this.token}`);
        this.logged_in = !!r?.user;
        this.account = r?.user?.account ?? '';
      } catch {
        this.logged_in = false;
      }
    },
    async activate(code: string) {
      const r = await post<any>('/api/license/activate', { code });
      if (r?.ok) {
        this.licensed = true;
        this.license_status = r?.status ?? 'active';
      }
      return r;
    },
    // 身份归位（ADR-0003）：产品唯一入口 = 账号密码 → 本机离线授权。
    // 验证码 /auth/send-code + /auth/login 保留为后端兼容接口，前端不再暴露。
    async registerAccount(username: string, password: string, confirm: string) {
      return post<any>('/api/auth/register-account', { username, password, confirm });
    },
    async loginAccount(username: string, password: string) {
      const r = await post<any>('/api/auth/login-account', { username, password });
      this.token = r.token;
      localStorage.setItem(STORAGE_KEYS.token, r.token);
      this.logged_in = true;
      this.account = username;
      return r;
    },
    logout() {
      post('/api/auth/logout', null as any).catch(() => {});
      this.token = '';
      this.logged_in = false;
      localStorage.removeItem(STORAGE_KEYS.token);
    },
  },
});
