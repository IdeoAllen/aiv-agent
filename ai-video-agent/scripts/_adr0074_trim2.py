# -*- coding: utf-8 -*-
"""Second exact trim pass to bring MEMORY.md under 3000 chars."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
p = ROOT / ".workbuddy" / "memory" / "MEMORY.md"
t = p.read_text(encoding="utf-8")


def rep(old, new):
    global t
    assert t.count(old) == 1, "count=%d for %r" % (t.count(old), old[:40])
    t = t.replace(old, new, 1)


# 品牌节压成一行指针（用户级记忆有完整版）
rep(
    "## 七、跨产品品牌\n「元乘智绘」官方页 `https://product.yczh.tech/`；「关于」页=徽标+版权行+\n"
    "`下载更多产品 ↗`→官方页；免费引流、界面极简、不出现第三方名（详见用户级记忆）。",
    "## 七、跨产品品牌\n品牌/关于页/版权/引流规范见用户级记忆，权威文件 `5.9音视频播放器/brand/`。",
)

# ADR-0073 压一行
rep(
    "- **ADR-0073** 云模型实测全通：qwen-plus 直连 10/10 + 8765 E2E 9/9，rewrite/title 落库\n"
    "  `engine_source=cloud/real=true`；edge-tts 真出 217KB wav；零改动。",
    "- **ADR-0073** 云模型实测全通：qwen-plus 直连 10/10 + 8765 E2E 9/9，rewrite/title 落库\n"
    "  `engine_source=cloud/real=true`；edge-tts 217KB wav；零改动。",
)

# 待拍板条压缩
rep(
    "- 待拍板：Key（BYOK/代付+限额防刷）、发布（手动/薄助手）。纯云 SaaS 触三红线；\n"
    "  架构 A（数字人按秒）¥17~61/条否，B ¥0.11~0.24/条可行。",
    "- 待拍板：Key（BYOK/代付+防刷）、发布（手动/薄助手）。架构 A 按秒 ¥17~61/条否，\n  B ¥0.11~0.24/条可行。",
)

# 第三节 TTS 再压
rep(
    "- TTS（ADR-0064/0069）：edge-tts 在线多音色优先、断网回落 SAPI，非克隆；语速/音量/\n"
    "  停顿/逐句真生效；试听独立 `<audio>`、结果条仅 `f.audioUrl`；剪辑/封面随包预览+模板\n"
    "  参数覆盖 style。",
    "- TTS（ADR-0064/0069）：edge-tts 在线多音色优先、断网回落 SAPI，非克隆；语速/音量/\n"
    "  停顿/逐句真生效；试听独立 `<audio>`；剪辑/封面随包预览+模板参数覆盖 style。",
)

# 第五节边界压缩
rep(
    "- 渲染仍 ffmpeg/Pillow/SAPI/edge-tts 自研栈，非 4.0 商业引擎底层。\n"
    "- 抖音风控不绕过；真发需 Playwright+扫码，dry_run 只出发布单，成功才 `published=True`。\n"
    "  火山 Key 缺（当前百炼 qwen-plus）；无 Key 如实标 `local_rule`，不造假。",
    "- 渲染仍 ffmpeg/Pillow/SAPI/edge-tts 自研栈，非 4.0 商业引擎底层。抖音风控不绕过；\n"
    "  真发需 Playwright+扫码，dry_run 只出发布单，成功才 `published=True`；无 Key 如实标\n  `local_rule`，不造假。",
)

p.write_bytes(t.encode("utf-8"))
print("MEMORY chars", len(t), "| within3000", len(t) <= 3000)
