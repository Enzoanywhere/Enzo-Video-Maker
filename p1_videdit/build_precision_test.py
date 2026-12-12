#!/usr/bin/env python3
"""Build a Kaggle CPU notebook that (1) downloads the real SharePoint video,
(2) extracts key frames, (3) CLIP-tags them with a domain-specific vocabulary.

This validates two things in one run: SharePoint download path + tagging
precision on real LED-wiring footage. Zero GPU quota.
"""
import json
from pathlib import Path

BASE = Path(__file__).resolve().parent
SHARE_URL = "https://tenant.sharepoint.com/:v:/g/personal/example_user/<SHARE_TOKEN>?e=<PASSCODE>"
TIMES = [5, 30, 60, 100, 140, 180, 220, 260, 300, 340, 380]

VOCAB = [
    "hands wiring LED display modules",
    "back side of LED matrix modules",
    "flat ribbon cable connected to module",
    "red and black power cables",
    "receiving card circuit board",
    "power supply unit for LED screen",
    "pile of LED modules on the floor",
    "using a power drill on module",
    "close-up of electronic circuit board",
    "person assembling LED screen",
]

cells = []
def md(t):
    cells.append({"cell_type": "markdown", "id": "m%02d" % len(cells), "metadata": {},
                  "source": [l + "\n" for l in t.split("\n")]})
def code(t):
    lines = t.split("\n")
    cells.append({"cell_type": "code", "id": "c%02d" % len(cells), "metadata": {},
                  "execution_count": None, "outputs": [],
                  "source": [l + "\n" for l in lines[:-1]] + [lines[-1]]})

md("# P1 实证 — SharePoint 下载 + CLIP 真实素材精度\n\n"
   "一次运行验证两件事：① SharePoint 匿名下载（预览页拿 FedAuth cookie → `?download=1`）；"
   "② CLIP 对 LED 接线真实帧的识别精度。CPU 运行，零 GPU 配额。")

md("## 1. 从 SharePoint 下载真实视频到 scratchpad")
code('''import requests, time, os
os.makedirs("/kaggle/temp", exist_ok=True)
SHARE_URL = %s
DOWNLOAD_URL = SHARE_URL.split("?")[0] + "?download=1"
VIDEO = "/kaggle/temp/led_wiring.MOV"
s = requests.Session()
t0 = time.time()
r1 = s.get(SHARE_URL, timeout=60, allow_redirects=True)
print("preview:", r1.status_code, "| cookies:", list(s.cookies.keys()))
if r1.status_code != 200 or "FedAuth" not in s.cookies:
    raise SystemExit("SharePoint preview did not yield FedAuth cookie - check sharing = Anyone")
with s.get(DOWNLOAD_URL, timeout=1800, stream=True) as r2:
    print("download HTTP:", r2.status_code, "| type:", r2.headers.get("content-type"),
          "| len:", r2.headers.get("content-length"))
    if r2.status_code != 200:
        raise SystemExit("download failed: " + str(r2.status_code))
    r2.raise_for_status()
    with open(VIDEO, "wb") as f:
        for chunk in r2.iter_content(chunk_size=1024*1024):
            if chunk: f.write(chunk)
size = os.path.getsize(VIDEO)
print("downloaded bytes:", size, "| MB:", round(size/1024/1024, 1),
      "| elapsed:", round(time.time()-t0, 1), "s")
if size < 10*1024*1024:
    raise SystemExit("downloaded file too small")''' % json.dumps(SHARE_URL))

md("## 2. ffmpeg 抽取关键帧（自动处理 -90° 旋转）")
code('''import subprocess, glob, os
TIMES = %s
FRAME_DIR = "/kaggle/temp/rframes"
os.makedirs(FRAME_DIR, exist_ok=True)
for t in TIMES:
    out = FRAME_DIR + "/t%%d.jpg" %% t
    r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                        "-ss", str(t), "-i", VIDEO, "-frames:v", "1",
                        "-vf", "scale=360:-2", out], capture_output=True, text=True)
    if r.returncode:
        print("extract t=", t, "WARN:", r.stderr[-200:])
frames = sorted(glob.glob(FRAME_DIR + "/*.jpg"))
print("frames extracted:", len(frames))''' % json.dumps(TIMES))

md("## 3. 加载 CLIP")
code('''import subprocess, sys, time
for pkg in ["transformers", "torch"]:
    r = subprocess.run([sys.executable, "-m", "pip", "install", "-q", pkg],
                       capture_output=True, text=True)
    print("pip", pkg, "rc:", r.returncode)
from transformers import CLIPModel, CLIPProcessor
import torch
t0 = time.time()
model = CLIPModel.from_pretrained("openai/clip-vit-base-patch32")
processor = CLIPProcessor.from_pretrained("openai/clip-vit-base-patch32")
model.eval()
print("CLIP loaded:", round(time.time()-t0, 1), "s")''')

md("## 4. 逐帧打标（LED 专用词表）")
code('''VOCAB = %s
from PIL import Image
rows = []
with torch.no_grad():
    for p in frames:
        img = Image.open(p).convert("RGB")
        inputs = processor(text=VOCAB, images=img, return_tensors="pt",
                           padding=True, truncation=True)
        logits = model(**inputs).logits_per_image
        probs = logits.softmax(dim=-1)[0].numpy()
        order = probs.argsort()[::-1][:3]
        top = [(VOCAB[i], round(float(probs[i]), 4)) for i in order]
        rows.append({"frame": os.path.basename(p), "top": top})
        print(os.path.basename(p), "->", top)''' % json.dumps(VOCAB))

md("## 5. 写出结果 + 清理")
code('''import json, shutil
out = {"schema": "videdit-precision/1", "vocab": VOCAB,
       "source": "SharePoint real LED-wiring video", "results": rows}
with open("/kaggle/working/led_precision.json", "w") as f:
    json.dump(out, f, ensure_ascii=False, indent=2)
shutil.rmtree("/kaggle/temp", ignore_errors=True)
os.makedirs("/kaggle/temp", exist_ok=True)
print("wrote led_precision.json | frames:", len(rows), "| TEMP cleaned")''')

nb = {
    "cells": cells,
    "metadata": {
        "kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
        "language_info": {"name": "python", "version": "3.11"},
        "kaggle": {"accelerator": "none", "isGpuEnabled": False,
                   "isInternetEnabled": True, "language": "python", "sourceType": "notebook"},
    },
    "nbformat": 4, "nbformat_minor": 5,
}
out = BASE / "led_precision_v2.ipynb"
out.write_text(json.dumps(nb, ensure_ascii=False) + "\n", encoding="utf-8")
print("wrote", out, "| cells:", len(cells))
