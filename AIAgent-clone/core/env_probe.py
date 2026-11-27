"""
环境探测与能力分级
==================
目标：同一份代码在任何用户机器上都能跑起来，并按硬件能力自动选档。

设计原则
--------
1. 不写死任何盘符/路径。所有"外部环境"都靠探测 + 环境变量 + 配置文件覆盖。
2. 探测失败不抛异常，一律降级成"不可用"，让上层给用户提示。
3. 结果带 TTL 缓存，避免每次请求都起子进程（起 torch 要 3-8s）。
"""
from __future__ import annotations

import glob
import json
import os
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
CACHE_FILE = BASE / "user_data" / ".env_probe.json"
CACHE_TTL = 300  # 秒

_CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


# ------------------------------------------------------------------ 基础硬件
def _run(cmd, timeout=10, **kw):
    """执行命令，失败返回 (None, err)。永不抛异常。"""
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           creationflags=_CREATE_NO_WINDOW, **kw)
        if p.returncode != 0:
            return None, (p.stderr or p.stdout or f"exit {p.returncode}").strip()[:200]
        return p.stdout, ""
    except FileNotFoundError:
        return None, "not found"
    except subprocess.TimeoutExpired:
        return None, "timeout"
    except Exception as e:  # noqa: BLE001
        return None, f"{type(e).__name__}: {e}"


def total_ram_gb() -> float:
    """物理内存总量（GB）。"""
    try:
        if os.name == "nt":
            import ctypes

            class MS(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

            m = MS()
            m.dwLength = ctypes.sizeof(MS)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            return round(m.ullTotalPhys / 1024 ** 3, 1)
        if sys.platform == "darwin":
            out, _ = _run(["sysctl", "-n", "hw.memsize"])
            return round(int(out.strip()) / 1024 ** 3, 1) if out else 0.0
        with open("/proc/meminfo", encoding="utf-8") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    return round(int(line.split()[1]) / 1024 ** 2, 1)
    except Exception:  # noqa: BLE001
        pass
    return 0.0


def cpu_info() -> dict:
    name = (os.environ.get("PROCESSOR_IDENTIFIER") or platform.processor() or "CPU").strip()
    cores = os.cpu_count() or 1
    return {"name": name[:80], "cores": cores, "arch": platform.machine()}


def _nvidia_smi_path() -> str | None:
    p = shutil.which("nvidia-smi")
    if p:
        return p
    cands = [
        os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "nvidia-smi.exe"),
        r"C:\Program Files\NVIDIA Corporation\NVSMI\nvidia-smi.exe",
        "/usr/bin/nvidia-smi",
        "/usr/local/bin/nvidia-smi",
    ]
    for c in cands:
        if Path(c).exists():
            return c
    return None


def gpus() -> list[dict]:
    """NVIDIA 显卡列表。其它品牌暂不支持（走 CPU 档），但不算错误。"""
    exe = _nvidia_smi_path()
    if not exe:
        return []
    out, _ = _run([exe, "--query-gpu=index,name,memory.total,memory.free,driver_version",
                   "--format=csv,noheader,nounits"], timeout=12)
    if not out:
        return []
    res = []
    for line in out.strip().splitlines():
        parts = [x.strip() for x in line.split(",")]
        if len(parts) < 5:
            continue
        try:
            res.append({
                "index": int(parts[0]),
                "name": parts[1],
                "vram_mb": int(float(parts[2])),
                "free_mb": int(float(parts[3])),
                "driver": parts[4],
            })
        except ValueError:
            continue
    return res


def disk_info(path: Path | None = None) -> dict:
    p = str(path or BASE)
    try:
        u = shutil.disk_usage(p)
        return {"path": p, "total_gb": round(u.total / 1024 ** 3, 1),
                "free_gb": round(u.free / 1024 ** 3, 1)}
    except Exception:  # noqa: BLE001
        return {"path": p, "total_gb": 0, "free_gb": 0}


# ------------------------------------------------------------------ Python 环境探测
_TORCH_PROBE = (
    "import json,sys;\n"
    "d={'py':sys.version.split()[0]};\n"
    "try:\n"
    " import torch;d['torch']=torch.__version__;d['cuda_ok']=bool(torch.cuda.is_available());\n"
    " d['device']=torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'cpu'\n"
    "except Exception as e:d['torch']='';d['cuda_ok']=False;d['device']='cpu';d['err']=str(e)[:80]\n"
    "print(json.dumps(d))"
)


