import asyncio, json, os, re, sys, time, urllib.parse, urllib.request
from playwright.async_api import async_playwright

EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
BASE = r"C:\Users\43594\WorkBuddy\spaces\2026_11_26_13-20-38"
PROFILE = os.path.join(BASE, "edge_yuanbao_profile")
OUTDIR = os.path.join(BASE, "downloads")
SPH_URL = "https://weixin.qq.com/sph/A9gbYJNeyH"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
MAC_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/148.0.0.0 Safari/537.36"

os.makedirs(OUTDIR, exist_ok=True)


def log(*a):
    print(*a, flush=True)


def safe_name(s):
    return re.sub(r'[\\/:*?"<>|\r\n]+', '_', s).strip()[:80] or 'video'


def http_post_json(url, body, headers):
    req = urllib.request.Request(url, data=json.dumps(body, ensure_ascii=False).encode('utf-8'), headers=headers)
    with urllib.request.urlopen(req, timeout=40) as r:
        return r.status, r.read()


def check_mp4(path):
    size = os.path.getsize(path)
    with open(path, 'rb') as f:
        head = f.read(16)
        if b'ftyp' not in head:
            return False, 'no ftyp in first 16 bytes (may be encrypted)'
        f.seek(0)
        total, has_mdat, types = 0, False, []
        while total < size:
            hdr = f.read(8)
            if len(hdr) < 8:
                break
            n = int.from_bytes(hdr[:4], 'big')
            typ = hdr[4:8]
            if n == 0:
                total = size
                break
            if n < 8:
                return False, 'invalid atom size'
            types.append(typ.decode('latin1'))
            if typ == b'mdat':
                has_mdat = True
            f.seek(n - 8, 1)
            total += n
    ok = (total == size and has_mdat)
    return ok, f'atoms={total} size={size} mdat={has_mdat} types={types[:8]}'


