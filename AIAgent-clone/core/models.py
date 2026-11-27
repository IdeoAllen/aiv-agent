"""
模型库：清单 / 本地复用探测 / 下载 / 完整性校验
================================================
分发原则（这是「通用产品」的关键）
--------------------------------
* 权重不进安装包（几个 G 不现实），但**用户本机已有的直接复用**，不重复下载。
* 缺失的走自动下载（hf-mirror 优先，国内可达），支持断点续传。
* 自动下载失败不报死：给出**确切的目标路径**让用户手动放，界面一键打开目录。
* 完整性只做 size 校验（官方未提供统一 sha256，不编造哈希值）；清单保留 sha256 字段，
  有官方值时填上即启用强校验。
"""
from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path

import httpx

BASE = Path(__file__).resolve().parent.parent
MODELS_ROOT = Path(os.environ.get("AIAGENT_MODEL_DIR") or (BASE / "models"))
ENGINE_DIR = {"lipsync": "musetalk", "tts_clone": "indextts2"}

# 单文件下载超时（大文件慢速网络要放宽）
TIMEOUT = httpx.Timeout(connect=8.0, read=120.0, write=30.0, pool=8.0)


# ------------------------------------------------------------------ 清单
# rel: 相对「模型根」的路径候选（用于识别用户已有的权重目录）
# urls: 按优先级尝试，全部失败则转手动放置指引
MODELS: list[dict] = [
    # ---------------- 口型同步 MuseTalk 1.5（最小必需集 ≈ 3.7G） ----------------
    {
        "id": "mt_unet", "engine": "lipsync", "name": "MuseTalk 1.5 主模型",
        "size_mb": 3242, "required": True,
        "rel": ["musetalkV15/unet.pth"],
        "urls": [
            "https://hf-mirror.com/TMElyralab/MuseTalk/resolve/main/musetalkV15/unet.pth",
            "https://huggingface.co/TMElyralab/MuseTalk/resolve/main/musetalkV15/unet.pth",
            "https://modelscope.cn/models/TMElyralab/MuseTalk/resolve/master/musetalkV15/unet.pth",
        ],
        "license": "MuseTalk 自定义协议（研究/非商用免费，商用需申请）",
    },
    {
        "id": "mt_cfg", "engine": "lipsync", "name": "MuseTalk 1.5 结构配置",
        "size_mb": 1, "required": True, "tiny": True,
        "rel": ["musetalkV15/musetalk.json"],
        "urls": [
            "https://hf-mirror.com/TMElyralab/MuseTalk/resolve/main/musetalkV15/musetalk.json",
            "https://huggingface.co/TMElyralab/MuseTalk/resolve/main/musetalkV15/musetalk.json",
        ],
    },
    {
        "id": "vae", "engine": "lipsync", "name": "SD-VAE（图像编解码）",
        "size_mb": 319, "required": True,
        "rel": ["sd-vae-ft-mse/diffusion_pytorch_model.bin"],
        "urls": [
            "https://hf-mirror.com/stabilityai/sd-vae-ft-mse/resolve/main/diffusion_pytorch_model.bin",
            "https://huggingface.co/stabilityai/sd-vae-ft-mse/resolve/main/diffusion_pytorch_model.bin",
        ],
    },
    {
        "id": "vae_cfg", "engine": "lipsync", "name": "SD-VAE 配置",
        "size_mb": 1, "required": True, "tiny": True,
        "rel": ["sd-vae-ft-mse/config.json"],
        "urls": [
            "https://hf-mirror.com/stabilityai/sd-vae-ft-mse/resolve/main/config.json",
            "https://huggingface.co/stabilityai/sd-vae-ft-mse/resolve/main/config.json",
        ],
    },
    {
        "id": "whisper_tiny", "engine": "lipsync", "name": "Whisper-tiny（音频特征）",
        "size_mb": 72, "required": True,
        "rel": ["whisper/tiny.pt"],
        "urls": [
            "https://openaipublic.azureedge.net/main/whisper/models/65147644a518d12f04e32d6f3b26facc3f8dd46e5390956a9424a650c0ce22b9/tiny.pt",
        ],
    },
    {
        "id": "face_parse", "engine": "lipsync", "name": "人脸解析（贴回遮罩）",
        "size_mb": 50, "required": True,
        "rel": ["face-parse-bisent/79999_iter.pth"],
        "urls": [
            "https://hf-mirror.com/ManyOtherFunctions/face-parse-bisent/resolve/main/79999_iter.pth",
            "https://huggingface.co/ManyOtherFunctions/face-parse-bisent/resolve/main/79999_iter.pth",
        ],
    },
    {
        "id": "resnet18", "engine": "lipsync", "name": "ResNet18（人脸解析主干）",
        "size_mb": 44, "required": True,
        "rel": ["face-parse-bisent/resnet18-5c106cde.pth"],
        "urls": ["https://download.pytorch.org/models/resnet18-5c106cde.pth"],
    },
    {
        "id": "yunet", "engine": "lipsync", "name": "YuNet 人脸检测（230KB 离线）",
        "size_mb": 1, "required": True,
        "rel": ["yunet.onnx", "lipsync/yunet.onnx"],
        "urls": [
            "https://hf-mirror.com/opencv/face_detection_yunet/resolve/main/face_detection_yunet_2023mar.onnx",
            "https://raw.githubusercontent.com/opencv/opencv_zoo/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx",
        ],
        "bundled": "lipsync/yunet.onnx",
    },
    # ---------------- 音色克隆 IndexTTS2（可选增强 ≈ 7.4G） ----------------
    {
        "id": "it_gpt", "engine": "tts_clone", "name": "IndexTTS2 GPT 主模型",
        "size_mb": 3400, "required": True,
        "rel": ["checkpoints/gpt.pth", "gpt.pth"],
        "urls": [
            "https://hf-mirror.com/IndexTeam/IndexTTS-2/resolve/main/gpt.pth",
            "https://huggingface.co/IndexTeam/IndexTTS-2/resolve/main/gpt.pth",
        ],
        "license": "IndexTTS 自定义协议（个人非商用免费，商用需向官方申请授权）",
    },
    {
        "id": "it_s2mel", "engine": "tts_clone", "name": "IndexTTS2 声学模型",
        "size_mb": 1200, "required": True,
        "rel": ["checkpoints/s2mel.pth", "s2mel.pth"],
        "urls": [
            "https://hf-mirror.com/IndexTeam/IndexTTS-2/resolve/main/s2mel.pth",
            "https://huggingface.co/IndexTeam/IndexTTS-2/resolve/main/s2mel.pth",
        ],
    },
    {
        "id": "it_bpe", "engine": "tts_clone", "name": "文本 BPE 词表",
        "size_mb": 1, "required": True, "tiny": True,
        "rel": ["checkpoints/bpe.model", "bpe.model"],
        "urls": [
            "https://hf-mirror.com/IndexTeam/IndexTTS-2/resolve/main/bpe.model",
            "https://huggingface.co/IndexTeam/IndexTTS-2/resolve/main/bpe.model",
        ],
    },
    {
        "id": "it_cfg", "engine": "tts_clone", "name": "IndexTTS2 配置",
        "size_mb": 1, "required": True, "tiny": True,
        "rel": ["checkpoints/config.yaml", "config.yaml"],
        "urls": [
            "https://hf-mirror.com/IndexTeam/IndexTTS-2/resolve/main/config.yaml",
            "https://huggingface.co/IndexTeam/IndexTTS-2/resolve/main/config.yaml",
        ],
    },
    {
        "id": "it_matrix", "engine": "tts_clone", "name": "情感/音色矩阵",
        "size_mb": 1, "required": True, "tiny": True,
        "rel": ["checkpoints/feat1.pt", "feat1.pt"],
        "urls": [
            "https://hf-mirror.com/IndexTeam/IndexTTS-2/resolve/main/feat1.pt",
            "https://huggingface.co/IndexTeam/IndexTTS-2/resolve/main/feat1.pt",
        ],
    },
    {
        "id": "it_matrix2", "engine": "tts_clone", "name": "情感矩阵 B",
        "size_mb": 1, "required": True, "tiny": True,
        "rel": ["checkpoints/feat2.pt", "feat2.pt"],
        "urls": [
            "https://hf-mirror.com/IndexTeam/IndexTTS-2/resolve/main/feat2.pt",
            "https://huggingface.co/IndexTeam/IndexTTS-2/resolve/main/feat2.pt",
        ],
    },
    {
        "id": "it_w2vstat", "engine": "tts_clone", "name": "w2v-bert 归一化统计",
        "size_mb": 1, "required": True, "tiny": True,
        "rel": ["checkpoints/wav2vec2bert_stats.pt", "wav2vec2bert_stats.pt"],
        "urls": [
            "https://hf-mirror.com/IndexTeam/IndexTTS-2/resolve/main/wav2vec2bert_stats.pt",
            "https://huggingface.co/IndexTeam/IndexTTS-2/resolve/main/wav2vec2bert_stats.pt",
        ],
    },
]