def probe_python(exe: str, timeout: int = 30) -> dict:
    """探测某个解释器：版本、torch、cuda。"""
    if not exe or not Path(exe).exists():
        return {"path": exe, "ok": False, "reason": "路径不存在"}
    out, err = _run([exe, "-c", _TORCH_PROBE], timeout=timeout)
    if not out:
        return {"path": exe, "ok": False, "reason": err or "无法执行"}
    try:
        d = json.loads(out.strip().splitlines()[-1])
    except Exception:  # noqa: BLE001
        return {"path": exe, "ok": False, "reason": "输出无法解析"}
    return {"path": exe, "ok": True, "py": d.get("py", ""), "torch": d.get("torch", ""),
            "cuda_ok": bool(d.get("cuda_ok")), "device": d.get("device", "cpu"),
            "reason": d.get("err", "")}


def _candidate_pythons(extra: list[str] | None = None) -> list[str]:
    """
    候选解释器（按优先级）：
      1. 显式配置 / 环境变量
      2. 项目内 .venv（产品自带环境）
      3. 本机已装的 ComfyUI（多实例，用通配符扫常见根，不写死盘符）
      4. 当前解释器 / 系统 python
    """
    out: list[str] = []

    def add(p):
        if p and p not in out:
            out.append(p)

    for p in (extra or []):
        add(p)
    for env in ("AIAGENT_PYTHON", "LIPSYNC_PYTHON", "MUSETALK_PYTHON"):
        add(os.environ.get(env, ""))

    # 项目自带 venv
    for rel in (".venv/Scripts/python.exe", ".venv/bin/python", "runtime/python.exe"):
        add(str(BASE / rel))

    # 已装 ComfyUI 的用户：扫常见安装根（不限定盘符）
    roots = []
    for env in ("COMFYUI_HOME", "COMFYUI_PATH"):
        if os.environ.get(env):
            roots.append(os.environ[env])
    home = Path.home()
    for pat in (
        str(home / "ComfyUI*"),
        str(home / "Documents" / "ComfyUI*"),
        str(home / "AppData" / "Local" / "ComfyUI*"),
        "C:/ComfyUI*", "D:/ComfyUI*", "E:/ComfyUI*",
        "C:/Comfy-Desktop/ComfyUI-Installs/*", "D:/Comfy-Desktop/ComfyUI-Installs/*",
        "E:/Comfy-Desktop/ComfyUI-Installs/*",
    ):
        roots.extend(glob.glob(pat))
    for r in roots[:24]:
        for rel in ("python_embeded/python.exe", "ComfyUI/.venv/Scripts/python.exe",
                    "standalone-env/python.exe", ".venv/Scripts/python.exe", "venv/Scripts/python.exe"):
            add(str(Path(r) / rel))

    add(sys.executable)
    for n in ("python", "python3", "py"):
        w = shutil.which(n)
        if w:
            add(w)
    return [p for p in out if p]


def pick_python(extra: list[str] | None = None) -> dict:
    """挑一个能跑 torch 的解释器；优先 CUDA 可用者。"""
    tried = []
    fallback = None
    for exe in _candidate_pythons(extra):
        info = probe_python(exe)
        tried.append({k: info.get(k) for k in ("path", "ok", "py", "torch", "cuda_ok", "device", "reason")})
        if info.get("ok") and info.get("torch"):
            if info.get("cuda_ok"):
                return {"best": info, "tried": tried}
            if fallback is None:
                fallback = info
    return {"best": fallback or {}, "tried": tried}


# ------------------------------------------------------------------ 分级
TIERS = {
    "T0": {"label": "入门 · 纯 CPU / 集显", "min_vram": 0,
           "desc": "能出片：AI 文案 + 免费音色配音 + 字幕 + 封面。口型同步与音色克隆不可用或极慢。"},
    "T1": {"label": "标准 · 4-6G 显存", "min_vram": 4,
           "desc": "可跑口型同步（480p 档），音色克隆勉强（建议先用免费音色）。"},
    "T2": {"label": "流畅 · 8G 显存", "min_vram": 7.5,
           "desc": "口型同步 720p 25fps 流畅；音色克隆可用（fp16）。"},
    "T3": {"label": "高效 · 12G+ 显存", "min_vram": 12,
           "desc": "口型同步 + 音色克隆 + 情感控制全开，可并行批量出片。"},
}


def tier_of(vram_mb: int) -> str:
    g = vram_mb / 1024
    t = "T0"
    for k, v in TIERS.items():
        if g >= v["min_vram"]:
            t = k
    return t


