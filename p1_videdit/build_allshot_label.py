#!/usr/bin/env python3
"""构建"全镜头打标"Notebook：对 83 个镜头中点帧统一 CLIP 打标，
输出 shot_id -> 语义标签，供本地脚本段落精确匹配。CPU 零 GPU 配额。"""
import json
from pathlib import Path
BASE = Path(__file__).resolve().parent
SHARE_URL = "https://tenant.sharepoint.com/:v:/g/personal/example_user/<SHARE_TOKEN>?e=<PASSCODE>"
mids = json.load(open(BASE / "shot_midpoints.json"))
TIMES = [round(m["t"], 2) for m in mids]
IDS = [m["id"] for m in mids]

# LED 场景专用词表（英文避免 CLIP 翻译损失）+ 抽象概念兜底
VOCAB = [
    "close-up of LED display module rear side",
    "flat ribbon cable and HUB75 connector on module",
    "red and black power cables connected to module",
    "receiving card circuit board with chips",
    "power supply unit for LED screen",
    "using a power drill to assemble module",
    "pile of LED modules scattered on the floor",
    "hands wiring and connecting components",
    "person assembling LED screen on site",
    "electronic circuit board macro view",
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

md("# P2 全镜头打标 — 为脚本匹配准备镜头语义\n\n"
   "对 83 个镜头中点帧统一 CLIP 打标，输出 shot_id → top 标签。"
   "CPU 运行，零 GPU 配额。")

md("## 1. 下载真实视频 + 抽 83 个镜头中点帧")
code('''import requests, time, os, subprocess, glob
os.makedirs("/kaggle/temp", exist_ok=True)
SHARE_URL = %s
DOWNLOAD_URL = SHARE_URL.split("?")[0] + "?download=1"
VIDEO = "/kaggle/temp/led_wiring.MOV"
s = requests.Session()
t0 = time.time()
r1 = s.get(SHARE_URL, timeout=60, allow_redirects=True)
if r1.status_code != 200 or "FedAuth" not in s.cookies:
    raise SystemExit("SharePoint preview failed - check sharing = Anyone with link")
with s.get(DOWNLOAD_URL, timeout=1800, stream=True) as r2:
    if r2.status_code != 200: raise SystemExit("download HTTP " + str(r2.status_code))
    with open(VIDEO, "wb") as f:
        for c in r2.iter_content(chunk_size=1024*1024):
            if c: f.write(c)
print("downloaded MB:", round(os.path.getsize(VIDEO)/1024/1024,1),
      "| elapsed:", round(time.time()-t0,1),"s")

IDS = %s
TIMES = %s
FRAME_DIR = "/kaggle/temp/shotframes"
os.makedirs(FRAME_DIR, exist_ok=True)
for i, t in enumerate(TIMES):
    out = FRAME_DIR + "/s%%03d.jpg" %% i
    subprocess.run(["ffmpeg","-hide_banner","-loglevel","error","-y",
                    "-ss",str(t),"-i",VIDEO,"-frames:v","1","-vf","scale=320:-2",out],
                   capture_output=True, text=True)
frames = sorted(glob.glob(FRAME_DIR + "/*.jpg"))
print("frames extracted:", len(frames), "| expected:", len(IDS))''' % (
    json.dumps(SHARE_URL), json.dumps(IDS), json.dumps(TIMES)))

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
print("CLIP loaded:", round(time.time()-t0,1),"s")''')

md("## 3. 全镜头打标")
code('''VOCAB = %s
from PIL import Image
results = {}
t0 = time.time()
with torch.no_grad():
    for i, p in enumerate(frames):
        img = Image.open(p).convert("RGB")
        inputs = processor(text=VOCAB, images=img, return_tensors="pt",
                           padding=True, truncation=True)
        probs = model(**inputs).logits_per_image.softmax(dim=-1)[0].numpy()
        order = probs.argsort()[::-1][:3]
        top = [{"label":VOCAB[j],"score":round(float(probs[j]),4)} for j in order]
        results[IDS[i]] = {"t":TIMES[i], "top":top}
print("tagged:", len(results), "| elapsed:", round(time.time()-t0,1),"s")
for k in list(results)[:5]:
    print(k, "->", results[k]["top"][0]["label"], results[k]["top"][0]["score"])''' % json.dumps(VOCAB))

md("## 4. 写出结果 + 清理 scratchpad")
code('''import json, shutil
out = {"schema":"videdit-shotlabels/1","vocab":VOCAB,
       "source":"SharePoint real LED-wiring video","shots":results}
with open("/kaggle/working/shot_labels.json","w") as f:
    json.dump(out,f,ensure_ascii=False,indent=2)
shutil.rmtree("/kaggle/temp",ignore_errors=True)
os.makedirs("/kaggle/temp",exist_ok=True)
print("wrote shot_labels.json | shots:",len(results),"| TEMP cleaned")''')

nb={"cells":cells,
    "metadata":{"kernelspec":{"display_name":"Python 3","language":"python","name":"python3"},
                "language_info":{"name":"python","version":"3.11"},
                "kaggle":{"accelerator":"none","isGpuEnabled":False,
                          "isInternetEnabled":True,"language":"python","sourceType":"notebook"}},
    "nbformat":4,"nbformat_minor":5}
out=BASE/"allshot_label.ipynb"
out.write_text(json.dumps(nb,ensure_ascii=False)+"\n",encoding="utf-8")
print("wrote",out,"| cells:",len(cells),"| shots:",len(IDS))
