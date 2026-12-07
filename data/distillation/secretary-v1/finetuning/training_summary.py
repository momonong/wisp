"""Recompute weighted epoch loss and the measured GPU range from a finished run."""
import argparse
import json
from pathlib import Path
import statistics

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import MaxNLocator


def read_jsonl(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def summarize(work, output):
    history = json.loads((work / "loss.json").read_text())
    run = json.loads((work / "run.json").read_text())
    gpu = read_jsonl(work / "gpu.jsonl")
    if [r["step"] for r in history] != list(range(1, len(history) + 1)):
        raise ValueError("Optimizer step sequence is incomplete")
    epochs = []
    for index, mode in enumerate(run["modes"], start=1):
        rows = [r for r in history if r["epoch"] == index]
        count = sum(r["examples"] for r in rows)
        if count != run["examples"] or any(r["mode"] != mode for r in rows):
            raise ValueError("Epoch coverage mismatch")
        tokens = sum(r["answer_tokens"] for r in rows)
        epochs.append({"epoch": index, "target": mode, "steps": len(rows), "sample_visits": count,
                       "supervised_tokens": tokens, "mean_loss": sum(r["loss"] * r["answer_tokens"] for r in rows) / tokens})
    summary = {"epochs": epochs, "optimizer_steps": len(history), "sample_visits": sum(e["sample_visits"] for e in epochs),
               "supervised_tokens": sum(e["supervised_tokens"] for e in epochs),
               "peak_torch_allocated_mib": max(h["peak_mib"] for h in history),
               "device_telemetry": {"samples": len(gpu), "interval_seconds": 10, "min_free_mib": min(r["free_mib"] for r in gpu),
                                    "max_used_mib": max(r["used_mib"] for r in gpu), "max_temperature_c": max(r["temp_c"] for r in gpu),
                                    "median_utilization_percent": statistics.median(r["utilization"] for r in gpu),
                                    "observed_seconds": round(gpu[-1]["time"] - gpu[0]["time"])},
               "first_step_loss": history[0]["loss"], "last_step_loss": history[-1]["loss"]}
    output.mkdir(parents=True, exist_ok=True)
    (output / "training-summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    fig, ax = plt.subplots(figsize=(9, 4.4), layout="constrained")
    palette = {"full": "#155d79", "labels": "#ad5d14"}
    start = 1
    for epoch in epochs:
        end = start + epoch["steps"] - 1
        rows = history[start-1:end]
        color = palette[epoch["target"]]
        ax.axvspan(start - 0.5, end + 0.5, color=color, alpha=0.05)
        ax.plot([r["step"] for r in rows], [r["loss"] for r in rows], lw=1.1, color=color, alpha=0.75)
        ax.hlines(epoch["mean_loss"], start, end, color=color, lw=2.2, linestyle="dashed")
        ax.text((start + end) / 2, 1.01, f'E{epoch["epoch"]} · {epoch["target"]}', ha="center", transform=ax.get_xaxis_transform(), fontsize=9)
        start = end + 1
    ax.set(xlabel="Optimizer step", ylabel="Cross-entropy per supervised token", xlim=(0.5, len(history)+0.5))
    ax.xaxis.set_major_locator(MaxNLocator(7, integer=True))
    ax.set_title("Secretary LoRA training loss", loc="left", pad=31, fontweight="bold")
    ax.spines[["top", "right"]].set_visible(False)
    ax.grid(axis="y", alpha=0.2)
    fig.text(0.99, 0.015, "Dashed: token-weighted epoch mean", ha="right", fontsize=8, color="#505861")
    fig.savefig(output / "loss-curve.png", dpi=150)
    plt.close(fig)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    options = parser.parse_args()
    summarize(options.work, options.out)
