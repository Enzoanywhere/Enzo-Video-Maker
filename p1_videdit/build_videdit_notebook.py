#!/usr/bin/env python3
"""Build a self-contained Kaggle Notebook from a videdit-task-pack/1 JSON.

Two stages, matching the three-part architecture:
  --stage label   : gdown material (or self-contained synthetic clips) -> CLIP
                    zero-shot tagging -> labels.json. Runs on CPU (zero GPU quota).
  --stage render  : gdown material + narration -> ffmpeg deterministic render
                    driven by EDL.shots -> final.mp4.

The generated Notebook is container-local: material lands in /kaggle/temp
(scratchpad, NOT counted against the 20GB /kaggle/working cap), and every cell
cleans scratchpad at the end. All cells carry an `id` (nbformat 4.5).

Usage:
  python build_videdit_notebook.py --pack schema/videdit-task-pack.example.json \
      --stage label --out label_run.ipynb
  python build_videdit_notebook.py --pack pack.json --stage render --out render_run.ipynb
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

BASE = Path(__file__).resolve().parent


class Cells:
    def __init__(self):
        self.items = []
        self.n = 0

    def _id(self):
        self.n += 1
        return "c%03d" % self.n

    def md(self, text):
        self.items.append({
            "cell_type": "markdown", "id": self._id(), "metadata": {},
            "source": [line + "\n" for line in text.split("\n")],
        })

    def code(self, text):
        lines = text.split("\n")
        src = [line + "\n" for line in lines[:-1]] + [lines[-1]]
        self.items.append({
            "cell_type": "code", "id": self._id(), "metadata": {},
            "execution_count": None, "outputs": [], "source": src,
        })


def py(v):
    """Python literal from a JSON value."""
    if isinstance(v, bool):
        return "True" if v else "False"
    return json.dumps(v, ensure_ascii=False)


# --------------------------------------------------------------------------
# Shared prelude: scratchpad helpers + gdown material acquisition
# --------------------------------------------------------------------------
PRELUDE = '''import os, subprocess, sys, glob, zipfile, time, shutil, json
WORK = "/kaggle/working"
TEMP = "/kaggle/temp"
os.makedirs(TEMP, exist_ok=True)
os.makedirs(WORK, exist_ok=True)

def tree_size(path):
    total = 0
    for root, dirs, files in os.walk(path):
        for f in files:
            try: total += os.path.getsize(os.path.join(root, f))
            except OSError: pass
    return total

def pip_install(pkg):
    r = subprocess.run([sys.executable, "-m", "pip", "install", "-q", pkg],
                       capture_output=True, text=True)
    if r.returncode != 0:
        print("pip install", pkg, "WARN:", r.stderr[-300:])
    else:
        print("pip install", pkg, "OK")

print("WORK initial:", tree_size(WORK), "bytes | TEMP initial:", tree_size(TEMP), "bytes")
print("cpu:", os.cpu_count())'''


def acquire_material_cell(pack, synthetic_fallback=True):
    """Material acquisition with three sources, in priority order:
       1. sharepointUrl  - single long video, downloaded via Session+FedAuth, then
                          split into scene clips by fixed interval (or ffmpeg scene detect)
       2. driveFileId    - zip pulled by gdown, extracted as multiple clips
       3. synthetic      - offline test clips (label stage only)
    """
    mat = pack["material"]
    sp_url = str(mat.get("sharepointUrl", "")).strip()
    fid = str(mat.get("driveFileId", "")).strip()
    zip_name = mat.get("zipName", "clips.zip")
    expected = int(mat.get("expectedEntries", 0))
    seg_sec = float(mat.get("segmentSec", 20))   # scene chunk length for long video
    proxy = int(mat.get("proxyResolution", 720))
    block = f'''SHARE_URL = {py(sp_url)}
DRIVE_ID = {py(fid)}
ZIP_NAME = {py(zip_name)}
EXPECTED = {expected}
SEG_SEC = {seg_sec}
PROXY = {proxy}
ZIP_PATH = TEMP + "/" + ZIP_NAME
MAT_DIR = TEMP + "/material"
os.makedirs(MAT_DIR, exist_ok=True)

def download_sharepoint(url, dest):
    import requests
    dl = url.split("?")[0] + "?download=1"
    s = requests.Session()
    r1 = s.get(url, timeout=60, allow_redirects=True)
    print("SP preview:", r1.status_code, "| cookies:", list(s.cookies.keys()))
    if r1.status_code != 200 or "FedAuth" not in s.cookies:
        raise SystemExit("SharePoint sharing must be set to 'Anyone with the link'")
    with s.get(dl, timeout=1800, stream=True) as r2:
        print("SP download:", r2.status_code, "| type:", r2.headers.get("content-type"),
              "| len:", r2.headers.get("content-length"))
        if r2.status_code != 200:
            raise SystemExit("SharePoint download failed: " + str(r2.status_code))
        r2.raise_for_status()
        t0 = time.time()
        with open(dest, "wb") as f:
            for chunk in r2.iter_content(chunk_size=1024*1024):
                if chunk: f.write(chunk)
    print("SP downloaded", os.path.getsize(dest), "bytes in", round(time.time()-t0,1), "s")

def download_drive(file_id, dest):
    import gdown
    gdown.download("https://drive.google.com/uc?id=" + file_id, dest, quiet=False, fuzzy=True)
    if not os.path.exists(dest) or os.path.getsize(dest) == 0:
        raise RuntimeError("gdown produced no file")
    print("Drive downloaded", os.path.getsize(dest), "bytes")

def split_video(video, outdir):
    # FFmpeg scene split into fixed-length proxy clips (rotation auto-applied).
    import subprocess
    probe = subprocess.run(["ffprobe","-v","error","-show_entries","format=duration",
                            "-of","default=nw=1:nk=1", video], capture_output=True, text=True)
    dur = float(probe.stdout.strip() or 0)
    print("source duration:", round(dur,1), "s | segment:", SEG_SEC, "s")
    n = 0
    t = 0.0
    while t < dur:
        seg = outdir + "/scene_%03d.mp4" % n
        r = subprocess.run(["ffmpeg","-hide_banner","-loglevel","error","-y",
                            "-ss", str(t), "-i", video, "-t", str(SEG_SEC),
                            "-vf", "scale=-2:" + str(PROXY),
                            "-an", "-c:v","libx264","-preset","veryfast","-crf","26", seg],
                           capture_output=True, text=True)
        if r.returncode == 0 and os.path.getsize(seg) > 0:
            n += 1
        else:
            print("split warn at", t, r.stderr[-150:])
        t += SEG_SEC
    return n

'''
    if synthetic_fallback:
        block += '''if SHARE_URL:
    VIDEO = TEMP + "/source_video" + (".MOV" if ".mov" in SHARE_URL.lower() else ".mp4")
    download_sharepoint(SHARE_URL, VIDEO)
    k = split_video(VIDEO, MAT_DIR)
    print("split into", k, "scene clips")
elif DRIVE_ID and not DRIVE_ID.startswith("REPLACE"):
    download_drive(DRIVE_ID, ZIP_PATH)
    with zipfile.ZipFile(ZIP_PATH) as zf:
        zf.extractall(MAT_DIR)
    print("material from Drive zip")
else:
    print("no source URL -> synthesizing labelled test clips in-container")
    from PIL import Image, ImageDraw
    specs = [
        ("clip_beach.mp4", (30, 120, 220), "BEACH SEA OCEAN", "sun"),
        ("clip_city.mp4", (90, 90, 100), "CITY SKYLINE BUILDINGS", "bars"),
        ("clip_food.mp4", (210, 110, 40), "FOOD COFFEE", "plate"),
        ("clip_forest.mp4", (40, 140, 60), "FOREST TREES NATURE", "trees"),
    ]
    for name, bg, text, motif in specs:
        img = Image.new("RGB", (640, 360), bg)
        d = ImageDraw.Draw(img)
        d.rectangle([40, 40, 600, 150], fill=tuple(max(0, c-40) for c in bg))
        d.text((60, 80), text, fill=(255, 255, 255))
        if motif == "sun":
            d.ellipse([480, 190, 600, 310], fill=(255, 230, 80))
            d.rectangle([0, 300, 640, 360], fill=(240, 220, 150))
        elif motif == "bars":
            for x in range(40, 600, 90):
                d.rectangle([x, 200, x+60, 340], fill=(160, 170, 190))
        elif motif == "plate":
            d.ellipse([240, 190, 400, 330], fill=(245, 245, 235))
            d.ellipse([280, 220, 360, 300], fill=(120, 70, 30))
        elif motif == "trees":
            for x in range(60, 600, 110):
                d.rectangle([x+20, 250, x+40, 340], fill=(90, 60, 30))
                d.ellipse([x, 180, x+60, 270], fill=(20, 100, 40))
        img.save(MAT_DIR + "/" + name.replace(".mp4", ".png"))
    print("synthetic PNG frames written:", sorted(os.listdir(MAT_DIR)))
'''
    else:
        block += '''if SHARE_URL:
    VIDEO = TEMP + "/source_video.MOV"
    download_sharepoint(SHARE_URL, VIDEO)
    k = split_video(VIDEO, MAT_DIR)
    print("split into", k, "scene clips")
elif DRIVE_ID and not DRIVE_ID.startswith("REPLACE"):
    download_drive(DRIVE_ID, ZIP_PATH)
    with zipfile.ZipFile(ZIP_PATH) as zf:
        zf.extractall(MAT_DIR)
else:
    raise SystemExit("render stage needs sharepointUrl or driveFileId")
'''
    block += '''
clips = [p for p in sorted(glob.glob(MAT_DIR + "/*"))
         if p.lower().endswith((".mp4", ".mov", ".png", ".jpg", ".jpeg", ".webm"))]
print("clip count:", len(clips), "| expected:", EXPECTED)
if not clips:
    raise SystemExit("no clips found after acquisition")'''
    return block


def build_label(cells, pack):
    vis = pack["vision"]
    md_head = (
        "# P1 · Stage 1 — CLIP 素材内容识别\n\n"
        "验证 AI 识别素材内容这一层：gdown 拉素材（或自包含合成片段）→ "
        "CLIP zero-shot 对候选标签打标 → 输出 `labels.json`。\n\n"
        "本 Notebook 走 CPU，**不消耗 GPU 配额**；CLIP base 对少量帧推理在 CPU 上可完成。"
    )
    cells.md(md_head)
    cells.md("## 0. 环境自检")
    cells.code(PRELUDE)

    cells.md("## 1. 获取素材（gdown → scratchpad，合成兜底）")
    cells.code(acquire_material_cell(pack, synthetic_fallback=True))

    cells.md("## 2. 安装并加载 CLIP（openai/clip-vit-base-patch32，约 600MB）")
    cells.code('''try:
    import transformers, torch
    print("transformers", transformers.__version__, "| torch", torch.__version__)
except ImportError:
    pip_install("transformers")
    pip_install("torch")
from transformers import CLIPModel, CLIPProcessor
MODEL_ID = __MODEL__
DEVICE = __DEVICE__
if DEVICE == "auto":
    DEVICE = "cuda" if __import__("torch").cuda.is_available() else "cpu"
print("device:", DEVICE, "| model:", MODEL_ID)
t0 = time.time()
model = CLIPModel.from_pretrained(MODEL_ID).to(DEVICE)
processor = CLIPProcessor.from_pretrained(MODEL_ID)
model.eval()
print("CLIP loaded in", round(time.time()-t0, 1), "s")'''.replace("__MODEL__", py(vis.get("model", "openai/clip-vit-base-patch32")))
              .replace("__DEVICE__", py(vis.get("device", "auto"))))

    cells.md("## 3. 逐片段抽帧 + zero-shot 打标")
    cells.code('''import torch
from PIL import Image
LABELS = __LABELS__
TOPK = __TOPK__
MINSCORE = __MINSCORE__
FPF = __FPF__
results = []
with torch.no_grad():
    for path in clips:
        name = os.path.basename(path)
        frames = []
        if path.lower().endswith((".png", ".jpg", ".jpeg")):
            frames = [Image.open(path).convert("RGB")]
        else:
            # video: use ffmpeg to extract stills into scratchpad
            outdir = TEMP + "/frames_" + name.replace(".", "_")
            os.makedirs(outdir, exist_ok=True)
            cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                   "-i", path, "-vf", "fps=%d" % FPF, outdir + "/f_%%03d.jpg"]
            r = subprocess.run(cmd, capture_output=True, text=True)
            if r.returncode == 0:
                frames = [Image.open(f).convert("RGB")
                          for f in sorted(glob.glob(outdir + "/f_*.jpg"))][:FPF]
            if not frames:
                frames = [Image.new("RGB", (224, 224), (128, 128, 128))]
        # average probabilities across sampled frames
        inputs = processor(text=LABELS, images=frames, return_tensors="pt",
                           padding=True, truncation=True).to(DEVICE)
        logits = model(**inputs).logits_per_image
        probs = logits.softmax(dim=-1).mean(dim=0).cpu().numpy()
        order = probs.argsort()[::-1][:TOPK]
        tags = [{"label": LABELS[i], "score": round(float(probs[i]), 4)}
                for i in order if float(probs[i]) >= MINSCORE]
        results.append({"clip": name, "top": tags})
        print(name, "->", [(t["label"], t["score"]) for t in tags])'''.replace("__LABELS__", py(vis.get("labels", [])))
              .replace("__TOPK__", py(int(vis.get("topK", 3))))
              .replace("__MINSCORE__", py(float(vis.get("minScore", 0.0))))
              .replace("__FPF__", py(int(vis.get("framesPerClip", 1)))))

    cells.md("## 4. 写出 labels.json（供本地 LLM 生成 EDL）")
    cells.code('''LABELS_PATH = WORK + "/labels.json"
with open(LABELS_PATH, "w") as f:
    json.dump({"schema": "videdit-labels/1", "model": MODEL_ID,
               "results": results}, f, ensure_ascii=False, indent=2)
print("wrote", LABELS_PATH, os.path.getsize(LABELS_PATH), "bytes")''')

    cells.md("## 5. 清理 scratchpad（版本快照保持干净）")
    cells.code('''shutil.rmtree(TEMP, ignore_errors=True)
os.makedirs(TEMP, exist_ok=True)
print("TEMP bytes after cleanup:", tree_size(TEMP))
print("WORK files:", sorted(os.listdir(WORK)))
print("=" * 50)
print("P1 LABEL STAGE: PASS | clips tagged:", len(results), "| labels.json ready")
print("=" * 50)''')


def build_render(cells, pack):
    cells.md("# P1 · Stage 3 — EDL 驱动渲染\n\n"
             "按 `edl.shots` 从素材裁剪片段、转场、拼接配音，确定性渲染 `final.mp4`。"
             "素材与配音走 `/kaggle/temp`，成品落 `/kaggle/working`。")
    cells.md("## 0. 环境自检")
    cells.code(PRELUDE)

    cells.md("## 1. 获取素材（gdown → scratchpad，必须真实 Drive id）")
    cells.code(acquire_material_cell(pack, synthetic_fallback=False))

    cells.md("## 2. 获取配音 WAV")
    nar = pack["narration"]
    wav = nar.get("wav", {})
    b64 = str(wav.get("uploadedB64", "")).strip()
    fid = str(wav.get("driveFileId", "")).strip()
    path = wav.get("path", "/kaggle/temp/narration.wav")
    if b64:
        chunks = [b64[i:i + 96000] for i in range(0, len(b64), 96000)]
        for i, ch in enumerate(chunks):
            cells.code(f'NARR_B64_{i} = "{ch}"')
        cells.code('''import base64
_b64 = "".join(globals()[f"NARR_B64_{i}"] for i in range(__N__))
NARR = __PATH__
with open(NARR, "wb") as f:
    f.write(base64.b64decode(_b64))
print("narration bytes:", os.path.getsize(NARR))'''.replace("__N__", str(len(chunks))).replace("__PATH__", py(path)))
    else:
        cells.code('''if not __FID__:
    raise SystemExit("render stage needs narration wav: driveFileId or uploadedB64")
download_drive(__FID__, __PATH__)
print("narration bytes:", os.path.getsize(__PATH__))'''.replace("__FID__", py(fid)).replace("__PATH__", py(path)))

    edl = pack["edl"]
    cells.md("## 3. 校验 EDL 并按 shot 渲染")
    cells.code('''SHOTS = __SHOTS__
FPS = __FPS__
W, H = __RES__
MAXSEC = __MAXSEC__
if not SHOTS:
    raise SystemExit("EDL.shots is empty - generate + review it locally first")
print("shots:", len(SHOTS), "| fps:", FPS, "| res:", W, "x", H, "| cap:", MAXSEC, "s")
total = sum(float(s["narrationOut"]) - float(s["narrationIn"]) for s in SHOTS)
if total > MAXSEC:
    raise SystemExit("EDL total %.1fs exceeds targetMaxSec %ds" % (total, MAXSEC))
print("EDL total duration:", round(total, 2), "s")'''.replace("__SHOTS__", py(edl.get("shots", [])))
              .replace("__FPS__", py(int(edl.get("fps", 30))))
              .replace("__RES__", py(edl.get("resolution", [1920, 1080])))
              .replace("__MAXSEC__", py(int(edl.get("targetMaxSec", 600)))))

    cells.code('''seg_dir = TEMP + "/segments"
os.makedirs(seg_dir, exist_ok=True)
list_path = TEMP + "/concat.txt"
cut_list = []
for i, shot in enumerate(SHOTS):
    clip_path = None
    for p in clips:
        if os.path.basename(p) == shot["clip"]:
            clip_path = p
            break
    if not clip_path:
        raise SystemExit("shot %d: clip not found: %s" % (i, shot["clip"]))
    dur = float(shot["clipOut"]) - float(shot["clipIn"])
    if dur <= 0:
        raise SystemExit("shot %d: non-positive clip duration" % i)
    seg = seg_dir + "/seg_%03d.mp4" % i
    vf = "scale=%d:%d:force_original_aspect_ratio=decrease,pad=%d:%d:(ow-iw)/2:(oh-ih)/2,fps=%d" % (W, H, W, H, FPS)
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
           "-ss", str(shot["clipIn"]), "-i", clip_path, "-t", str(dur),
           "-vf", vf, "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", seg]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        raise SystemExit("ffmpeg cut failed on shot %d: %s" % (i, r.stderr[-400:]))
    cut_list.append(seg)
    print("rendered shot", i, shot["clip"], round(dur, 2), "s")

with open(list_path, "w") as f:
    for seg in cut_list:
        f.write("file '" + seg + "'\\n")
silent = TEMP + "/silent_video.mp4"
r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                    "-f", "concat", "-safe", "0", "-i", list_path,
                    "-c", "copy", silent], capture_output=True, text=True)
if r.returncode:
    raise SystemExit("ffmpeg concat failed: " + r.stderr[-400:])
print("concatenated video:", os.path.getsize(silent), "bytes")''')

    cells.md("## 4. 混入配音 → final.mp4")
    cells.code('''FINAL = WORK + "/final.mp4"
r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                    "-i", silent, "-i", NARR,
                    "-map", "0:v:0", "-map", "1:a:0",
                    "-c:v", "copy", "-c:a", "aac", "-shortest",
                    "-movflags", "+faststart", FINAL],
                   capture_output=True, text=True)
if r.returncode:
    raise SystemExit("ffmpeg mux failed: " + r.stderr[-400:])
print("final.mp4:", os.path.getsize(FINAL), "bytes")''')

    cells.md("## 5. 清理 scratchpad + 校验成品")
    cells.code('''probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                       "format=duration", "-of", "default=nw=1:nk=1", FINAL],
                      capture_output=True, text=True)
print("final duration:", probe.stdout.strip() or "n/a", "s")
shutil.rmtree(TEMP, ignore_errors=True)
os.makedirs(TEMP, exist_ok=True)
print("TEMP bytes after cleanup:", tree_size(TEMP))
print("WORK files:", sorted(os.listdir(WORK)))
print("=" * 50)
print("P1 RENDER STAGE: PASS | final.mp4 ready")
print("=" * 50)''')


def make_notebook(pack, stage):
    cells = Cells()
    if stage == "label":
        build_label(cells, pack)
        gpu = False
    elif stage == "render":
        build_render(cells, pack)
        gpu = False  # ffmpeg + CLIP-free render needs no GPU; change if a VLM gate is added
    else:
        raise SystemExit("unknown stage: " + stage)
    return {
        "cells": cells.items,
        "metadata": {
            "kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
            "language_info": {"name": "python", "version": "3.11"},
            "kaggle": {"accelerator": "nvidiaTeslaT4" if gpu else "none",
                       "isGpuEnabled": gpu, "isInternetEnabled": True,
                       "language": "python", "sourceType": "notebook"},
        },
        "nbformat": 4, "nbformat_minor": 5,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pack", required=True, type=Path)
    ap.add_argument("--stage", required=True, choices=["label", "render"])
    ap.add_argument("--out", default=None, type=Path)
    args = ap.parse_args()

    pack = json.loads(args.pack.read_text(encoding="utf-8"))
    if pack.get("schema") != "videdit-task-pack/1":
        raise SystemExit("unexpected schema: %r" % pack.get("schema"))
    out = args.out or BASE / ("%s_run.ipynb" % args.stage)
    nb = make_notebook(pack, args.stage)
    out.write_text(json.dumps(nb, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    ids = [c.get("id") for c in nb["cells"]]
    assert len(ids) == len(set(ids)), "duplicate cell ids"
    print("wrote", out, "| stage:", args.stage, "| cells:", len(nb["cells"]),
          "| gpu:", nb["metadata"]["kaggle"]["isGpuEnabled"])


if __name__ == "__main__":
    main()
