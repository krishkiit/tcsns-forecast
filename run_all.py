# src/run_all.py
"""
Full pipeline runner .
Usage (from repo root):
  PYTHONPATH=. python -m run_all show
  PYTHONPATH=. python -m run_all run
  PYTHONPATH=. python -m run_all dry   # runs without DB writes (where modules support 'show'/'run' choices)
"""

from __future__ import annotations
import subprocess
import logging
import argparse
import sys
from pathlib import Path
from src.config.logging_config import logger

# Commands to run in sequence. Use the same CLI you already use.
SEQUENCE = [
    # data cleaning (uses write to update clean tables)
    ("Cleaning (show)", ["python", "-m", "src.data.cleaning", "show", "--ticker", "TCS.NS"]),
    ("Cleaning (write)", ["python", "-m", "src.data.cleaning", "write", "--ticker", "TCS.NS"]),

    # features (compute & write)
    ("Features (show)", ["python", "-m", "src.features.features_daily", "show", "--ticker", "TCS.NS"]),
    ("Features (write)", ["python", "-m", "src.features.features_daily", "write", "--ticker", "TCS.NS"]),

    # build datasets
    ("Build dataset (show)", ["python", "-m", "src.models.build_dataset", "show", "--horizon", "both"]),
    ("Build dataset (write)", ["python", "-m", "src.models.build_dataset", "write", "--horizon", "both"]),

    # train
    ("Train short", ["python", "-m", "src.models.train_short", "run", "--ticker", "TCS.NS"]),
    ("Train long", ["python", "-m", "src.models.train_long", "run", "--ticker", "TCS.NS"]),

    # predict
    ("Predict short", ["python", "-m", "src.models.predict_short", "run", "--ticker", "TCS.NS"]),
    ("Predict long", ["python", "-m", "src.models.predict_long", "run", "--ticker", "TCS.NS"]),

    # evaluation_summary (if you add this script)
    ("Evaluation summary", ["python", "-m", "src.models.evaluation_summary", "run", "--ticker", "TCS.NS"]),
    # evaluation_plot
    ("Evaluation plots", ["python", "-m", "src.models.evaluation_plots", "run", "--ticker", "TCS.NS"]),

]

def run_cmd(cmd_list, cwd=None):
    logger.info("RUN: %s", " ".join(cmd_list))
    try:
        # Keep streaming output to console so you see each step interactively
        proc = subprocess.run(cmd_list, cwd=cwd, check=False, text=True)
        if proc.returncode != 0:
            logger.error("Command failed (rc=%s): %s", proc.returncode, " ".join(cmd_list))
            return False
        return True
    except Exception as e:
        logger.exception("Exception while running command: %s", e)
        return False

def run_all(dry: bool = False):
    # ensure output folders exist
    Path("predictions").mkdir(exist_ok=True)
    Path("models").mkdir(exist_ok=True)
    Path("reports").mkdir(exist_ok=True)
    Path("figures").mkdir(exist_ok=True)

    for label, cmd in SEQUENCE:
        # if dry mode: skip commands that write; our convention uses 'show'/'run'/'write' in sequence, but the script
        # already contains both show and write steps. If user wants dry, we run only 'show' steps.
        if dry and ("write" in cmd or "run" in cmd) and ("show" not in cmd):
            logger.info("DRY: skipping %s", label)
            continue

        logger.info("STEP: %s", label)
        ok = run_cmd(cmd)
        if not ok:
            logger.error("Stopping pipeline because step failed: %s", label)
            return False
    logger.info("Pipeline finished successfully.")
    return True

def _parse_args():
    p = argparse.ArgumentParser(description="Run full pipeline sequentially.")
    p.add_argument("mode", choices=["show", "run", "dry"], help="show=only show steps; run=run full pipeline; dry=only show steps (like show)")
    return p.parse_args()

def main():
    args = _parse_args()
    mode = args.mode
    logger.info("Mode=%s", mode)
    if mode == "show" or mode == "dry":
        ok = run_all(dry=True)
    else:
        ok = run_all(dry=False)
    if not ok:
        sys.exit(1)

if __name__ == "__main__":
    main()
