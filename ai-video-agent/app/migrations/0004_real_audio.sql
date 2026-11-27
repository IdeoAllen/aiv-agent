-- 0004: 真实 ASR/TTS 接入五步向导（ADR-0007）
-- source_audio：用户上传的口播音频，存相对 data/uploads 的路径（如 assets/xxx.m4a）
-- srt_url    ：ASR 真实产出的字幕静态 URL
-- audio_url  ：TTS 真实产出的配音静态 URL
-- 三列均为可空，旧项目/离线示例不受影响。

ALTER TABLE projects ADD COLUMN source_audio TEXT;
ALTER TABLE projects ADD COLUMN srt_url TEXT;
ALTER TABLE projects ADD COLUMN audio_url TEXT;
