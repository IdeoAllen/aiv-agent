"""视频真实感质检：走火山方舟视频理解模型（整段视频输入，不用关键帧抽样）。

用途：数字人口播成片验收。把整段 mp4 交给方舟的多模态模型，要求它按时间轴
指出四类问题——张嘴不足 / 嘴周重影贴图 / 下牙比例失真 / 一眼 AI 感，并给
0-10 真实感分。人工只做终审，避免「抽帧看不全」的误判。

用法：
    python 工程底座/tools/qc_video.py 档位实测_20261218/1_本地算力版_LatentSync.mp4
    python 工程底座/tools/qc_video.py a.mp4 b.mp4 --out qc
    python 工程底座/tools/qc_video.py a.mp4 --model doubao-xxx --api-key <ARK_KEY>

鉴权：优先用本机 `ve login`/`arkcli auth login` 的登录态；也可用 --api-key
或环境变量 ARK_API_KEY 直接覆盖。缺鉴权时会原样打印 CLI 提示，不静默失败。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

PROMPT = """你是数字人口播视频的质检专家。请完整观看整段视频（不要只看开头或关键帧），
按时间轴逐段检查并输出 JSON（不要输出 JSON 以外的任何文字）：

{
  "score": 0-10 的真实感总分（真人拍摄=10）,
  "issues": [
    {"t_start": 秒, "t_end": 秒,
     "type": "mouth_closed|ghost_edge|teeth_ratio|ai_look|other",
     "severity": "high|medium|low",
     "note": "一句话具体描述，例如：发‘内’音时下牙露出面积过大"}
  ],
  "top_gaps": ["与真人拍摄差距最大的三点，按影响排序"]
}

判定标准：
- mouth_closed：明显在发音但嘴几乎没张开的片段；
- ghost_edge：嘴唇/下巴边界出现重影、双层轮廓、贴图感、与周围肤色不一致；
- teeth_ratio：上下牙比例失真（如下牙露出过多、牙齿过大过白）、口腔纵深不自然；
- ai_look：皮肤塑料感、眼神空洞、头发/耳朵细节糊、动作节奏像抽帧。
至少给出 5 条 issues；没有问题的时间段不要编造。"""


def find_cli() -> list[str]:
    """arkcli 可能单独安装，也可能挂在 ve 下。

    Windows 上 npm 装的是 ``ve.cmd`` 垫片，subprocess 直接执行会报
    WinError 2，必须经 ``cmd /c`` 转一层。
    """
    for name in ("arkcli", "ve"):
        p = shutil.which(name)
        if not p:
            continue
        head = [name] if not re.search(r"\.(cmd|bat)$", p, re.I) else ["cmd", "/c", p]
        if name == "ve":
            head.append("arkcli")
        return head
    raise SystemExit("未找到 arkcli / ve，请先安装火山引擎 CLI")


def run_one(video: Path, out_dir: Path, model: str = "", api_key: str = "") -> dict:
    cmd = find_cli() + [
        "+understand", PROMPT,
        "--input", f"@{video}",
        "--timeout", "15m",
        "--max-output-tokens", "4000",
        "--no-progress",
        "--format", "json",
    ]
    if model:
        cmd += ["--model", model]
    if api_key:
        cmd += ["--api-key", api_key]
    print(f"[qc] {video.name} …", flush=True)
    r = subprocess.run(cmd, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=1200)
    raw = (r.stdout or "") + ("\n" + r.stderr if r.stderr else "")
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{video.stem}.raw.txt").write_text(raw, encoding="utf-8")
    if r.returncode != 0:
        print(raw[-800:])
        return {"video": str(video), "ok": False, "error": raw[-400:]}
    m = re.search(r"\{[\s\S]*\}", r.stdout)
    data = {}
    if m:
        try:
            data = json.loads(m.group(0))
        except Exception:
            data = {}
    data.update({"video": str(video), "ok": True})
    (out_dir / f"{video.stem}.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[qc] score={data.get('score')} issues={len(data.get('issues', []))}")
    return data


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("videos", nargs="+")
    ap.add_argument("--out", default="qc_reports")
    ap.add_argument("--model", default=os.environ.get("ARK_QC_MODEL", ""))
    ap.add_argument("--api-key", default=os.environ.get("ARK_API_KEY", ""))
    args = ap.parse_args()
    out_dir = Path(args.out)
    results = [run_one(Path(v), out_dir, args.model, args.api_key) for v in args.videos]
    ok = [r for r in results if r.get("ok")]
    print(json.dumps({"ok": len(ok), "total": len(results)}, ensure_ascii=False))
    for r in ok:
        print(f"\n== {Path(r['video']).name}  score={r.get('score')}")
        for it in r.get("issues", []):
            print(f"  {it.get('t_start')}-{it.get('t_end')}s "
                  f"[{it.get('severity')}] {it.get('type')}: {it.get('note')}")
        for g in r.get("top_gaps", []):
            print(f"  · {g}")


if __name__ == "__main__":
    main()
