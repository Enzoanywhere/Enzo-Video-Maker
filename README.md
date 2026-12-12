# Enzo Video Maker

一套「本地任务包 → Kaggle 云端只做 AI 推理 → 本地确定性渲染」的视频剪辑自动化工程。

它不追求一键成片，而是采用 **AI 提案 + 人工审片 + 确定性渲染**：Kaggle 只承担本机缺失的模型能力（CLIP 素材理解、可选的 faster-whisper 字级对齐），EDL 编排与 ffmpeg 渲染全部留在本地。已在真实素材上完成端到端验证：16 分钟竖屏成片本地渲染约 2 分 38 秒，云端 AI 打标零 GPU 配额消耗。

> 本仓库为脱敏后的工程副本。所有本机路径、企业网盘租户、分享令牌、Kaggle 账号均已替换为占位符。

---

## 一、已验证的端到端流程

```
[本地] 素材文件夹 ──┐
[本地] 配音 WAV ────┼──> 任务包 JSON（videdit-task-pack/2）
[本地] 文稿 ────────┘            │
                                  ▼
                     [Kaggle CPU] 下载素材 → 抽帧 → CLIP 打标
                                  │  只回传小标签 JSON（~33 KB）
                                  ▼
                     [本地] 标签 + 配音 → EDL 时间轴提案
                                  ▼
                     [本地] 抽帧核对图 + EDL 摘要 → 人工审片
                                  ▼
                     [本地] ffmpeg 按 EDL 逐段编码 → 拼接 → 混音 → 成片
```

### 阶段状态

| 阶段 | 内容 | 状态 |
|---|---|---|
| P0 | 素材通路：下载 → scratchpad → 清理 | ✅ 全 PASS，零 GPU 配额 |
| P1 | 任务包 schema + 构建器 + Notebook 推送 | ✅ 完成 |
| P2 | 素材理解：CLIP 抽帧打标、人脸风险过滤 | ✅ 真实素材 10/11 帧命中 |
| P3 | 镜头构造：场景检测 + 节奏兜底切镜 + EDL 编排 | ✅ 单素材切出 83 镜头 |
| P4 | 渲染：竖屏 1080×1920、逐段 ffmpeg、混音、定格补齐 | ✅ 两轮真实成片验证 |
| P5 | 批量合并、缓存复用、错峰提交 | 设计中 |

### 关键实测数据

- **素材下载**：Kaggle 上 1.22 GB 测试文件 13.9 秒完成（约 104 MB/s）；SharePoint 直链 375.9 MB 约 15.8 秒（约 24 MB/s）。
- **scratchpad 隔离**：素材解压到 `/kaggle/temp`，`/kaggle/working` 从 10,181 字节仅增至 28,914 字节；清理后 TEMP=0，working 无 >1MB 残留。
- **素材理解**：真实场景 11 帧中 10 帧 top1/top2 命中，平均 top1 置信度约 0.59；83 镜头打标结果仅 33 KB。
- **人脸过滤**：CLIP 人脸标签阈值 + 边缘肉色比例启发式，136 → 125 个安全镜头。
- **渲染性能**（30 秒 1080×1920 片段）：libx264 ultrafast 3.2 s / 289 MB；h264_videotoolbox 4.6 s / 206 MB（发热最低）。16 分 54 秒成片本地约 2 分 38 秒完成。

---

## 二、资源分工原则

| 维度 | 本地 | Kaggle |
|---|---|---|
| 能力 | ffmpeg、文本处理、JSON 编排、确定性渲染 | CLIP / faster-whisper 等本机未装的模型推理 |
| 数据 | 大素材与成片（GB 级），避免来回搬运 | 只回传浓缩结果（标签 JSON，KB 级） |
| 交互 | 人工审片与反复迭代 | 一次性批处理，跑完即取 |
| 成本 | 免费、即时、无需排队 | 免费但需排队，GPU 有周配额 |

**结论**：Kaggle 只出「智能」，本地做完「苦力」。只有本机算力确实不足（30–60 分钟长片、多路 4K 并行）时才考虑把渲染也搬到云端。

### Kaggle 占用口径