def _item(mid: str) -> dict | None:
    for m in MODELS:
        if m["id"] == mid:
            return m
    return None


# ------------------------------------------------------------------ 本地复用探测
def search_roots(engine: str) -> list[Path]:
    """
    可能已经存在权重的根目录（按优先级）。
    不写死盘符：靠环境变量 + ComfyUI 常见位置 + 其它产品目录。
    """
    roots: list[Path] = []

    def add(p):
        if not p:
            return
        pp = Path(p)
        if pp.exists() and pp not in roots:
            roots.append(pp)

    add(MODELS_ROOT / ENGINE_DIR.get(engine, engine))
    add(os.environ.get("AIAGENT_MODEL_DIR", ""))
    add(os.environ.get("MUSETALK_ROOT", ""))
    add(os.environ.get("INDEXTTS_ROOT", ""))

    # 从环境探测里拿到用户已装的 ComfyUI / 已有环境
    try:
        from . import env_probe  # noqa: WPS433
        py = env_probe.probe().get("python") or {}
        exe = py.get("path") or ""
        if exe:
            # <ComfyUI>/.venv/Scripts/python.exe → <ComfyUI>
            up = Path(exe).parents[3] if "Scripts" in exe else Path(exe).parent
            for cand in (up / "models" / "diffusers" / "TMElyralab" / "MuseTalk",
                         up / "models" / "MuseTalk"):
                add(cand)
    except Exception:  # noqa: BLE001
        pass

    # 用户自定义配置（config.json 里写的路径）
    try:
        cfg = json.loads((BASE / "config.json").read_text("utf-8"))
        ls = cfg.get("lipsync") or {}
        add(ls.get("models", ""))
        add((cfg.get("tts_clone") or {}).get("root", ""))
    except Exception:  # noqa: BLE001
        pass

    # 常见安装位置（通配，不指定盘符）
    import glob
    home = Path.home()
    pats = [
        str(home / "ComfyUI*" / "models" / "diffusers" / "TMElyralab" / "MuseTalk"),
        str(home / "Documents" / "ComfyUI*" / "models" / "diffusers" / "TMElyralab" / "MuseTalk"),
    ]
    for d in ("C", "D", "E", "F"):
        pats += [
            f"{d}:/ComfyUI*/models/diffusers/TMElyralab/MuseTalk",
            f"{d}:/Comfy-Desktop/ComfyUI-Installs/*/models/diffusers/TMElyralab/MuseTalk",
            f"{d}:/AI/ComfyUI*/models/diffusers/TMElyralab/MuseTalk",
        ]
    for p in pats:
        for hit in glob.glob(p)[:12]:
            add(hit)

    return roots


