#!/usr/bin/env python3
"""按 EDL 渲染完整成片：拼画面 + 混入配音，输出竖屏 1080x1920 MP4。

策略（兼顾速度与可靠性）：
  1. 逐片段用 ffmpeg 抽取+scale/pad 到 1080x1920，编码为统一规格的中间片段
  2. concat demuxer 无损拼接成视频轨
  3. 最后一步把配音 WAV 混入（aac），输出最终 MP4

为控制磁盘/时间，中间片段用 libx264 ultrafast；最终输出复用视频流仅重编码音频。
"""
import argparse, json, os, subprocess, sys
from pathlib import Path

def get_ffmpeg():
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()

def run(cmd, quiet=True):
    r = subprocess.run(cmd, shell=True, capture_output=True, text=True)
    if r.returncode != 0:
        print("FFMPEG ERROR:", (r.stderr or "")[-600:], file=sys.stderr)
        sys.exit(1)
    return r

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--edl", default="shot_output/edl_final.json")
    ap.add_argument("--video", default="real_material/led_wiring.MOV")
    ap.add_argument("--audio", default="~/voice-studio-work/narration.wav")
    ap.add_argument("--out", default="shot_output/final_video.mp4")
    ap.add_argument("--preview-sec", type=float, default=0, help=">0 时只渲染前N秒样片")
    args = ap.parse_args()

    ff = get_ffmpeg()
    edl = json.load(open(args.edl))
    shots = edl["shots"]
    if args.preview_sec > 0:
        shots = [s for s in shots if s["narrationIn"] < args.preview_sec]
        print(f"PREVIEW MODE: 只渲染前 {args.preview_sec}s | 片段数 {len(shots)}")

    work = Path(args.out).parent / "_final_segments"
    work.mkdir(parents=True, exist_ok=True)
    seg_files = []
    total = len(shots)
    for i, s in enumerate(shots):
        dur = round(s["narrationOut"] - s["narrationIn"], 3)
        out = work / f"seg_{i:04d}.mp4"
        cmd = (f'"{ff}" -hide_banner -loglevel error -y '
               f'-ss {s["clipIn"]} -i "{args.video}" -t {dur} -an '
               f'-vf "scale=1080:1920:force_original_aspect_ratio=decrease,'
               f'pad=1080:1920:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30" '
               f'-c:v libx264 -preset ultrafast -crf 28 -pix_fmt yuv420p "{out}"')
        run(cmd)
        seg_files.append(str(out))
        if (i+1) % 20 == 0 or i+1 == total:
            print(f"  渲染画面 {i+1}/{total} | 成片时间轴 {s['narrationOut']:.1f}s")

    lst = work / "concat.txt"
    with open(lst, "w") as f:
        for p in seg_files:
            f.write(f"file '{os.path.abspath(p)}'\n")
    video_only = work / "video_only.mp4"
    print("拼接画面轨...")
    run(f'"{ff}" -hide_banner -loglevel error -y -f concat -safe 0 -i "{lst}" -c copy "{video_only}"')

    if args.preview_sec > 0:
        # 预览模式：截取对应时长的配音
        audio_track = work / "audio_preview.m4a"
        run(f'"{ff}" -hide_banner -loglevel error -y -i "{args.audio}" -t {args.preview_sec} '
            f'-c:a aac -b:a 128k "{audio_track}"')
    else:
        audio_track = args.audio

    print("混入配音 + 输出成片...")
    run(f'"{ff}" -hide_banner -loglevel error -y -i "{video_only}" -i "{audio_track}" '
        f'-map 0:v:0 -map 1:a:0 -c:v copy -c:a aac -b:a 160k -shortest "{args.out}"')

    sz = os.path.getsize(args.out) / 1024 / 1024
    print(f"完成: {args.out} | {sz:.1f} MB | {len(shots)} 片段")
    # 探测最终时长
    r = subprocess.run(f'"{ff}" -hide_banner -i "{args.out}" -f null - 2>&1 | grep Duration',
                       shell=True, capture_output=True, text=True)
    print("成片时长:", r.stdout.strip())

if __name__ == "__main__":
    main()
