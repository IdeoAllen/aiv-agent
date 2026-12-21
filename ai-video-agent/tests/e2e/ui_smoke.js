/**
 * 工程版 UI 冒烟自动化（Playwright，复用本机已安装的 chromium）。
 *
 * 用法：
 *   node tests/e2e/ui_smoke.js
 *   node tests/e2e/ui_smoke.js --base http://127.0.0.1:8765
 *
 * 覆盖《测试用例-全工程功能-20261216.md》冒烟集：
 *   登录 → 首页 → 8 个业务页 → 六章页面 → 档位下拉可读性（本轮修复回归）→ 经典版。
 * 失败不中断，最后汇总并以非 0 退出码结束。
 */
const fs = require('fs');
const path = require('path');

// ---- 定位 playwright（全局 npm 安装，或环境变量指定）----
const candidates = [
  process.env.PLAYWRIGHT_PATH,
  'C:/Users/43594/AppData/Roaming/npm/node_modules/playwright',
  path.resolve(__dirname, '../../webapp/node_modules/playwright'),
].filter(Boolean);
let playwright = null;
for (const c of candidates) {
  try { playwright = require(c); break; } catch (e) { /* 继续找 */ }
}
if (!playwright) {
  console.error('未找到 playwright，请设置 PLAYWRIGHT_PATH 或全局安装 playwright');
  process.exit(2);
}

const args = process.argv.slice(2);
const baseArg = args.indexOf('--base');
const BASE = (baseArg >= 0 ? args[baseArg + 1] : (process.env.AIV_TEST_BASE || 'http://127.0.0.1:8765')).replace(/\/$/, '');
const SHOT_DIR = path.resolve(__dirname, '../_ui_shots');
const ACCOUNT = process.env.AIV_TEST_ACCOUNT || 'review_v9';
const PASSWORD = process.env.AIV_TEST_PASSWORD || 'ReviewV9!2026';