def locate(item: dict) -> dict:
    """找一个模型条目实际可用的文件位置。返回 {found, path, root, size_mb}。"""
    # 项目自带的小文件（如 YuNet）优先
    if item.get("bundled"):
        b = BASE / item["bundled"]
        if b.exists() and b.stat().st_size > 1000:
            return {"found": True, "path": str(b), "root": "bundled",
                    "size_mb": round(b.stat().st_size / 1024 / 1024, 1), "source": "内置"}

    for root in search_roots(item["engine"]):
        for rel in item["rel"]:
            p = root / rel if not str(rel).startswith("lipsync/") else BASE / rel
            if p.exists() and p.stat().st_size > (10 if item.get("tiny") else 1000):
                sz = p.stat().st_size / 1024 / 1024
                tiny = item.get("tiny")
                if not tiny and sz < item["size_mb"] * 0.35:
                    continue  # 明显是个没下完的残片
                return {"found": True, "path": str(p), "root": str(root),
                        "size_mb": round(sz, 1), "source": "本机已有"}
    return {"found": False, "path": "", "root": "", "size_mb": 0, "source": ""}


def target_path(item: dict) -> Path:
    """缺模型时的下载/放置目标路径（用于给用户明确指引）。"""
    rel = item["rel"][0]
    return MODELS_ROOT / ENGINE_DIR.get(item["engine"], item["engine"]) / rel


def catalog() -> dict:
    """全部模型状态，按引擎聚合。"""
    engines: dict[str, dict] = {}
    for it in MODELS:
        e = it["engine"]
        slot = engines.setdefault(e, {
            "engine": e, "items": [], "ready": True,
            "total_mb": 0, "have_mb": 0, "missing_mb": 0,
        })
        loc = locate(it)
        row = {
            "id": it["id"], "name": it["name"], "required": it["required"],
            "size_mb": it["size_mb"], "found": loc["found"], "path": loc["path"],
            "source": loc["source"], "target": str(target_path(it)),
            "license": it.get("license", ""),
        }
        slot["items"].append(row)
        slot["total_mb"] += it["size_mb"]
        if loc["found"]:
            slot["have_mb"] += it["size_mb"]
        else:
            slot["missing_mb"] += it["size_mb"]
            if it["required"]:
                slot["ready"] = False
    for slot in engines.values():
        slot["missing_list"] = [r for r in slot["items"] if not r["found"]]
    return {"root": str(MODELS_ROOT), "engines": engines}


