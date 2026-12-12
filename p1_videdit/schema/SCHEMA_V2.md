# videdit-task-pack/2 — 任务包契约（操作面板输出格式）

档位 A 视频剪辑任务包的第二版。**由操作面板 `video_task_panel.html` 生成**，用于解决 v1 成片的三个短板：素材使用率低、画面无序、与配音关联度低。

相对 v1 的核心升级：

| 维度 | v1 | v2 |
|---|---|---|
| 配音对齐 | 按字数匀速分配段落 | **faster-whisper 字级时间戳**，切点落在真实语义节点 |
| 素材匹配 | CLIP 零样本打分 + 人工主题映射 | **语义检索 + LLM rerank + 置信度**，逐句匹配镜头 |
| 素材使用 | 洗牌复用，容易认出重复 | **覆盖率/复用上限/多样性约束**，强制用满素材 |
| 画面层 | 只有画面 + 配音 | 字幕 / 标题 / 关键词屏显 / 细节特写 / BGM 闪避 |
| 质量关卡 | 自动出片 | **EDL 抽帧复核关卡**（"宁缺勿错"） |

## 顶层字段

| 字段 | 类型 | 说明 |
|---|---|---|
| `schema` | string | 固定 `videdit-task-pack/2` |
| `meta` | object | 标题、备注、创建时间 |
| `output` | object | 画幅、分辨率、fps、时长策略 |
| `narration` | object | 配音来源 + ASR 对齐配置 |
| `materials` | object | 视频/图片/音频素材清单 |
| `vision` | object | 素材理解（模型、词表、人脸过滤、检索模式） |
| `editing` | object | 编排策略、镜头时长、覆盖率、多样性 |
| `overlays` | object | 字幕 / 标题 / 关键词 / 细节特写 / 水印 |
| `audio` | object | BGM、闪避、配音增益 |
| `review` | object | 审片关卡设置 |
| `instructions` | array | 执行指令（面板自动生成） |

---

## 关键字段语义

### output（画幅与规格）

`aspectRatio` 可选值（这就是"还能生成哪些屏幕尺寸"的答案）：

| 值 | 分辨率 | 场景 | 对竖屏素材的处理 |
|---|---|---|---|
| `9:16` | 1080×1920 | 抖音/视频号/Reels/Shorts | 原生，无裁切（当前默认） |
| `16:9` | 1920×1080 | B站/YouTube/横屏 | 左右模糊填充或裁切上下 |
| `1:1` | 1080×1080 | 朋友圈/feed | 居中裁切 |
| `4:5` | 1080×1350 | 小红书/Instagram | 轻微裁切上下 |
| `3:4` | 1080×1440 | 小红书竖版 | 轻微裁切 |
| `2.39:1` | 2048×858 | 电影宽银幕 | 上下大量裁切或留黑边 |
| `custom` | 自定义 | — | 按 `framePolicy` 处理 |

`framePolicy`：`pad`（模糊填充，保留全画面）｜`crop`（裁切填满）｜`scale`（拉伸，不推荐）。

`durationPolicy`：`follow_narration`（成片时长 = 配音时长，当前默认）｜`fixed`（固定秒数，超出循环/截断）。

### narration（配音 + 字级对齐）

```json
"narration": {
  "source": "/path/to/voice.wav",
  "sourceType": "local" | "url",
  "durationSec": 965.67,
  "script": "/path/to/script.txt",
  "asr": {
    "enabled": true,
    "model": "faster-whisper-small",
    "wordLevel": true,
    "language": "zh",
    "alignMode": "word" | "sentence" | "paragraph"
  }
}
```

**这是解决"关联度低"的第一杠杆**。`alignMode: "word"` 用字级时间戳把配音切成语义节点，每个节点对应一个镜头，切点落在真实停顿/语义边界，而不是匀速按字数分配。

- `word`：最精细，切点精确到词（推荐）
- `sentence`：按句子边界，镜头更稳定
- `paragraph`：v1 的老办法，仅作兼容

### materials（素材清单）

```json
"materials": {
  "videos": [
    {"source": "https://.../IMG_8723.MOV?download=1", "sourceType": "url", "note": "整车展示", "priority": 1}
  ],
  "images": [
    {"source": "https://.../detail.jpg", "sourceType": "url", "defaultDurationSec": 3}
  ]
}
```

