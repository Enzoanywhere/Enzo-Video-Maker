#!/usr/bin/env python3
"""
shot_builder.py - 双模式镜头构造引擎

把「一段视频素材」变成「一组可编排镜头」，再按配音时间轴产出 EDL。
解决三类场景：
  1) 素材有清晰故事线   -> 模式 A 叙事对齐（语义匹配镜头 ↔ 文稿分镜）
  2) 素材单一场景/无故事线 -> 模式 B 氛围铺底（配音时长驱动，切镜+拼接+循环）
  3) 素材与配音无因果     -> 模式 B，素材仅作背景画面

设计要点：
  - 物理切镜分层：硬切检测(scene score) + 单一场景时的节奏兜底切分
  - 相邻打散：洗牌袋算法，避免连续复用同一镜头
  - 时长对齐：延伸 shot -> 跨镜拼接 -> 循环，比变速更自然
  - EDL 结构兼容已验证的 videdit-task-pack/1 schema

本机依赖：imageio_ffmpeg 自带 ffmpeg（已装），numpy/Pillow（已装）
Kaggle 端：同样逻辑可注入 Notebook，ffmpeg 由 apt 装或镜像自带
"""
import argparse
import json
import math
import os
import random
import re
import subprocess
import sys


# ---------------------------------------------------------------------------
# ffmpeg 工具层
# ---------------------------------------------------------------------------
def get_ffmpeg():
    """优先用 imageio_ffmpeg 自带的静态 ffmpeg，找不到再退回系统 PATH。"""
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return "ffmpeg"


def run(cmd, capture=True, timeout=600):
    p = subprocess.run(cmd, shell=True, capture_output=capture,
                       text=True, timeout=timeout)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def probe(video):
    """探测时长/分辨率/旋转，返回 dict。"""
    ff = get_ffmpeg()
    rc, out = run(f'"{ff}" -hide_banner -i "{video}" -f null - 2>&1')
    dur, w, h, rot = 0.0, 0, 0, 0
    m = re.search(r"Duration:\s*(\d+):(\d+):([\d.]+)", out)
    if m:
        dur = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    m = re.search(r"Video:.*?(\d{3,4})x(\d{3,4})", out)
    if m:
        w, h = int(m.group(1)), int(m.group(2))
    m = re.search(r"rotate\s*:\s*(-?\d+)", out)
    if m:
        rot = int(m.group(1))
    # iPhone 视频用 Display Matrix rotation（注意大小写），ffmpeg 解码时会自动应用
    side = re.search(r"Display Matrix:\s*rotation of (-?\d+\.?\d*) degrees", out, re.I)
    if side:
        rot = int(float(side.group(1)))
    # 有 ±90° 旋转时，解码后的真实画幅是容器宽高互换
    dw, dh = (h, w) if (rot % 180 != 0) else (w, h)
    return {"duration": dur, "width": w, "height": h,
            "decoded_width": dw, "decoded_height": dh,
            "rotation": rot, "portrait": dw < dh or (rot % 180 != 0)}


def detect_scene_scores(video, sample_fps=1):
    """
    逐秒采样计算相邻帧 scene score。返回 [(time_sec, score), ...]
    scene score 是 ffmpeg 的帧间差异度量（0~1+），硬切通常 > 0.3。
    """
    ff = get_ffmpeg()
    vf = f"fps={sample_fps},select='gte(scene,0)',metadata=print:file=-"
    rc, out = run(f'"{ff}" -hide_banner -nostats -loglevel info -i "{video}" '
                  f'-vf "{vf}" -an -f null - 2>/dev/null')
    pts, scores = [], []
    lines = out.splitlines()
    for i, line in enumerate(lines):
        if "lavfi.scene_score" in line:
            sc = float(line.split("=")[-1].strip())
            # metadata=print 同时打印 pts_time，向上找最近的 pts_time
            p = None
            for j in range(i, max(-1, i - 6), -1):
                m = re.search(r"pts_time:([0-9.]+)", lines[j])
                if m:
                    p = float(m.group(1))
                    break
            if p is not None:
                pts.append(p)
                scores.append(sc)
    return list(zip(pts, scores))