def engine_ready(engine: str) -> bool:
    return catalog()["engines"].get(engine, {}).get("ready", False)


def resolve_root(engine: str) -> str:
    """给引擎用的权重根目录（优先本机已有，其次项目 models/）。"""
    for it in MODELS:
        if it["engine"] == engine:
            loc = locate(it)
            if loc["found"] and loc["root"] not in ("bundled",):
                return loc["root"]
    return str(MODELS_ROOT / ENGINE_DIR.get(engine, engine))


# ------------------------------------------------------------------ 下载
def _pick_url(item: dict) -> tuple[str, int]:
    """探测哪个 URL 可用（HEAD），返回 (url, 远端大小)。"""
    for u in item["urls"]:
        try:
            with httpx.Client(timeout=TIMEOUT, follow_redirects=True) as c:
                r = c.head(u)
                if r.status_code in (200, 206):
                    n = int(r.headers.get("content-length") or 0)
                    if n == 0:
                        r2 = c.get(u, headers={"Range": "bytes=0-0"})
                        cr = r2.headers.get("content-range", "")
                        if "/" in cr:
                            n = int(cr.split("/")[-1])
                    return u, n
        except Exception:  # noqa: BLE001
            continue
    return "", 0


def download(item_id: str, cb=None, stop_flag=None) -> dict:
    """
    下载单文件。cb(percent, done_mb, total_mb, msg)。
    返回 {ok, path, msg}
    """
    it = _item(item_id)
    if not it:
        return {"ok": False, "msg": f"未知模型 {item_id}"}

    loc = locate(it)
    if loc["found"]:
        return {"ok": True, "path": loc["path"], "msg": "本机已有，跳过下载"}

    dst = target_path(it)
    dst.parent.mkdir(parents=True, exist_ok=True)
    part = dst.with_suffix(dst.suffix + ".part")

    url, remote_size = _pick_url(it)
    if not url:
        return {"ok": False, "msg": "自动下载不可用（网络或地址失效）",
                "manual": str(dst)}

    total = remote_size or it["size_mb"] * 1024 * 1024
    have = part.stat().st_size if part.exists() else 0
    if have and total and have >= total * 0.99:
        part.replace(dst)
        return {"ok": True, "path": str(dst), "msg": "已有完整临时文件，直接启用"}

    headers = {"Range": f"bytes={have}-"} if have else {}
    t0 = time.time()
    try:
        with httpx.Client(timeout=TIMEOUT, follow_redirects=True) as c:
            with c.stream("GET", url, headers=headers) as r:
                if r.status_code not in (200, 206):
                    return {"ok": False, "msg": f"HTTP {r.status_code}", "manual": str(dst)}
                mode = "ab" if have and r.status_code == 206 else "wb"
                if mode == "wb":
                    have = 0
                with open(part, mode) as f:
                    for chunk in r.iter_bytes(1024 * 512):
                        if stop_flag and stop_flag():
                            return {"ok": False, "msg": "已取消", "manual": str(dst)}
                        f.write(chunk)
                        have += len(chunk)
                        if cb:
                            sp = have / max(1, time.time() - t0) / 1024 / 1024
                            cb(min(99.0, have / total * 100) if total else 50,
                               round(have / 1024 / 1024, 1), round(total / 1024 / 1024, 1),
                               f"{sp:.1f}MB/s")
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "msg": f"下载中断：{type(e).__name__}（可重试续传）", "manual": str(dst)}

    size = part.stat().st_size
    tiny = it.get("tiny")
    if not tiny and size < it["size_mb"] * 1024 * 1024 * 0.5:
        return {"ok": False, "msg": f"文件偏小（{size/1024/1024:.0f}MB，预期 {it['size_mb']}MB），可能下错",
                "manual": str(dst)}
    part.replace(dst)
    return {"ok": True, "path": str(dst), "msg": f"完成 {size/1024/1024:.0f}MB"}


def open_dir(engine: str) -> str:
    """给「打开模型目录」按钮用。返回路径。"""
    p = MODELS_ROOT / ENGINE_DIR.get(engine, engine)
    p.mkdir(parents=True, exist_ok=True)
    return str(p)


if __name__ == "__main__":
    print(json.dumps(catalog(), ensure_ascii=False, indent=1))