`source` 支持三类：`url`（SharePoint/Drive 直链）、`local`（本机路径）、`sharepointFolder`（文件夹链接，自动列文件）。

**极简面板（当前主入口）**：只需给出一个 `materials.sourceFolder`（本地目录绝对路径，或 SharePoint / Drive 链接）并置 `autoDiscover: true`，执行端自行扫描该目录、按扩展名识别视频（`mp4/mov/m4v/webm/avi/mkv`）、图片（`jpg/png/webp/heic`）、配音（`wav/mp3/m4a/flac`）与文稿（`rtf/txt/md/srt/vtt/json`），生成内容标签词表、标题与关键词。用户不必逐项登记素材。若面板同时拖入文件，`detected` 字段记录已识别清单供核对；`videos`/`images` 仍按原契约填写，便于执行端直接使用。

### vision（素材理解 + 人脸过滤）

```json
"vision": {
  "model": "openai/clip-vit-base-patch32",
  "matchMode": "semantic_search" | "zero_shot",
  "labels": ["后拨特写", "飞轮齿片", "链条", "手握零件", "整车", "工具操作"],
  "faceFilter": {"enabled": true, "strict": true, "minFaceScore": 0.30},
  "framesPerShot": 1,
  "topK": 3
}
```

- `matchMode: "semantic_search"`：逐句把配音语义与镜头标签做向量检索 + rerank（需 LLM），比 v1 的零样本打分关联更强。
- `faceFilter.strict: true`：宁可少用镜头，也不冒人脸风险（承接上次硬约束）。

### editing（编排策略 —— 解决"画面无序 + 素材用得少"）

```json
"editing": {
  "strategy": "semantic_align" | "ambient" | "hybrid",
  "shotMinSec": 3,
  "shotMaxSec": 7,
  "coverageTarget": 0.85,
  "maxReusePerClip": 3,
  "diversity": {"noAdjacentRepeat": true, "shuffleSeed": 42, "avoidSameLabelRun": 3},
  "transition": {"betweenSentences": "fade", "withinSentence": "cut"}
}
```

- `strategy`：`semantic_align`（配音有明确叙事，逐句匹配，本次 M6100 属此类）｜`ambient`（素材只做背景，氛围铺底）｜`hybrid`（关键句语义对齐，其余铺底）。
- **`coverageTarget: 0.85`**：要求成片至少用到 85% 的候选镜头，直接解决"素材用得少"。渲染前校验，不达标告警。
- **`maxReusePerClip: 3`**：单个镜头最多复用 3 次，防止反复出现同一画面。
- `diversity`：相邻不重复 + 同标签连续不超过 N 个，解决"画面无序/扎堆"。

### overlays（画面层）

```json
"overlays": {
  "subtitles": {"enabled": true, "source": "asr", "style": "bottom_bold", "maxCharsPerLine": 16},
  "titles": {"enabled": true, "items": [{"text": "320块的M6100值不值", "atSec": 0, "durationSec": 3}]},
  "keywords": {"enabled": true, "items": [{"text": "Deore M6100", "trigger": "script", "durationSec": 2.5}]},
  "detailInserts": {"enabled": true, "items": [{"source": "detail.jpg", "atSec": 120, "durationSec": 2, "effect": "zoom_in"}]},
  "watermark": {"enabled": false, "text": ""}
}
```

- `subtitles`：字幕，`source: asr` 从配音识别，`source: script` 从文稿；`style` 可选 `bottom_bold`/`karaoke`/`box`。
- `keywords`：**关键字词屏幕显示**，`trigger: script` 表示文稿出现该词时自动在屏幕打出，`trigger: time` 表示按时间点。
- `detailInserts`：**细节图片特写**，在指定时间点插入图片并做推近效果。

### audio（BGM 与闪避）