async def main():
    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            PROFILE, executable_path=EDGE, headless=False,
            args=['--no-first-run', '--no-default-browser-check'],
            viewport={'width': 1180, 'height': 820}, user_agent=UA,
        )
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()
        log('STEP1 已打开独立 Edge 窗口，请在窗口中扫码登录 yuanbao.tencent.com')
        try:
            await page.goto('https://yuanbao.tencent.com', wait_until='domcontentloaded', timeout=60000)
        except Exception as e:
            log('WARN goto:', e)

        cookie_str = None
        deadline = time.time() + 600
        while time.time() < deadline:
            cookies = await ctx.cookies()
            m = {c['name']: c['value'] for c in cookies if c['name'] in ('hy_user', 'hy_token', 'hy_source')}
            if m.get('hy_user') and m.get('hy_token'):
                cookie_str = 'hy_user=%s; hy_token=%s; hy_source=web' % (m['hy_user'], m['hy_token'])
                log('STEP2 已检测到元宝登录态')
                break
            await asyncio.sleep(2)
        if not cookie_str:
            log('ERROR 等待登录超时（10分钟）')
            await ctx.close()
            return

        # 元宝解析：优先页面内同源 fetch（自动带 cookie）
        data = None
        try:
            res = await page.evaluate("""async (u) => {
                const r = await fetch('https://yuanbao.tencent.com/api/weixin/get_parse_result', {
                    method: 'POST',
                    headers: {'Content-Type':'application/json','X-Source':'web','X-Requested-With':'XMLHttpRequest'},
                    credentials: 'include',
                    body: JSON.stringify({type:'video_channel_url', url:u, scene:1})
                });
                return {status:r.status, text: await r.text()};
            }""", SPH_URL)
            log('STEP3 元宝接口 status=%s len=%s' % (res['status'], len(res['text'])))
            j = json.loads(res['text'])
            data = j.get('data') or {}
            if not data:
                log('WARN 元宝返回 data 为空:', res['text'][:300])
        except Exception as e:
            log('WARN 页面内 fetch 失败:', e)

        if not data:
            try:
                st, raw = http_post_json(
                    'https://yuanbao.tencent.com/api/weixin/get_parse_result',
                    {'type': 'video_channel_url', 'url': SPH_URL, 'scene': 1},
                    {'Content-Type': 'application/json', 'X-Source': 'web',
                     'X-Requested-With': 'XMLHttpRequest', 'Cookie': cookie_str, 'User-Agent': UA},
                )
                log('STEP3b 直连元宝 status=%s' % st)
                data = (json.loads(raw).get('data') or {})
            except Exception as e:
                log('ERROR 元宝解析失败:', e)
                await ctx.close()
                return

        playable = data.get('playable_url') or data.get('playableUrl') or ''
        log('STEP4 playable_url 已获取: %s' % ('yes' if playable else 'no'))
        if not playable:
            log('ERROR 元宝未返回 playable_url，字段: %s' % list(data.keys()))
            await ctx.close()
            return
        q = urllib.parse.parse_qs(urllib.parse.urlparse(playable).query)
        token = q.get('token', [''])[0]
        eid = q.get('eid', [''])[0]
        if not eid:
            eid = data.get('wx_export_id', '')
        log('STEP5 token_len=%s eid=%s' % (len(token), eid[:60]))

        feed_url = ('https://channels.weixin.qq.com/finder-preview/api/feed/get_feed_info?'
                    '_rid=&_pageUrl=https%3A%2F%2Fchannels.weixin.qq.com%2Ffinder-preview%2Fpages%2Ffeed')
        ref = ('https://channels.weixin.qq.com/finder-preview/pages/feed?entry_card_type=48'
               '&comment_scene=39&appid=0&token=%s&entry_scene=0&eid=%s'
               % (urllib.parse.quote(token, safe=''), urllib.parse.quote(eid, safe='')))
        try:
            st, raw = http_post_json(
                feed_url,
                {'baseReq': {'generalToken': token}, 'exportId': eid},
                {'Content-Type': 'application/json', 'User-Agent': MAC_UA,
                 'Referer': ref, 'Origin': 'https://channels.weixin.qq.com'},
            )
            feed = json.loads(raw)
            log('STEP6 feed 接口 status=%s errCode=%s' % (st, feed.get('errCode')))
        except Exception as e:
            log('ERROR feed 接口失败:', e)
            await ctx.close()
            return

        fi = (feed.get('data') or {}).get('feedInfo') or {}
        author = ((feed.get('data') or {}).get('authorInfo') or {}).get('nickname', '')
        desc = fi.get('description') or data.get('desc') or ''
        vurl = (fi.get('videoUrl')
                or (fi.get('h265VideoInfo') or {}).get('videoUrl')
                or (fi.get('h264VideoInfo') or {}).get('videoUrl')
                or '')
        if not vurl:
            log('ERROR 未取到 videoUrl；feedInfo keys=%s' % list(fi.keys()))
            log('RAW: %s' % raw[:600].decode('utf-8', 'replace'))
            await ctx.close()
            return
        log('STEP7 视频直链已获取，开始下载')

        fname = safe_name((author + '_' if author else '') + desc) + '.mp4'
        final = os.path.join(OUTDIR, fname)
        part = final + '.part'
        req = urllib.request.Request(vurl, headers={'User-Agent': MAC_UA,
                                                    'Referer': 'https://channels.weixin.qq.com/'})
        with urllib.request.urlopen(req, timeout=120) as r, open(part, 'wb') as f:
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
        os.replace(part, final)
        size = os.path.getsize(final)
        ok, detail = check_mp4(final)
        log('STEP8 下载完成: %s (%s bytes) mp4_ok=%s %s' % (final, size, ok, detail))
        result = {'file': final, 'size': size, 'mp4_valid': ok, 'atom_check': detail,
                  'title': desc, 'author': author, 'sph_url': SPH_URL,
                  'cover': fi.get('coverUrl', '')}
        with open(os.path.join(OUTDIR, 'result.json'), 'w', encoding='utf-8') as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        log('RESULT ' + json.dumps(result, ensure_ascii=False))
        await ctx.close()


if __name__ == '__main__':
    asyncio.run(main())
