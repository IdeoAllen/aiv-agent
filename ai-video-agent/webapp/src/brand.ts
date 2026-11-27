/**
 * 品牌信息单点定义（设计语言「留白叙事」· ADR-0019 / 0022）。
 *
 * 所有页面文案、产品名、章节名、主题名只允许从这里取，禁止在组件里写死，
 * 这样换品牌只改一处；brand_guard.py 会校验全库不出现上游参考软件品牌词。
 *
 * ADR-0022：外观扩展为「两套界面语言 / 6 个主题 / 1 个底座」。
 * 经典工具台系（deep/light/brand）与留白叙事系（paper/ink/sage）并列，
 * 只切换 data-theme，不改任何组件、路由、调度器与接口。
 */
export const BRAND = {
  /** 产品名（中文） */
  name: '叙影',
  /** 拉丁标识，用于极窄场景与文档 */
  latin: 'XUYING',
  /** 一句话主张 */
  tagline: '把想法，讲成一条片子',
  /** 关于页 / 设置页的产品全称 */
  fullName: '叙影 · 本地视频工作台',
  /** 浏览器标题 */
  documentTitle: '叙影 · 视频工作台',
  /** 登录页主视觉标题（两行） */
  heroLines: ['从一段想法', '到一条成片'],
  /** 登录页副说明 */
  heroNote: '立意 · 命题 · 成声 · 成片 · 发布\n五章推进，本机优先，离线可出片',
  /** 登录页页脚 */
  heroFoot: '留白，是为了让内容成为主角',
  /** logo 资源（相对站点根） */
  logo: '/brand/logo.svg',
  favicon: '/brand/favicon.svg',
} as const;

/** 五章（原参考软件菜单名已全部替换；8-stage 分组不变）。 */
export const CHAPTERS = [
  { name: '立意', hint: '把素材讲成文案', stages: ['asr', 'rewrite'] },
  { name: '命题', hint: '为片子起个名字', stages: ['title'] },
  { name: '成声', hint: '配音与形象', stages: ['tts', 'avatar'] },
  { name: '成片', hint: '剪辑、字幕与封面', stages: ['editor', 'cover'] },
  { name: '发布', hint: '导出与归档', stages: ['publisher'] },
] as const;

/** 两套界面语言；每个主题归属一组，设置页据此分组渲染。 */
export type ThemeGroup = 'classic' | 'narrative';
export const THEME_GROUPS: { id: ThemeGroup; name: string; note: string }[] = [
  { id: 'classic', name: '4.0 经典', note: '深空蓝渐变与工具质感' },
  { id: 'narrative', name: '叙影 · 留白叙事', note: '纸墨朱砂，默认' },
];

/** 6 个主题：经典工具台 3 个 + 留白叙事 3 个。 */
export type ThemeId = 'deep' | 'light' | 'brand' | 'paper' | 'ink' | 'sage';
export const THEMES: { id: ThemeId; name: string; note: string; group: ThemeGroup }[] = [
  { id: 'deep',  name: '深空蓝',       note: '深色渐变 · 经典质感', group: 'classic' },
  { id: 'light', name: '浅色专业工具', note: '明亮工作台',           group: 'classic' },
  { id: 'brand', name: '品牌化商务',   note: '墨金低饱和',           group: 'classic' },
  { id: 'paper', name: '纸白',         note: '暖纸与墨，默认',       group: 'narrative' },
  { id: 'ink',   name: '墨夜',         note: '低光环境',             group: 'narrative' },
  { id: 'sage',  name: '竹青',         note: '低饱和护眼',           group: 'narrative' },
];

/** 旧主题值迁移：6 个有效值原样保留；未知值回落 paper。 */
export function migrateTheme(raw: string | null): ThemeId {
  const valid: ThemeId[] = ['deep', 'light', 'brand', 'paper', 'ink', 'sage'];
  return valid.includes(raw as ThemeId) ? (raw as ThemeId) : 'paper';
}

export const STORAGE_KEYS = { theme: 'aiv-theme-v3', token: 'aiv-token' } as const;
