"""Generate the full 4.0 u.project skill reconciliation table (ADR-0039).

Read-only evidence source: unpacked asar bundle. Parses the frozen `u.project`
object to get every `skill:function` pair, resolves each function to its
backend call (HTTP path / RPC / Electron JsBridge), then classifies it.
Outputs Markdown to ai-video-agent/docs/.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ASSETS = Path(sys.argv[1])
OUT = Path(sys.argv[2])
s = (ASSETS / "index-D6FiXhm3.js").read_text(encoding="utf-8", errors="ignore")

m = re.search(r"const rre=Object\.freeze\(Object\.defineProperty\(\{__proto__:null,(.*?)\},Symbol\.toStringTag", s, re.S)
assert m, "u.project object not found"
pairs = re.findall(r"([A-Za-z_$][\w$]*):([A-Za-z_$][\w$]*)", m.group(1))
print(f"skills parsed: {len(pairs)}")

# resolve function body -> backend call signature
def resolve(fn: str) -> str:
    mm = re.search(r"function\s+" + re.escape(fn) + r"\s*\(", s)
    if not mm:
        # arrow / const form
        mm = re.search(re.escape(fn) + r"\s*=\s*", s)
        if not mm:
            return "?"
    body = s[mm.start():mm.start() + 420]
    url = re.search(r'url:\s*"([^"]+)"', body)
    rpc = re.search(r'url:\s*"(/rpc/[^"]+)"', body)
    if rpc:
        return "RPC " + rpc.group(1)
    if url:
        verb = re.search(r'method:\s*"([^"]+)"', body)
        return f"HTTP {(verb.group(1) if verb else '?').upper():4s} {url.group(1)}"
    for tag, pat in (("JsBridge", r"\blt\("), ("JsBridge", r"\bAa\("),
                     ("JsBridge", r"\bft\("), ("JsBridge", r"\b_c\("),
                     ("JsBridge", r"\bje\(")):
        if re.search(pat, body):
            return tag
    return "local"


# ---- classification -------------------------------------------------------
R_PATHS = {  # 上一轮（ADR-0032/0033/0037）已 1:1 的原路径
    "changeText", "getDouyinText", "textDouyin", "parseDouyinLink",
    "parseDouyinLinkCloud", "transcribeDouyinVideo", "dashScopeChat",
    "generateTitle", "generateTitleV2", "configPrompt", "getConfigPrompt",
    "getUserConfig", "saveUserConfig", "queryStatus", "getAudioProgress",
    "getProgress", "getClipTemplateInfo", "getCoverTemplateInfo",
    "getPublishPlatforms", "getPublishAccounts",
}
N_PATHS = {  # 本轮 ADR-0039 补齐
    "bailianModelChat", "setStoragePath", "getVersion", "getTtsInfo",
    "getMusic", "getTemplate", "getCoverAll", "listFilesInFolder",
    "uploadFile", "getSrt", "canelAudio", "canelVideo",
    "getActivationInfo", "start", "stop",
}
OVERRIDE = {
    # 4.0 该 skill 的真实 HTTP 动词与路径（解析不到时手工对齐取证）
    "setStoragePath": "HTTP POST /config/storage_path/",
    "getVersion": "HTTP GET  /version/",
    "getTtsInfo": "HTTP GET  /algorithm/tts/info/",
    "getMusic": "HTTP GET  /background_music/",
    "getTemplate": "HTTP GET  /video/clip_template/",
    "getCoverAll": "HTTP GET  /cover/",
    "listFilesInFolder": "HTTP GET  /files/list/",
    "uploadFile": "HTTP POST /files/upload/",
    "getSrt": "HTTP POST /srt/",
    "canelAudio": "HTTP POST /audio/cancel/",
    "canelVideo": "HTTP POST /video/meta_human_video/cancel/",
    "getActivationInfo": "HTTP GET  /activation/info/",
    "start": "HTTP POST /algorithm/start/",
    "stop": "HTTP POST /algorithm/stop/",
    "bailianModelChat": "HTTP POST /chat/aliyun/",
}

ENGINE_KW = ("generateCover", "generateCoverV2", "applyCoverTemplate",
             "metaHumanVideo", "videoClipV3", "activateAudioGenerate",
             "listVideoClipV3TemplateTasks", "leadGenerate", "upload",
             "publish", "PublishStream", "onPublishStreamEvent",
             "App3WorkAuthSessionState")
THIRD_KW = ("MiniMax", "Qtss", "qtts", "UserVoice", "VoiceClone",
            "voiceClone", "deleteVoice", "addVoice", "updateVoice")
RPC_KW = ("Activation", "activateCode", "ActivateCode", "AgentInfo",
          "OemMaterials", "ReleaseVersions")


def classify(name: str, call: str):
    if name in N_PATHS:
        return "N", "本轮补齐（接自有真值 / 如实回显）"
    if name in R_PATHS:
        return "R", "已 1:1（ADR-0032/0033/0037）"
    if call.startswith("RPC ") or any(k in name for k in RPC_KW):
        return "E", "云端激活码 / 授权 RPC：本产品全程离线授权，不照搬"
    if any(k in name for k in THIRD_KW) or "minimax" in call.lower():
        return "E", "第三方声音克隆服务：零配置包不接入，不照搬"
    if call == "JsBridge" or name.startswith(("getLocal", "importLocal",
                                              "revealLocal", "renameLocal",
                                              "writeLocal", "selectLocal",
                                              "replaceLocal", "getVideoFonts",
                                              "isElectron", "getLocalMedia")):
        return "E", "Electron 本地库 JsBridge：本产品用包内静态素材 + /api/media，不照搬"
    if any(k in name for k in ENGINE_KW):
        return "C", "渲染/生成层：由 8-stage 自研 ffmpeg/Pillow/SAPI 等效承载（ADR-0036）"
    return "C", "自有链路承载（渲染/素材/配置层等效，非 4.0 商业引擎底层）"


rows = []
for name, fn in pairs:
    call = OVERRIDE.get(name) or resolve(fn)
    tag, why = classify(name, call)
    rows.append((name, fn, call, tag, why))

order = {"N": 0, "R": 1, "C": 2, "E": 3}
rows.sort(key=lambda x: (order[x[3]], x[0]))
cnt = {k: sum(1 for r in rows if r[3] == k) for k in "NRCE"}

lines = [
    "# 4.0 `u.project` 全量 skill 用法 1:1 对账表（ADR-0039）",
    "",
    "> 取证源：`工程底座/asar_dump/dist/assets/index-D6FiXhm3.js` 中 "
    "`const rre=Object.freeze(...)` 的完整 `u.project` 映射表（只读取证，未启动复刻对象）。",
    "> 分类：**N** 本轮补齐 / **R** 此前已 1:1 / **C** 自研等效承载 / "
    "**E** 引擎·云端·Electron 专属（必要差异，不照搬、不造假）。",
    f"> 合计 **{len(rows)}** 个 skill：N {cnt['N']} / R {cnt['R']} / "
    f"C {cnt['C']} / E {cnt['E']}。",
    "",
    "## 一、判定口径（先说清楚什么算 1:1）",
    "",
    "1. **1:1 = 原路径 + HTTP 动词 + 请求参数形态 + 响应结构 + 真实业务执行** 全部对齐，"
    "且不依赖商业引擎 / 本机安装。",
    "2. **C 类**是用户拍板保留的必要差异：4.0 的渲染/生成走商业引擎 35005 算法服务，"
    "本产品是零配置独立包，改由自研 ffmpeg / Pillow / SAPI 承载同等业务功能"
    "（ADR-0036 已逐帧做实），**不是** 4.0 引擎底层，如实标注不冒充。",
    "3. **E 类**不补空壳：云端激活码 RPC、MiniMax/ElevenLabs 第三方声音、"
    "Electron 本地库 JsBridge、商业算法服务启停 —— 照搬即等于依赖包外服务或造假，"
    "与产品形态红线冲突，故逐条登记原因。",
    "4. 界面一行未改；所有补齐项均为 4.0 已有原路径，不自创功能。",
    "",
    "## 二、逐条对账",
    "",
    "| # | skill | 4.0 函数 | 4.0 底层契约 | 判定 | 对位 / 必要差异说明 |",
    "|---:|---|---|---|---|---|",
]
for i, (name, fn, call, tag, why) in enumerate(rows, 1):
    lines.append(f"| {i} | `{name}` | `{fn}` | `{call}` | **{tag}** | {why} |")

lines += [
    "",
    "## 三、本轮补齐的 15 条原路径（N 类）",
    "",
    "| 4.0 原路径 | 动词 | skill | 接线真值 |",
    "|---|---|---|---|",
    "| `/chat/aliyun/` | POST | `bailianModelChat` | 百炼模型直连，走真实 LLM（无 Key 如实报错） |",
    "| `/config/storage_path/` | POST | `setStoragePath` | 真写配置中心，GET 读回生效；如实声明不改运行时目录 |",
    "| `/version/` | GET | `getVersion` | 自有产品版本 / schema / 8-stage，不冒充 4.0 |",
    "| `/algorithm/tts/info/` | GET | `getTtsInfo` | 自有 TTS 后端探测 + 随包音色 |",
    "| `/background_music/` | GET | `getMusic` | 随包 bgm 8 首真实文件 |",
    "| `/video/clip_template/` | GET | `getTemplate` | 自有剪辑模板 |",
    "| `/cover/` | GET | `getCoverAll` | 随包封面模板 / 成图 |",
    "| `/files/list/` | GET | `listFilesInFolder` | 包内白名单目录真值，拒绝越界 |",
    "| `/files/upload/` | POST | `uploadFile` | multipart 真实落盘包内 uploads |",
    "| `/srt/` | POST | `getSrt` | 真实 srt 解析行，无产物明确报错 |",
    "| `/audio/cancel/` | POST | `canelAudio` | 真实 jobs 表 cancel_requested 置位 |",
    "| `/video/meta_human_video/cancel/` | POST | `canelVideo` | 真实 jobs 表置位 |",
    "| `/activation/info/` | GET | `getActivationInfo` | 本地离线授权真值，标注 mode=offline |",
    "| `/algorithm/start/` | POST | `start` | 如实回显 builtin / changed=false，不伪造启停 |",
    "| `/algorithm/stop/` | POST | `stop` | 同上 |",
    "",
    "## 四、上一轮对账表的两处口径修正",
    "",
    "1. `dashScopeChat:Xne` → `/text/bailian_app/` 是**百炼应用协议**（app_id/app_key）；"
    "`bailianModelChat:Gne` → `/chat/aliyun/` 是**百炼模型直连**"
    "（`{api_key, model:'qwen-plus', messages:[{role:'user', content:prompt}]}`）。"
    "ADR-0037 把两者记为同一条，本轮补齐独立 skill。",
    "2. `setStoragePath:Ate` 在 4.0 是 **POST** `/config/storage_path/`，"
    "ADR-0033 只实现了 GET（动词错位）。本轮补 POST 并形成写入→读回闭环。",
    "",
    "## 五、边界（没做的，不藏着）",
    "",
    "- 渲染/生成层 C 类仍为自研 ffmpeg/Pillow/SAPI 等效实现，非 4.0 商业引擎底层。",
    "- 26 个样式模板无损映射、火山真 ARK_API_KEY、多平台仅抖音真发、"
    "自动「对标→再拆解→下一轮生产」仍未闭合。",
    "- 4.0 自身 `titleAliAk`/`wordAliAk` 缺失导致其标题与改写接口 500；"
    "本底座不复制失效状态，保持自身 Key 可用、无 Key 如实报错。",
    "",
    "---",
    "",
    "*本表由 `工程底座/_m40_skill_table.py` 从解包产物自动生成，避免手工漏项。*",
]

OUT.parent.mkdir(parents=True, exist_ok=True)
OUT.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
print(f"written: {OUT}  ({len(lines)} lines)")
print(f"counts: {cnt}")
