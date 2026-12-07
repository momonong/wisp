#!/usr/bin/env python3
"""CLI entry point for the isolated Wisp secretary benchmark."""
from pathlib import Path
import runpy
import sys

if __name__ == "__main__":
    sys.dont_write_bytecode = True
    dataset = Path(__file__).resolve().parents[1] / "data/distillation/secretary-v1"
    sys.path.insert(0, str(dataset))
    runpy.run_path(str(dataset / "benchmark.py"), run_name="__main__")
