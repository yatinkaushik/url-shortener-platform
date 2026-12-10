"""
Reproducible Lighthouse (mobile + desktop, 3 runs each -> median) verification
using Playwright Chromium and pinned lighthouse@12.6.0 against isolated :18080.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import statistics
import subprocess
from urllib.parse import urlparse


def get_chromium_path() -> str:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        return p.chromium.executable_path


def run_once(url: str, preset: str, out_json: Path, chrome_path: str) -> dict:
    npx_bin = shutil.which("npx.cmd") or shutil.which("npx") or "npx"
    cmd = [
        npx_bin,
        "--yes",
        "lighthouse@12.6.0",
        url,
        "--output=json",
        f"--output-path={out_json}",
        "--only-categories=performance,accessibility,best-practices,seo",
        "--chrome-flags=--headless=new --no-sandbox --disable-gpu",
        "--quiet",
    ]
    if preset == "desktop":
        cmd.append("--preset=desktop")

    env = dict(os.environ)
    env["CHROME_PATH"] = chrome_path
    proc = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=120)
    if proc.returncode != 0 or not out_json.exists():
        raise RuntimeError(f"Lighthouse failed ({preset}, rc={proc.returncode}): {proc.stderr[:600]}")

    data = json.loads(out_json.read_text(encoding="utf-8"))
    cats = data["categories"]
    audits = data["audits"]
    return {
        "performance": round((cats["performance"]["score"] or 0) * 100),
        "accessibility": round((cats["accessibility"]["score"] or 0) * 100),
        "best_practices": round((cats["best-practices"]["score"] or 0) * 100),
        "seo": round((cats["seo"]["score"] or 0) * 100),
        "fcp_ms": round(audits["first-contentful-paint"]["numericValue"], 1),
        "lcp_ms": round(audits["largest-contentful-paint"]["numericValue"], 1),
        "tbt_ms": round(audits["total-blocking-time"]["numericValue"], 1),
        "cls": round(audits["cumulative-layout-shift"]["numericValue"], 4),
        "speed_index_ms": round(audits["speed-index"]["numericValue"], 1),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:18080/")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--out-dir", required=True)
    args = parser.parse_args()

    parsed = urlparse(args.url)
    if parsed.port == 8081:
        raise SystemExit("REFUSING to run Lighthouse benchmark against primary port 8081.")

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    chrome_path = get_chromium_path()

    summary: dict = {"url": args.url, "lighthouse_version": "12.6.0", "profiles": {}}
    for profile in ("mobile", "desktop"):
        runs = []
        for idx in range(args.runs):
            out_json = out_dir / f"lh_{profile}_run{idx+1}.json"
            runs.append(run_once(args.url, profile, out_json, chrome_path))

        medians = {
            k: round(statistics.median([r[k] for r in runs]), 4 if k == "cls" else 1)
            for k in runs[0]
        }
        summary["profiles"][profile] = {"runs": runs, "median": medians}

    (out_dir / "lighthouse_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
