#!/usr/bin/env python3
"""为多个源视频分别建镜头库，合并成一个带 source 标识的总镜头库。"""
import json, os, sys
from pathlib import Path
BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))
from shot_builder import build_shot_library

VIDEOS = ["IMG_8723.MOV", "IMG_8724.MOV", "IMG_8725.MOV"]
SRC_DIR = BASE / "real_m6100"
OUT = BASE / "shot_output_m6100" / "shot_library.json"

def main():
    all_shots, metas = [], {}
    for name in VIDEOS:
        path = str(SRC_DIR / name)
        print(f"=== {name} ===")
        shots, meta = build_shot_library(path, min_sec=3.0, max_sec=7.0)
        # 重新编号，避免跨视频 id 冲突
        off = len(all_shots)
        for i, s in enumerate(shots):
            s["id"] = f"{off + i:04d}"
            s["source"] = name
            s["videoIndex"] = VIDEOS.index(name)
        all_shots.extend(shots)
        metas[name] = meta
        print(f"  {meta['strategy']} | {meta['shot_count']} shots | "
              f"{meta['shot_duration_range'][0]:.1f}~{meta['shot_duration_range'][1]:.1f}s")

    OUT.parent.mkdir(parents=True, exist_ok=True)
    with open(OUT, "w") as f:
        json.dump({"meta": metas, "shots": all_shots, "sources": VIDEOS}, f, ensure_ascii=False, indent=2)
    print(f"\n总镜头数: {len(all_shots)} -> {OUT}")

    # 生成打标用中点（含 source 供抽帧）
    mid = [{"id": s["id"], "t": round((s["in"] + s["out"]) / 2, 2),
            "source": s["source"]} for s in all_shots]
    with open(BASE / "shot_output_m6100" / "shot_midpoints.json", "w") as f:
        json.dump(mid, f, ensure_ascii=False)
    print(f"中点清单: {len(mid)} 条")

if __name__ == "__main__":
    main()