def hard_cut_points(scores, threshold=0.30, min_gap=3.0):
    """从 scene score 序列里取硬切点：超阈值且互相间隔 >= min_gap。"""
    cuts = []
    for t, sc in scores:
        if sc >= threshold and (not cuts or t - cuts[-1] >= min_gap):
            cuts.append(round(t, 2))
    return cuts


# ---------------------------------------------------------------------------
# 物理切镜层
# ---------------------------------------------------------------------------
def shots_from_cuts(duration, cuts, source, min_sec=3.0, max_sec=8.0):
    """按硬切点把视频切成镜头；过长镜头再按节奏细切。"""
    boundaries = [0.0] + list(cuts) + [duration]
    shots = []
    for i in range(len(boundaries) - 1):
        a, b = boundaries[i], boundaries[i + 1]
        span = b - a
        if span < 0.5:
            continue
        # 对过长镜头做节奏细分
        n = max(1, math.ceil(span / max_sec))
        if n > 1:
            step = span / n
            # 轻微抖动，避免机械等长
            for k in range(n):
                jitter = random.uniform(-0.15, 0.15) * step if 0 < k < n - 1 else 0
                s = a + k * step + jitter
                e = a + (k + 1) * step + (jitter if k < n - 1 else 0)
                shots.append(_mk_shot(len(shots), s, e, source))
        else:
            shots.append(_mk_shot(len(shots), a, b, source))
    return _enforce_min(shots, min_sec)


def shots_by_rhythm(duration, source, min_sec=3.0, max_sec=7.0, seed=7):
    """
    单一场景兜底切分：无硬切时，用带约束的随机时长把素材切成镜头池。
    这些不是「语义镜头」，而是「可见变化单元」——用于氛围铺底。
    """
    rnd = random.Random(seed)
    shots, t = [], 0.0
    while t < duration - 0.5:
        # 时长在 [min,max] 间波动，偏向中段（三角分布）
        span = rnd.triangular(min_sec, max_sec, (min_sec + max_sec) / 2)
        span = min(span, duration - t)
        if span < min_sec * 0.8 and shots:
            shots[-1]["out"] = round(duration, 2)
            shots[-1]["duration"] = round(duration - shots[-1]["in"], 2)
            break
        shots.append(_mk_shot(len(shots), t, t + span, source))
        t += span
    return shots


def _mk_shot(idx, start, end, source):
    return {
        "id": f"shot_{idx:03d}",
        "source": source,
        "in": round(start, 2),
        "out": round(end, 2),
        "duration": round(end - start, 2),
        "label": "",  # 由 CLIP labels.json 回填（模式 A 用）
    }


def _enforce_min(shots, min_sec):
    """合并过短的相邻镜头。"""
    out = []
    for s in shots:
        if out and (s["in"] - out[-1]["in"]) < min_sec and s["in"] - out[-1]["in"] > 0:
            # 合并到上一个
            out[-1]["out"] = s["out"]
            out[-1]["duration"] = round(s["out"] - out[-1]["in"], 2)
        else:
            out.append(dict(s))
    for i, s in enumerate(out):
        s["id"] = f"shot_{i:03d}"
    return out


