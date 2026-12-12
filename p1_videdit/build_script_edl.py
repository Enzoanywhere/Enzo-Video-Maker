#!/usr/bin/env python3
"""脚本驱动的成片 EDL 生成器。

输入：
  - script_paras.json   脚本 12 段正文 + 字数权重
  - shot_labels.json    Kaggle CLIP 对 83 镜头的打标结果
  - shot_library.json   镜头库（in/out/source）
  - 配音时长 1013.87s
输出：
  - edl_final.json      12 段按主题匹配镜头、铺满配音时长的完整 EDL

匹配策略：
  每段有中文主题关键词 -> 映射到 CLIP 英文词表索引（VOCAB_IDX）
  用每段镜头 top1 标签的命中得分排序，取 top-N 组成该段候选池
  段内用洗牌袋 + 氛围铺底填满该段时长，相邻不重复
"""
import json, random, os, sys
from pathlib import Path
BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))
from shot_builder import ShuffleBag, emit_edl, validate_edl, summary

NARRATION_SEC = 1013.87
SENTINEL = "好，就说到这儿。"

# CLIP 词表索引（与 build_allshot_label.py 的 VOCAB 顺序一致）
VOCAB = [
    "close-up of LED display module rear side",          # 0 模组背面
    "flat ribbon cable and HUB75 connector on module",   # 1 排线/HUB75
    "red and black power cables connected to module",    # 2 红黑电源线
    "receiving card circuit board with chips",           # 3 接收卡
    "power supply unit for LED screen",                  # 4 电源
    "using a power drill to assemble module",            # 5 电钻
    "pile of LED modules scattered on the floor",        # 6 模组堆
    "hands wiring and connecting components",            # 7 人手接线
    "person assembling LED screen on site",              # 8 现场装配
    "electronic circuit board macro view",               # 9 电路板特写
]

# 每段主题 -> 期望命中的词表索引及权重（数字越大越想要）
SEGMENT_THEME = [
    {1:3.0, 7:2.0, 0:1.0},              # 0 排线引子/连接逻辑 -> 排线特写
    {4:3.0, 3:2.5, 0:1.5, 2:1.0},       # 1 电源/接收卡/模组逻辑
    {7:3.0, 0:2.0, 9:1.5},              # 2 入行/插反烧模组
    {2:3.0, 4:2.5, 0:1.0},              # 3 供电踩坑/配电箱
    {6:3.0, 0:2.0, 5:1.0},              # 4 散热/光衰/贴墙装
    {6:3.0, 8:1.5, 0:1.0},              # 5 产地供应链/制造
    {6:2.5, 8:2.0, 0:1.0},              # 6 品牌分档/项目
    {6:2.5, 0:2.0, 9:1.5},              # 7 口碑/混bin/售后
    {9:3.0, 0:2.0, 6:1.5},              # 8 行业的坑/灯珠板卡电源
    {5:3.0, 4:2.0, 8:1.5, 7:1.0},       # 9 安装现场/供电散热调试
    {7:3.0, 1:2.0, 9:1.5},              # 10 给年轻人建议/技能
    {1:3.0, 7:2.0, 0:1.0},              # 11 收尾回到排线
]


def seg_time_bounds(weights, total):
    tw = sum(weights)
    acc, bounds = 0.0, []
    for w in weights:
        a = acc / tw * total
        acc += w
        b = acc / tw * total
        bounds.append((round(a, 2), round(b, 2)))
    return bounds


def label_score(top, theme):
    """一个镜头的 top3 标签对某段主题的匹配得分。"""
    sc = 0.0
    for rank, entry in enumerate(top):
        idx = None
        for i, v in enumerate(VOCAB):
            if v == entry["label"]:
                idx = i
                break
        if idx in theme:
            # top1 权重最高，label 的 CLIP score 也计入
            sc += theme[idx] * entry["score"] * (1.0 / (rank + 1))
    return sc


