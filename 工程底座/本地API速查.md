# 本地 API 速查（实测版）

后端基址：`http://127.0.0.1:35005/`（进程 `KrLongAI.exe`，PID 101148）
TTS 服务：`http://127.0.0.1:9880/`（`FastAPI + gradio`）
前端 API 定义位置：`resources\app.asar` → `dist\assets\index-D6FiXhm3.js`（约 902818 字符处）、`index-legacy-C1-lT7Sn.js`（约 896801 字符处）。解包副本在会话工作区 `asar_dump\`，路由清单见 `本次会话产物\asar_routes.txt`。

## 已验证

| 方法 | 路径 | 说明 / 实测返回 |
|---|---|---|
| GET | `/algorithm/status/` | `code=0`，v2 音色 open、sync 视频 open |
| GET | `/version/` | `20260629` |
| POST | `/video/meta_human_video/` | **数字人渲染主接口**，见下方参数 |
| GET | `/video/meta_human_video/progress/` | 轮询进度；18:16 实测完成返回 `data.status="done"` + `data.data=100` + `data.urlData`（成片 URL） |
| POST | `/video/meta_human_video/cancel/` | 取消渲染 |
| GET | `/files/<URL编码目录>/<URL编码文件名>` | 取数据目录下的素材（TTS wav、数字人 mp4 等） |

### POST /video/meta_human_video/ —— 唯一必填三参数

```json
{
  "audio_file": "http://127.0.0.1:35005/files/tts%E9%9F%B3%E9%A2%91/2026_11_26_13_02_47_673008.wav",
  "type": "sync",
  "meta_human_name": "站立测试数字人.mp4"
}
```

坑位（黑盒逐个试出来的）：

- `audio_file` 字段名**只能是这个**；`audio_url` / `url` / `file_url` / `video_url` / `media_url` 等均报缺参。
- `type` 必须为 `"sync"`，传 `video` / `audio` / `1` / `2` 都不通过。
- `meta_human_name` **必须带 `.mp4` 后缀**。只给「站立测试数字人」时后端会去找训练模型的 `info.json` 并报错；带后缀才走免训练数字人分支。
- 音频需能被 `/files/` 访问，即文件要在 `…\爆款口播视频智能体数据\tts音频\` 下；中文目录用 URL 编码（`tts音频` → `tts%E9%9F%B3%E9%A2%91`）。

实测任务：17:47:15 发起 → 17:48:14 `progress=100/done`；成片落在 `…\数字人视频\2026_11_26_17_47_15_651710.mp4`。

## 未验证 / 待攻

| 方法 | 路径 | 现状 |
|---|---|---|
| POST | `/audio/generate/` | 前端封装名 `Mte(e)` / `activateAudioGenerate(e)`，**参数未确认**。空 body 报 `int(None)`，说明缺某个整型字段。 |
| GET | `/audio/progress/` | 生成进度，参数未确认 |
| POST | `/audio/cancel/` | 取消 |
| POST | `/text/rewrite/`、`/text/douyin/` | 文案改写 |
| GET | `/algorithm/tts/info/` | 需带 `path`（算法路径，前端 `Ite/Y4` 自动补） |
| POST | `/video/clip_v3/…` | 剪辑模板链路 |

`/audio/generate/` 线索：

- 9880 的 `openapi.json` 只暴露 `/`（gradio 挂载，真实接口不在 openapi 里）；35005 未返回 `paths`。
- TTS 引擎是 **IndexTTS-1.5**，其推理样例 `src-tts\examples\cases.jsonl` 字段为 `prompt_audio` / `text` / `emo_mode`。
- `src-tts\app.py` 只做启动：`start_service()`（fastapi）、`gradio_thread`、`start_workers(1)`；真实路由在编译模块 `kelong_tts2.cp310-win_amd64.pyd` 内，无源码。
- 建议下一步：黑盒试 `{text, voice_id/voice_name, speed, emo_mode, type}` 组合，或直接在 UI 点一次「生成音频」并抓 35005 请求体。

## 前端请求封装备忘

```
Mte(e)  -> POST /audio/generate/
Ute(e)  -> POST /video/meta_human_video/
Kte(e)  -> GET  /video/meta_human_video/progress/
Fte()   -> GET  /algorithm/status/
$te()   -> GET  /algorithm/tts/info/  (自动补 path)
```
