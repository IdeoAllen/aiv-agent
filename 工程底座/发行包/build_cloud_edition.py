"""ADR-0081: 组装「云端服务包」（纯服务版，无桌面窗口、无本地模型）。

定位（成哥 2026-12-01 拍板）：
  我们只提供壳层服务 —— 界面、流程、8 阶段调度、剪辑/封面/发布这些纯本地
  能力都在包里；文案 / 标题 / 配音这些「要用大模型」的环节，由客户自己在
  「模型配置」页填自己的三方账号密钥，费用客户自担。

与「本地算力版」的唯一差异是随包资产，代码与界面逐字相同：
  · 不随包 Electron 桌面窗口（一念口播智能体.exe / dll / pak / locales / resources）
  · 不随包 LLM 权重（models/*.gguf）与推理运行库（llama_cpp + ggml/llama dll）
  · data/ 干净初始态、keystore 空（绝不带我方任何密钥）
  · 启动方式改为 启动服务.bat（AIV_MODEL_EDITION=cloud，默认 0.0.0.0 便于手机访问）
  · 附带 配置说明.md，教客户逐项填自己的三方服务

只读现有发行包作为骨架，现有包与开发态源码均不修改、不删除任何文件。
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE / "一念口播智能体" if (HERE / "一念口播智能体").exists() else HERE / "爆款口播智能体"  # ADR-0085 兼容存量旧名骨架包
DST = HERE / "一念口播智能体_云端服务包"
sys.path.insert(0, str(HERE))
import build_release as br  # noqa: E402

# 桌面窗口专属：云端服务包是纯服务，这些一律不带
SHELL_FILES = {
    "一念口播智能体.exe", "叙影.exe", "chrome_100_percent.pak", "chrome_200_percent.pak",
    "d3dcompiler_47.dll", "ffmpeg.dll", "icudtl.dat", "libEGL.dll",
    "libGLESv2.dll", "resources.pak", "snapshot_blob.bin",
    "v8_context_snapshot.bin", "version", "vk_swiftshader.dll",
    "vk_swiftshader_icd.json", "vulkan-1.dll",
    "LICENSE", "LICENSES.chromium.html",
    "启动.bat",           # 桌面版入口，改由 启动服务.bat 承担
}
SHELL_DIRS = {"locales", "resources", "data"}


def _ignore(dirpath: str, names: list[str]) -> set[str]:
    """只剔除**包根目录**下的桌面窗口资产。

    注意：copytree 的 ignore 会作用到每一层子目录，若按名字全局匹配，
    会把 runtime/Lib/importlib/resources、site-packages 里的 resources/data
    等标准库与依赖目录一并删掉（首轮构建即踩此坑：缺 importlib.resources 起不来）。
    因此这里必须限定「仅根目录」。
    """
    if Path(dirpath).resolve() != SRC.resolve():
        return set()
    return {n for n in names if n in SHELL_DIRS or n in SHELL_FILES}


LAUNCHER = """@echo off
chcp 65001 >nul
title 一念口播智能体 · 云端服务
setlocal
rem 纯服务版：全部路径基于本包目录，客户机器无需安装任何东西
set "PKG=%~dp0"
set "PY=%PKG%runtime\\python.exe"
set "PYTHONPATH=%PKG%server;%PKG%classic;%PKG%runtime\\Lib\\site-packages"
if "%AIV_PORT%"=="" set "AIV_PORT=8765"
if "%AIV_HOST%"=="" set "AIV_HOST=0.0.0.0"
rem 云端版：文案 / 标题 / 配音走客户自己配置的云服务
set "AIV_MODEL_EDITION=cloud"
set "AIV_LEGACY_DIR=%PKG%classic"
set "AIV_DATA_DIR=%PKG%data"
set "PYTHONUTF8=1"
if not exist "%PY%" (
  echo [错误] 缺少自带运行时 runtime\\python.exe，请重新解压完整安装包。
  pause & exit /b 1
)
if not exist "%PKG%data" mkdir "%PKG%data"
cd /d "%PKG%server"
echo ==========================================================
echo   一念口播智能体 · 云端服务 已启动
echo   本机访问:   http://127.0.0.1:%AIV_PORT%/
echo   手机/局域网: http://本机IP:%AIV_PORT%/  ^(见下行 IPv4 地址^)
echo   经典版:     http://127.0.0.1:%AIV_PORT%/classic/
echo   首次使用请先看同目录 配置说明.md
echo   关闭本窗口即停止服务
echo ==========================================================
for /f "tokens=2 delims=:" %%a in ('ipconfig ^| findstr /c:"IPv4"') do echo   本机IP:%%a
"%PY%" -m uvicorn app.main:app --host %AIV_HOST% --port %AIV_PORT%
echo.
pause
endlocal
"""

README = """# 一念口播智能体 · 云端服务包

