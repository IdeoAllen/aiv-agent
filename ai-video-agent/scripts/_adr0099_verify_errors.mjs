/** ADR-0099 离线验证：直接编译 src/api/errors.ts 真源码跑断言。
 *  零网络、零服务依赖、不改 DB。运行：node scripts/_adr0099_verify_errors.mjs
 */
import { createRequire } from 'node:module';
import { readFileSync, writeFileSync, mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const src = path.resolve(here, '../webapp/src/api/errors.ts');
const webapp = path.resolve(here, '../webapp');
const require = createRequire(path.join(webapp, 'package.json'));
const esbuild = require('esbuild');

const tmp = mkdtempSync(path.join(tmpdir(), 'adr0099-'));
const mod = path.join(tmp, 'errors.mjs');
try {
  writeFileSync(mod, esbuild.transformSync(readFileSync(src, 'utf-8'), {
    loader: 'ts', format: 'esm', target: 'es2020',
  }).code, 'utf-8');
  const { humanizeError } = await import(pathToFileURL(mod).href);

  const CASES = [
    {
      name: '用户截图逐字原文（半角冒号·双平台·浏览器被关）',
      in: '未发布成功: publish_worker.py: douyin: Page.wait_for_timeout: Target page, context or browser has been closed; shipinhao: Page.wait_for_timeout: Target page, context or browser has been closed',
      must: ['未发布成功:', '抖音、视频号', '浏览器窗口被关闭了', '发布到平台'],
      not: ['publish_worker.py', 'Target page', 'Page.wait_for_timeout', 'douyin', 'shipinhao', 'has been closed'],
    },
    {
      name: '全角冒号同款（双平台·浏览器被关）',
      in: '未发布成功：publish_worker.py: douyin: Page.wait_for_timeout: Target page, context or browser has been closed; shipinhao: Page.wait_for_timeout: Target page, context or browser has been closed',
      must: ['未发布成功：', '抖音、视频号', '浏览器窗口被关闭了', '发布到平台'],
      not: ['publish_worker.py', 'Target page', 'Page.wait_for_timeout', 'douyin', 'shipinhao', 'has been closed'],
    },
    {
      name: 'ADR-0067 运行态原文（登录超时）',
      in: '未发布成功：publish_worker.py: douyin：等待登录超时(300s)：页面仍显示扫码登录墙，请先人工登录',
      must: ['未发布成功：', '抖音', '扫码登录'],
      not: ['publish_worker.py', 'douyin', '300s'],
    },
    {
      name: '浏览器内核缺失（ADR-0067 根因）',
      in: 'publish_worker.py 失败 (rc=1): BrowserType.launch_persistent_context: Executable doesn\'t exist at chromium-1255\\chrome-win64\\chrome.exe',
      must: ['浏览器组件未就绪', '启动系统'],
      not: ['Executable', 'BrowserType', 'chromium-1255', 'rc=1'],
    },
    {
      name: '网络/服务未连接（列表加载失败）',
      in: '项目列表加载失败：Failed to fetch',
      must: ['项目列表加载失败：', '检查网络', '本地工作台'],
      not: ['Failed to fetch'],
    },
    {
      name: '成片文件缺失（中文原因整串匹配）',
      in: '缺少成片文件：D:\\aiv\\editor\\final.mp4',
      must: ['成片文件找不到', '视频剪辑'],
      not: ['final.mp4', '缺少成片文件：'],
    },
    {
      name: '子进程失败 rc=1',
      in: 'cover_worker.py 失败 (rc=1): ffmpeg exited with code 1',
      must: ['本次操作未能完成', '启动系统'],
      not: ['cover_worker.py', 'rc=1', 'ffmpeg'],
    },
    {
      name: 'HTTP 500 原始错误',
      in: '500 Internal Server Error',
      must: ['本次操作未能完成'],
      not: ['Internal Server Error'],
    },
    {
      name: '本机模型未就绪',
      in: '本机 LLM 不可用：未检测到任何本地模型后端',
      must: ['本机文字模型未就绪', '模型'],
      not: ['LLM', '后端'],
    },
    {
      name: '旧文案误带「成功」结论时如实纠正',
      in: '发布成功: publish_worker.py: douyin: Page.wait_for_timeout: Target page, context or browser has been closed',
      must: ['操作未完成：', '浏览器窗口被关闭了'],
      not: ['发布成功', 'publish_worker.py'],
    },
    {
      name: '未知技术异常走通用兜底',
      in: 'publish_worker.py: weird_thing_happened() at line 42',
      must: ['本次操作未能完成'],
      not: ['weird_thing_happened', 'publish_worker.py'],
    },
    // 以下是纯中文业务提示，必须逐字原样，不得误伤
    { name: '中文提示原样·请先选择平台', in: '请先选择要发布的平台', same: true },
    { name: '中文提示原样·封面未生成', in: '封面未生成：通常是缺少封面标题，请先到第②章「标题话题」生成标题再重试', same: true },
    { name: '中文提示原样·音频格式', in: '仅支持 wav / mp3 / m4a 格式的音频文件', same: true },
    { name: '中文提示原样·上游未完成', in: '上游环节（editor）未完成，本环节未执行', same: true },
    { name: '中文提示原样·被取代', in: '被新的运行请求取代', same: true },
    { name: '中文提示原样·外观主题', in: '外观：墨白 · 中文', same: true },
    { name: '空值', in: '', must: [], empty: true },
  ];

  const rows = CASES.map((c) => {
    const out = humanizeError(c.in);
    const ok = c.empty ? out === ''
      : c.same ? out === c.in
      : (c.must || []).every((x) => out.includes(x)) &&
        (c.not || []).every((x) => !out.includes(x)) &&
        !/^[\x20-\x7e]+$/.test(out);   // 输出不得仍是纯英文
    return { name: c.name, pass: ok, out };
  });
  const pass = rows.filter((r) => r.pass).length;
  const report = { adr: 'ADR-0099', source: 'webapp/src/api/errors.ts',
                   total: rows.length, pass, fail: rows.length - pass, rows };
  const outPath = path.resolve(here, '../../.workbuddy/ADR0099错误提示_20261203/离线验证.json');
  writeFileSync(outPath, JSON.stringify(report, null, 2), 'utf-8');
  console.log(JSON.stringify(report, null, 2));
  process.exitCode = pass === rows.length ? 0 : 1;
} finally {
  rmSync(tmp, { recursive: true, force: true });
}