```json
"audio": {
  "bgm": {
    "enabled": true,
    "mode": "generate | file | url",
    "source": null,
    "style": "strings",
    "generate": {
      "engine": "easy-video-maker",
      "style": "strings",
      "script": "~/easy-video-maker/video-toolkit/scripts/bgm/gen_bgm_strings.py",
      "cwd": "~/easy-video-maker/video-toolkit",
      "output": "~/easy-video-maker/video-toolkit/public/audio/bgm-strings.wav",
      "command": "cd .../video-toolkit && python3 scripts/bgm/gen_bgm_strings.py",
      "bpm": 126,
      "loopSec": 96,
      "original": true,
      "copyright": "原创合成，无外部音源"
    },
    "volume": 0.18,
    "loop": true,
    "ducking": {"enabled": true, "reduceDb": -12}
  },
  "narrationGainDb": 0
}
```

**当前默认 `mode: "content_adaptive"`**：不预先指定曲风。执行端先读文稿与配音，判断主题、情绪、节奏与信息密度，再在 **easy-video-maker** 原创合成逻辑（7 种脚本：`march`/`strings`/`catchy`/`fusion`/`rock`/`rock2`/`choral`）中选择或组合曲风、BPM、编制与强弱，用纯 Python 标准库合成 96 秒 WAV 并循环覆盖成片，人声处闪避 -12dB。禁止外部版权音源。面板只需一个「智能 BGM」开关，不暴露曲风选择。注意 `rock/rock2/choral` 的输出路径相对当前目录，执行前须 `cd` 到 `video-toolkit`。

`mode: "generate"`（旧版高级面板保留）为指定曲风的直接生成，字段同上；`file` / `url` 为外部音频。

`ducking`：配音出现时自动压低 BGM（闪避），保证人声清晰——这是专业成片的标配，v1 没有。

### review（审片关卡）

```json
"review": {
  "checkpoint": true,
  "mode": "contact_sheet",
  "samplePoints": 8
}
```

`checkpoint: true` 时，渲染全片前先出 N 点抽帧核对图 + EDL 摘要，人工确认后再全片渲染——"宁缺勿错"，避免白跑。

## 数据通路（沿用已验证能力）

- 素材：SharePoint 服务器相对路径 + `?download=1`，需浏览器 UA + 分享页 cookie（M6100 已实测 683MB/18.5s）；Google Drive 走 gdown。
- AI 层：Kaggle CPU Notebook 做 CLIP 打标 + 可选 faster-whisper 字级对齐（零 GPU 配额）。
- 渲染：本地 ffmpeg（Apple M2 实测 16:05 成片 5m23s，硬件编码更省资源）。
- 清理：素材只暂存 scratchpad，用完即清；成片交付后按用户层规则出清理建议。

## 操作面板

`video_task_panel.html` 当前是**极简版**单文件网页，双击即可打开，只有 3 个区：

1. **素材文件夹**：拖入整个文件夹，或粘贴本地路径 / SharePoint / Drive 链接。拖入时显示「视频 N · 图片 N · 配音 N · 文稿 N」识别统计。
2. **成片画幅**：9:16 / 16:9 / 1:1 / 4:5 / 3:4 点选。
3. **偏好**：字幕、不出现人脸、智能 BGM、审片关卡四个开关 + 特殊要求一句。开关整行可点，已修复旧版点击无效的问题。

**不做生成拦截**：拖入文件夹后已识别的素材一律直接生成任务包。浏览器通常不暴露绝对路径，此时 `materials.absolutePathResolved: false`，面板把识别到的文件以 `detectedFiles[{name,relativePath,absolutePath,type}]` 全量写入包内，`source` 用相对路径占位，文件夹输入框自动填根目录名。执行端在 WorkBuddy 对话中向用户确认绝对路径（或自行定位）后修正再执行。

旧版全字段面板备份为 `video_task_panel_advanced_backup.html`，仅在需要逐项手工配置时使用；其 9 类详细校验规则仍适用于手工包。

## 边界

- 字级对齐需 faster-whisper 权重（首次约 75MB–500MB，视模型大小），Kaggle 端零 GPU 即可跑。
- 语义检索 + rerank 需 LLM API（可用本地或 OpenAI 兼容端点），面板里可关闭退化为零样本匹配。
- 人脸过滤是启发式（CLIP 打分 + 边缘肉色），不保证 100%，硬约束场景仍需抽帧复核。
