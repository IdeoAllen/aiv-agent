"""ADR-0069: keep preview sample separate from the real generated audio URL."""
from pathlib import Path

p = Path(__file__).resolve().parents[1] / "webapp" / "src" / "stores" / "flow.ts"
b = p.read_bytes()

old1 = b"    audioBusy: false,   // ADR-0069: 4.0 generatingAudioRequest, this chapter only\n    audioAdvancedOpen: false,"
new1 = (b"    audioBusy: false,   // ADR-0069: 4.0 generatingAudioRequest, this chapter only\n"
        b"    audioSampleUrl: '',  // ADR-0069: preview sample, NOT a generated artifact\n"
        b"    audioAdvancedOpen: false,")
assert b.count(old1) == 1, "state anchor"
b = b.replace(old1, new1, 1)

old2 = '''      // 兜底只取 44.1kHz 高清音色示例：audio_outputs 里那份 22.05kHz / 310s 的
      // 开发期遗留 TTS 产物高频上限仅 11kHz，听感发闷，不能当默认试听源（ADR-0027）。
      if (!this.audioUrl) {
        const vs = this.media.of('voices');
        const hi = vs.find(v => /\\.wav$/i.test(v.url)) || vs.find(v => /\\.mp3$/i.test(v.url));
        this.audioUrl = hi?.url || '';
      }'''.encode("utf-8")
new2 = '''      // ADR-0069: the 44.1kHz sample (ADR-0027) is a PREVIEW asset, not a
      // generated artifact. 4.0 shows the audio bar only when audioAddress
      // exists, so keep audioUrl strictly for real output. Otherwise the page
      // looks "already generated" before any run and the new bar never appears.
      this.audioSampleUrl = '';
      if (!this.audioUrl) {
        const vs = this.media.of('voices');
        const hi = vs.find(v => /\\.wav$/i.test(v.url)) || vs.find(v => /\\.mp3$/i.test(v.url));
        this.audioSampleUrl = hi?.url || '';
      }'''.encode("utf-8")
assert b.count(old2) == 1, "load fallback anchor"
b = b.replace(old2, new2, 1)
p.write_bytes(b)
print("[OK] flow.ts", len(b), "bytes")
