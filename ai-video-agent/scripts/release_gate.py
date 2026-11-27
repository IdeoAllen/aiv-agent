"""发布前合规门禁（ADR-0017）。

把「文档里的一句合规提醒」升级为「打包脚本里真正会拦住的自动检查」。
**只读**：不下载、不安装、不修改任何环境、不碰 4.0 服务与桌面目录。

背景（本轮新发现的真问题）：
  产品代码原先写死 ``-c:v libx264``，而 libx264 只在 GPL 构建里存在。
  所以「green 包换 LGPL ffmpeg」不是换个 exe 就完事 —— 换完 avatar/editor
  两条合成链路会直接 ``Unknown encoder 'libx264'``。本门禁同时校验
  「构建许可证」与「当前配置编码器在该构建里是否真实可用」。

检查项：
  1. ffmpeg 构建许可证：解析 ``-version`` 的 configuration 行
  2. 编码器可用性：``-encoders`` 实测，给出 LGPL 可用候选
  3. 随包 GGUF / llama_cpp 是否自足（不自足则如实标警告）
  4. 黑名单权重是否被误打进随包目录
  5. 关键运行时依赖（fastapi / uvicorn / Pillow）
  6. 4.0 强制禁用状态、干净物理机验收提醒
  7. 品牌门禁（Tier1/Tier2 / logo / 隔离）与素材授权；指定 --bundle-media 时
     改为实测净化后的待分发目录（由 build_release_media.py 生成）

用法：
  python scripts/release_gate.py                     # 输出报告 + 写 JSON，不阻断
  python scripts/release_gate.py --strict            # 有硬阻断则 exit 1（给 CI / 打包脚本）
  python scripts/release_gate.py --allow-gpl         # 开发期：GPL 降为警告
  python scripts/release_gate.py --bundle-media data/release_media  # 实测净化发布目录
  python scripts/release_gate.py --ffmpeg <path>     # 检查指定 ffmpeg（验 LGPL 候选）
  python scripts/release_gate.py --plan              # 输出修复步骤与配置片段
  python scripts/release_gate.py --json              # 只输出 JSON
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import contract_audit  # noqa: E402  （同目录，需在 sys.path 调整后导入）
import brand_guard     # noqa: E402  （ADR-0019 品牌 / 素材授权门禁）
import build_release_media  # noqa: E402  （发布包素材净化实测）

REPORT_PATH = ROOT / "data" / "release_gate_report.json"

# 随包目录：黑名单扫描只覆盖这些，绝不扫开发机 HF 缓存 / 桌面 / 兼容引擎安装目录
BUNDLE_DIRS = ("app", "adapters", "license")
MODEL_SUFFIXES = {".gguf", ".bin", ".pt", ".pth", ".onnx", ".safetensors"}
# 见 docs/本地权重许可证核对表.md：非商用 / 需单独授权，禁止随包
BLACKLIST = ("indextts", "xtts", "f5tts", "chattts", "sparktts",
             "musicgen", "musetalk", "echomimic", "tortoise", "coqui")
# LGPL 构建常见可用编码器（按推荐顺序）
LGPL_FALLBACKS = ("libopenh264", "mpeg4", "libx264", "libx265")

FIX_PLAN = {
    "step_1": "换 LGPL 构建：优先 BtbN 的 ffmpeg-master-latest-win64-lgpl-shared.zip（避免 gyan.dev full_build）",
    "step_2": "把 bin/ffmpeg.exe 放进 green 包，或设 AIV_FFMPEG 指向它",
    "step_3": "设 AIV_FFMPEG_VCODEC=mpeg4（或 libopenh264，取决于构建实际提供哪个）",
    "step_4": "重跑 python scripts/release_gate.py --strict，确认 license_class=lgpl 且 vcodec_available=true",
    "step_5": "跑一次离线全链路 E2E，确认 avatar/editor 两条合成链路都能出片（不是只换了 exe）",
    "step_6": "跑 python scripts/brand_guard.py --strict，确认原品牌信息清零、logo 已隔离、manifest license 完整",
    "step_7": "素材授权二选一：① 生成净化发布目录 python scripts/build_release_media.py --out data/release_media，再用 --bundle-media data/release_media 跑门禁（37 项不随包）；② 按 docs/素材与字体授权清单.md 逐项替换或取得授权、把 manifest 的 unverified 清零",
    "env_for_lgpl": {
        "AIV_FFMPEG": "<green包>/bin/ffmpeg.exe",
        "AIV_FFMPEG_VCODEC": "mpeg4",
        "AIV_LOCAL_LLM_BACKEND": "gguf",
        "AIV_LLM_GGUF": "<green包>/weights/Qwen3-0.6B-Q4_K_M.gguf",
        "AIV_LLM_COMPACT": "1",
        "AIV_M40_DISABLE": "1",
    },
    "note": "许可证判定基于 -version 的 configuration 标记，属工程核查而非法律意见；正式交付仍须法务复核。",
}


def ffmpeg_bin(override: str = "") -> str:
    return (override or os.environ.get("AIV_FFMPEG") or
            shutil.which("ffmpeg") or "ffmpeg")


def _ffmpeg_text(bin_path: str, args: list[str], timeout: int = 15) -> str | None:
    """只执行只读的 -version / -encoders，失败返回 None，不抛异常。"""
    try:
        r = subprocess.run([bin_path, "-hide_banner", *args],
                           capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
        if r.returncode != 0:
            return None
        return (r.stdout or "") + (r.stderr or "")
    except (OSError, subprocess.SubprocessError):
        return None


def _version_output(bin_path: str) -> str | None:
    return _ffmpeg_text(bin_path, ["-version"])


def _encoders_output(bin_path: str) -> str | None:
    return _ffmpeg_text(bin_path, ["-encoders"])


def classify_license(version_text: str | None) -> dict:
    """从 ``ffmpeg -version`` 文本判定构建许可证类别（纯函数，可单测）。"""
    if not version_text:
        return {"license_class": "unknown", "redistributable": False,
                "flags": [], "confidence": "none",
                "reason": "无法执行 ffmpeg -version 或命令失败"}
    config = ""
    for line in version_text.splitlines():
        if line.strip().lower().startswith("configuration:"):
            config = line.strip()
            break
    if not config:
        return {"license_class": "unknown", "redistributable": False,
                "flags": [], "confidence": "none",
                "reason": "输出中没有 configuration: 行，无法判定"}
    flags = [f for f in ("--enable-nonfree", "--enable-gpl", "--enable-version3")
             if f in config]
    if "--enable-nonfree" in flags:
        return {"license_class": "nonfree", "redistributable": False,
                "flags": flags, "confidence": "explicit",
                "reason": "含 --enable-nonfree，禁止再分发"}
    if "--enable-gpl" in flags:
        cls = "gplv3" if "--enable-version3" in flags else "gplv2+"
        return {"license_class": cls, "redistributable": False,
                "flags": flags, "confidence": "explicit",
                "reason": f"含 --enable-gpl（{cls}），随闭源商业包分发有强制开源义务"}
    if "--enable-version3" in flags:
        return {"license_class": "gplv3", "redistributable": False,
                "flags": flags, "confidence": "explicit",
                "reason": "含 --enable-version3，按 GPLv3 处理"}
    pos = [f for f in ("--enable-lgplv3", "--enable-lgpl") if f in config]
    return {"license_class": "lgpl", "redistributable": True,
            "flags": flags + pos,
            "confidence": "explicit" if pos else "inferred",
            "reason": ("含 LGPL 标记" if pos else
                       "未检出 gpl / version3 / nonfree 标记，按 LGPL 构建推断（建议人工复核构建来源）")}


def parse_encoders(enc_text: str | None) -> set[str]:
    """从 ``ffmpeg -encoders`` 文本抽取编码器名（纯函数，可单测）。"""
    if not enc_text:
        return set()
    names = set()
    for line in enc_text.splitlines():
        # 形如 " V....D libx264 ..."，第 2 列是名字
        parts = line.split()
        if len(parts) >= 2 and len(parts[0]) == 6 and parts[0][0] in "VAS":
            names.add(parts[1])
    return names


def _blacklist_hits() -> list[str]:
    hits = []
    for rel in BUNDLE_DIRS:
        base = ROOT / rel
        if not base.exists():
            continue
        for p in base.rglob("*"):
            if not p.is_file() or p.suffix.lower() not in MODEL_SUFFIXES:
                continue
            low = p.name.lower()
            if any(k in low for k in BLACKLIST):
                hits.append(str(p.relative_to(ROOT)))
    return sorted(hits)


def _runtime() -> dict:
    return {name: importlib.util.find_spec(name) is not None
            for name in ("fastapi", "uvicorn", "PIL")}


def _weights() -> dict:
    from adapters.local import engines
    gguf = os.environ.get("AIV_LLM_GGUF", "").strip()
    cfg = engines.local_llm_config() or {}
    return {
        "backend": cfg.get("backend"),
        "gguf_path": gguf,
        "gguf_exists": bool(gguf and Path(gguf).is_file()),
        "llama_cpp_installed": importlib.util.find_spec("llama_cpp") is not None,
    }


def build_report(*, override: str = "", allow_gpl: bool = False,
                 allow_unverified_assets: bool = False,
                 bundle_media: str = "",
                 version_text: str | None = "__AUTO__",
                 enc_text: str | None = "__AUTO__") -> dict:
    """生成门禁报告。version_text / enc_text 供单测注入伪造输出。

    bundle_media：指定「真正要分发的净化素材目录」时，门禁把素材授权的检查对象
    从「开发素材库总量」切换为「实测发布目录内容」。未指定时行为完全不变。
    """
    from adapters.local import engines
    bin_path = ffmpeg_bin(override)
    vtxt = _version_output(bin_path) if version_text == "__AUTO__" else version_text
    etxt = _encoders_output(bin_path) if enc_text == "__AUTO__" else enc_text

    lic = classify_license(vtxt)
    encoders = parse_encoders(etxt)
    vcodec = engines.ffmpeg_vcodec()
    vcodec_available = vcodec in encoders
    fallbacks = [c for c in LGPL_FALLBACKS if c in encoders]

    runtime = _runtime()
    weights = _weights()
    hits = _blacklist_hits()
    contract = contract_audit.audit()
    brand = brand_guard.audit()
    assets = brand.get("manifest", {}).get("license_summary", {})
    unverified = int(assets.get("unverified", 0))
    # 发布包素材实测：只检查真正要分发的目录，源文件库保持原样
    bundle = (build_release_media.verify_dir(Path(bundle_media))
              if bundle_media else None)
    m40_disabled = os.environ.get("AIV_M40_DISABLE", "").strip() == "1"

    blocking: list[str] = []
    warnings: list[str] = []

    if lic["license_class"] == "unknown":
        blocking.append("ffmpeg 许可证无法判定（找不到 ffmpeg 或 -version 无 configuration 行）")
    elif not lic["redistributable"]:
        msg = f"ffmpeg 为 {lic['license_class']}：{lic['reason']}"
        (warnings if allow_gpl else blocking).append(msg)

    if not encoders:
        blocking.append("ffmpeg -encoders 不可用，无法确认编码器可用性")
    elif not vcodec_available:
        blocking.append(
            f"当前编码器 {vcodec} 在该构建中不存在；可用候选 {fallbacks or '无'}，"
            "需设 AIV_FFMPEG_VCODEC 后重跑")
    if lic["redistributable"] and vcodec in ("libx264", "libx265"):
        warnings.append(
            "LGPL 构建通常不含 libx264；当前配置仍为 " + vcodec +
            "，请确认该构建确实提供了它，或改设 AIV_FFMPEG_VCODEC")

    if hits:
        blocking.append("随包目录检出黑名单权重：" + ", ".join(hits[:5]))
    if not contract.get("ok"):
        blocking.append("能力真值表校验失败：" +
                        "；".join(contract.get("issues") or ["未知原因"]))

    # ADR-0019：原品牌信息零容忍，任何 Tier1 命中都直接阻断发布
    if not brand.get("ok"):
        blocking.append("品牌门禁未通过：" +
                        "；".join(f"{v['file']}::{v['word']}"
                                 for v in brand.get("violations", [])[:5]))
    # 素材授权：未指定净化目录时按「开发素材库总量」判定（默认阻断）；
    # 指定 --bundle-media 时改为实测「真正要分发的目录」——源库保持原样，
    # 37 项 unverified 只要不进发布包即视为已解决（不是放宽门禁，是换对检查对象）。
    bundle_ok = bool(bundle and bundle.get("ok"))
    if bundle is not None:
        if bundle_ok:
            warnings.append(
                f"发布目录实测 PASS：{bundle['files']} 项素材全部可随包"
                f"（已排除 {bundle['excluded']} 项 unverified，源文件库未改动）")
        else:
            blocking.append("发布目录素材实测未通过：" +
                            "；".join(bundle["issues"][:3]))
    if unverified:
        if bundle_ok:
            warnings.append(
                f"开发机素材库仍含 {unverified} 项 unverified，但均不随本次发布包分发；"
                "见 docs/素材与字体授权清单.md")
        else:
            msg = (f"素材清单仍有 {unverified} 项授权未核实（unverified），"
                   "默认不得随商业包分发；见 docs/素材与字体授权清单.md")
            (warnings if allow_unverified_assets else blocking).append(msg)

    warnings.append(
        f"界面保留控件 {contract.get('ui_only_count', 0)} 项（已在 UI 标注"
        "「暂不生效」），见 adapters/contracts/capabilities.json")

    missing = [k for k, v in runtime.items() if not v]
    if missing:
        warnings.append("主 Python 缺少运行时依赖（可能由 green 包自带）：" + ", ".join(missing))

    if not (weights["gguf_exists"] and weights["llama_cpp_installed"]):
        warnings.append(
            "随包 GGUF / llama_cpp 未齐备：当前依赖客户机自备本地 LLM 后端"
            "（Ollama / OpenAI 兼容服务），非完全自足")
    if not m40_disabled:
        warnings.append("AIV_M40_DISABLE 未设为 1：本次检查未模拟「无兼容引擎客户机」")
    warnings.append("干净物理机双击即用未实测（需第二台未装 Python / 兼容引擎 / Ollama 的机器）")

    return {
        "ok": not blocking,
        "ffmpeg_bin": bin_path,
        "license": lic,
        "vcodec": vcodec,
        "vcodec_available": vcodec_available,
        "encoder_candidates": fallbacks,
        "encoders_probed": len(encoders),
        "runtime": runtime,
        "weights": weights,
        "blacklist_hits": hits,
        "contract": contract,
        "brand": {
            "ok": brand.get("ok"),
            "tier1_hits": len(brand.get("tier1_text_hits", [])),
            "tier2_hits": len(brand.get("tier2_text_hits", [])),
            "filename_hits": len(brand.get("filename_hits", [])),
            "quarantine_ok": brand.get("quarantine", {}).get("ok"),
            "violations": brand.get("violations", []),
        },
        "assets": {"unverified": unverified, "summary": assets,
                   "allowed_for_dev": allow_unverified_assets,
                   "bundle_media": bundle},
        "m40_disabled": m40_disabled,
        "blocking": blocking,
        "warnings": warnings,
        "fix_plan": FIX_PLAN,
    }


def _print_human(rep: dict) -> None:
    print("=" * 68)
    print("发布前合规门禁 · " + ("PASS（无硬阻断）" if rep["ok"] else "BLOCKED"))
    print("=" * 68)
    print(f"ffmpeg      : {rep['ffmpeg_bin']}")
    print(f"许可证      : {rep['license']['license_class']}  "
          f"可再分发={rep['license']['redistributable']}  "
          f"flags={','.join(rep['license']['flags']) or '-'}")
    print(f"编码器      : {rep['vcodec']}  可用={rep['vcodec_available']}  "
          f"LGPL候选={rep['encoder_candidates'] or '-'}")
    print(f"GGUF随包    : exists={rep['weights']['gguf_exists']}  "
          f"llama_cpp={rep['weights']['llama_cpp_installed']}  "
          f"backend={rep['weights']['backend']}")
    print(f"黑名单权重  : {rep['blacklist_hits'] or '无'}")
    c = rep.get("contract") or {}
    print(f"控件对账    : {'PASS' if c.get('ok') else 'FAIL'}  "
          f"wired={c.get('wired_verified')}/{c.get('total_controls')}  "
          f"ui_only={c.get('ui_only_count')}  UI标注={c.get('ui_annotated')}")
    b = rep.get("brand") or {}
    print(f"品牌门禁    : {'PASS' if b.get('ok') else 'BLOCKED'}  "
          f"Tier1={b.get('tier1_hits')} Tier2={b.get('tier2_hits')} "
          f"logo={b.get('filename_hits')} 隔离={b.get('quarantine_ok')}")
    a = rep.get("assets") or {}
    print(f"素材授权    : unverified={a.get('unverified')}  "
          f"summary={a.get('summary')}  开发期放行={a.get('allowed_for_dev')}")
    bm = a.get("bundle_media")
    if bm:
        print(f"发布目录实测: {'PASS' if bm.get('ok') else 'FAIL'}  "
              f"files={bm.get('files')} excluded={bm.get('excluded')}  "
              f"dir={bm.get('dir')}")
    print(f"兼容引擎禁用: {rep['m40_disabled']}")
    if rep["blocking"]:
        print("\n[硬阻断]")
        for i, b in enumerate(rep["blocking"], 1):
            print(f"  {i}. {b}")
    if rep["warnings"]:
        print("\n[提醒 / 非阻断]")
        for i, w in enumerate(rep["warnings"], 1):
            print(f"  {i}. {w}")
    print("\n[修复步骤]")
    for k in sorted(k for k in rep["fix_plan"] if k.startswith("step_")):
        print(f"  - {rep['fix_plan'][k]}")
    print("=" * 68)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--strict", action="store_true", help="有硬阻断则 exit 1")
    ap.add_argument("--allow-gpl", action="store_true", help="开发期把 GPL 降为警告")
    ap.add_argument("--allow-unverified-assets", action="store_true",
                    help="开发期把「未核实授权素材」降为警告（发布时不得使用）")
    ap.add_argument("--bundle-media", default="",
                    help="指定净化后的待分发素材目录，门禁改为实测该目录"
                         "（由 scripts/build_release_media.py --out 生成）")
    ap.add_argument("--ffmpeg", default="", help="指定被检 ffmpeg 路径")
    ap.add_argument("--plan", action="store_true", help="只输出修复方案 JSON")
    ap.add_argument("--json", action="store_true", help="只输出报告 JSON")
    a = ap.parse_args()

    if a.plan:
        print(json.dumps(FIX_PLAN, ensure_ascii=False, indent=2))
        return 0

    rep = build_report(override=a.ffmpeg, allow_gpl=a.allow_gpl,
                       allow_unverified_assets=a.allow_unverified_assets,
                       bundle_media=a.bundle_media)
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(json.dumps(rep, ensure_ascii=False, indent=2),
                           encoding="utf-8")
    if a.json:
        print(json.dumps(rep, ensure_ascii=False, indent=2))
    else:
        _print_human(rep)
        print(f"报告已写入 {REPORT_PATH}")
    return 0 if (rep["ok"] or not a.strict) else 1


if __name__ == "__main__":
    sys.exit(main())
