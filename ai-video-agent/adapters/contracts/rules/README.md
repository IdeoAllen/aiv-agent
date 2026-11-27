# 4.0 规则资产清单与可用性评价（ADR-0014）

来源目录（只读反编译，不修改 4.0 安装）：
`上游参考实现模板目录（已本地化）/`
已把 26 个明文 json 全量落盘到本目录 `m40_templates/`（69 KB）。

## 逐类评价

| 资产 | 数量 | 内容 | 有用？ | 本轮处理 |
|---|---|---|---|---|
| `info.json` | 1 | 9 个模板索引：名称（轻奢安哥拉红 / 商业爆款预设 / 跳动清新绿 / 爆款简约 / 商业大气 / 硬朗品宣 / 爆款风格 / 长期主义 / 真相揭秘）、路径、预览、type=video/image | ✅ 模板名与分类可直接用 | 落盘；未接 UI（避免加没用的选择项） |
| `templateN/subtitle.json` | 5 | ASS 字幕样式：`FontUrl / FontSize / FontColor / Alignment / BackColour / BorderStyle / Shadow / SubtitleEffects` | ✅ **可无损迁移** | 落盘 + `m40_style.py` 映射，editor 可选启用 |
| `templateN/covertitle.json` | 5 | 封面标题时间轴：`TimelineIn/Out / FontSize / FontColor / LineSpacing / Spacing / SubtitleEffects` | ⚠️ 结构可参考 | 落盘；不接（Pillow 渲染器字段不同） |
| `templateN/templateN{Subtitle,Covertitle}.json` | 10 | 同款模板的 camelCase 变体 | ⚠️ 与上两类重复 | 落盘备查，不接 |
| `screenTemplateN/screenTemplate.json` | 5 | 封面图层：`canvas 1080x1440`、`layers`（mask/title）、`advanced_layout_patterns` | ⚠️ 强依赖 4.0 自有渲染器 | 落盘；不接 |
| `template-packs/cn`、`kr` | 2 包 × 13 条 | 加密样式包（`templates.pack` + `.sig` + `manifest_public_keys.json`，`encryption_key_id=app3-template-cn-v1`） | ❌ **不复用** | 不落盘、不解密 |

## 三个不接的理由（不粉饰）

1. **字体不在包里**：4.0 的 `FontUrl` 是 `http://127.0.0.1:35005/files/fonts/xxx.ttf`，
   指向它自己的本地文件服务；本产品不随包分发这些字体（且商用授权未核），
   libass 找不到时只会回退系统字体，效果与 4.0 不一致。
2. **坐标系不同**：4.0 用 0~1 相对 `Y` + `TextWidth` + `advanced_layout_patterns`
   由自研渲染器解释；ASS 只有 `MarginV/Alignment`，封面用 Pillow 绝对像素。
   硬映射会变形，属于「看起来复用、实际效果更差」。
3. **加密包有签名校验**：`templates.manifest.json` 每条带 `ciphertext_sha256`、
   `nonce_b64url`，`templates.manifest.sig` 用公钥验签。技术上是厂商受控资产，
   照搬既跑不通也有授权风险；且其内容与上面 26 个明文 json 同类。

## 已接实的部分

`m40_style.py` 只映射**可无损迁移**的字段：字体名 / 字号 / 颜色（`#RRGGBB` →
ASS `&H00BBGGRR`）/ 描边 / 阴影 / 对齐（`TopCenter` → ASS `8`）。
`compliance.py` 是 4.0「AI 法务审核」的本地规则级等价（4.0 词库在云端，
安装包内无词库文件）。

**默认不启用**，显式指定才生效：

```jsonc
// PATCH /api/projects/{pid} 的 meta 字段（JSON 字符串）
{
  "clip": {
    "subtitleTemplate": "template3/subtitle.json"   // 相对 m40_templates/
  }
}
```

路径做白名单校验（不能越出 `m40_templates/`）。启用后 editor 产物 payload 会带
`subtitle_template: "compat/template3/subtitle.json"`，可审计「这次用的是哪套样式」。
不指定时 `_srt_to_ass` 仍用原有 `Microsoft YaHei / 64 / 白字黑描边`，E2E 行为不变。