def build_shot_library(video, source_name=None, min_sec=3.0, max_sec=7.0):
    """
    主入口：探测 -> scene score -> 判定是否有硬切 -> 切镜 -> 镜头库。
    返回 (shots, meta)。
    """
    source = source_name or os.path.basename(video)
    info = probe(video)
    scores = detect_scene_scores(video)
    hard = hard_cut_points(scores, threshold=0.30, min_gap=3.0)
    # 判定：硬切点密度 >= 每 20 秒 1 个，认为「有故事线」
    density = len(hard) / max(1.0, info["duration"] / 20.0)
    has_storyline = density >= 1.0

    if has_storyline:
        shots = shots_from_cuts(info["duration"], hard, source, min_sec, max_sec)
        strategy = "hard_cut"
    else:
        shots = shots_by_rhythm(info["duration"], source, min_sec, max_sec)
        strategy = "rhythm_fallback"

    meta = {
        "source": source,
        "probe": info,
        "scene_samples": len(scores),
        "hard_cut_count": len(hard),
        "hard_cut_points": hard[:50],
        "cut_density_per_20s": round(density, 2),
        "strategy": strategy,
        "has_storyline": has_storyline,
        "shot_count": len(shots),
        "shot_duration_range": [
            min(s["duration"] for s in shots) if shots else 0,
            max(s["duration"] for s in shots) if shots else 0,
        ],
    }
    return shots, meta


# ---------------------------------------------------------------------------
# 编排层 - 模式 B：氛围铺底（配音时长驱动）
# ---------------------------------------------------------------------------
class ShuffleBag:
    """洗牌袋：一轮内不重复，用完再洗，保证相邻镜头不同。"""

    def __init__(self, items, seed=11):
        self.items = list(items)
        self.rnd = random.Random(seed)
        self.bag = []

    def next(self):
        if not self.bag:
            self.bag = list(self.items)
            self.rnd.shuffle(self.bag)
            # 避免上一轮末尾和这一轮开头相同
            if len(self.bag) > 1 and hasattr(self, "_last") and self.bag[0] == self._last:
                self.bag[0], self.bag[1] = self.bag[1], self.bag[0]
        x = self.bag.pop()
        self._last = x
        return x


def compose_ambient(shots, narration_sec, *, segments=None, min_shot=3.0,
                    max_shot=7.0, transition="fade", seed=11,
                    allow_speed=True):
    """
    模式 B：素材仅作背景画面，按配音时长铺满时间轴。
    算法：
      1) 把 narration 分成若干「节奏段」（给文稿则按段落，否则按 8~15s 波动）
      2) 每段从洗牌袋取镜头，循环复用；不够长则跨镜拼接
      3) 段落边界可插 fade；镜头边界默认 hard cut
    返回 EDL shots 列表。
    """
    bag = ShuffleBag(shots, seed=seed)
    rnd = random.Random(seed + 1)
    if not segments:
        segments = []
        t = 0.0
        while t < narration_sec - 0.5:
            seg = rnd.triangular(8, 15, 11)
            seg = min(seg, narration_sec - t)
            segments.append(round(seg, 2))
            t += seg

    edl, tl = [], 0.0
    for si, seg_len in enumerate(segments):
        remaining = seg_len
        while remaining > 0.05:
            # 碎片保护：剩余不足一个最短镜头时，并入上一个镜头，避免闪烁
            if remaining < min_shot and edl:
                prev = edl[-1]
                extra = remaining
                prev["narrationOut"] = round(prev["narrationOut"] + extra, 2)
                prev["clipOut"] = round(prev["clipOut"] + extra * prev.get("speed", 1.0), 2)
                remaining = 0.0
                tl += extra
                break
            shot = bag.next()
            take = min(remaining, shot["duration"], max_shot)
            if take < min_shot and remaining > take and allow_speed:
                # 剩余不够一个短镜头：用变速轻微拉长该镜头（0.85x）
                take = min(remaining, max_shot)
                speed = round(max(0.7, take / shot["duration"]), 2)
                speed = min(speed, 1.0)  # 只慢放不快放，保持画面完整
                take = round(shot["duration"] * speed, 2)
            else:
                speed = 1.0
            take = min(take, remaining)
            if take <= 0.05:
                break
            # 从镜头内随机择一段入点，增加变化
            slack = max(0.0, shot["duration"] - take)
            cin = round(rnd.uniform(0, slack), 2) if slack > 0.1 else 0.0
            edl.append({
                "narrationIn": round(tl, 2),
                "narrationOut": round(tl + take, 2),
                "clip": shot["source"],
                "clipIn": round(shot["in"] + cin, 2),
                "clipOut": round(shot["in"] + cin + take * speed, 2),
                "speed": speed,
                "shotId": shot["id"],
                "label": shot.get("label", ""),
                "transition": transition if take >= remaining - 0.05 and si > 0 else "cut",
            })
            tl += take
            remaining -= take
    return edl


