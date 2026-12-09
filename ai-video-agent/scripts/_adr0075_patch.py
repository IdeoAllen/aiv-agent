# -*- coding: utf-8 -*-
"""ADR-0075 字节级补丁：修「第一遍音色不对 / 第二遍生成失败」。
只改 3 类逻辑，不碰界面元素、契约、capabilities.json、DB schema。
中文源码一律 bytes 替换，避免 Edit/heredoc 编码污染。
"""
from pathlib import Path
import sys

ROOT = Path(r"C:\Users\43594\Desktop\5.产品\5.8爆款口播智能体")

TTS_DEV = ROOT / r"ai-video-agent\adapters\local\tts.py"
TTS_PKG = ROOT / r"工程底座\发行包\爆款口播智能体\server\adapters\local\tts.py"
SCH_DEV = ROOT / r"ai-video-agent\app\services\scheduler.py"
SCH_PKG = ROOT / r"工程底座\发行包\爆款口播智能体\server\app\services\scheduler.py"
FLOW    = ROOT / r"ai-video-agent\webapp\src\stores\flow.ts"

TTS_OLD = (
'    if any(k in name for k in ("\u65b0\u95fb", "\u6c14\u8c61")):\n'
'        return "zh-CN-YunyangNeural"        # news / weather anchor\n'
).encode("utf-8")
TTS_NEW = (
'    if any(k in name for k in ("\u65b0\u95fb", "\u6c14\u8c61")):\n'
'        # ADR-0075\uff1a4.0 prompt_audio \u6309\u53c2\u8003\u97f3\u9891\u590d\u523b\u97f3\u8272\uff0c\u6027\u522b\u662f\u6700\u57fa\u672c\u7684\u8bed\u4e49\u3002\n'
'        # \u300c\u65b0\u95fb\u64ad\u97f3\u5973-\u6210\u719f\u300d\u300c\u6c14\u8c61\u4e3b\u6301\u4eba\u5973\u300d\u662f\u5973\u58f0\u97f3\u8272\uff0c\u6b64\u524d\u88ab\u300c\u65b0\u95fb/\u6c14\u8c61\u300d\n'
'        # \u98ce\u683c\u8bcd\u62a2\u5148\u547d\u4e2d\uff0c\u843d\u5230 zh-CN-YunyangNeural\uff08Male\uff09\uff0c\u542c\u611f\u4e0e\u8bd5\u542c\u6837\u672c\n'
'        # \u76f8\u53cd\u3002\u6027\u522b\u7ebf\u7d22\u4f18\u5148\u4e8e\u98ce\u683c\u7ebf\u7d22\uff0c\u5982\u5b9e\u56de\u62a5\u5b9e\u9645\u53d1\u97f3\u4eba\u3002\n'
'        if any(k in name for k in ("\u5973", "\u6027\u611f")):\n'
'            return "zh-CN-XiaoxiaoNeural"    # \u5973\u58f0\u64ad\u62a5\uff08Female\uff09\n'
'        return "zh-CN-YunyangNeural"        # news / weather anchor (Male)\n'
).encode("utf-8")

SCH_OLD = (
'                      "tts_model": audio.get("model") or "",\n'
'                      "tts_lang": audio.get("lang") or "\u666e\u901a\u8bdd"}\n'
).encode("utf-8")
SCH_NEW = (
'                      "tts_model": audio.get("model") or "",\n'
'                      "tts_lang": audio.get("lang") or "\u666e\u901a\u8bdd",\n'
'                      # ADR-0075\uff1a\u97f3\u8272\u6620\u5c04\u4fee\u8ba2\uff08\u6027\u522b\u4f18\u5148\uff09\u7eb3\u5165\u672c stage \u7f13\u5b58\u952e\uff0c\n'
'                      # \u4f7f\u6309\u65e7\u6620\u5c04\u751f\u6210\u7684\u7537\u58f0\u4ea7\u7269\u5931\u6548\uff1b\u4ec5\u5f71\u54cd tts\uff0c\u4e0d\u52a8\u5176\u5b83\u73af\u8282\u3002\n'
'                      "voice_map_rev": 2}\n'
).encode("utf-8")

FLOW_OLD_A = (
"      if (stage === 'tts') this.audioBusy = true;\n"
"      const before = this.audioUrl;\n"
"      try {\n"
).encode("utf-8")
FLOW_NEW_A = (
"      if (stage === 'tts') this.audioBusy = true;\n"
"      try {\n"
).encode("utf-8")

