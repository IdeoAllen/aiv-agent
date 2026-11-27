"""干净物理机验收清单（ADR-0017 / ADR-0018）。

**不伪称「干净机器已验证」**：本脚本把验收拆成两部分
  - 本机可自动预检的项（包体完整性 / 门禁可运行 / 能力对账 / 双 E2E / 控件探针）
  - 必须在「第二台未装 Python、未装兼容引擎、无 Ollama」的机器上人工执行的项

输出 JSON 到 data/clean_machine_checklist.json，可直接打印给交付同学照着做。

用法：
  python scripts/clean_machine_checklist.py
  python scripts/clean_machine_checklist.py --strict   # 自动项不过则 exit 1
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import contract_audit  # noqa: E402
import release_gate  # noqa: E402

REPORT = ROOT / "data" / "clean_machine_checklist.json"

MANUAL = [
    {"id": "M1", "title": "准备干净机器",
     "steps": "一台未安装本项目 Python 依赖、未安装 4.0（兼容引擎）、"
              "未启动 Ollama / 任何本地 LLM 服务、未设置 AIV_* 环境变量的 Windows 机器",
     "expect": "与开发机环境完全隔离"},
    {"id": "M2", "title": "只拷贝随包目录",
     "steps": "仅拷贝 app/、adapters/、license/、运行时（Python + LGPL ffmpeg + 依赖 wheel）"
              "与随包 GGUF；不要拷 data/、preview/、_reference/、桌面截图目录",
     "expect": "包内不含开发期产物与任何黑名单权重"},
    {"id": "M3", "title": "零配置双击启动",
     "steps": "不设任何 AIV_* 变量直接启动，记录冷启动耗时",
     "expect": "boot 与本机 green_sim 同量级（本机实测 1.6~3.1s），/api/health ok"},
    {"id": "M4", "title": "无 4.0 + 无 Ollama 下跑 8 环节",
     "steps": "设 AIV_M40_DISABLE=1、AIV_LOCAL_LLM_BACKEND=gguf、"
              "AIV_LLM_GGUF=<随包权重>，跑 scripts/try_full_pipeline.py",
     "expect": "8/8 succeeded，rewrite/title 的 engine_source=local 且不需要任何云 Key"},
    {"id": "M5", "title": "LGPL 构建实测",
     "steps": "python scripts/release_gate.py --ffmpeg <随包 ffmpeg> --strict",
     "expect": "license_class=lgpl、vcodec_available=true、exit 0；"
               "随后确认 avatar/editor 两条合成链路都能出片（不是只换了 exe）"},
    {"id": "M6", "title": "产物与耗时真值",
     "steps": "记录 CPU 型号/内存、8 环节总耗时、成片与封面体积、"
              "是否出现缺失依赖报错",
     "expect": "填回交付清单，替换当前「开发机模拟值」"},
    {"id": "M7", "title": "UI 与发布口径复核",
     "steps": "逐页确认「暂不生效」标注可见；发布第⑤步默认 dry_run，"
              "不出现「已自动发布」的假提示",
     "expect": "与 docs/自动发布口径定版.md 一致"},
]


def _json_if_exists(rel: str) -> dict | None:
    p = ROOT / rel
    if not p.is_file():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def build() -> dict:
    gate = release_gate.build_report()
    contract = contract_audit.audit()
    bundle = {d: (ROOT / d).exists()
              for d in ("app", "adapters", "license", "app/web_dist")}
    e2e = {}
    for label in ("offline_mpeg4", "online_adr0018"):
        r = _json_if_exists(f"data/probe_{label}_report.json")
        e2e[label] = {"exists": r is not None,
                      "all_ok": (r or {}).get("all_ok")}
    ctrl = _json_if_exists("data/controls_probe_report.json") or {}

    auto = {
        "随包目录齐全": {"ok": all(bundle.values()), "detail": bundle},
        "发布门禁可运行": {"ok": bool(gate.get("license")),
                          "detail": gate["license"]["license_class"]},
        "能力真值表校验": {"ok": bool(contract.get("ok")),
                          "detail": f"wired={contract.get('wired_verified')}"
                                    f" ui_only={contract.get('ui_only_count')}"},
        "mpeg4 离线 E2E": {"ok": e2e["offline_mpeg4"]["all_ok"] is True,
                           "detail": e2e["offline_mpeg4"]},
        "在线路径 E2E": {"ok": e2e["online_adr0018"]["all_ok"] is True,
                         "detail": e2e["online_adr0018"]},
        "控件生效探针": {"ok": ctrl.get("ok") is True,
                        "detail": f"{sum(1 for v in (ctrl.get('checks') or {}).values() if v)}"
                                  f"/{len(ctrl.get('checks') or {})} checks"},
    }
    auto_ok = all(v["ok"] for v in auto.values())
    return {
        "auto_precheck_ok": auto_ok,
        "auto_precheck": auto,
        "manual_required": MANUAL,
        "not_verified_here": [
            "干净物理机双击即用（M1–M7 全部人工项）",
            "CPU 跨平台耗时与成片体积真值",
            "LGPL ffmpeg 二进制随包后的实际画质/体积",
            "随包 GGUF 在客户机上的小模型改写质量",
        ],
        "note": "本机全部为「隔离环境模拟」，不能替代第二台干净物理机实测；"
                "ffmpeg 许可证判定为工程核查，非法律意见。",
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--strict", action="store_true")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    r = build()
    REPORT.write_text(json.dumps(r, ensure_ascii=False, indent=2),
                      encoding="utf-8")
    if a.json:
        print(json.dumps(r, ensure_ascii=False, indent=2))
    else:
        print("干净物理机验收清单 · 自动预检 "
              + ("PASS" if r["auto_precheck_ok"] else "FAIL"))
        for k, v in r["auto_precheck"].items():
            print(f"  {'✓' if v['ok'] else '×'} {k}: {v['detail']}")
        print("\n必须在第二台干净机器上执行：")
        for m in r["manual_required"]:
            print(f"  [{m['id']}] {m['title']} → {m['expect']}")
        print(f"\n报告：{REPORT}")
    return 0 if (r["auto_precheck_ok"] or not a.strict) else 1


if __name__ == "__main__":
    sys.exit(main())