# ---------------------------------------------------------------------------
# 编排层 - 模式 A：叙事对齐（语义匹配预留接口）
# ---------------------------------------------------------------------------
def compose_narrative(shots, storyboard, labels=None, *, max_shot=7.0):
    """
    模式 A：文稿已拆成分镜，每个分镜有语义描述，检索最匹配的镜头。
    storyboard: [{"narrationIn":..,"narrationOut":..,"description":..}, ...]
    labels: shot_id -> 标签字符串（来自 CLIP labels.json），可选。
    本地无 CLIP 时用关键词重合度打分；Kaggle 端可替换为 CLIP 文本相似度。
    """
    def score(desc, text):
        if not text:
            return 0.0
        d, t = set(desc.lower().split()), set(text.lower().split())
        return len(d & t) / max(1, len(d)) if d else 0.0

    edl = []
    for sb in storyboard:
        need = sb["narrationOut"] - sb["narrationIn"]
        ranked = sorted(shots, key=lambda s: -score(sb.get("description", ""),
                                                     (labels or {}).get(s["id"], s.get("label", ""))))
        tl, remain = sb["narrationIn"], need
        while remain > 0.05:
            for s in ranked:
                take = min(remain, s["duration"], max_shot)
                if take <= 0.05:
                    continue
                edl.append({
                    "narrationIn": round(tl, 2),
                    "narrationOut": round(tl + take, 2),
                    "clip": s["source"],
                    "clipIn": s["in"],
                    "clipOut": round(s["in"] + take, 2),
                    "speed": 1.0,
                    "shotId": s["id"],
                    "label": (labels or {}).get(s["id"], s.get("label", "")),
                    "transition": "cut",
                })
                tl += take
                remain -= take
                break
    return edl


# ---------------------------------------------------------------------------
# EDL 输出与校验
# ---------------------------------------------------------------------------
def emit_edl(edl, *, fps=30, resolution=(1080, 1920), target_sec=600,
             frame_policy="pad", mode="ambient", meta=None):
    return {
        "schema": "videdit-edl/1",
        "mode": mode,
        "fps": fps,
        "resolution": list(resolution),
        "framePolicy": frame_policy,  # pad(加黑边) | crop(裁切) | scale(拉伸)
        "targetMaxSec": target_sec,
        "totalDuration": round(max((e["narrationOut"] for e in edl), default=0), 2),
        "clipCount": len(edl),
        "sourceMeta": meta or {},
        "shots": edl,
    }


def validate_edl(edl):
    errs = []
    prev_out = 0.0
    for i, s in enumerate(edl["shots"]):
        if s["narrationIn"] < prev_out - 0.06:
            errs.append(f"shot {i}: narration 回退 {s['narrationIn']} < {prev_out}")
        if s["narrationOut"] <= s["narrationIn"]:
            errs.append(f"shot {i}: 零/负时长")
        if s["clipOut"] <= s["clipIn"]:
            errs.append(f"shot {i}: clip in>=out")
        prev_out = s["narrationOut"]
    if edl["totalDuration"] > edl["targetMaxSec"] + 0.1:
        errs.append(f"超出目标时长 {edl['totalDuration']} > {edl['targetMaxSec']}")
    return errs


