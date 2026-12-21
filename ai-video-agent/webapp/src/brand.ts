/**
 * 品牌信息单点定义（设计语言「留白叙事」· ADR-0019 / 0022）。
 *
 * 所有页面文案、产品名、章节名、主题名只允许从这里取，禁止在组件里写死，
 * 这样换品牌只改一处；brand_guard.py 会校验全库不出现上游参考软件品牌词。
 *
 * ADR-0022：外观扩展为「两套界面语言 / 6 个主题 / 1 个底座」。
 * 经典工具台系（deep/light/brand）与留白叙事系（paper/ink/sage）并列，
 * 只切换 data-theme，不改任何组件、路由、调度器与接口。
 * ADR-0053：五章顺序按复刻对象逐帧对齐，只改分组不改 8-stage 契约。
 */
export const BRAND = {
  /** 产品名（中文） */
  name: '一念',
  /** 拉丁标识，用于极窄场景与文档 */
  latin: 'YINIAN',
  /** 一句话主张 */
  tagline: '把想法，讲成一条片子',
  /** 关于页 / 设置页的产品全称 */
  fullName: '一念口播智能体 · 本地视频工作台',
  /** 浏览器标题 */
  documentTitle: '一念口播智能体 · 视频工作台',
  /** 登录页主视觉标题（两行） */
  heroLines: ['从一段想法', '到一条成片'],
  /** 登录页副说明 */
  heroNote: '文案仿写 · 标题话题 · 音频视频 · 剪辑 · 封面 · 发布\n六步推进，本机优先，离线可出片',
  /** 登录页页脚 */
  heroFoot: '留白，是为了让内容成为主角',
  /** logo 资源（相对站点根） */
  logo: '/brand/logo.svg',
  favicon: '/brand/favicon.svg',
} as const;

/** 六章（ADR-0062 按产品定义拆章；4.0 的「文案仿写」含标题话题，此处拆为独立第②章；
 *  8-stage 契约与顺序不变，此处仅 UI 分组，一处改动即全站生效）。 */
export const CHAPTERS = [
  { name: '文案仿写', hint: '提取与改写', stages: ['asr', 'rewrite'] },
  { name: '标题话题', hint: '标题与话题', stages: ['title'] },
  { name: '音频视频', hint: '音色与形象', stages: ['tts', 'avatar'] },
  { name: '视频剪辑', hint: '字幕与音乐', stages: ['editor'] },
  { name: '设置封面', hint: '模板与文字', stages: ['cover'] },
  { name: '发布', hint: '平台发布', stages: ['publisher'] },
] as const;

/** 界面语言分组：每组就是一套完整配色（同结构、不同 token）。设置页按组渲染。 */
export type ThemeGroup = 'classic' | 'narrative' | 'carbon';
export const THEME_GROUPS: { id: ThemeGroup; name: string; note: string }[] = [
  { id: 'narrative', name: '一念 · 暮紫工作台', note: '深紫暗色，品牌主色' },
  { id: 'carbon', name: '一念 · 墨青工作台', note: '近黑底 + 青色点缀 + 米白文字' },
];

/** 主题 id：保留旧值迁移，避免历史 localStorage 失配。 */
export type ThemeId = 'paper' | 'carbon';
export const THEMES: { id: ThemeId; name: string; note: string; group: ThemeGroup }[] = [
  { id: 'paper', name: '暮紫', note: '深紫暗色工作台', group: 'narrative' },
  { id: 'carbon', name: '墨青', note: '近黑底 · 青色点缀 · 米白文字', group: 'carbon' },
];

/** 旧主题值迁移：只认 carbon，其余历史值一律回落到默认暮紫。 */
export function migrateTheme(raw: string | null): ThemeId {
  return raw === 'carbon' ? 'carbon' : 'paper';
}

export const STORAGE_KEYS = { theme: 'aiv-theme-v3', token: 'aiv-token' } as const;
