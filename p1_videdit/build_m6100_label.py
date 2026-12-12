#!/usr/bin/env python3
"""构建 M6100 全镜头打标 + 人脸检测 Notebook。
对 136 个镜头中点帧做 CLIP 打标，并单独做人脸置信度打分，供本地过滤"不要人脸"的镜头。
CPU 运行，零 GPU 配额。素材走 SharePoint 服务器相对路径直链（已实测可匿名下载）。"""
import json
from pathlib import Path
BASE = Path(__file__).resolve().parent
mids = json.load(open(BASE / "shot_output_m6100" / "shot_midpoints.json"))

BASE_URL = "https://tenant.sharepoint.com/personal/example_user/Documents/"
FOLDER = "%E4%B8%AD%E8%BD%AC%E6%96%87%E4%BB%B6/M6100/"  # 中转文件/M6100
SOURCES = ["IMG_8723.MOV", "IMG_8724.MOV", "IMG_8725.MOV"]
URLS = {n: BASE_URL + FOLDER + n + "?download=1" for n in SOURCES}

IDS = [m["id"] for m in mids]
TIMES = [m["t"] for m in mids]
SRC = [m["source"] for m in mids]

# 自行车 M6100 场景词表 + 人脸标签（最后一类用于过滤）
VOCAB = [
    "close-up of bicycle rear derailleur and cassette",       # 0 后拨+飞轮
    "bicycle chain and gear teeth close-up",                   # 1 链条/齿片
    "hands installing bicycle cassette with tool",             # 2 手装飞轮/工具
    "bicycle rear wheel and spokes",                           # 3 后轮/辐条
    "shimano derailleur shifter and cable",                    # 4 指拨/线管
    "orange work gloves holding bicycle parts",                # 5 橙色手套
    "bicycle drivetrain maintenance on floor",                 # 6 地面维修全景
    "bicycle frame and handlebar",                             # 7 车架/车把
    "tools screwdriver and wrench on the ground",              # 8 工具/地面
    "clear close-up of a human face looking at camera",         # 9 人脸（过滤用）
]

cells = []
def md(t):
    cells.append({"cell_type":"markdown","id":"m%02d"%len(cells),"metadata":{},
                  "source":[l+"\n" for l in t.split("\n")]})
def code(t):
    lines=t.split("\n")
    cells.append({"cell_type":"code","id":"c%02d"%len(cells),"metadata":{},
                  "execution_count":None,"outputs":[],
                  "source":[l+"\n" for l in lines[:-1]]+[lines[-1]]})

md("# M6100 全镜头打标 + 人脸过滤\n\n"
   "对 136 个镜头中点帧做 CLIP 打标，单独输出人脸置信度。CPU 运行，零 GPU 配额。")

md("## 1. 下载三个视频 + 抽 136 个镜头中点帧")
code('''import requests, time, os, subprocess, glob, json
os.makedirs("/kaggle/temp", exist_ok=True)
URLS = %s
SHARE_PAGE = "https://tenant.sharepoint.com/:f:/g/personal/example_user/<SHARE_TOKEN>?e=<PASSCODE>"
IDS = %s
TIMES = %s
SRC = %s
# 先 GET 文件夹分享页拿 FedAuth cookie（Kaggle 直连文件路径会 403）
s = requests.Session()
s.headers.update({"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/120 Safari/537.36"})
r0 = s.get(SHARE_PAGE, timeout=120, allow_redirects=True)
print("share page:", r0.status_code, "| FedAuth cookie:", "FedAuth" in s.cookies)
# 分享页非 200 也继续：文件路径直链带浏览器 UA 即可访问
VIDEO_DIR = "/kaggle/temp/videos"
os.makedirs(VIDEO_DIR, exist_ok=True)
t0 = time.time()
for name, url in URLS.items():
    dest = VIDEO_DIR + "/" + name
    if os.path.exists(dest) and os.path.getsize(dest) > 1000000:
        print("reuse cached:", name); continue
    with s.get(url, timeout=1800, stream=True) as r:
        if r.status_code != 200: raise SystemExit("download failed " + name + " HTTP " + str(r.status_code))
        with open(dest, "wb") as f:
            for c in r.iter_content(chunk_size=1024*1024):
                if c: f.write(c)
    print("downloaded:", name, round(os.path.getsize(dest)/1024/1024,1), "MB")
print("download elapsed:", round(time.time()-t0,1), "s")

FRAME_DIR = "/kaggle/temp/shotframes"
os.makedirs(FRAME_DIR, exist_ok=True)
n_ok = 0
for i, t in enumerate(TIMES):
    out = FRAME_DIR + "/s%%03d.jpg" %% i
    src = VIDEO_DIR + "/" + SRC[i]
    subprocess.run(["ffmpeg","-hide_banner","-loglevel","error","-y",
                    "-ss",str(t),"-i",src,"-frames:v","1","-vf","scale=320:-2",out],
                   capture_output=True, text=True)
    if os.path.exists(out): n_ok += 1
print("frames extracted:", n_ok, "| expected:", len(IDS))''' % (
    json.dumps(URLS), json.dumps(IDS), json.dumps(TIMES), json.dumps(SRC)))