FLOW_OLD_B = (
"        if (stage === 'tts') {\n"
"          // 4.0 done branch: the audio bar appears only when audioAddress exists.\n"
"          if (this.audioUrl && this.audioUrl !== before) this.say('\u97f3\u9891\u751f\u6210\u6210\u529f');\n"
"          else {\n"
"            // 4.0 getGenerationTaskErrorMessage: read the backend's real reason.\n"
"            const msg = await this.latestJobError('tts');\n"
"            this.say(msg || '\u97f3\u9891\u751f\u6210\u5931\u8d25', 'error');\n"
"          }\n"
"        }\n"
).encode("utf-8")
FLOW_NEW_B = (
"        if (stage === 'tts') {\n"
"          // 4.0 done \u5206\u652f\uff1athis.audioAddress = s.url \u2014\u2014 \u6709\u97f3\u9891\u5730\u5740\u5373\u663e\u793a\u97f3\u9891\u6761\uff0c\n"
"          // \u4e0d\u6bd4\u8f83\u65b0\u65e7 URL\u3002ADR-0075\uff1a\u540c\u97f3\u8272\u540c\u6587\u6848\u518d\u751f\u6210\u4f1a\u547d\u4e2d\u540e\u7aef\u7f13\u5b58\n"
"          // \uff08job \u4ecd succeeded\u3001\u4ea7\u7269 URL \u4e0d\u53d8\uff09\uff0c\u6b64\u524d\u7528\u300cURL \u662f\u5426\u53d8\u5316\u300d\u5224\u6210\u529f\n"
"          // \u4f1a\u8bef\u62a5\u300c\u97f3\u9891\u751f\u6210\u5931\u8d25\u300d\u3002\u6539\u4ee5\u672c\u6b21\u4efb\u52a1\u7684\u771f\u5b9e\u7ec8\u6001\u4e3a\u51c6\u3002\n"
"          const st = await this.latestJobState('tts');\n"
"          if (st !== 'failed' && this.audioUrl) this.say('\u97f3\u9891\u751f\u6210\u6210\u529f');\n"
"          else {\n"
"            // 4.0 getGenerationTaskErrorMessage: read the backend's real reason.\n"
"            const msg = await this.latestJobError('tts');\n"
"            this.say(msg || '\u97f3\u9891\u751f\u6210\u5931\u8d25', 'error');\n"
"          }\n"
"        }\n"
).encode("utf-8")

FLOW_OLD_C = (
"    /** 4.0 getGenerationTaskErrorMessage(e,t): never hardcode a guessed cause. */\n"
"    async latestJobError(stage: string): Promise<string> {\n"
).encode("utf-8")
FLOW_NEW_C = (
"    /** 4.0 done/fail \u4ee5\u751f\u6210\u4efb\u52a1\u7ec8\u6001\u4e3a\u51c6\uff1b\u53d6\u672c\u9879\u76ee\u8be5 stage \u6700\u65b0\u4e00\u6761 job \u72b6\u6001\u3002 */\n"
"    async latestJobState(stage: string): Promise<string> {\n"
"      try {\n"
"        const r = await get<any>(`/api/jobs?project_id=${encodeURIComponent(this.pid)}&limit=20`);\n"
"        const j = (r.items || []).find((x: any) => x.stage === stage);\n"
"        return String(j?.state || '');\n"
"      } catch { return ''; }\n"
"    },\n"
"    /** 4.0 getGenerationTaskErrorMessage(e,t): never hardcode a guessed cause. */\n"
"    async latestJobError(stage: string): Promise<string> {\n"
).encode("utf-8")


def patch(path: Path, pairs, label: str):
    b = path.read_bytes()
    for old, new in pairs:
        cnt = b.count(old)
        if cnt != 1:
            raise SystemExit(f"{label}: anchor count={cnt}, abort. anchor={old[:80]!r}")
        b = b.replace(old, new, 1)
    path.write_bytes(b)
    print(f"OK {label}: {path.name} -> {len(b)} bytes")


patch(TTS_DEV, [(TTS_OLD, TTS_NEW)], "dev tts.py")
patch(TTS_PKG, [(TTS_OLD, TTS_NEW)], "pkg tts.py")
patch(SCH_DEV, [(SCH_OLD, SCH_NEW)], "dev scheduler.py")
patch(SCH_PKG, [(SCH_OLD, SCH_NEW)], "pkg scheduler.py")
patch(FLOW, [(FLOW_OLD_A, FLOW_NEW_A), (FLOW_OLD_B, FLOW_NEW_B),
             (FLOW_OLD_C, FLOW_NEW_C)], "flow.ts")
print("ALL PATCHED")
