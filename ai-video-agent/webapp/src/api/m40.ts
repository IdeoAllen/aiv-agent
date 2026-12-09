/** 4.0 底层契约前端调用与中文真值（ADR-0033 · 底层技术 1:1 复刻）。
 *
 *  路径、响应结构、loading / 进度 / 服务状态 / 发布规则文案，全部取自
 *  4.0 `app.asar` 全量解包 与运行态只读实测，不新增 4.0 没有的界面元素。
 *  本模块只提供「真值常量 + 契约读取」，各页面按真值对齐文案与进度显示。
 */
import { get } from './http';

/** 4.0 copywriting 页实测 loading 三段真值。 */
export const LOADING_EXTRACT = '提取视频文案';
export const LOADING_REWRITE = '文案改写';
export const LOADING_LEGAL = '法务审核中';

/** 4.0 audio / videoClip / coverMake / release 页实测进度关键词。 */
export const WORD_RUNNING = '正在';
export const WORD_PROGRESS = '进度';
export const WORD_DONE = '完成';
export const WORD_FAILED = '失败';

/** 4.0 home_service 页实测服务状态真值。 */
export const SVC_AUDIO = '音频服务';
export const SVC_VIDEO = '视频服务';
export const SVC_STARTED = '已启动';
export const SVC_STOPPED = '未启动';
export const SVC_STARTING = '启动中';

/** 4.0 release 页实测发布规则与 loading 真值。 */
export const PUBLISH_RULES = '账号与发布规则：首次发布需在浏览器登录账号，后续无需登录；如需切换账号，请手动在浏览器内切换';
export const PUBLISH_LOADING = '正在发布，请稍后... 发布页会打开在电脑下方任务栏右侧，请手动点击查看';
export const PUBLISH_BG = '可手动关闭此窗口，发布将在后台继续';

export interface PromptPayload { prompt1: string; prompt2: string }
export interface ProgressData {
  status: string; data: number; url: string | null;
  srt: string | null; urlData: string | null;
}

/** 4.0 GET /config/prompt/：prompt1 与随包 rewrite.md 逐字同源。 */
export async function getPrompt(): Promise<PromptPayload> {
  const r = await get<any>('/config/prompt/');
  return r?.data || { prompt1: '', prompt2: '' };
}

/** 4.0 GET /algorithm/status/：音频/视频服务 7 字段真实状态。 */
export async function getAlgorithmStatus(): Promise<Record<string, string>> {
  const r = await get<any>('/algorithm/status/');
  return r?.data || {};
}

/** 4.0 GET /audio/progress/：{status,data,url,srt}。 */
export async function getAudioProgress(): Promise<ProgressData> {
  const r = await get<any>('/audio/progress/');
  return r?.data || { status: 'idle', data: 0, url: null, srt: null, urlData: null };
}

/** 4.0 GET /video/meta_human_video/progress/：{status,urlData,data}。 */
export async function getVideoProgress(): Promise<ProgressData> {
  const r = await get<any>('/video/meta_human_video/progress/');
  return r?.data || { status: 'idle', data: 0, url: null, srt: null, urlData: null };
}

/** 4.0 GET /video/publish/platforms/：抖音/快手/视频号/小红书。 */
export async function getPublishPlatforms(): Promise<{ platform: string; name: string }[]> {
  const r = await get<any>('/video/publish/platforms/');
  return r?.data?.platforms || [];
}
