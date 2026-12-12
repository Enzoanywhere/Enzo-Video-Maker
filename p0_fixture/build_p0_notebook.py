#!/usr/bin/env python3
"""Build the P0 path-verification Kaggle notebook.

Goal: prove the素材通路 end-to-end inside a Kaggle container:
  1. gdown can download a Drive zip into /kaggle/temp (scratchpad, NOT 20GB-capped)
  2. unzip lands in scratchpad and /kaggle/working stays small
  3. cleanup removes all traces; /kaggle/working has no large residue

The notebook is fully self-contained: it can synthesize its own 100MB fixture
if no real Drive file_id is supplied, so the path logic is verified even without
a live Drive link. Supply --drive-id to additionally prove the real gdown hop.

Usage:
  python build_p0_notebook.py                          # synthetic fixture mode
  python build_p0_notebook.py --drive-id FILE_ID       # + real gdown hop
"""
import argparse, json
from pathlib import Path

BASE = Path(__file__).resolve().parent
OUT = BASE / "p0_path_check.ipynb"

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--drive-id", default="", help="Google Drive file id of a ~100MB zip")
    ap.add_argument("--probe-file-id", default="", help="public Drive file id to prove the gdown hop")
    args = ap.parse_args()
    drive_id = args.drive_id.strip()
    probe_id = args.probe_file_id.strip()

    cells = []
    def md(t):
        cells.append({"cell_type": "markdown", "metadata": {},
                      "source": [l + "\n" for l in t.split("\n")]})
    def code(t):
        lines = t.split("\n")
        cells.append({"cell_type": "code", "metadata": {}, "execution_count": None,
                      "outputs": [], "source": [l + "\n" for l in lines[:-1]] + [lines[-1]]})

    md("# P0 · 素材通路验证（gdown → scratchpad → 清理）\n\n"
       "验证三件事：① gdown 能把 Drive 的 zip 拉进容器；"
       "② 解压落在 `/kaggle/temp`（scratchpad，不计入 20GB）；"
       "③ 清理后 `/kaggle/working` 无大文件残留。\n\n"
       "本 Notebook 用 CPU 跑，**不消耗 GPU 配额**。")

    md("## 0. 环境自检")
    code('''import os, shutil, subprocess, sys, glob, zipfile, time
WORK = "/kaggle/working"
TEMP = "/kaggle/temp"
os.makedirs(TEMP, exist_ok=True)
def tree_size(path):
    total = 0
    for root, dirs, files in os.walk(path):
        for f in files:
            try: total += os.path.getsize(os.path.join(root, f))
            except OSError: pass
    return total
print("cpu:", os.cpu_count())
print("WORK initial bytes:", tree_size(WORK))
print("TEMP initial bytes:", tree_size(TEMP))
print("writable TEMP:", os.access(TEMP, os.W_OK))''')

    if probe_id:
        md("## 0b. 真实 gdown 跳验证（公开测试文件）\n\n"
           "下载一个公开 Drive 文件到 scratchpad，验证 gdown 通路确实可用，随后清理。")
        code('''PROBE_ID = "__PROBE_ID__"
PROBE_PATH = TEMP + "/gdown_probe.npy"
try:
    import gdown
except ImportError:
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "gdown"], check=True)
    import gdown
t0 = time.time()
gdown.download("https://drive.google.com/uc?id=" + PROBE_ID, PROBE_PATH, quiet=False)
elapsed = time.time() - t0
probe_bytes = os.path.getsize(PROBE_PATH) if os.path.exists(PROBE_PATH) else 0
print("GDOWN PROBE: id=%s bytes=%d elapsed=%.1fs" % (PROBE_ID, probe_bytes, elapsed))
assert probe_bytes > 1024 * 1024, "gdown downloaded too little -> hop not verified"
os.remove(PROBE_PATH)
print("GDOWN HOP VERIFIED")'''.replace("__PROBE_ID__", probe_id))

    md("## 1. 获取素材 zip（真实 gdown 或本地合成）\n\n"
       "有 `--drive-id` 时走真实 gdown；否则容器内合成 100MB 测试 zip，保证通路逻辑可验证。")
    code('''DRIVE_ID = "__DRIVE_ID__"
ZIP_PATH = TEMP + "/p0_clips_100MB.zip"
mode = "gdown" if DRIVE_ID else "synthetic"
print("mode:", mode, "| DRIVE_ID:", DRIVE_ID or "(none)")

if DRIVE_ID:
    try:
        import gdown
    except ImportError:
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "gdown"], check=True)
        import gdown
    url = "https://drive.google.com/uc?id=" + DRIVE_ID
    print("downloading from Drive:", url)
    t0 = time.time()
    gdown.download(url, ZIP_PATH, quiet=False)
    print("gdown elapsed: %.1fs" % (time.time() - t0))
else:
    # synthesize a ~100MB zip of 4 incompressible 25MB "clips"
    patterns = [bytes([i % 251]) for i in range(4)]
    with zipfile.ZipFile(ZIP_PATH, "w", zipfile.ZIP_STORED) as zf:
        for idx, p in enumerate(patterns):
            block = p * (1024 * 1024)
            with zf.open("clip_%02d.mp4" % (idx + 1), "w") as fh:
                written = 0
                while written < 25 * 1024 * 1024:
                    fh.write(block); written += len(block)
assert os.path.exists(ZIP_PATH), "zip not created"
print("zip bytes:", os.path.getsize(ZIP_PATH),
      "| MB:", round(os.path.getsize(ZIP_PATH) / 1024 / 1024, 1))'''.replace("__DRIVE_ID__", drive_id))

    md("## 2. 解压到 scratchpad，验证 WORK 不增长")
    code('''EXTRACT = TEMP + "/p0_extract"
os.makedirs(EXTRACT, exist_ok=True)
with zipfile.ZipFile(ZIP_PATH) as zf:
    names = zf.namelist()
    zf.extractall(EXTRACT)
    print("zip entries:", names)
work_after_unzip = tree_size(WORK)
extract_bytes = tree_size(EXTRACT)
print("extracted bytes:", extract_bytes, "| MB:", round(extract_bytes / 1024 / 1024, 1))
print("WORK after unzip:", work_after_unzip, "(must stay near initial -> scratchpad isolated)")
assert work_after_unzip < 100 * 1024 * 1024, "WORK grew too large after unzip!"
assert extract_bytes > 50 * 1024 * 1024, "extract too small, fixture suspect"''')

    md("## 3. 清理并验证无残留")
    code('''shutil.rmtree(EXTRACT, ignore_errors=True)
if os.path.exists(ZIP_PATH):
    os.remove(ZIP_PATH)
print("TEMP after cleanup:", tree_size(TEMP))
print("WORK after cleanup:", tree_size(WORK))
leftover = [p for p in glob.glob(WORK + "/**/*", recursive=True)
            if os.path.isfile(p) and os.path.getsize(p) > 1024 * 1024]
print("large files left in WORK:", leftover)
assert tree_size(TEMP) == 0, "TEMP not clean"
assert not leftover, "large residue in WORK -> would be auto-saved!"
print("CLEANUP OK")''')

    md("## 4. P0 结论")
    code('''print("=" * 56)
print("P0 PATH CHECK: PASS")
print("  download mode :", mode)
gdown_status = "VERIFIED" if (DRIVE_ID or %s) else "skipped (no drive-id)"
print("  gdown hop     :", gdown_status)
print("  scratchpad    : VERIFIED (/kaggle/temp, unzip did not inflate WORK)")
print("  cleanup       : VERIFIED (TEMP=0, no large residue in WORK)")
print("=" * 56)''' % ("True" if probe_id else "False"))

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
    json.dump(nb, open(OUT, "w"), ensure_ascii=False, indent=1)
    txt = json.dumps(nb, separators=(",", ":"), ensure_ascii=False)
    print("notebook:", OUT, "| cells:", len(cells), "| min json chars:", len(txt))
    print("mode:", "gdown+synthetic-fallback" if drive_id else "synthetic-only")

if __name__ == "__main__":
    main()
