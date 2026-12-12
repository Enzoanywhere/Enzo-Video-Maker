#!/usr/bin/env python3
"""M6100 脚本驱动 EDL 生成器（含人脸过滤）。

输入：
  - script_m6100.json        23 段正文 + 字数权重 + 主题
  - shot_labels_m6100.json   Kaggle CLIP 打标（含 face_score / skin_edge）
  - shot_output_m6100/shot_library.json   136 镜头库
  - 配音 965.67s
输出：
  - shot_output_m6100/edl_final.json

关键：face_score > FACE_THRESH 或 skin_edge > EDGE_THRESH 的镜头被剔除，
保证成片不出现人脸画面。
"""
import json, random, sys
from pathlib import Path
BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))
from shot_builder import ShuffleBag, emit_edl, validate_edl, summary

NARRATION_SEC = 965.67
FACE_THRESH = 0.25       # CLIP face 标签置信度阈值
EDGE_THRESH = 0.35       # 边缘肉色比例阈值
MIN_SHOT, MAX_SHOT = 3.0, 7.0

# 主题 -> 词表索引权重（VOCAB 见 build_m6100_label.py）
THEME_MAP = {
    "parts":      {0: 2.0, 1: 1.5, 4: 2.5, 8: 1.0, 6: 1.0},
    "cassette":   {1: 3.0, 0: 2.0, 2: 1.5, 6: 0.8},
    "derailleur": {0: 3.0, 4: 2.0, 2: 1.5, 7: 0.8},
    "price":      {5: 2.5, 2: 2.0, 0: 1.5, 8: 1.0},
    "bike":       {7: 2.5, 6: 2.0, 3: 1.5, 0: 1.0},
}
VOCAB = [
    "close-up of bicycle rear derailleur and cassette",
    "bicycle chain and gear teeth close-up",
    "hands installing bicycle cassette with tool",
    "bicycle rear wheel and spokes",
    "shimano derailleur shifter and cable",
    "orange work gloves holding bicycle parts",
    "bicycle drivetrain maintenance on floor",
    "bicycle frame and handlebar",
    "tools screwdriver and wrench on the ground",
    "clear close-up of a human face looking at camera",
]


def seg_bounds(weights, total):
    tw = sum(weights); acc = 0.0; out = []
    for w in weights:
        a = acc / tw * total; acc += w
        out.append((round(a, 2), round(acc / tw * total, 2)))
    return out


def face_ok(v):
    return v["face_score"] <= FACE_THRESH and v["skin_edge"] <= EDGE_THRESH


def match_score(v, theme):
    sc = 0.0
    for rank, e in enumerate(v["top"]):
        try: idx = VOCAB.index(e["label"])
        except ValueError: continue
        if idx in theme:
            sc += theme[idx] * e["score"] * (1.0 / (rank + 1))
    return sc


def pick_pool(labels, theme, ids, n=12):
    ranked = sorted(ids, key=lambda sid: -match_score(labels[sid], theme))
    return ranked[:n]


def compose(pool, shots_by_id, seg_len, seed, tl0):
    bag = ShuffleBag(pool, seed=seed)
    rnd = random.Random(seed + 1)
    edl, tl, rem = [], tl0, seg_len
    while rem > 0.05:
        if rem < MIN_SHOT and edl:
            prev = edl[-1]
            prev["narrationOut"] = round(prev["narrationOut"] + rem, 2)
            prev["clipOut"] = round(prev["clipOut"] + rem, 2)
            rem = 0.0
            break
        s = shots_by_id[bag.next()]
        take = min(rem, s["duration"], MAX_SHOT)
        if take <= 0.05: break
        slack = max(0.0, s["duration"] - take)
        cin = round(rnd.uniform(0, slack), 2) if slack > 0.1 else 0.0
        edl.append({
            "narrationIn": round(tl, 2), "narrationOut": round(tl + take, 2),
            "clip": s["source"],
            "clipIn": round(s["in"] + cin, 2),
            "clipOut": round(s["in"] + cin + take, 2),
            "speed": 1.0, "shotId": s["id"], "label": "", "transition": "cut",
        })
        tl += take; rem -= take
    return edl


def main():
    script = json.load(open(BASE / "script_m6100.json"))
    labels = json.load(open(BASE / "shot_labels_m6100.json"))["shots"]
    lib = json.load(open(BASE / "shot_output_m6100" / "shot_library.json"))["shots"]

    # 人脸过滤
    all_ids = [s["id"] for s in lib]
    safe_ids = [sid for sid in all_ids if face_ok(labels[sid])]
    blocked = [sid for sid in all_ids if not face_ok(labels[sid])]
    print(f"人脸过滤: {len(safe_ids)}/{len(all_ids)} 安全 | 剔除 {len(blocked)}")
    for sid in blocked[:10]:
        v = labels[sid]
        print(f"  BLOCK {sid}: face={v['face_score']} edge={v['skin_edge']} top={v['top'][0]['label'][:40]}")

    shots_by_id = {s["id"]: s for s in lib}
    bounds = seg_bounds(script["weights"], NARRATION_SEC)
    all_edl = []
    for i, ((a, b), theme) in enumerate(zip(bounds, script["themes"])):
        theme_map = THEME_MAP[theme]
        pool = pick_pool(labels, theme_map, safe_ids, n=12)
        if not pool: pool = safe_ids[:12]
        seg = compose(pool, shots_by_id, b - a, seed=200 + i, tl0=a)
        if seg:
            seg[0]["transition"] = "fade"
            for e in seg:
                e["label"] = labels.get(e["shotId"], {}).get("top", [{}])[0].get("label", "")
        all_edl.extend(seg)
        top = labels[pool[0]]["top"][0]["label"][:40]
        print(f"  段{i:2d} [{theme:10s}] {b-a:6.1f}s | {len(seg):2d}片段 | 首选 {top}")

    edl = emit_edl(all_edl, fps=30, resolution=(1080, 1920),
                   target_sec=int(NARRATION_SEC) + 1, frame_policy="pad",
                   mode="narrative", meta={"source": "M6100", "face_filter": True,
                                           "face_thresh": FACE_THRESH, "edge_thresh": EDGE_THRESH})
    errs = validate_edl(edl)
    out = BASE / "shot_output_m6100" / "edl_final.json"
    with open(out, "w") as f:
        json.dump(edl, f, ensure_ascii=False, indent=2)
    print(f"\n写出: {out}")
    print("校验:", "PASS" if not errs else "FAIL -> " + "; ".join(errs[:5]))
    print("摘要:", json.dumps(summary(edl), ensure_ascii=False))


if __name__ == "__main__":
    main()