def capabilities(vram_mb: int, ram_gb: float, free_gb: float) -> dict:
    """能力矩阵：哪些能做、哪些降级、为什么。"""
    g = vram_mb / 1024
    caps = {}

    caps["tts_edge"] = {"ok": True, "label": "免费音色配音",
                        "note": "联网调用，8 种普通话/方言音色，零显存"}

    clone_ok = g >= 5.5
    caps["tts_clone"] = {
        "ok": clone_ok,
        "label": "音色克隆（IndexTTS2）",
        "note": ("需要约 5.5G 显存；当前 " + (f"{g:.1f}G" if g else "无独显")) if not clone_ok
                else "上传 5-15 秒参考音即可克隆音色，支持情感控制",
        "cpu_slow": True,
    }

    ls_ok = g >= 3.2
    caps["lipsync"] = {
        "ok": ls_ok,
        "label": "口型同步（MuseTalk）",
        "note": ("需要约 3.2G 显存；当前 " + (f"{g:.1f}G" if g else "无独显")) if not ls_ok
                else "唇形与配音逐帧对齐，720p 约 0.13s/帧",
        "cpu_slow": True,
    }

    caps["asr"] = {"ok": ram_gb >= 4, "label": "语音转写 / 字幕对齐",
                   "note": "CPU 可跑（faster-whisper small）" if ram_gb >= 4 else "内存不足 4G"}
    caps["llm"] = {"ok": ram_gb >= 8, "label": "AI 改写文案",
                   "note": "需 Ollama 在跑" if ram_gb >= 8 else "内存不足 8G，建议改用在线大模型接口"}
    caps["render"] = {"ok": free_gb >= 8, "label": "成片合成（ffmpeg）",
                      "note": "需要 ≥8G 空闲磁盘" if free_gb < 8 else "本机 ffmpeg 硬编码加速"}
    caps["lipsync_disk"] = {"ok": free_gb >= 12, "label": "长文案口型同步",
                            "note": "逐帧中间图需 6-10G 空闲空间；不足会自动分段" if free_gb < 12 else ""}
    return caps


# ------------------------------------------------------------------ 汇总
def probe(use_cache: bool = True, force_python: bool = False) -> dict:
    if use_cache and not force_python and CACHE_FILE.exists():
        try:
            d = json.loads(CACHE_FILE.read_text("utf-8"))
            if time.time() - d.get("_ts", 0) < CACHE_TTL:
                return d
        except Exception:  # noqa: BLE001
            pass

    gs = gpus()
    vram = max([g["vram_mb"] for g in gs], default=0)
    ram = total_ram_gb()
    cpu = cpu_info()
    disk = disk_info()
    ff = shutil.which("ffmpeg") or shutil.which("ffmpeg.exe") or ""
    fp = shutil.which("ffprobe") or shutil.which("ffprobe.exe") or ""

    py = pick_python()
    best = py.get("best") or {}

    # 显卡可用显存（取最大空闲）用于当前是否有程序占用
    free_vram = max([g["free_mb"] for g in gs], default=0)

    t = tier_of(vram if vram else 0)
    caps = capabilities(vram, ram, disk["free_gb"])

    notes = []
    if not gs:
        notes.append("未检测到 NVIDIA 显卡（AMD/Intel 或纯核显）：口型同步与音色克隆将不可用，其余功能正常。")
    elif free_vram < vram * 0.45:
        notes.append(f"显卡显存被其它程序占用较多（空闲 {free_vram/1024:.1f}G / 共 {vram/1024:.1f}G），"
                     "跑口型同步前建议先关掉本地大模型。")
    if ram and ram < 16:
        notes.append(f"内存 {ram}G，属于紧凑配置：长文案建议分段生成。")
    if disk["free_gb"] < 8:
        notes.append(f"项目所在盘只剩 {disk['free_gb']}G，口型同步需要大量临时空间，建议清理或换盘。")
    if not ff:
        notes.append("未找到 ffmpeg：请安装并加入 PATH，或在 config.json 指定 ffmpeg 绝对路径。")
    if not best.get("torch"):
        notes.append("未找到带 PyTorch 的 Python 环境：口型同步/音色克隆需要它。可在「引擎环境」里一键安装，或指定已有的 ComfyUI 环境。")

    data = {
        "_ts": time.time(),
        "os": f"{platform.system()} {platform.release()}",
        "cpu": cpu,
        "ram_gb": ram,
        "gpus": gs,
        "vram_mb": vram,
        "free_vram_mb": free_vram,
        "disk": disk,
        "ffmpeg": ff,
        "ffprobe": fp,
        "python": best,
        "python_candidates": py.get("tried", []),
        "tier": t,
        "tier_label": TIERS[t]["label"],
        "tier_desc": TIERS[t]["desc"],
        "caps": caps,
        "notes": notes,
    }
    try:
        CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        CACHE_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=1), "utf-8")
    except Exception:  # noqa: BLE001
        pass
    return data


def clear_cache():
    try:
        CACHE_FILE.unlink()
    except Exception:  # noqa: BLE001
        pass


if __name__ == "__main__":
    print(json.dumps(probe(use_cache=False), ensure_ascii=False, indent=2))