def pick_pool(labels, theme, shot_ids, pool_n):
    ranked = sorted(shot_ids, key=lambda sid: -label_score(labels[sid]["top"], theme))
    return ranked[:pool_n]


def compose_segment(pool, shots_by_id, seg_len, min_shot, max_shot, seed, tl0):
    """段内氛围铺底：洗牌袋循环 + 碎片保护 + 段落间 cut。"""
    bag = ShuffleBag(pool, seed=seed)
    rnd = random.Random(seed + 1)
    edl, tl, remaining = [], tl0, seg_len
    while remaining > 0.05:
        if remaining < min_shot and edl:
            prev = edl[-1]
            extra = remaining
            prev["narrationOut"] = round(prev["narrationOut"] + extra, 2)
            prev["clipOut"] = round(prev["clipOut"] + extra * prev.get("speed", 1.0), 2)
            remaining = 0.0
            tl += extra
            break
        s = shots_by_id[bag.next()]
        take = min(remaining, s["duration"], max_shot)
        if take <= 0.05:
            break
        slack = max(0.0, s["duration"] - take)
        cin = round(rnd.uniform(0, slack), 2) if slack > 0.1 else 0.0
        edl.append({
            "narrationIn": round(tl, 2), "narrationOut": round(tl + take, 2),
            "clip": s["source"],
            "clipIn": round(s["in"] + cin, 2),
            "clipOut": round(s["in"] + cin + take, 2),
            "speed": 1.0, "shotId": s["id"],
            "label": "", "transition": "cut",
        })
        tl += take
        remaining -= take
    return edl


def main():
    script = json.load(open(BASE / "script_paras.json"))
    labels = json.load(open(BASE / "shot_labels.json"))["shots"]
    lib = json.load(open(BASE / "shot_output/shot_library.json"))["shots"]
    shots_by_id = {s["id"]: s for s in lib}
    shot_ids = list(shots_by_id.keys())

    weights = script["weights"]
    bounds = seg_time_bounds(weights, NARRATION_SEC)
    print("段落时间轴（按字数权重）:")
    for i, (a, b) in enumerate(bounds):
        print(f"  段{i:2d}: {a:7.2f}s ~ {b:7.2f}s | {b-a:6.2f}s | 主题VOCAB={list(SEGMENT_THEME[i].keys())}")

    all_edl = []
    for i, (a, b) in enumerate(bounds):
        seg_len = b - a
        pool = pick_pool(labels, SEGMENT_THEME[i], shot_ids, pool_n=14)
        seg_edl = compose_segment(pool, shots_by_id, seg_len,
                                  min_shot=3.0, max_shot=7.0,
                                  seed=100 + i, tl0=a)
        # 段首用 fade，段内 cut
        if seg_edl:
            seg_edl[0]["transition"] = "fade"
            for e in seg_edl:
                e["label"] = labels.get(e["shotId"], {}).get("top", [{}])[0].get("label", "")
        all_edl.extend(seg_edl)
        top_lbl = labels.get(pool[0], {}).get("top", [{}])[0].get("label", "?")
        print(f"  段{i:2d}: 候选池14镜头 | 首选 {pool[0]} ({top_lbl[:45]}) | 片段数 {len(seg_edl)}")

    edl = emit_edl(all_edl, fps=30, resolution=(1080, 1920),
                   target_sec=int(NARRATION_SEC) + 10,
                   frame_policy="pad", mode="narrative-script",
                   meta={"source": "SharePoint real LED-wiring video",
                         "narration": "narration.wav",
                         "narrationSec": NARRATION_SEC,
                         "segments": len(bounds)})
    errs = validate_edl(edl)
    out = BASE / "shot_output/edl_final.json"
    json.dump(edl, open(out, "w"), ensure_ascii=False, indent=2)
    print("=" * 60)
    print("写出", out)
    print("校验:", "PASS" if not errs else "FAIL -> " + "; ".join(errs[:5]))
    print("摘要:", json.dumps(summary(edl), ensure_ascii=False))


if __name__ == "__main__":
    main()
