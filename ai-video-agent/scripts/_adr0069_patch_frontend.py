"""ADR-0069 frontend byte-level patches (avoid CJK corruption from Edit)."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "webapp" / "src"


def patch(rel, pairs):
    p = ROOT / rel
    b = p.read_bytes()
    for old, new in pairs:
        o = old.encode("utf-8")
        n = new.encode("utf-8")
        if b.count(o) != 1:
            raise SystemExit(f"[FAIL] {rel}: anchor count={b.count(o)} :: {old[:70]!r}")
        b = b.replace(o, n, 1)
    p.write_bytes(b)
    print("[OK]", rel, len(b), "bytes")


patch("stores/flow.ts", [
    (
        "    audioUrl: '', subtitleText: '', subtitleOriginal: '', subtitleOn: true,\n    audioAdvancedOpen: false,",
        "    audioUrl: '', subtitleText: '', subtitleOriginal: '', subtitleOn: true,\n"
        "    audioBusy: false,   // ADR-0069: 4.0 generatingAudioRequest, this chapter only\n"
        "    audioAdvancedOpen: false,",
    ),
    (
        "            if (cur !== lastPct) {\n              L.setLoadingMessage(`${baseMsg} · ${cur}%`);\n              lastPct = cur;\n            }",
        "            if (cur !== lastPct) {\n"
        "              L.setLoadingMessage(`${baseMsg} · ${cur}%`);\n"
        "              L.setPercent(cur);   // 4.0 generation-progress-dialog: real percent\n"
        "              lastPct = cur;\n            }",
    ),
    (
'''    async genVideo(stage = 'tts') {
      // ADR-0015 补充：Step3「声音参数」的情感/停顿/生成方式此前只写
      // localStorage，后端零接收，属于控件空转。随 meta 提交，scheduler
      // 的 tts/avatar 按此透传给兼容引擎；兼容引擎离线时这些参数不生效（SAPI 无情感），
      // 但会写进 payload 如实标注，不伪装成已生效。
      const meta = { ...this.metaObj(), audio: { ...this.audio } };
      await this.save({ voice_id: this.voiceId, avatar_id: this.avatarId,
                        rewritten_text: this.rewritten,
                        meta: JSON.stringify(meta) });
      await this.runOne(stage);
    },''',
'''    async genVideo(stage = 'tts') {
      // 4.0 audio-M5JlDauT.js: generatingAudioRequest guards duplicate clicks,
      // open()/close() bracket the request, and success/failure both give feedback.
      if (this.busy) { this.say('音频生成中，请勿重复点击'); return; }
      if (stage === 'tts') this.audioBusy = true;
      const before = this.audioUrl;
      try {
        // ADR-0015: Step3 voice params travel with meta so scheduler passes them
        // through to the engine; off-line-only dimensions are reported honestly.
        const meta = { ...this.metaObj(), audio: { ...this.audio } };
        await this.save({ voice_id: this.voiceId, avatar_id: this.avatarId,
                          rewritten_text: this.rewritten,
                          meta: JSON.stringify(meta) });
        await this.runOne(stage);
        if (stage === 'tts') {
          // 4.0 done branch: the audio bar appears only when audioAddress exists.
          if (this.audioUrl && this.audioUrl !== before) this.say('音频生成成功');
          else {
            // 4.0 getGenerationTaskErrorMessage: read the backend's real reason.
            const msg = await this.latestJobError('tts');
            this.say(msg || '音频生成失败', 'error');
          }
        }
      } finally {
        if (stage === 'tts') this.audioBusy = false;
      }
    },
    /** 4.0 getGenerationTaskErrorMessage(e,t): never hardcode a guessed cause. */
    async latestJobError(stage: string): Promise<string> {
      try {
        const r = await get<any>(`/api/jobs?project_id=${encodeURIComponent(this.pid)}&limit=20`);
        const j = (r.items || []).find((x: any) => x.stage === stage && x.state === 'failed');
        if (!j) return '';
        let detail = '';
        try {
          const d = typeof j.result_json === 'string'
            ? JSON.parse(j.result_json || '{}') : (j.result_json || {});
          detail = String(d?.payload?.error || d?.message || '');
        } catch { /* fall through to error_message */ }
        return String(j.error_message || detail || '').trim();
      } catch { return ''; }
    },'''),
])


patch("stores/loading.ts", [
    (
        "    isShow: false,\n    message: '加载中...',\n    closable: true,\n    cancelling: false,",
        "    isShow: false,\n    message: '加载中...',\n    percent: 0,   // ADR-0069: real percent from jobs, 0 = indeterminate\n    closable: true,\n    cancelling: false,",
    ),
    (
        "      this.cancelling = false;\n      this.message = opt.message ?? '加载中...';",
        "      this.cancelling = false;\n      this.percent = 0;\n      this.message = opt.message ?? '加载中...';",
    ),
    (
        "      this.cancelling = false;\n      this.closable = true;\n      this.isShow = false;",
        "      this.cancelling = false;\n      this.closable = true;\n      this.percent = 0;\n      this.isShow = false;",
    ),
    (
        "    /** 4.0 setLoadingMessage()：长任务按阶段更新文案。 */\n    setLoadingMessage(m?: string) { this.message = m ?? '加载中...'; },",
        "    /** 4.0 setLoadingMessage()：长任务按阶段更新文案。 */\n"
        "    setLoadingMessage(m?: string) { this.message = m ?? '加载中...'; },\n"
        "    /** ADR-0069 / 4.0 generation-progress-dialog：真实 percent 驱动确定进度条。 */\n"
        "    setPercent(v?: number) {\n"
        "      const n = Number(v);\n"
        "      this.percent = Number.isFinite(n) ? Math.min(100, Math.max(0, Math.round(n))) : 0;\n"
        "    },",
    ),
])


patch("components/LoadingMask.vue", [
    (
        "        <div class=\"lm-bar\"><i /></div>",
        "        <div class=\"lm-bar\" :class=\"{ det: L.percent > 0 }\" role=\"progressbar\"\n"
        "             :aria-valuenow=\"L.percent\" aria-valuemin=\"0\" aria-valuemax=\"100\">\n"
        "          <i v-if=\"L.percent > 0\" :style=\"{ width: L.percent + '%' }\" />\n"
        "          <i v-else />\n"
        "        </div>\n"
        "        <div v-if=\"L.percent > 0\" class=\"lm-pct\">当前进度 {{ L.percent }}%</div>",
    ),
    (
        "/* 明确诉求：不确定进度条（长任务无真实阶段值，按 4.0 口径不伪造百分比） */",
        "/* ADR-0069: indeterminate until the backend reports a real percent,\n"
        "   then switch to 4.0 generation-progress-dialog style determinate bar. */",
    ),
    (
        "@keyframes lm-slide{from{transform:translateX(-100%)}to{transform:translateX(330%)}}",
        "@keyframes lm-slide{from{transform:translateX(-100%)}to{transform:translateX(330%)}}\n"
        ".lm-bar.det i{animation:none;width:0;transition:width .25s linear}\n"
        ".lm-pct{margin-top:12px;color:var(--ink3);font-size:12px;font-family:var(--num)}",
    ),
])


patch("steps/Step4Clip.vue", [
    (
'''        <div class="u-sec">剪辑模板 <span class="mini">{{ templates.length }} 套 · 示意缩略，参数见下方说明</span></div>''',
'''        <div class="u-sec">剪辑模板 <span class="mini">{{ templates.length }} 套 · 预览样片</span></div>'''),
    (
'''            <div class="tpl-shot">
              <span v-if="tplFlags(t).title" class="tpl-title-bar" />
              <span v-if="tplFlags(t).sub" class="tpl-sub-bar" />
              <span v-if="tplFlags(t).pip" class="tpl-pip" />
              <span v-if="tplFlags(t).bgm" class="tpl-bgm">♪</span>
              <span class="tpl-face">口播画面</span>
            </div>''',
'''            <div class="tpl-shot">
              <!-- 4.0 videoClip-Bddc6j5x.js: template tile shows the real
                   preview video from template_preview_url; no preview -> text. -->
              <video v-if="t.previewUrl" :src="t.previewUrl"
                     class="clip-template-video-player" controls muted
                     preload="metadata" playsinline></video>
              <div v-else class="u-empty" style="min-height:0;height:100%;border:0">暂无预览</div>
            </div>'''),
    (
'''/* 4.0 每页 3 套模板 + 预览：零配置包无模板预览视频资产，
   用参数化 CSS 示意缩略如实表达「这个模板含什么」，不伪造产物图。 */''',
'''/* ADR-0069: 4.0 template tiles render the real preview video.
   Zero-config bundle ships parameter-accurate rendered preview clips. */'''),
    (
'''.tpl-face{font-size:11px;color:var(--ink3);letter-spacing:.08em}
.tpl-title-bar{position:absolute;top:12%;left:18%;width:64%;height:9%;background:var(--ink3);opacity:.55;border-radius:1px}
.tpl-sub-bar{position:absolute;bottom:12%;left:12%;width:76%;height:8%;background:var(--ink3);opacity:.38;border-radius:1px}
.tpl-pip{position:absolute;right:7%;bottom:20%;width:22%;height:26%;border:1px solid var(--seal);background:var(--seal-soft);border-radius:1px}
.tpl-bgm{position:absolute;right:7%;top:7%;font-size:13px;color:var(--seal)}''',
'''.tpl-shot video{width:100%;height:100%;object-fit:cover;display:block;border:0}'''),
])

print("ALL FRONTEND PATCHES OK")
