/**
 * ADR-0099 · 错误提示「说人话」（owner 2026-12-03 点头）。
 *
 * 背景：ADR-0067 按 4.0 口径原样显示后端 message，于是发布失败时屏幕上出现
 *   `未发布成功：publish_worker.py: douyin: Page.wait_for_timeout: Target page,
 *    context or browser has been closed; shipinhao: ...`
 * 终端客户看不懂。本次在**唯一展示出口**收敛措辞：把技术异常翻译成中文 +
 * 可操作的下一步；后端 DB / 日志仍保留原始技术文本，供排障，不新增字段/表/
 * 接口/引擎，也不改任何界面元素（只替换显示用的字符串）。
 *
 * 纯函数、零依赖、无副作用；已是中文的业务提示原样返回，避免误伤。
 */
const PLAT_ZH: Record<string, string> = {
  douyin: '抖音', shipinhao: '视频号', kuaishou: '快手', xiaohongshu: '小红书',
};

/** 只有含技术痕迹时才翻译；纯中文业务提示（含 wav/mp3/JPG 等短词）原样返回。 */
const TECH =
  /(\.py\b|Traceback|\bError\b|Exception|Page\.|BrowserType|launch_persistent|net::|chromium-\d|Target (?:page|closed)|rc=\d|Timeout|ENOENT|No such file|ERR_|Failed to fetch|NetworkError|HTTP \d{3}|payload JSON|\bgguf\b|\bworker\b|timeout|缺少成片文件|本机 LLM|未检测到任何本地模型|本地 LLM 调用失败|等待登录超时|登录墙|浏览器内核)/i;

/** 平台 id → 中文，按固定顺序去重；拼成「（抖音、视频号）」这类可读写法。 */
function whoText(s: string): string {
  const hit = s.match(/\b(douyin|shipinhao|kuaishou|xiaohongshu)\b/gi) || [];
  const names = Array.from(new Set(hit.map((x) => PLAT_ZH[x.toLowerCase()] || '')))
    .filter(Boolean);
  return names.length ? `（${names.join('、')}）` : '';
}

type Rule = [RegExp, string | ((w: string) => string)];

/** 顺序即优先级：越具体越靠前。文案控制在两行 toast 内，且必须给出下一步。 */
const RULES: Rule[] = [
  // 用户报障原图：发布过程中浏览器窗口被关掉
  [/Target page, context or browser has been closed|Target closed|Browser has been closed|page has been closed|Browser closed/i,
    (w) => `${w}发布用的浏览器窗口被关闭了，请重新点「发布到平台」，过程中不要关掉浏览器窗口。`],
  // 登录等待超时 / 扫码登录墙
  [/等待登录超时|扫码登录|登录墙|login.?wait|Timeout.*exceeded|TimeoutError/i,
    (w) => `${w}等待登录超时，请在弹出的浏览器里完成扫码登录，再重新点「发布到平台」。`],
  // 浏览器内核缺失 / 启动失败
  [/Executable doesn't exist|BrowserType\.launch|chromium-\d|Failed to launch|浏览器内核/i,
    '浏览器组件未就绪，请关闭软件后重新双击「启动系统」再试。'],
  // 网络 / 本地服务未起来
  [/net::ERR_|ERR_CONNECTION|ENOTFOUND|EAI_AGAIN|getaddrinfo|Failed to fetch|NetworkError|本地服务未连接|连接服务失败/i,
    '连接服务失败，请检查网络或稍后重试；刚启动软件时请等「本地工作台」加载完成再操作。'],
  // 成片 / 文件缺失
  [/缺少成片文件|No such file or directory|ENOENT|成片.*不存在|视频文件不存在/i,
    '成片文件找不到，请先回到第④章「视频剪辑」重新生成成片，再发布。'],
  // 本机文字模型
  [/本机 LLM 不可用|未检测到任何本地模型|模型.*未就绪|\bgguf\b|本地 LLM 调用失败/i,
    '本机文字模型未就绪，请到「模型」页检查配置，或改用离线规则模式后重试。'],
  // 子进程超时 / 非零退出 / 内部异常
  [/超时 \d+s|失败 \(rc=|Traceback|Exception|\bError\b|payload JSON|未返回有效 JSON|未返回有效文本|HTTP \d{3}/i,
    '本次操作未能完成，请稍后重试；若反复出现，请关闭软件后重新双击「启动系统」。'],
];

const FALLBACK = '本次操作未能完成，请稍后重试；若反复出现，请关闭软件后重新双击「启动系统」。';

/**
 * 把一条用户可见的提示（可能是后端原始 message）收敛成中文人话。
 * 形如「未发布成功：<技术串>」时保留中文结论前缀，只翻译后半段。
 */
export function humanizeError(raw: unknown): string {
  const s = String(raw ?? '').trim();
  if (!s) return '';
  if (!TECH.test(s)) return s;                    // 已是中文业务提示，原样
  // 「未发布成功：<技术串>」这类：保留中文结论前缀，只翻译技术部分；
  // 「缺少成片文件：C:\...」这类中文原因则整串匹配，避免前缀与译文重复。
  // head 只允许纯中文结论前缀（不含英文），否则「本机 LLM 不可用：」这类
  // 会把英文残留进译文；scope 为实际用于规则匹配的范围。
  const m = s.match(/^([\u4e00-\u9fa5][^:：A-Za-z]{0,14}[:：])\s*(.+)$/);
  let head = '';
  let scope = s;
  if (m && TECH.test(m[2])) {
    head = m[1];
    scope = m[2];
  }
  // 如实口径：错误提示里误带「成功」结论时绝不沿用，避免谎报成功；
  // 「未发布成功：」是否定式，必须原样保留。
  if (/成功/.test(head) && !/未/.test(head)) head = '操作未完成：';
  const w = whoText(scope);
  for (const [re, out] of RULES) {
    if (re.test(scope)) {
      const text = typeof out === 'function' ? out(w) : out;
      return head + text;
    }
  }
  return head + FALLBACK;
}
