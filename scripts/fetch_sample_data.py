"""
NIVIS - Reproducible Real Indian Road Sample Fetcher (IDD-AW Validation Subset).

Fetches a small stratified sample of genuine Indian road frames from the ungated
IDD-AW research mirror on Hugging Face (Shaik et al., WACV 2024;
`idd-aw-research-license`) without downloading the entire multi-GB archive, so
anyone cloning this repository can reproduce `scripts/evaluate_real_video.py`.

Raw downloaded frames are saved under `sample_data/real_iddaw_sample/` (gitignored)
and must NOT be committed to git.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_OUT_DIR = os.path.join(ROOT_DIR, "sample_data", "real_iddaw_sample")
HF_API_BASE = "https://huggingface.co/api/datasets/Furqan7007/IDDAW_OFFICIAL/tree/main"
HF_RESOLVE_BASE = "https://huggingface.co/datasets/Furqan7007/IDDAW_OFFICIAL/resolve/main"

# Curated small validation drives matching results/real_indian_benchmark.json
DEFAULT_DRIVES = {
    "night": ["val/106", "val/22"],
    "dusk": ["val/149", "val/80"],
    "rain": ["val/41", "val/26"],
    "daytime": ["val/91", "val/105"],
}


def _http_get_bytes(url: str, timeout: float = 20.0) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "NIVIS-Sample-Fetcher/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def fetch_sample(out_dir: str, max_per_condition: int = 10, dry_run: bool = False) -> dict:
    """Fetch up to `max_per_condition` PNG frames per weather/lighting condition."""
    os.makedirs(out_dir, exist_ok=True)
    summary = {"dataset": "IDD-AW (WACV 2024)", "license": "idd-aw-research-license", "downloaded": {}}

    for cond, drives in DEFAULT_DRIVES.items():
        cond_dir = os.path.join(out_dir, cond)
        os.makedirs(cond_dir, exist_ok=True)
        fetched = 0
        for drive in drives:
            if fetched >= max_per_condition:
                break
            tree_url = f"{HF_API_BASE}/{drive}"
            try:
                entries = json.loads(_http_get_bytes(tree_url).decode("utf-8"))
            except Exception as exc:
                print(f"[WARN] Could not list {tree_url}: {exc}")
                continue

            pngs = sorted(
                e["path"] for e in entries
                if isinstance(e, dict) and e.get("type") == "file" and str(e.get("path", "")).lower().endswith(".png")
            )
            for rel_path in pngs:
                if fetched >= max_per_condition:
                    break
                fname = rel_path.replace("/", "_")
                dest = os.path.join(cond_dir, fname)
                if dry_run:
                    print(f"[DRY-RUN] Would fetch {rel_path} -> {dest}")
                    fetched += 1
                    continue
                if not os.path.isfile(dest):
                    raw = _http_get_bytes(f"{HF_RESOLVE_BASE}/{rel_path}")
                    with open(dest, "wb") as fh:
                        fh.write(raw)
                fetched += 1
        summary["downloaded"][cond] = fetched
        print(f"Condition '{cond}': {fetched} frames ready in {cond_dir}")

    return summary


def main():
    parser = argparse.ArgumentParser(description="Fetch a small real Indian road sample (IDD-AW) for NIVIS evaluation.")
    parser.add_argument("--out-dir", default=DEFAULT_OUT_DIR, help="Output directory (gitignored)")
    parser.add_argument("--max-per-condition", type=int, default=8, help="Max frames per condition (default: 8)")
    parser.add_argument("--dry-run", action="store_true", help="List sample frame URLs without downloading")
    args = parser.parse_args()

    fetch_sample(args.out_dir, max_per_condition=max(1, args.max_per_condition), dry_run=args.dry_run)
    print("\nNext step: evaluate any condition folder with:")
    print(f"  python scripts/evaluate_real_video.py --input \"{os.path.join(args.out_dir, 'night')}\" --speed 72 --posted-limit 80")


if __name__ == "__main__":
    main()
