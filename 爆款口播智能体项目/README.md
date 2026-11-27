# 爆款口播智能体（自研项目）

> 建立：2026-11-26 18:25
> 定位：**我们自己的项目** —— 本地口播视频生产控制台。零第三方依赖，Python 标准库 + 单页 HTML。

## 边界（重要）

| 角色 | 是什么 | 本项目对它做什么 |
|---|---|---|
| 本项目 | `5.8\爆款口播智能体项目\` 下的 `server.py` + `index.html` | 启动、运行、可视化操作 |
| 复刻对象 | `C:\qiboshi\4.0\MetaHuman-V2\爆款口播视频智能体.exe` 商业软件 | **不启动、不激活、不修改**；仅调用它已在运行的 `127.0.0.1:35005` 本地 API 作渲染后端 |

之前 5.8 里只有：`craft-anything`（复刻引擎发布包，`projects/` 空）、素材/成片 mp4、`工程底座`（文档与脚本）。**没有可启动的自研项目**，本项目补上这个缺口。

## 启动

```bash
cd "C:\Users\43594\Desktop\5.产品\5.8爆款口播智能体\爆款口播智能体项目"
python server.py
# 浏览器打开 http://127.0.0.1:8765
```

前提：口播系统后端已在运行（`KrLongAI.exe` → 35005，TTS → 9880）。若 35005 不在线，控制台会标红，生成按钮不可用。

## 项目结构

```
爆款口播智能体项目/
├── README.md      ← 本文件
├── server.py      ← 本地服务（8765），代理 35005 + 提供成片播放
└── index.html     ← 控制台 UI（状态 / 生成 / 进度 / 成片预览）
```

## 功能

| 功能 | 实现 |
|---|---|
| 后端健康 | `GET /api/status` → 35005 `/algorithm/status/` + `/version/`，9880 端口探测 |
| 资产列表 | `GET /api/assets` → 读 `…\爆款口播视频智能体数据\` 下 tts音频 / 免训练数字人模型 / 数字人视频 |
| 一键生成 | `POST /api/render` → 35005 `/video/meta_human_video/`（`audio_file` + `type=sync` + `meta_human_name`） |
| 进度轮询 | `GET /api/progress` → 35005 `/video/meta_human_video/progress/` |
| 成片预览 | `GET /video/<文件名>` → 支持 HTTP Range，HTML5 `<video>` 可拖动进度 |

## 已验证接口参数（黑盒实测，见 `工程底座\本地API速查.md`）

```json
{
  "audio_file": "http://127.0.0.1:35005/files/tts%E9%9F%B3%E9%A2%91/<wav>",
  "type": "sync",
  "meta_human_name": "站立测试数字人.mp4"
}
```

`meta_human_name` 必须带 `.mp4`，否则后端去找训练模型 `info.json` 报错。

## 未做

- 文案 → TTS 链路：`/audio/generate/` 参数未确认（空 body 报 `int(None)`），控制台的输入框为预留位，当前从已有 wav 起步。
- 不复制、不修改商业软件任何文件；不写系统配置。
