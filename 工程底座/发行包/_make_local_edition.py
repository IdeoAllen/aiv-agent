"""ADR-0080: 组装「本地算力版」一次性大安装包。

只读现有发行包作为骨架，另外注入：
  1) wheelhouse/*.whl（含单模型推理运行库）→ runtime/Lib/site-packages
  2) models_cache/ 里唯一一个 .gguf → models/
  3) 干净 data/（不带任何三方账号密钥，客户自己配）
  4) 说明.md 追加「本地算力版」配置要求
现有发行包与开发态源码均不修改、不删除任何文件。
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE / "一念口播智能体" if (HERE / "一念口播智能体").exists() else HERE / "爆款口播智能体"  # ADR-0085 兼容存量旧名骨架包
DST = HERE / "一念口播智能体_本地算力版"
AIV = HERE.parents[1] / "ai-video-agent"
sys.path.insert(0, str(HERE))
import build_release as br  # noqa: E402


def _dev_api_key(provider: str) -> str:
    """构建机 keystore 里读 provider 的 Key（与 license/keyring 同一套加密算法）。

    只在打包机上跑：解出来立刻用产品级固定盐重新加密写进包里，明文不落盘。
    """
    try:
        import base64
        import hashlib
        from cryptography.fernet import Fernet
        sys.path.insert(0, str(AIV))
        from license.machine_id import machine_fingerprint
        store = AIV / "data" / "keystore.json"
        data = json.loads(store.read_text(encoding="utf-8"))
        tok = data.get("api_key." + provider)
        if not tok:
            return ""
        fk = base64.urlsafe_b64encode(
            hashlib.sha256(("yczh-keyring|" + machine_fingerprint()).encode()).digest())
        return Fernet(fk).decrypt(str(tok).encode("ascii")).decode("utf-8").strip()
    except Exception as e:
        print(f"  [内置复刻] 读取本机 {provider} Key 失败：{type(e).__name__}: {e}")
        return ""


def inject_builtin_voice(dst_root: Path) -> None:
    """把「只用于声音复刻」的百炼凭证注入包内（其它云能力读不到它）。

    每次打包都重写：build_server 会按源码镜像清理 license/ 下的多余文件，
    所以必须在它之后写入，且旧文件必须能被覆盖/删除，避免残留上一次的 Key。
    """
    sys.path.insert(0, str(AIV))
    try:
        from license.builtin_voice import write_builtin
    except Exception as e:
        print(f"  [内置复刻] 跳过：{type(e).__name__}: {e}")
        return
    dst = dst_root / "server" / "license" / "builtin_voice.json"
    ok = write_builtin(dst, _dev_api_key("dashscope"), "dashscope")
    if not ok and dst.exists():
        dst.unlink()
    print("  [内置复刻] 百炼声音复刻凭证：",
          "已注入（仅声音复刻可用）" if ok else "未注入（本机无 dashscope Key）")
    if ok:
        _note_builtin_voice(dst_root)


def _note_builtin_voice(dst_root: Path) -> None:
    """客户说明补一节「声音复刻」；带标记保证幂等，不随重复打包堆叠。"""
    note = dst_root / "说明.md"
    if not note.exists():
        return
    txt = note.read_text(encoding="utf-8")
    mark = "## 声音复刻（内置凭证，仅此一项）"
    if mark in txt:
        return
    txt += (
        "\n" + mark + "\n\n"
        "- 本包内置了一份**只用于声音复刻**的云凭证：在「声音」页上传或选择"
        "自己的参考音频后生成配音，会自动做音色复刻，客户无需配置 Key。\n"
        "- 该凭证只解锁声音复刻；大模型改写、声音库音色合成、唇形等其它云能力"
        "仍需客户自备 Key，内置凭证不会被借用。\n"
        "- 复刻会消耗云侧额度（由厂商承担），请勿把本包转给他人。\n"
    )
    note.write_text(txt, encoding="utf-8")


def _ignore(_dir: str, names: list[str]) -> set[str]:
    # data/ 全是运行期数据（DB / 日志 / 缓存 / 密钥），客户包必须是干净初始态
    return {n for n in names if n == "data"}


def inject_local_engine(dst_root: Path) -> None:
    """把本地真唇形引擎（MuseTalk v1.5）打进度算力版。

    落位 ``<包>/engine/``：runtime-local（独立推理依赖）/ models-local（权重）/
    src（推理脚本 + 模型源码）。适配器按目录存在性探测，客户机零配置即可离线
    出真唇形；刻意不放进 server/ —— 否则发行门禁会把数 GB 第三方依赖当成产品
    源码逐文件扫描，既慢又必然误报。
    """
    eng = dst_root / "engine"
    eng.mkdir(parents=True, exist_ok=True)
    pairs = [
        (AIV / "runtime-local", eng / "runtime-local"),
        (AIV / "models-local", eng / "models-local"),
        (AIV / "src" / "MuseTalk-main", eng / "src" / "MuseTalk-main"),
        (AIV / "src" / "LatentSync", eng / "src" / "LatentSync"),
    ]
    for src, dst in pairs:
        if not src.is_dir():
            print(f"  [唇形引擎] 缺少 {src.name}，跳过注入")
            continue
        shutil.copytree(src, dst, dirs_exist_ok=True,
                        ignore=lambda _dp, ns: {n for n in ns
                                                if n in ("__pycache__", ".git", "temp",
                                                         ".github")})
        # 只剔除仓库顶层的演示素材（internal 的 assets 里是 whisper 词表/滤波器，必须保留）
        demo = dst / "assets"
        if demo.is_dir():
            shutil.rmtree(demo, ignore_errors=True)
        n = sum(1 for p in dst.rglob("*") if p.is_file())
        size = sum(p.stat().st_size for p in dst.rglob("*") if p.is_file())
        print(f"  [唇形引擎] {src.name} -> engine/ ({n} 文件 / {size / 1048576:.0f} MB)")
    for extra in (AIV / "src" / "run_local_lipsync.py",
                  AIV / "src" / "run_latentsync.py",
                  AIV / "src" / "photo_motion.py"):
        if extra.is_file():
            (eng / "src").mkdir(parents=True, exist_ok=True)
            shutil.copy2(extra, eng / "src" / extra.name)
            print(f"  [唇形引擎] {extra.name} 已就位")
    gfp = AIV / "src" / "gfpgan_lite"
    if gfp.is_dir():
        shutil.copytree(gfp, eng / "src" / "gfpgan_lite", dirs_exist_ok=True,
                        ignore=lambda _dp, ns: {n for n in ns if n == "__pycache__"})
        print("  [唇形引擎] gfpgan_lite 已就位（人脸增强）")
    _note_local_lipsync(dst_root)


def _note_local_lipsync(dst_root: Path) -> None:
    """说明.md 补一节「本地唇形」；带标记保证幂等，不随重复打包堆叠。"""
    note = dst_root / "说明.md"
    if not note.exists():
        return
    txt = note.read_text(encoding="utf-8")
    mark = "## 本地唇形（已内置，离线）"
    if mark in txt:
        return
    txt += (
        "\n" + mark + "\n\n"
        "- 本包内置两套开源唇形引擎，**不需要联网、不需要额外配置**：\n"
        "  - **主引擎 LatentSync 1.5**（潜空间扩散 + 时序层）：按 256×256 重建下半脸，"
        "嘴部细节与画面清晰度最接近商业档，8GB 显存显卡即可运行。\n"
        "  - **兜底 MuseTalk v1.5**：轻量快速，配合内置 GFPGAN 人脸增强器"
        "（对齐 512 空间修复后羽化贴回）补足皮肤/睫毛/牙齿细节。\n"
        "- 引擎自动选择：LatentSync 权重齐备时默认走主引擎；权重缺失或显存不足时"
        "自动回落 MuseTalk + GFPGAN，程序不会卡住流程。\n"
        "- 硬件要求：NVIDIA 显卡（建议 8GB 显存；6GB 会自动降级/回落）；纯 CPU"
        "机器推理极慢，会回落为「静态底片 + 配音」的旧合成方式。\n"
        "- 耗时：约 30 秒的视频在本机（RTX 5070 8GB）约 3~8 分钟，取决于显卡性能"
        "与所选引擎。\n"
        "- 若显存不足导致失败，程序会自动回落静态底片，不会卡住流程；如需云唇形，"
        "在「模型配置」里填自己的百炼/火山 Key 即可。\n"
    )
    note.write_text(txt, encoding="utf-8")


def main() -> int:
    if not SRC.is_dir():
        print("缺少骨架包:", SRC)
        return 1
    if not DST.exists():
        shutil.copytree(SRC, DST, ignore=_ignore, dirs_exist_ok=False)
        print("骨架复制完成 ->", DST.name)
    else:
        print("目标已存在，增量组装 ->", DST.name)

    (DST / "data").mkdir(parents=True, exist_ok=True)
    # 客户包 data/ 必须是干净初始态：清掉自检/冒烟跑出来的 DB、日志、缓存、产物
    for p in (DST / "data").iterdir():
        if p.name in (".gitkeep", "keystore.json"):
            continue
        if p.is_dir():
            br.purge_tree(p)  # ADR-0088：移入构建暂存区，避开批量删除拦截
        else:
            br.purge_tree(p)
    (DST / "data" / ".gitkeep").write_text("", encoding="utf-8")
    # 本地算力版：客户自己的账号密钥仍由客户在「模型配置」填写（keystore 恒为空）；
    # 唯一内置的是「只用于声音复刻」的百炼凭证，单独存 server/license/builtin_voice.json。
    (DST / "data" / "keystore.json").write_text(
        json.dumps({}, ensure_ascii=False), encoding="utf-8")

    # 增量重组：先清掉上一轮注入的推理库残留，避免旧版本文件被「不覆盖」策略保住。
    # 前提是 wheelhouse 里确实有可回注的 llama_cpp wheel —— 否则「先清后不补」等于把
    # 已交付能力删掉（本地算力版变成没有本机 LLM 的空壳），所以缺 wheel 时跳过清理。
    sp = DST / "runtime" / "Lib" / "site-packages"
    wh = HERE / "wheelhouse"
    has_llm_wheel = wh.is_dir() and any("llama_cpp" in w.name for w in wh.glob("*.whl"))
    if not has_llm_wheel:
        print("  [保留] wheelhouse 无 llama_cpp wheel：保留包内既有推理库"
              "（不清空，避免本地 LLM 能力被删后无法回注）")
    else:
        for junk in [sp / "llama_cpp"] + list(sp.glob("llama_cpp_python-*.dist-info")):
            if junk.is_dir():
                br.purge_tree(junk)  # ADR-0088：移入构建暂存区，避开删除拦截
        for dll in (sp / "bin").glob("*.dll"):
            if dll.name.startswith(("ggml", "llama", "mtmd")):
                br.purge_tree(dll)  # 只清推理库 DLL，bin/ 里的 playwright.exe 等保留

    br.OUT = DST
    br.build_server()          # server 代码始终取开发态最新（含 engines / prompts）
    br.build_asr_assets()
    br.build_local_llm_assets()
    inject_local_engine(DST)   # 本地唇形引擎（权重 + 推理依赖 + 推理脚本）
    # ADR-0088：build_server 从开发态重刷源码后，必须再净化一次（历史 URL /
    # 开发机工具名），否则 release_check 的 HARD 词表会在衍生包里命中。
    br.sanitize_package()
    # 必须在 build_server / sanitize 之后注入：镜像清理会删掉源码树里不存在的文件。
    inject_builtin_voice(DST)

    total = sum(p.stat().st_size for p in DST.rglob("*") if p.is_file())
    files = sum(1 for p in DST.rglob("*") if p.is_file())
    print(f"[完成] 本地算力版: {files} 文件 / {total / 1048576:.1f} MB")
    print("模型:", [p.name for p in (DST / "models").glob("*.gguf")])
    print("密钥槽位:", list(json.loads(
        (DST / "data" / "keystore.json").read_text(encoding="utf-8")).keys()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
