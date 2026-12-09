"""Append ADR-0069 index entry and today's work log (byte-safe CJK append)."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
README = ROOT / "ai-video-agent" / "docs" / "DECISIONS" / "README.md"
LOG = ROOT / ".workbuddy" / "memory" / "2026-11-30.md"

readme_line = ("\n- [ADR-0069 音频读稿参数交互与剪辑模板预览修复]"
               "(ADR-0069-音频读稿参数交互与剪辑模板预览修复.md) — "
               "4.0 取证 audio/videoClip 原文；在线 TTS 停顿/逐句生成真实生效并如实回报"
               "（修掉谎报）、音色扩到 5 个 zh-CN 发音人、试听与结果音频条拆开、"
               "遮罩内确定进度条与成功/失败反馈、剪辑模板改真实预览视频且模板参数覆盖全局 style；"
               "修前后波形 12.26s→19.87s，E2E 12/12、三门禁 PASS、全站 83 项 FAIL 0\n")

log_lines = """
## 22:00~23:00 ADR-0069 音频读稿参数/交互与剪辑模板预览修复（成哥「再检查一遍」）
- 4.0 只读取证（asar_extracted/dist/assets）：audio-M5JlDauT.js 试听是内嵌
  `<audio controls preload=metadata>` 不是弹窗、结果音频条只在 audioAddress 存在时出现、
  生成有 generation-progress-dialog「当前进度 N%」+ 后端轮询、videoClip 模板卡显示
  真实预览视频 `<video controls muted>`。
- 基线实锤 `工程底座/验证证据_ADR0069/基线/`：语速1.5/音量1.5 → 12.26s→8.18s（真生效），
  但停顿0.3/0.6+逐句 → 仍 12.26s/588750B 与默认逐字节相同，而 payload 谎报已生效。
  根因 = edge(auto 默认) worker 只读 rate/volume，pause/tts_type 全丢；SAPI worker 反而已实现。
- 修：tts_worker.py 按标点切句逐段合成 + ffmpeg anullsrc 插静音 + concat；
  默认 direct 单次请求不回归；applied 回报实际 speech/silence 段数与毫秒。
  修后 C=19.87s / 953934B / 8 语音段 + 7 静音段（波形图可见分段），A/B 逐字不回归。
  `_edge_voice_for` 扩到 5 个可用 zh-CN 发音人（包内 8 个实测）。
- 前端：Step3 拆两条 audio（试听样本 / 生成结果），`audioSampleUrl` 与真实产物分离
  （此前 load() 把样本塞进 audioUrl → 页面一进来就「已有音频」）；
  遮罩内 progressMode + 确定进度条 +「当前进度 N%」；成功 toast「音频生成成功」、
  失败读 jobs.error_message；防重复「音频生成中，请勿重复点击」。
- 剪辑模板：SYSTEM_TEMPLATES 增 previewUrl/extra、三套 anim 渐入弹出/强烈弹跳/居中；
  `_load_state()` 按 id 刷新内置模板（老 state.json 快照自动补齐）；
  `editor.py` 模板剪辑时模板 anim/showTitle 覆盖全局 style；4.0 契约 template_preview_url 不再空；
  新增随包 3 个按模板真实参数渲染的预览 mp4；Step4 卡改 `<video>`，删 CSS 示意条。
- 验证：三门禁 PASS（release_check HARD 0 / WARN 4）、全站 83 项 PASS 75 / FAIL 0；
  运行态 E2E 12/12（三态截图 + DB 落库 speed=1.3 / volume=+40% /
  pause_in_ms=200 / pause_between_ms=500 / stitched=true / audio_url 回写；
  三套模板预览各不同且 HTTP 200）。证据 `工程底座/验证证据_ADR0069/`。
- 备份 `工程底座/音频读稿与剪辑模板核查备份_20261130_221456/`；新入口 `index-D2N2oVJI.js`。
- ⚠️ 手动重启 8765 时漏配 main.cjs 的 env 导致 classic 503 / 83 项一度 FAIL 22，
  已按 `AIV_DATA_DIR=PKG/data`、`AIV_LEGACY_DIR=PKG/classic`、`PYTHONPATH`、
  cwd=`PKG/server` 完整复原（classic 51 路由、原库 50 项目、83 项 100%）。
  副作用：`server/data/app.db` 留下一个 stray 库（仅 3 个测试项目），**未删除、未触碰原库**，
  清理须成哥明确点头。
- 交付提示：后端 Python 改动已在当前 8765 生效，前端 chunk 已同步 server/app/web_dist/；
  窗口 Ctrl+R 或重双击 `启动系统.bat`。
"""

with README.open("ab") as f:
    f.write(readme_line.encode("utf-8"))
print("[OK] README appended", len(readme_line))

LOG.parent.mkdir(parents=True, exist_ok=True)
with LOG.open("ab") as f:
    f.write(log_lines.encode("utf-8"))
print("[OK] daily log appended", len(log_lines))
