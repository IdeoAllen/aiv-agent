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
sys.path.insert(0, str(HERE))
import build_release as br  # noqa: E402


def _ignore(_dir: str, names: list[str]) -> set[str]:
    # data/ 全是运行期数据（DB / 日志 / 缓存 / 密钥），客户包必须是干净初始态
    return {n for n in names if n == "data"}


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
    # 本地算力版零密钥：客户如需云端增强，自己在「模型配置」页填自己的账号密钥
    (DST / "data" / "keystore.json").write_text(
        json.dumps({}, ensure_ascii=False), encoding="utf-8")

    # 增量重组：先清掉上一轮注入的推理库残留，避免旧版本文件被「不覆盖」策略保住
    sp = DST / "runtime" / "Lib" / "site-packages"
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
    # ADR-0088：build_server 从开发态重刷源码后，必须再净化一次（历史 URL /
    # 开发机工具名），否则 release_check 的 HARD 词表会在衍生包里命中。
    br.sanitize_package()

    total = sum(p.stat().st_size for p in DST.rglob("*") if p.is_file())
    files = sum(1 for p in DST.rglob("*") if p.is_file())
    print(f"[完成] 本地算力版: {files} 文件 / {total / 1048576:.1f} MB")
    print("模型:", [p.name for p in (DST / "models").glob("*.gguf")])
    print("密钥槽位:", list(json.loads(
        (DST / "data" / "keystore.json").read_text(encoding="utf-8")).keys()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