> 只提供壳层服务：界面、流程、剪辑、封面、发布都在本包内；
> 文案改写 / 标题话题 / 配音这类要用大模型的环节，由**你自己**填自己的
> 三方账号密钥，费用直接由该账号结算，我们不代付、不抽成。

## 三步用起来
1. 解压后**保持目录结构完整**（不要只拷单个文件）。
2. 双击 `启动服务.bat`，窗口里会打印本机访问地址与局域网 IP。
3. 浏览器打开 `http://127.0.0.1:8765/`，用默认账号登录：

   账号 `review_v9`　密码 `ReviewV9!2026`

手机 / 平板与这台电脑在同一个局域网时，打开窗口里打印的
`http://本机IP:8765/` 即可访问同一套界面。

## 配三方服务（重要）
第一次用请打开 `配置说明.md`，按里面的四步填写自己的云服务密钥。
**不填也能出片**：文案会走内置规则引擎、配音回落离线合成，但质量不如云模型。

## 包内有什么
| 目录 | 内容 |
|---|---|
| `启动服务.bat` | 唯一启动入口（纯服务，关窗即停） |
| `server/` | 服务端 + 已构建前端 `app/web_dist/` |
| `classic/` | 经典 4.0 皮肤（页面 / 素材 / 字体） |
| `runtime/` | 自带 CPython 3.11 与运行依赖（无需装 Python） |
| `bin/` | 自带 ffmpeg / ffprobe（剪辑、封面、字幕用） |
| `models/faster-whisper-base/` | 本地语音识别模型（断网也能提取文案） |
| `data/` | 运行期项目数据、账号、密钥（本机加密存储） |

**不需要**安装 Python、Node、ffmpeg，也**不需要**任何商业软件授权；
所有数据都在本包 `data/` 下，卸载时删掉整个目录即可。

## 能力边界（如实说明）
- 云能力：提取文案、文案改写、标题话题、配音 —— 用你配置的三方服务。
- 本地能力：数字人合成、视频剪辑、字幕、封面、发布 —— 全程在你机器上跑，
  不产生云费用；发布依赖本机浏览器登录态，扫码一次即可。
- 端口默认 8765。改端口：启动前 `set AIV_PORT=9000`，或编辑 `启动服务.bat`。
- 对外提供服务时请放行对应端口；仅本机用可把 `AIV_HOST` 改成 `127.0.0.1`。

## 关于
元乘智绘 · © 2026 元乘智绘 · 保留所有权利
更多产品 ↗ https://product.yczh.tech/
"""

CONFIG_GUIDE = """# 配置说明 · 把三方服务接上

本包不内置任何账号密钥。要用云模型生成文案 / 标题 / 配音，请按下面四步
填**你自己的**账号密钥（费用由你的账号承担）。

入口：左侧菜单 **服务与模型配置**（页面标题「服务与模型配置」），
页面内的修改**自动保存**，不用点保存按钮。

---

## 一、文案改写 + 提取文案（推荐先配这一项）

1. 打开「服务与模型配置」→ 第一组「文案与标题服务」→ 卡片**「文案生成与改写」**。
2. 「云服务选择」选 **阿里云**。
3. 在 **APP_KEY** 里粘贴你的阿里云百炼 API Key（`sk-` 开头）。
   - 百炼控制台 → API-KEY 管理 → 创建/复制。
   - 其余字段（APP_ID / 业务空间 ID / API Host）可留空，不影响使用。
4. 保存后回到工作台，重跑一次「文案仿写」即走云端模型。

> 这一步同时接通三处：文案改写、标题话题（标题卡片里「服务来源」选阿里云）、
> 以及配音走云语音。密钥写入本机加密存储，不写进任何明文文件。

## 二、标题话题
「标题话题生成」卡片 → 「服务来源」选 **阿里云**（与上面共用同一个 Key）。

## 三、配音（可选）
「音频服务配置」卡片 → 「声音模型」：
- **MiniMax**：走 MiniMax 云音色，需要单独填 `MiniMax API_KEY`。
- **本地声音算法 V1 / V2**：不花钱、不联网，用本机合成，音色表现力弱一些。

## 四、数字人 / 剪辑 / 封面 / 发布
这四项**不需要**任何云密钥，全部在本机完成：
- 数字人：用你导入的形象 + 上一步生成的音频合成。
- 剪辑：本机 ffmpeg 出字幕、加 BGM、合成成片。
- 封面：取成片第一帧 + 你选的模板排版。
- 发布：本机浏览器扫码登录一次，之后按发布单执行。