md("## 2. 加载 CLIP")
code('''import subprocess, sys, time
for pkg in ["transformers","torch"]:
    subprocess.run([sys.executable,"-m","pip","install","-q",pkg],capture_output=True,text=True)
from transformers import CLIPModel, CLIPProcessor
import torch
t0=time.time()
model = CLIPModel.from_pretrained("openai/clip-vit-base-patch32")
processor = CLIPProcessor.from_pretrained("openai/clip-vit-base-patch32")
model.eval()
print("CLIP loaded in", round(time.time()-t0,1), "s | device: cpu")''')

md("## 3. 全镜头打标 + 人脸置信度 + 边缘人脸粗筛")
code('''from PIL import Image
import glob, numpy as np
VOCAB = %s
FACE_IDX = 9
FRAME_DIR = "/kaggle/temp/shotframes"
frames = sorted(glob.glob(FRAME_DIR + "/*.jpg"))
print("frames:", len(frames))

def face_edge_score(img):
    """边缘区域肉色比例粗筛：人脸若在画面边缘入镜，肉色像素会偏高。
    注意：这是启发式辅助信号，最终以 CLIP face 标签分数为主。"""
    a = np.asarray(img.convert("RGB")).astype(int)
    h, w = a.shape[:2]
    r, g, b = a[:,:,0], a[:,:,1], a[:,:,2]
    skin = (r > 95) & (g > 40) & (b > 20) & (r > g) & (r > b) & ((r - np.minimum(g,b)) > 15)
    # 只看上/左/右各 25%% 边缘带，忽略中心（手部操作在中心）
    edge = np.zeros_like(skin)
    ew = int(w*0.25); eh = int(h*0.25)
    edge[:, :ew] = True; edge[:, -ew:] = True; edge[:eh, :] = True
    return float(skin[edge].mean()) if edge.any() else 0.0

results = {}
for i, path in enumerate(frames):
    img = Image.open(path)
    inputs = processor(text=VOCAB, images=img, return_tensors="pt", padding=True)
    with torch.no_grad():
        out = model(**inputs)
    probs = out.logits_per_image.softmax(dim=1)[0].numpy()
    top3 = sorted(range(len(VOCAB)), key=lambda j: -probs[j])[:3]
    results[IDS[i]] = {
        "top": [{"label": VOCAB[j], "score": round(float(probs[j]), 4)} for j in top3],
        "face_score": round(float(probs[FACE_IDX]), 4),
        "skin_edge": round(face_edge_score(img), 4),
        "source": SRC[i],
    }
    if (i+1) %% 20 == 0: print("tagged", i+1, "/", len(frames))
out_path = "/kaggle/working/shot_labels_m6100.json"
with open(out_path, "w") as f:
    json.dump({"schema":"videdit-shotlabels/2", "vocab":VOCAB,
               "face_idx":FACE_IDX, "shots":results}, f, ensure_ascii=False, indent=2)
print("wrote", out_path, "| bytes:", os.path.getsize(out_path))
# 人脸风险摘要
risky = [(k, v["face_score"], v["skin_edge"]) for k,v in results.items()
         if v["face_score"] > 0.25 or v["skin_edge"] > 0.35]
print("face-risk shots:", len(risky), "| sample:", risky[:8])''' % json.dumps(VOCAB))

md("## 4. 清理 scratchpad")
code('''import shutil, os
for p in ["/kaggle/temp/videos", "/kaggle/temp/shotframes"]:
    if os.path.isdir(p): shutil.rmtree(p)
print("TEMP cleared | WORK files:", os.listdir("/kaggle/working"))''')

nb = {"cells": cells, "metadata": {
    "kernelspec": {"display_name":"Python 3","language":"python","name":"python3"},
    "kaggle": {"isGpuEnabled": False, "isInternetEnabled": True,
               "language":"python", "machineShape":"Cpu"}},
    "nbformat": 4, "nbformat_minor": 5}
out = BASE / "m6100_label.ipynb"
with open(out, "w") as f:
    json.dump(nb, f, ensure_ascii=False, indent=1)
print("built:", out, "| cells:", len(cells), "| shots:", len(IDS))
