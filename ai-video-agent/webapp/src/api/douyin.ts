/** 4.0 文案提取 API · 技术复刻（ADR-0032）。
 *
 *  路径、方法名、参数、归一化规则、兜底顺序、错误文案全部照抄 4.0
 *  `u.project` 与 CopywritingExtract 组件编译产物，不自创实现。
 *
 *  4.0 链路：
 *    extractTheVideo() → getLink() → requestDouyinTextWithFallback()
 *      主路径  getDouyinText(e)                 → POST /text/douyin/
 *      兜底①  parseDouyinLink({text})          → POST /text/douyin/parse/
 *      兜底②  parseDouyinLinkCloud({text})     → POST /text/douyin/parse/cloud/
 *      兜底③  transcribeDouyinVideo({url,...})→ POST /text/douyin/transcribe/
 *    结果均为「纯文本」，由 getLink 直接覆盖 videoText（本工程 sourceText）。
 */
import { post } from './http';

type Resp = any;

/** 对标 4.0 extractUrlFromText()：取第一个 http(s) 链接。 */
export function extractUrlFromText(e: unknown): string {
  const t = String(e ?? '').trim();
  if (!t) return '';
  const m = t.match(/https?:\/\/[^\s，。；：、]+/i);
  return (m?.[0] ?? '').trim();
}

/** 对标 4.0 isSuccessResponse()。 */
export function isSuccessResponse(e: Resp): boolean {
  return e?.code === 0 || e?.success === true || e?.status === 'SC'
    || e?.status === '200' || e?.status === 200;
}

/** 对标 4.0 getDouyinResponseText()：data.data / data / 顶层，多字段兼容。 */
export function getDouyinResponseText(e: Resp): string {
  let t = e?.data?.data ?? e?.data ?? e;
  if (typeof t === 'string') return t.trim();
  if (t && typeof t === 'object') {
    return String(t.text ?? t.content ?? t.copywriting
      ?? t.transcription ?? t.transcript ?? '').trim();
  }
  return '';
}

/** 对标 4.0 getRewriteResponseText()：text / content / result。 */
export function getRewriteResponseText(e: Resp): string {
  const t = e?.data?.data ?? e?.data ?? e;
  if (typeof t === 'string') return t.trim();
  if (t && typeof t === 'object') {
    return String(t.text ?? t.content ?? t.result ?? '').trim();
  }
  return '';
}

/** 对标 4.0 getDouyinVideoUrl()：string 抽 URL，object 多字段兼容。 */
export function getDouyinVideoUrl(e: Resp): string {
  const t = e?.data?.data ?? e?.data ?? e;
  if (typeof t === 'string') return extractUrlFromText(t);
  if (t && typeof t === 'object') {
    return extractUrlFromText(
      t.url ?? t.video_url ?? t.videoUrl ?? t.play_url ?? t.playUrl ?? '');
  }
  return '';
}

/** 对标 4.0 u.project.getDouyinText(e)。 */
export function getDouyinText(e: Record<string, unknown>): Promise<Resp> {
  return post('/text/douyin/', e);
}

/** 对标 4.0 u.project.parseDouyinLink({text})。 */
export function parseDouyinLink(text: string): Promise<Resp> {
  return post('/text/douyin/parse/', { text });
}

/** 对标 4.0 u.project.parseDouyinLinkCloud({text})（同路径不同 baseURL）。 */
export function parseDouyinLinkCloud(text: string): Promise<Resp> {
  return post('/text/douyin/parse/cloud/', { text });
}

/** 对标 4.0 u.project.transcribeDouyinVideo({url, source, activateCode, key_info})。 */
export function transcribeDouyinVideo(url: string, e: Record<string, unknown>): Promise<Resp> {
  return post('/text/douyin/transcribe/', {
    url, source: e.source, activateCode: e.activateCode, key_info: e.key_info,
  });
}

/** 对标 4.0 requestLegacyDouyinText()：主路径，取不到文本即抛 4.0 原文。 */
export async function requestLegacyDouyinText(e: Record<string, unknown>): Promise<string> {
  const t = await getDouyinText(e);
  const o = getDouyinResponseText(t);
  if (!o) throw new Error(t?.message ?? '本地文案提取未返回内容');
  return o;
}

/** 对标 4.0 parseDouyinVideoUrl()：本地解析 → 失败走云端解析。 */
export async function parseDouyinVideoUrl(text: string): Promise<string> {
  try {
    const n = await parseDouyinLink(text);
    const s = getDouyinVideoUrl(n);
    if (s) return s;
    throw new Error(n?.message ?? '本地解析未返回视频链接');
  } catch (n) {
    console.warn('本地解析抖音链接失败，尝试云端解析:', n);
  }
  const t = await parseDouyinLinkCloud(text);
  const o = getDouyinVideoUrl(t);
  if (!o) throw new Error(t?.title ?? t?.message ?? '解析抖音链接失败');
  return o;
}

/** 对标 4.0 requestDouyinTextWithFallback()：主路径 → 两步兜底 → 转写。 */
export async function requestDouyinTextWithFallback(
  e: Record<string, unknown>,
): Promise<string> {
  try {
    return await requestLegacyDouyinText(e);
  } catch (s) {
    console.warn('原抖音文案提取接口失败，尝试两步兜底:', s);
  }
  const t = await parseDouyinVideoUrl(String(e.text ?? ''));
  const o = await transcribeDouyinVideo(t, e);
  const n = getDouyinResponseText(o);
  if (!n) throw new Error(o?.message ?? '视频文案提取失败');
  return n;
}

/** 对标 4.0 getLink() 的参数组装：{text, source, activateCode, key_info}。 */
export function getLinkParams(linkInput: string): Record<string, unknown> {
  return {
    text: linkInput,
    source: 0,
    activateCode: '',
    key_info: {},
  };
}

/** 对标 4.0 getLoadingMessage('extract')。 */
export const LOADING_EXTRACT = '提取视频文案';
/** 对标 4.0 getLink() 空输入校验 / catch 兜底文案（本产品支持抖音与视频号两种链接）。 */
export const ERR_EMPTY_LINK = '请粘贴抖音 / 视频号链接，或直接在「文案内容」里手动输入';
export const ERR_OPERATION = '操作失败，请稍后重试';