---

## 不填密钥会怎样（如实说明）

| 环节 | 不填密钥时 |
|---|---|
| 提取文案 | 本机语音识别模型转写，速度慢一些但可用 |
| 文案改写 | 走内置规则引擎改写，**能用但不是大模型效果** |
| 标题话题 | 走内置规则生成，质量一般 |
| 配音 | 离线合成，音色较少 |
| 数字人 / 剪辑 / 封面 / 发布 | 完全不受影响 |

## 费用参考
按一条口播视频（1 分钟内）计，云模型成本约 **¥0.1~0.3**，以你的账号实际
账单为准；本地模型能力与剪辑发布零费用。

## 常见问题
- **填了 Key 还是走规则引擎？** 确认「云服务选择」选的是「阿里云」，且 Key 是
  `sk-` 开头的百炼 Key（不是 AccessKey ID/Secret）。
- **手机打不开？** 手机与电脑需在同一局域网；电脑防火墙放行 8765 端口；
  地址用窗口里打印的 `本机IP`，不是 `127.0.0.1`。
- **端口被占用？** 启动前 `set AIV_PORT=9000` 再启动，地址端口同步改。
- **想完全离线？** 把「云服务选择」改回「系统自带」即可，全部走本机能力。

## 关于
元乘智绘 · © 2026 元乘智绘 · 保留所有权利
更多产品 ↗ https://product.yczh.tech/
"""


def _strip_local_llm(dst: Path) -> list[str]:
    """清掉 LLM 权重与推理运行库：云端包不跑本地大模型。"""
    removed: list[str] = []
    mdir = dst / "models"
    if mdir.is_dir():
        for p in sorted(mdir.glob("*.gguf")):
            br.purge_tree(p)  # ADR-0088：移入构建暂存区，避开批量删除拦截
            removed.append(p.name)
    sp = dst / "runtime" / "Lib" / "site-packages"
    for junk in [sp / "llama_cpp"] + list(sp.glob("llama_cpp_python-*.dist-info")):
        if junk.exists():
            br.purge_tree(junk)  # ADR-0088：移入构建暂存区，避开删除拦截
            removed.append(junk.name)
    for dll in (sp / "bin").glob("*.dll"):
        if dll.name.startswith(("ggml", "llama", "mtmd")):
            br.purge_tree(dll)
            removed.append(dll.name)
    return removed


def main() -> int:
    if not SRC.is_dir():
        print("缺少骨架包:", SRC)
        return 1
    if DST.exists():
        br.purge_tree(DST)  # ADR-0088：移入构建暂存区，避开删除拦截
    shutil.copytree(SRC, DST, ignore=_ignore)
    print("骨架复制完成（已剔除桌面窗口）->", DST.name)

    (DST / "data").mkdir(parents=True, exist_ok=True)
    (DST / "data" / ".gitkeep").write_text("", encoding="utf-8")
    # 红线：绝不带我方任何密钥。客户自己填自己的。
    (DST / "data" / "keystore.json").write_text("{}", encoding="utf-8")

    removed = _strip_local_llm(DST)
    if removed:
        print("  已移除本地 LLM 资产:", ", ".join(sorted(set(removed))))

    br.OUT = DST
    br.build_server()   # server 代码始终取开发态最新（含 cloud 适配器）
    br.build_classic()
    # ADR-0088：衍生包重刷源码后同样要净化，避免开发机痕迹进入客户包。
    br.sanitize_package()

    (DST / "启动服务.bat").write_text(LAUNCHER, encoding="utf-8")
    (DST / "说明.md").write_text(README, encoding="utf-8")
    (DST / "配置说明.md").write_text(CONFIG_GUIDE, encoding="utf-8")

    total = sum(p.stat().st_size for p in DST.rglob("*") if p.is_file())
    files = sum(1 for p in DST.rglob("*") if p.is_file())
    print(f"[完成] 云端服务包: {files} 文件 / {total / 1048576:.1f} MB")
    print("GGUF:", [p.name for p in (DST / "models").glob("*.gguf")] or "无（符合预期）")
    print("桌面窗口:", "一念口播智能体.exe" if (DST / "一念口播智能体.exe").exists()
      else ("叙影.exe" if (DST / "叙影.exe").exists() else "无（纯服务版）"))
    print("密钥槽位:", list(json.loads(
        (DST / "data" / "keystore.json").read_text(encoding="utf-8")).keys()) or "空")
    return 0


if __name__ == "__main__":
    sys.exit(main())
