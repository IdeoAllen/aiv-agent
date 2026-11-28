"""ADR-0039 runtime HTTP verification against isolated 18770 instance.

Only GET / safe POST with explicit required fields. No empty-body probing.
"""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:18770"
PASS, FAIL = 0, 0
lines = []


def req(method, path, body=None, timeout=30):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    r = urllib.request.Request(BASE + path, data=data, method=method,
                               headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8", "replace") or "{}")
    except Exception as e:
        return -1, {"error": type(e).__name__, "msg": str(e)}


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        lines.append(f"  PASS  {name}")
    else:
        FAIL += 1
        lines.append(f"  FAIL  {name}  {detail}")


# ---- GET 只读契约（10 条）----
GETS = [
    ("/version/", "version"),
    ("/algorithm/tts/info/", "backends"),
    ("/background_music/", "items"),
    ("/video/clip_template/", "items"),
    ("/cover/", "items"),
    ("/files/list/?root=uploads", "items"),
    ("/activation/info/", "mode"),
    ("/config/storage_path/", "storage_dir"),
    ("/algorithm/status/", "v2_voice_status"),
    ("/config/prompt/", "prompt1"),
]
for path, key in GETS:
    st, d = req("GET", path)
    ok = st == 200 and d.get("code") == 0 and key in json.dumps(d.get("data", {}))
    check(f"GET {path:38s} code=0 & {key}", ok,
          f"status={st} body={str(d)[:160]}")

# ---- POST 契约（带必填，绝不空 body）----
st, d = req("POST", "/config/storage_path/", {"storage_dir": "D:/adr0039-pref"})
check("POST /config/storage_path/ 写入", st == 200 and d.get("code") == 0, str(d)[:160])
st, d2 = req("GET", "/config/storage_path/")
check("POST → GET 读回偏好生效",
      d2.get("data", {}).get("user_preference") == "D:/adr0039-pref", str(d2)[:200])
check("applied_to_runtime 如实 false",
      d2.get("data", {}).get("applied_to_runtime") is False)

st, d = req("POST", "/config/storage_path/", {"storage_dir": ""})
st, d3 = req("GET", "/config/storage_path/")
check("空串清键回落默认",
      d3.get("data", {}).get("user_preference") == "", str(d3)[:200])

st, d = req("POST", "/srt/", {"audio_file": "subtitles/2026_05_07_02_19_10_784957.srt"})
check("POST /srt/ 真实字幕行", st == 200 and d.get("code") == 0 and
      isinstance(d.get("data"), list) and len(d["data"]) >= 1, str(d)[:160])

st, d = req("POST", "/audio/cancel/")
check("POST /audio/cancel/ 真实置位返回", st == 200 and d.get("code") == 0 and
      "cancelled" in d.get("data", {}), str(d)[:160])

st, d = req("POST", "/video/meta_human_video/cancel/")
check("POST /video/.../cancel/ 真实置位返回", st == 200 and d.get("code") == 0,
      str(d)[:160])

st, d = req("POST", "/algorithm/start/", {"type": "v2_voice"})
check("POST /algorithm/start/ 不伪造启停", st == 200 and
      d.get("data", {}).get("changed") is False and
      d.get("data", {}).get("mode") == "builtin", str(d)[:200])

st, d = req("POST", "/algorithm/stop/", {"type": "v2_voice"})
check("POST /algorithm/stop/ 不伪造启停", st == 200 and
      d.get("data", {}).get("changed") is False, str(d)[:200])

# ---- 写路由空 body 必填校验（400，绝不触发真实链路）----
for path in ("/config/storage_path/", "/srt/"):
    st, d = req("POST", path, {})
    check(f"POST {path:30s} 空 body 400", st == 400, f"status={st} {str(d)[:120]}")

# ---- 百炼模型直连：真 Key 真出内容 ----
st, d = req("POST", "/chat/aliyun/", {
    "model": "qwen-plus",
    "messages": [{"role": "user", "content": "用一句话写一个小吃店爆单的黄金三秒钩子，12字以内"}],
}, timeout=90)
txt = (d.get("data") or {}).get("text", "") if isinstance(d.get("data"), dict) else str(d.get("data") or "")
check("POST /chat/aliyun/ 真 LLM 出内容", st == 200 and d.get("code") == 0 and
      len(txt.strip()) >= 4, f"status={st} body={str(d)[:260]}")
lines.append(f"        真实输出：{txt.strip()[:80]}")

st, d = req("POST", "/chat/aliyun/", {"prompt": ""})
check("POST /chat/aliyun/ 空内容如实报错", d.get("code") != 0, str(d)[:160])

# ---- 既有契约零回归（抽样）----
st, d = req("GET", "/video/publish/platforms/")
check("既有 /video/publish/platforms/ 未回归", st == 200 and d.get("code") == 0)
st, d = req("GET", "/config/prompt/")
check("既有 /config/prompt/ prompt1 完好", st == 200 and
      len((d.get("data") or {}).get("prompt1", "")) > 1700)

print("\n".join(lines))
print(f"\nADR-0039 RUNTIME HTTP: {PASS} PASS / {FAIL} FAIL / {PASS + FAIL} TOTAL")
sys.exit(1 if FAIL else 0)
