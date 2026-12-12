#!/usr/bin/env python3
"""从 EDL 抽取前 N 个镜头，本地渲染一段样片，验证 EDL→ffmpeg 闭环。
竖屏素材(pad 策略)：解码自动应用 -90 旋转后为 1080x1920，成片保持竖屏。
"""
import argparse, json, os, subprocess, sys

def get_ffmpeg():
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--edl", required=True)
    ap.add_argument("--video", required=True)
    ap.add_argument("--count", type=int, default=6)
    ap.add_argument("--out", default="shot_output/preview.mp4")
    args = ap.parse_args()

    ff = get_ffmpeg()
    edl = json.load(open(args.edl))
    shots = edl["shots"][:args.count]
    work = os.path.join(os.path.dirname(args.out), "_segments")
    os.makedirs(work, exist_ok=True)
    segs = []
    for i, s in enumerate(shots):
        dur = s["narrationOut"] - s["narrationIn"]
        out = f"{work}/seg_{i:03d}.mp4"
        # -ss 放在 -i 前做快速定位；-t 控制时长；竖屏素材自动应用旋转后为 1080x1920
        cmd = (f'"{ff}" -hide_banner -loglevel error -y -ss {s["clipIn"]} '
               f'-i "{args.video}" -t {dur} -an '
               f'-vf "scale=1080:1920:force_original_aspect_ratio=decrease,'
               f'pad=1080:1920:(ow-iw)/2:(oh-ih)/2,setsar=1" '
               f'-c:v libx264 -preset ultrafast -pix_fmt yuv420p -r 30 "{out}"')
        rc, err = subprocess.run(cmd, shell=True, capture_output=True, text=True), None
        if rc.returncode != 0:
            print(f"seg {i} FAILED: {rc.stderr[:200]}", file=sys.stderr)
            sys.exit(1)
        segs.append(out)
        print(f"seg {i:02d}: clipIn={s['clipIn']:.2f} dur={dur:.2f}s shot={s['shotId']}")

    # concat
    lst = os.path.join(work, "concat.txt")
    with open(lst, "w") as f:
        for p in segs:
            f.write(f"file '{os.path.abspath(p)}'\n")
    cmd = (f'"{ff}" -hide_banner -loglevel error -y -f concat -safe 0 -i "{lst}" '
           f'-c copy "{args.out}"')
    rc = subprocess.run(cmd, shell=True, capture_output=True, text=True)
    if rc.returncode != 0:
        print("concat FAILED:", rc.stderr[:300], file=sys.stderr)
        sys.exit(1)
    sz = os.path.getsize(args.out)
    print(f"渲染完成: {args.out} | {sz/1024:.0f} KB | {len(segs)} 镜头 | "
          f"总时长 {sum(s['narrationOut']-s['narrationIn'] for s in shots):.2f}s")

if __name__ == "__main__":
    main()
