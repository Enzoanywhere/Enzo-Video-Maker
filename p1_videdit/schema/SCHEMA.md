# videdit-task-pack/1 — 任务包契约

档位 A（自建轻量、全程可控）的视频剪辑任务包格式。参照已验证的 `voicestudio-task-pack/1` 范式：本地生成 JSON → 构建器注入自包含 Kaggle Notebook → 推送 T4/CPU 执行 → 成品落 `/kaggle/working` → 下载。

## 为什么是三段式

AI 识别素材内容这一需求决定了**不能做成单个 Notebook**。CLIP 打标结果必须先回流本地，本地 LLM 才能结合配音文稿生成 EDL，人工审片后才是确定性的渲染任务。因此拆成三段：

```
Stage 1 (Kaggle CPU)   Stage 2 (本地)              Stage 3 (Kaggle)
素材 zip ──gdown──>    读 labels.json + 文稿        EDL ──gdown──>
CLIP zero-shot 打标    LLM 提案 EDL.shots           ffmpeg 裁剪/转场/混音
     ↓                  人工审片修正                      ↓
labels.json ──下载──>  回填 edl.shots ──构建──>        final.mp4
```

- **Stage 1 用 CPU，零 GPU 配额**：CLIP base 对少量帧推理在 CPU 上可完成；省下的 T4 配额留给渲染（若未来加 VLM 画质门禁再开 GPU）。
- **Stage 2 是人机协同关卡**：LLM 提案 + 人工确认，同时解决质量、失败率、可追溯性。
- **Stage 3 是确定性渲染**：无 AI 随机性，纯 ffmpeg，可复现。

## 顶层字段

| 字段 | 类型 | 说明 |
|---|---|---|
| `schema` | string | 固定 `videdit-task-pack/1` |
| `meta` | object | 标题、备注、创建时间 |
| `engine` | object | accelerator、许可声明 |
| `material` | object | 素材 zip 的 Drive fileId、zipName、expectedEntries、代理分辨率 |
| `narration` | object | 配音 WAV（Drive id 或内嵌 base64）、时长 |
| `vision` | object | CLIP 模型、候选标签词表、抽帧数、topK、阈值、device |
| `edl` | object | fps、分辨率、目标时长上限、shots 时间轴 |
| `stages` | object | runLabel / runRender 开关 |
| `instructions` | array | 三段执行指令 |

## 关键字段语义

### vision（素材理解层，一等公民）
- `model`：默认 `openai/clip-vit-base-patch32`（约 600MB，MIT）。
- `labels`：**候选语义标签词表**——这是你"AI 识别素材内容"的核心。标签要结合 Pocket 素材实际内容来写，越贴近越准。示例词表覆盖人物、城市、山景、食物、水上运动、夜景、手部特写、人群。
- `framesPerClip`：每片段抽帧数。1 帧够用且快；运动镜头可提到 3。
- `topK` / `minScore`：输出的标签数量与置信度门槛。
- `device`：`auto` 时 Kaggle 上有 T4 就用 cuda，否则 cpu。

### edl.shots（时间轴）
每个 shot：
- `clip` / `clipIn` / `clipOut`：素材文件名与片段内进出时间。
- `narrationIn` / `narrationOut`：该镜头在成片时间轴上的位置，与配音对齐。
- `label`：CLIP 建议、人工确认的语义标签（可追溯为什么选这个片段）。
- `transition`：`cut` 或 `fade`。

`targetMaxSec` 硬约束 600s（10 分钟），构建器会在渲染前校验 EDL 总时长不超限。

### material / narration 的数据通路
- 素材 zip 走 **gdown → `/kaggle/temp`**（scratchpad，不计入 `/kaggle/working` 的 20GB 上限）——P0 已实测 1.22GB / 13.9s / ~104MB/s。
- 配音 WAV 短音频可内嵌 base64，长音频走 Drive id。
- 两个 Notebook 末尾都 `shutil.rmtree(TEMP)`，保持版本快照干净——规避 `kaggle_inventory.md` 记录的 12GB 缓存自动保存坑。

## 构建器用法

```bash
# Stage 1：生成打标 Notebook（CPU 零配额，素材无 Drive id 时自动合成带标签测试片段）
python build_videdit_notebook.py --pack schema/videdit-task-pack.example.json \
    --stage label --out label_run.ipynb

# Stage 3：生成渲染 Notebook（需真实 Drive id + EDL.shots 非空）
python build_videdit_notebook.py --pack pack.json --stage render --out render_run.ipynb
```

推送与监控复用 `p0_fixture/push_p0.py`（CPU 模式）和 `VoiceStudio/tools/watch_run.py`。

## 与 VoiceStudio 的复用关系

| 环节 | 复用度 | 说明 |
|---|---|---|
| 本地任务包 JSON → 构建器注入 | 100% | 同一范式 |
| push / watch 三件套 | 100% | 直接复用 |
| scratchpad 通路 + 清理 | 100% | P0 已验证 |
| CLIP 打标单元 | 新增 | 本项目核心 |
| EDL 渲染单元 | 新增 | ffmpeg 确定性管线 |
| 配音生成 | 复用成品 | VoiceStudio 产出的 WAV 直接作为 narration 输入 |

## 边界

- 权重许可：CLIP (openai) MIT；素材与配音须为已授权用途。
- 素材理解精度上限由 CLIP base 决定；若需更强语义，换大 CLIP 或接 VLM（会吃掉 GPU 配额）。
- Kaggle 每周 GPU 配额、单次运行超时、Dataset 挂载由平台决定；本档位 A 主用 CPU，配额压力小。
