# -*- coding: utf-8 -*-
"""爆款口播智能体 - 自研控制台后端。零第三方依赖，Python 3.8+。"""
import json
import os
import socket
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE = "http://127.0.0.1:35005"
DATA = r"C:\Users\43594\Desktop\爆款口播视频智能体数据"
TTS_DIR = os.path.join(DATA, "tts音频")
VIDEO_DIR = os.path.join(DATA, "数字人视频")
MODEL_DIR = os.path.join(DATA, "免训练数字人模型")
ROOT = os.path.dirname(os.path.abspath(__file__))
PORT = 8765


def q(s):
    return urllib.parse.quote(s)


def backend(path, payload=None, timeout=20):
    if payload is None:
        req = urllib.request.Request(BASE + path)
    else:
        req = urllib.request.Request(
            BASE + path,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "ignore"))


def port_open(port):
    try:
        with socket.create_connection(("127.0.0.1", port), 0.6):
            return True
    except Exception:
        return False


def list_dir(d, exts):
    out = []
    if not os.path.isdir(d):
        return out
    for f in os.listdir(d):
        p = os.path.join(d, f)
        if os.path.isfile(p) and f.lower().endswith(exts):
            st = os.stat(p)
            out.append({"name": f, "size": st.st_size, "mtime": st.st_mtime})
    return sorted(out, key=lambda x: -x["mtime"])


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        elif isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _file(self, fp):
        size = os.path.getsize(fp)
        rng = self.headers.get("Range")
        start, end, code, extra = 0, size - 1, 200, {"Accept-Ranges": "bytes"}
        if rng and rng.startswith("bytes="):
            try:
                parts = rng[6:].split(",")[0].strip().split("-")
                start = int(parts[0]) if parts[0] else 0
                if len(parts) > 1 and parts[1]:
                    end = int(parts[1])
                code = 206
            except Exception:
                pass
        end = min(end, size - 1)
        length = end - start + 1
        if code == 206:
            extra["Content-Range"] = "bytes {}-{}/{}".format(start, end, size)
        self.send_response(code)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        for k, v in extra.items():
            self.send_header(k, v)
        self.end_headers()
        try:
            with open(fp, "rb") as f:
                f.seek(start)
                left = length
                while left > 0:
                    b = f.read(min(65536, left))
                    if not b:
                        break
                    self.wfile.write(b)
                    left -= len(b)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self):
        p = urllib.parse.urlparse(self.path).path
        try:
            if p in ("/", "/index.html"):
                with open(os.path.join(ROOT, "index.html"), "rb") as f:
                    return self._send(200, f.read(), "text/html; charset=utf-8")
            if p == "/api/status":
                st = backend("/algorithm/status/")
                ver = backend("/version/")
                return self._send(200, {
                    "backend": port_open(35005), "tts": port_open(9880),
                    "status": st, "version": ver})
            if p == "/api/assets":
                return self._send(200, {
                    "audios": list_dir(TTS_DIR, (".wav", ".mp3")),
                    "models": list_dir(MODEL_DIR, (".mp4",)),
                    "videos": list_dir(VIDEO_DIR, (".mp4",)),
                })
            if p == "/api/progress":
                return self._send(200, backend("/video/meta_human_video/progress/"))
            if p.startswith("/video/"):
                name = urllib.parse.unquote(p[len("/video/"):])
                if "/" in name or "\\" in name or ".." in name:
                    return self._send(403, {"error": "bad path"})
                fp = os.path.join(VIDEO_DIR, name)
                if not os.path.isfile(fp):
                    return self._send(404, {"error": "not found"})
                return self._file(fp)
            return self._send(404, {"error": "not found"})
        except Exception as e:
            return self._send(500, {"error": str(e)})

    def do_POST(self):
        p = urllib.parse.urlparse(self.path).path
        try:
            n = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(n).decode("utf-8", "ignore")) if n else {}
            if p == "/api/render":
                audio = str(body.get("audio", "")).strip()
                model = str(body.get("model", "站立测试数字人.mp4")).strip()
                if not audio:
                    return self._send(400, {"error": "缺少 audio"})
                if audio.startswith("http://") or audio.startswith("https://"):
                    audio_url = audio
                else:
                    if "/" in audio or "\\" in audio or ".." in audio:
                        return self._send(400, {"error": "bad audio name"})
                    audio_url = "{}/files/{}/{}".format(BASE, q("tts音频"), q(audio))
                payload = {"audio_file": audio_url, "type": "sync", "meta_human_name": model}
                return self._send(200, backend("/video/meta_human_video/", payload, timeout=30))
            return self._send(404, {"error": "not found"})
        except Exception as e:
            return self._send(500, {"error": str(e)})


if __name__ == "__main__":
    ThreadingHTTPServer.allow_reuse_address = True
    print("爆款口播智能体 - 自研控制台  http://127.0.0.1:{}".format(PORT), flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
