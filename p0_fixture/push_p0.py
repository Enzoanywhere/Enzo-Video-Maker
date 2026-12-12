#!/usr/bin/env python3
"""P0 notebook pusher: CPU-only (zero GPU quota), internet on, private."""
import argparse, json, sys
from pathlib import Path

TOOLS = Path("~/voice-studio-work/VoiceStudio/tools")
sys.path.insert(0, str(TOOLS))
from kaggle_client import KaggleMCP

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--notebook", type=Path, required=True)
    ap.add_argument("--title", default="P0 path check gdown scratchpad cleanup")
    args = ap.parse_args()

    nb = json.loads(args.notebook.read_text(encoding="utf-8"))
    text = json.dumps(nb, separators=(",", ":"), ensure_ascii=False)
    request = {
        "newTitle": args.title,
        "text": text,
        "language": "python",
        "kernelType": "notebook",
        "kernelExecutionType": "SaveAndRunAll",
        "isPrivate": True,
        "enableInternet": True,
        "enableGpu": False,
        "machineShape": "Cpu",
        "sessionTimeoutSeconds": 3600,
    }
    with KaggleMCP("p0-push") as c:
        result = c.tool("save_notebook", {"request": request})
        body = c.text(result)
        print("SAVE RESULT:", body[:3000])
        if result.get("result", {}).get("isError"):
            raise SystemExit("save_notebook failed")

if __name__ == "__main__":
    main()