def summary(edl):
    shots = edl["shots"]
    used = {}
    for s in shots:
        used[s["shotId"]] = used.get(s["shotId"], 0) + (s["narrationOut"] - s["narrationIn"])
    speeds = [s.get("speed", 1.0) for s in shots]
    top = sorted(used.items(), key=lambda x: -x[1])[:3]
    return {
        "totalDuration": edl["totalDuration"],
        "clipCount": len(shots),
        "uniqueShots": len(used),
        "speedRange": [min(speeds), max(speeds)],
        "transitions": {t: sum(1 for s in shots if s["transition"] == t)
                        for t in set(s["transition"] for s in shots)},
        "topReused": [(k, round(v, 1)) for k, v in top],
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description="双模式镜头构造引擎")
    ap.add_argument("--video", required=True, help="源视频路径")
    ap.add_argument("--mode", choices=["ambient", "narrative", "library-only"], default="ambient")
    ap.add_argument("--narration-sec", type=float, default=600, help="配音总时长")
    ap.add_argument("--storyboard", help="模式A分镜JSON（含 narrationIn/Out/description）")
    ap.add_argument("--labels", help="shot_id -> 标签 JSON（CLIP 产出）")
    ap.add_argument("--min-sec", type=float, default=3.0)
    ap.add_argument("--max-sec", type=float, default=7.0)
    ap.add_argument("--transition", default="fade", choices=["cut", "fade"])
    ap.add_argument("--frame-policy", default="pad", choices=["pad", "crop", "scale"])
    ap.add_argument("--resolution", default="1080x1920")
    ap.add_argument("--seed", type=int, default=11)
    ap.add_argument("--out-dir", default="shot_output")
    args = ap.parse_args()

    os.makedirs(args.out_dir, exist_ok=True)
    print("=" * 60)
    print("SHOT BUILDER · 双模式镜头构造引擎")
    print("=" * 60)

    shots, meta = build_shot_library(args.video, min_sec=args.min_sec, max_sec=args.max_sec)
    print(f"探测: {meta['probe']['duration']:.1f}s | "
          f"{meta['probe']['width']}x{meta['probe']['height']} | "
          f"rotation={meta['probe']['rotation']} | portrait={meta['probe']['portrait']}")
    print(f"切镜策略: {meta['strategy']} | 硬切点 {meta['hard_cut_count']} | "
          f"密度 {meta['cut_density_per_20s']}/20s | 镜头数 {meta['shot_count']}")
    print(f"镜头时长范围: {meta['shot_duration_range'][0]}~{meta['shot_duration_range'][1]}s")

    lib_path = os.path.join(args.out_dir, "shot_library.json")
    with open(lib_path, "w") as f:
        json.dump({"meta": meta, "shots": shots}, f, ensure_ascii=False, indent=2)
    print(f"写出镜头库: {lib_path}")

    if args.mode == "library-only":
        return

    w, h = (int(x) for x in args.resolution.split("x"))
    if args.mode == "ambient":
        edl_shots = compose_ambient(shots, args.narration_sec,
                                    min_shot=args.min_sec, max_shot=args.max_sec,
                                    transition=args.transition, seed=args.seed)
        mode = "ambient"
    else:
        if not args.storyboard:
            print("ERROR: narrative 模式需要 --storyboard", file=sys.stderr)
            sys.exit(2)
        sb = json.load(open(args.storyboard))
        labels = json.load(open(args.labels)) if args.labels else None
        edl_shots = compose_narrative(shots, sb, labels, max_shot=args.max_sec)
        mode = "narrative"

    edl = emit_edl(edl_shots, resolution=(w, h), target_sec=int(args.narration_sec),
                   frame_policy=args.frame_policy, mode=mode, meta=meta)
    errs = validate_edl(edl)
    edl_path = os.path.join(args.out_dir, f"edl_{mode}.json")
    with open(edl_path, "w") as f:
        json.dump(edl, f, ensure_ascii=False, indent=2)
    print(f"写出 EDL: {edl_path}")
    print("校验:", "PASS" if not errs else "FAIL -> " + "; ".join(errs[:5]))
    print("编排摘要:", json.dumps(summary(edl), ensure_ascii=False))
    print("=" * 60)


if __name__ == "__main__":
    main()
