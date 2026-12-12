#!/usr/bin/env python3
"""M6100 多源视频渲染器：按 EDL 的 clip 字段选择源视频，竖屏 1080x1920 + 配音。

沿用已验证流程：逐片段 ffmpeg 编码 -> concat 无损拼接 -> 混入配音。
本版改进：
  - 支持多个源视频（clip 字段区分）
  - 默认 h264_videotoolbox 硬件编码（实测内存 206MB vs 软件 289MB，发热更低）
  - 视频轨按配音时长补齐末帧，避免 -shortest 截断配音
"""
import argparse, json, os, subprocess, sys
from pathlib import Path

def get_ffmpeg():
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()

def run(cmd):
    r = subprocess.run(cmd, shell=True, capture_output=True, text=True)
    if r.returncode != 0:
        print("FFMPEG ERROR:", (r.stderr or "")[-800:], file=sys.stderr)
        sys.exit(1)
    return r

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--edl", default="shot_output_m6100/edl_final.json")
    ap.add_argument("--src-dir", default="real_m6100")
    ap.add_argument("--audio", default="~/voice-studio-work/narration_calm.wav")
    ap.add_argument("--out", default="shot_output_m6100/final_video.mp4")
    ap.add_argument("--encoder", default="videotoolbox", choices=["videotoolbox", "libx264"])
    ap.add_argument("--preview-sec", type=float, default=0)
    args = ap.parse_args()

    ff = get_ffmpeg()
    edl = json.load(open(args.edl))
    shots = edl["shots"]
    if args.preview_sec > 0:
        shots = [s for s in shots if s["narrationIn"] < args.preview_sec]
        print(f"PREVIEW MODE: 前 {args.preview_sec}s | 片段 {len(shots)}")

    work = Path(args.out).parent / "_final_segments"
    work.mkdir(parents=True, exist_ok=True)
    enc = ("-c:v h264_videotoolbox -pix_fmt yuv420p" if args.encoder == "videotoolbox"
           else "-c:v libx264 -preset ultrafast -crf 28 -pix_fmt yuv420p")
    vf = ("scale=1080:1920:force_original_aspect_ratio=decrease,"
          "pad=1080:1920:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30")

    seg_files = []
    for i, s in enumerate(shots):
        dur = round(s["narrationOut"] - s["narrationIn"], 3)
        src = os.path.join(args.src_dir, s["clip"])
        out = work / f"seg_{i:04d}.mp4"
        cmd = (f'"{ff}" -hide_banner -loglevel error -y '
               f'-ss {s["clipIn"]} -i "{src}" -t {dur} -an '
               f'-vf "{vf}" {enc} "{out}"')
        run(cmd)
        seg_files.append(str(out))
        if (i+1) % 25 == 0 or i+1 == len(shots):
            print(f"  渲染 {i+1}/{len(shots)} | 时间轴 {s['narrationOut']:.1f}s")

    lst = work / "concat.txt"
    with open(lst, "w") as f:
        for p in seg_files:
            f.write(f"file '{os.path.abspath(p)}'\n")
    video_only = work / "video_only.mp4"
    print("拼接画面轨...")
    run(f'"{ff}" -hide_banner -loglevel error -y -f concat -safe 0 -i "{lst}" -c copy "{video_only}"')

    # 探测视频轨与配音时长差，末帧定格补齐
    import wave
    w = wave.open(args.audio, "rb")
    target = w.getnframes() / w.getframerate()
    w.close()
    r = subprocess.run(f'"{ff}" -hide_banner -i "{video_only}" -f null - 2>&1 | grep Duration',
                       shell=True, capture_output=True, text=True)
    import re
    m = re.search(r"(\d+):(\d+):(\d+\.\d+)", r.stdout)
    vdur = int(m.group(1))*3600 + int(m.group(2))*60 + float(m.group(3)) if m else 0
    gap = target - vdur
    print(f"配音 {target:.2f}s | 视频 {vdur:.2f}s | 差 {gap:.2f}s")
    if gap > 0.1 and args.preview_sec == 0:
        last = work / "lastframe.jpg"
        run(f'"{ff}" -hide_banner -loglevel error -y -sseof -0.1 -i "{video_only}" '
            f'-frames:v 1 -vf "scale=1080:1920,setsar=1" "{last}"')
        tail = work / "tail.mp4"
        run(f'"{ff}" -hide_banner -loglevel error -y -loop 1 -framerate 30 -t {gap:.2f} '
            f'-i "{last}" {enc} "{tail}"')
        lst2 = work / "concat2.txt"
        with open(lst2, "w") as f:
            f.write(f"file '{os.path.abspath(video_only)}'\n")
            f.write(f"file '{os.path.abspath(tail)}'\n")
        padded = work / "video_padded.mp4"
        run(f'"{ff}" -hide_banner -loglevel error -y -f concat -safe 0 -i "{lst2}" -c copy "{padded}"')
        video_track = padded
    else:
        video_track = video_only

    audio_track = args.audio
    if args.preview_sec > 0:
        audio_track = work / "audio_preview.m4a"
        run(f'"{ff}" -hide_banner -loglevel error -y -i "{args.audio}" -t {args.preview_sec} '
            f'-c:a aac -b:a 128k "{audio_track}"')

    print("混入配音 + 输出成片...")
    run(f'"{ff}" -hide_banner -loglevel error -y -i "{video_track}" -i "{audio_track}" '
        f'-map 0:v:0 -map 1:a:0 -c:v copy -c:a aac -b:a 160k -shortest "{args.out}"')
    sz = os.path.getsize(args.out) / 1024 / 1024
    r = subprocess.run(f'"{ff}" -hide_banner -i "{args.out}" -f null - 2>&1 | grep Duration',
                       shell=True, capture_output=True, text=True)
    print(f"完成: {args.out} | {sz:.1f} MB | {len(shots)} 片段 | {r.stdout.strip()}")

if __name__ == "__main__":
    main()