- 私有 Dataset：工具链缓存可长期放；一次性素材只在 scratchpad `/kaggle/temp` 暂存，用完删除。
- `/kaggle/working`：20 GB 自动保存上限；本工程实测输出小于 40 KB。
- GPU 周配额 30 h：CLIP/whisper 在 CPU 上即可跑，实际 GPU 消耗为 0。
- 会话 12 h；排队（约 20 分钟）才是体验瓶颈，而非跑批时长。

### 模型权重

| 组件 | 权重 | 显存 | 说明 |
|---|---|---|---|
| 素材理解 | openai/clip-vit-base-patch32 | <1 GB | 抽帧打标，CPU 可跑 |
| 字级对齐 | faster-whisper-small | 2–4 GB | 可选，Kaggle T4 可跑 |
| 编排 / 分镜 | 不放在 Kaggle | 0 | 本地 LLM/规则生成 EDL |
| 配音 | 不放在 Kaggle | 0 | 复用已有 WAV |

未采用需要约 24 GB 显存的 9B 编排模型，免费 T4（16 GB）装不下。

---

## 三、仓库结构

```
docs/                     可行性分析、引擎选型、P0/P1 验证、资源审计、交付说明
p0_fixture/               P0 通路构建器、推送脚本、已验证 Notebook
p1_videdit/               镜头构造、打标/EDL/渲染脚本
  schema/                 videdit-task-pack/1、/2 契约与示例
  examples/               脱敏后的 EDL / 标签样例
tools/                    极简任务包面板与高级面板（单文件 HTML）
```

### 常用入口

- `tools/video_task_panel.html`：极简面板。把素材文件夹拖进去或粘贴路径，选画幅与偏好，生成 `videdit-task-pack/2` JSON。面板不做生成拦截，识别到的文件以相对路径写入任务包，绝对路径在任务对话中补充。
- `p0_fixture/build_p0_notebook.py --drive-id <DRIVE_FILE_ID>`：用真实 Drive 素材替换合成 zip 跑 P0 通路。
- `p1_videdit/build_videdit_notebook.py --stage label|render`：构建打标或渲染 Notebook。
- `p1_videdit/shot_builder.py`：场景检测 + 节奏兜底切镜 + EDL 生成。
- `p1_videdit/render_final.py`：本地 ffmpeg 确定性渲染。

---

## 四、任务包契约要点

`videdit-task-pack/2` 的核心字段：

- `output`：画幅（9:16 / 16:9 / 1:1 / 4:5 / 3:4 / custom）、分辨率、fps、时长策略。
- `narration`：配音来源、文稿、faster-whisper 字级对齐配置。
- `materials`：`sourceFolder` + `autoDiscover`，由执行端扫描识别视频/图片/配音/文稿。
- `vision`：CLIP 匹配模式、人脸过滤、标签词表（可自动生成）。
- `editing`：编排策略、镜头时长、覆盖率目标、复用上限、多样性约束。
- `overlays`：字幕、标题、关键词屏显、细节特写、水印。
- `audio.bgm`：原创合成 BGM，支持 `content_adaptive`（按文稿内容自主决定曲风/BPM/编制）。
- `review`：全片渲染前的抽帧核对关卡。

旧版全字段契约见 `p1_videdit/schema/SCHEMA.md`，极简版见 `SCHEMA_V2.md`。

---

## 五、已知坑与规避

1. 大帧 base64 内嵌 Notebook 会触发 `Incorrect padding`：改为 Notebook 直接从源下载再抽帧。
2. `/kaggle/temp` 在某些 CPU 会话不存在：写入前显式创建。
3. 企业网盘直链需要浏览器 UA + 分享页 cookie；文件夹分享链接还需抓渲染元数据。
4. Kaggle 私有 Notebook 缺 `nbformat` / `nbformat_minor` 字段会报 `nbformat` 转换错误，需补齐。
5. 竖屏素材带 -90° 旋转标记，解码后自动竖屏；渲染目标画幅需显式决策（pad / crop / scale）。
6. `-shortest` 会截短配音：末帧定格补齐（实测补齐 1.5–2.2 秒）。
7. 全自动语义选材不可靠：必须保留 EDL 抽帧核对关卡。

---

## 六、边界

- 本项目只处理你有权使用的素材与声音；BGM 为原创程序化合成，不含外部版权音源。
- 人脸过滤是启发式方法，不保证 100%，硬约束场景仍需抽帧复核。
- 语义检索 + rerank 需要 LLM 端点；未配置时可退化为 CLIP 零样本匹配。
