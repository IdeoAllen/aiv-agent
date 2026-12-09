# -*- coding: utf-8 -*-
"""Second-stage QR verification: real decode by the browser's native
BarcodeDetector (Chromium/Edge) over an http://127.0.0.1 context.
Serves the evidence folder with http.server on 8767 in-process."""
import functools
import http.server
import json
import shutil
import socketserver
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright

EVID = Path(r"C:\Users\43594\Desktop\5.产品\5.8爆款口播智能体\工程底座\验证证据_本地移动端_20261201")
QR_SRC = EVID / "扫码入口.png"
QR_ASCII = EVID / "qr.png"
PORT = 8767


def main():
    shutil.copyfile(QR_SRC, QR_ASCII)

    handler = functools.partial(http.server.SimpleHTTPRequestHandler,
                                directory=str(EVID))

    with socketserver.TCPServer(("127.0.0.1", PORT), handler) as httpd:
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()
        try:
            with sync_playwright() as p:
                browsers = [dict(), dict(channel="msedge"), dict(channel="chrome")]
                b = None
                result = None
                for kw in browsers:
                    try:
                        b = p.chromium.launch(headless=True, **kw)
                        pg = b.new_page()
                        pg.goto("http://127.0.0.1:%d/qr.png" % PORT, wait_until="domcontentloaded")
                        result = pg.evaluate("""async () => {
                            const img = new Image();
                            img.src = '/qr.png';
                            await new Promise(r => {img.onload = r; img.onerror = r;});
                            if (!img.width) return {error: 'img load fail', w: img.width};
                            if (typeof BarcodeDetector === 'undefined')
                                return {error: 'BarcodeDetector unavailable'};
                            const bmp = await createImageBitmap(img);
                            const det = new BarcodeDetector({formats: ['qr_code']});
                            const res = await det.detect(bmp);
                            return {found: res.length,
                                    values: res.map(r => r.rawValue),
                                    formats: res.map(r => r.format)};
                        }""")
                        pg.close()
                        if not result.get("error"):
                            break
                    except Exception as e:
                        result = {"error": "launch: %s" % e}
                    finally:
                        if b:
                            b.close()
                            b = None
                if b:
                    b.close()
        finally:
            httpd.shutdown()
    ok = (not result.get("error")) and result.get("values") == ["http://10.2.239.57:8766/"]
    print(json.dumps({"browser_decode": result, "match": ok}, ensure_ascii=False, indent=2))
    if not ok:
        raise SystemExit("BROWSER DECODE FAILED OR MISMATCH")


if __name__ == "__main__":
    main()