const results = [];
function check(caseId, name, cond, detail = '') {
  results.push({ caseId, name, ok: !!cond, detail });
  console.log(`[${cond ? 'PASS' : 'FAIL'}] ${caseId.padEnd(8)} ${name}${!cond && detail ? '  -> ' + detail : ''}`);
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// ---- 定位可用的 chromium 可执行文件（本机已装 headless shell，版本可能与 playwright 包不完全一致）----
function findChromium() {
  const explicit = process.env.CHROMIUM_PATH;
  if (explicit && fs.existsSync(explicit)) return explicit;
  const roots = [
    path.join(process.env.LOCALAPPDATA || '', 'ms-playwright'),
    'C:/Users/43594/AppData/Local/ms-playwright',
  ].filter((p) => p && fs.existsSync(p));
  const found = [];
  for (const root of roots) {
    for (const d of fs.readdirSync(root)) {
      const shell = path.join(root, d, 'chrome-headless-shell-win64', 'chrome-headless-shell.exe');
      const full = path.join(root, d, 'chrome-win', 'chrome.exe');
      if (fs.existsSync(shell)) found.push(shell);
      if (fs.existsSync(full)) found.push(full);
    }
  }
  // 优先取版本号最大的
  found.sort((a, b) => b.localeCompare(a, undefined, { numeric: true }));
  return found[0] || '';
}
const CHROMIUM = findChromium();

(async () => {
  fs.mkdirSync(SHOT_DIR, { recursive: true });
  const launchOpts = { headless: true };
  if (CHROMIUM) launchOpts.executablePath = CHROMIUM;
  const browser = await playwright.chromium.launch(launchOpts);
  const ctx = await browser.newContext({ viewport: { width: 1600, height: 900 } });
  const page = await ctx.newPage();
  const consoleErrors = [];
  const httpFails = [];
  page.on('console', (m) => {
    if (m.type() !== 'error') return;
    const t = m.text();
    // 只把真正的 JS 运行时报错算失败；资源 4xx 属于业务响应，单独记录
    if (/Uncaught|TypeError|ReferenceError|is not a function|Cannot read/.test(t)) consoleErrors.push(t);
  });
  page.on('pageerror', (e) => consoleErrors.push('pageerror: ' + e.message));
  page.on('response', (r) => {
    if (r.status() >= 400) httpFails.push(`${r.status()} ${r.url().replace(BASE, '')}`);
  });

  try {
    // 1. 打开根路径：未登录应落到登录页
    await page.goto(BASE + '/', { waitUntil: 'domcontentloaded', timeout: 30000 });
    await sleep(1500);
    const url1 = page.url();
    const body1 = await page.evaluate(() => document.body.innerText || '');
    check('AUTH-05', '未登录访问被引导到登录页', url1.includes('/login') || body1.includes('登录'), url1);
    const userVal = await page.inputValue('input[type="text"]').catch(() => '');
    check('AUTH-01', '登录页已预填本机账号', userVal.trim() === ACCOUNT, userVal);
    await page.screenshot({ path: path.join(SHOT_DIR, '01_login.png') });

    // 2. 登录
    const pwdVal = await page.inputValue('input[type="password"]').catch(() => '');
    if (!pwdVal) {
      const inputs = await page.$$('input[type="password"]');
      if (inputs[0]) await inputs[0].fill(PASSWORD);
    }
    await page.click('button.primary, button.submit, button[type="submit"]').catch(async () => {
      const btns = await page.$$('button');
      if (btns.length) await btns[btns.length - 1].click();
    });
    await sleep(3000);
    const url2 = page.url();
    const body2 = await page.evaluate(() => document.body.innerText || '');
    check('AUTH-01', '账号密码登录成功进入工作台', !url2.includes('/login'), url2 + ' | ' + body2.slice(0, 60));
    await page.screenshot({ path: path.join(SHOT_DIR, '02_home.png') });

    // 3. 首页可读
    check('PRJ-01', '首页内容已加载', body2.length > 40, `len=${body2.length}`);

    // 4. 8 个业务页逐页访问
    const pages = [
      ['avatars', 'S3-12', '形象管理页'],
      ['voices', 'S3-01', '音色管理页'],
      ['assets', 'MED-01', '素材库页'],
      ['models', 'ENG-01', '模型设置页'],
      ['history', 'DAT-11', '历史记录页'],
      ['shop', 'PAY-11', '商城页'],
      ['settings', 'PERF-03', '设置页'],
      ['admin', 'ADM-01', '管理后台页'],
    ];
    for (const [route, caseId, label] of pages) {
      await page.goto(`${BASE}/#/${route}`, { waitUntil: 'domcontentloaded', timeout: 30000 });
      await sleep(1200);
      const txt = await page.evaluate(() => document.body.innerText || '');
      const crashed = /Cannot read|TypeError|is not a function/.test(txt);
      check(caseId, `${label}可正常打开`, txt.length > 30 && !crashed, `len=${txt.length} crashed=${crashed}`);
      await page.screenshot({ path: path.join(SHOT_DIR, `page_${route}.png`) });
    }

    // 5. 六章页面（取第一个真实项目）
    const pid = await page.evaluate(async () => {
      try {
        const r = await fetch('/api/projects');
        const j = await r.json();
        const arr = Array.isArray(j) ? j : (j.items || j.projects || []);
        return (arr[0] && arr[0].id) || '';
      } catch (e) { return ''; }
    });
    if (pid) {
      for (let n = 1; n <= 6; n++) {
        await page.goto(`${BASE}/#/project/${pid}/step/${n}`, { waitUntil: 'domcontentloaded', timeout: 30000 });
        await sleep(1500);
        const txt = await page.evaluate(() => document.body.innerText || '');
        const crashed = /Cannot read|TypeError|is not a function/.test(txt);
        check('S1-14', `第 ${n} 章页面渲染正常`, txt.length > 30 && !crashed, `len=${txt.length} crashed=${crashed}`);
        if (n === 4) await page.screenshot({ path: path.join(SHOT_DIR, '03_step4_clip.png') });
      }
    } else {
      check('S1-14', '六章页面渲染正常', false, '没有可用的项目 ID');
    }

    // 6. 档位下拉可读性（本轮修复回归，核心断言）
    // 普通备选项 = 深底浅字；当前选中项 = 更亮底色 + 白字。两者都必须可读。
    const optStyles = await page.evaluate(() => {
      const opts = Array.from(document.querySelectorAll('.sb-tier option'));
      return opts.map((o) => {
        const cs = getComputedStyle(o);
        return { text: o.textContent.trim().slice(0, 12), selected: o.selected, bg: cs.backgroundColor, color: cs.color };
      });
    });
    const normal = optStyles.filter((o) => !o.selected);
    const checked = optStyles.filter((o) => o.selected);
    const normalOk = normal.length > 0 && normal.every((o) => o.bg === 'rgb(36, 22, 53)' && o.color === 'rgb(248, 245, 255)');
    const checkedOk = checked.length === 0 || checked.every((o) => o.bg === 'rgb(74, 53, 112)' && o.color === 'rgb(255, 255, 255)');
    check('PAY-01', '档位下拉备选项为深底浅字（含选中项高亮）', normalOk && checkedOk, JSON.stringify(optStyles));

    // 7. 下拉可展开（原生 select 交互）
    const sbTier = await page.$('.sb-tier');
    if (sbTier) {
      await sbTier.click();
      await sleep(400);
      await page.keyboard.press('Escape');
      check('PAY-03', '档位下拉可点击展开', true, '');
    } else {
      check('PAY-03', '档位下拉可点击展开', false, '未找到 .sb-tier（可能不在章节页）');
    }

    // 8. 经典版
    await page.goto(BASE + '/classic/', { waitUntil: 'domcontentloaded', timeout: 30000 });
    await sleep(2000);
    const classicTxt = await page.evaluate(() => document.body.innerText || '');
    check('CLS-01', '经典版页面可打开', classicTxt.length > 60, `len=${classicTxt.length}`);
    await page.screenshot({ path: path.join(SHOT_DIR, '04_classic.png') });

    // 9. 控制台错误（只看 JS 运行时错误；4xx 业务响应仅作提示）
    check('PERF-04', '关键页面无 JS 运行时报错', consoleErrors.length === 0, consoleErrors.slice(0, 3).join(' | '));
    if (httpFails.length) {
      const uniq = [...new Set(httpFails)];
      console.log(`\n[提示] 业务 4xx 响应 ${uniq.length} 类（非 JS 错误，供核对）：`);
      uniq.slice(0, 8).forEach((x) => console.log('   - ' + x));
    }
  } catch (e) {
    check('UI-999', 'UI 冒烟执行未中断', false, e.message);
  } finally {
    await browser.close();
  }

  const total = results.length;
  const passed = results.filter((r) => r.ok).length;
  console.log('\n' + '='.repeat(56));
  console.log(`UI 冒烟结果：${passed}/${total} 通过，${total - passed} 失败`);
  if (total !== passed) {
    console.log('失败清单：');
    results.filter((r) => !r.ok).forEach((r) => console.log(`  - ${r.caseId}: ${r.name} -> ${String(r.detail).slice(0, 160)}`));
  }
  console.log(`截图目录：${SHOT_DIR}`);
  console.log('='.repeat(56));
  process.exit(total === passed ? 0 : 1);
})();
