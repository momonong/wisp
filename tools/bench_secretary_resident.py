"""Measure the real Wisp review route and socket with local synthetic inputs."""
import argparse
from collections import Counter
from contextlib import contextmanager
from hashlib import sha256
import importlib.util
import json
import math
import os
from pathlib import Path
import statistics
import subprocess
import sys
import time
from unittest.mock import patch

TARGET_MS = 5000
TOKEN_LIMIT = 1024
BASELINE_CASE = {
    "id": "synthetic-cpu-baseline",
    "messages": [{"role": "user", "content": (
        "店家建議先安排維修再報價。請幫我寫一段回覆，先要求書面報價和檢測依據。尚未同意付款或開始維修。"
    )}],
}


def complete(row):
    latency = row.get("wall_ms")
    tokens = row.get("tokens")
    return ("error" not in row and row.get("http") == 200 and row.get("device") == "cuda"
            and type(tokens) is int and 1 <= tokens <= TOKEN_LIMIT
            and type(latency) in (int, float) and math.isfinite(latency) and latency >= 0)


def summarize(engines, case_ids, results, limit_ms, *, full_output_case_ids=()):
    cases = (*case_ids, *full_output_case_ids)
    full_output_cases = set(full_output_case_ids or case_ids)
    expected = Counter((engine, case) for engine in engines for case in cases)
    actual = Counter((row["engine"], row["case"]) for row in results)
    matrix_complete = bool(case_ids and expected) and len(cases) == len(set(cases)) and actual == expected
    summary = {}
    full_budget_covered = True
    for engine in engines:
        valid = [row for row in results if row["engine"] == engine and complete(row)]
        ms = sorted(row["wall_ms"] for row in valid)
        full_budget_ms = [row["wall_ms"] for row in valid
                          if row["case"] in full_output_cases and row["tokens"] == TOKEN_LIMIT]
        full_budget_covered = full_budget_covered and bool(full_budget_ms) and max(full_budget_ms) <= limit_ms
        summary[engine] = {
            "complete": len(valid),
            "total": len(cases),
            "requests_within_limit": sum(value <= limit_ms for value in ms),
            "median_ms": round(statistics.median(ms), 2) if ms else None,
            "p90_ms": round(ms[math.ceil(.9 * len(ms)) - 1], 2) if ms else None,
            "max_ms": round(max(ms), 2) if ms else None,
            "longest_output_tokens": max((row["tokens"] for row in valid), default=0),
            "full_output_budget_samples": len(full_budget_ms),
            "full_output_budget_max_ms": round(max(full_budget_ms), 2) if full_budget_ms else None,
        }
    return {
        "case_matrix_complete": matrix_complete,
        "all_requests_within_limit": matrix_complete and all(
            complete(row) and row["wall_ms"] <= limit_ms for row in results),
        "full_output_budget_within_limit": matrix_complete and full_budget_covered,
        "summary": summary,
    }


@contextmanager
def review_client(checkout, profile):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    plugin_path = checkout / "wisp/extensions/core/dashboard/plugin_api.py"
    spec = importlib.util.spec_from_file_location("wisp_bench_plugin", plugin_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    engine = sys.modules[f"{module.name}.local_secretary"]
    app = FastAPI()
    app.include_router(module.router)
    with patch("hermes_constants.get_hermes_home", return_value=profile):
        yield TestClient(app), engine


def measure(client, engine, name, row):
    messages = [msg for msg in row["messages"] if msg["role"] != "system"]
    started = time.perf_counter()
    response = client.post("/secretary/review", json={"engine": name, "messages": messages})
    elapsed = (time.perf_counter() - started) * 1000
    item = {"case": row["id"], "engine": name, "wall_ms": elapsed, "http": response.status_code}
    if response.status_code != 200:
        try:
            detail = response.json().get("detail")
        except (ValueError, AttributeError):
            detail = None
        error = detail if isinstance(detail, str) and detail in engine.ERROR_STATUS else "REVIEW_HTTP_ERROR"
        return {**item, "error": error}
    try:
        body = response.json()
        engine.checked_review(json.dumps(body["review"], ensure_ascii=False))
        assert body["engine"] == name
        assert body["action_required"] is True
        assert body["constraint_check"]["status"] in {"clear", "no_constraints", "review_required"}
        assert response.headers["cache-control"] == "private, no-store"
        metrics = body["inference"]
        return {**item, "device": metrics["device"], "tokens": metrics["output_tokens"],
                "worker_ms": round(metrics["seconds"] * 1000, 1)}
    except (AssertionError, KeyError, TypeError, ValueError):
        return {**item, "error": "REVIEW_CONTRACT_INVALID"}


def main():
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__)
    for arg in ("checkout", "inputs", "profile", "output"):
        p.add_argument("--" + arg, type=Path, required=True)
    p.add_argument("--per-adapter", type=int, default=20)
    p.add_argument("--require-full-output-budget", action="store_true",
                   help="also require a complete 1,024-token response within the limit from each adapter")
    p.add_argument("--full-output-inputs", type=Path,
                   help="additional frozen JSONL workload used as the sole source of full-output proof")
    args = p.parse_args()
    if args.full_output_inputs is not None and not args.require_full_output_budget:
        p.error("--full-output-inputs requires --require-full-output-budget")
    if args.output.exists():
        p.error("please provide a new receipt path")
    commands = ["git", "-C", str(args.checkout)]
    if subprocess.check_output([*commands, "status", "--porcelain", "--", "wisp", "tools/bench_secretary_resident.py"]):
        p.error("benchmark the committed review route and benchmark harness")
    source = subprocess.check_output([*commands, "rev-parse", "HEAD:wisp"], text=True).strip()
    raw = args.inputs.read_bytes()
    data = [json.loads(row) for row in raw.splitlines()]
    if not 1 <= args.per_adapter <= len(data):
        p.error("--per-adapter must be within the available cases")
    chosen = [data[(i * len(data)) // args.per_adapter] for i in range(args.per_adapter)] + [BASELINE_CASE]
    case_ids = tuple(row["id"] for row in chosen)
    full_raw = args.full_output_inputs.read_bytes() if args.full_output_inputs is not None else None
    full_requests = [json.loads(row) for row in full_raw.splitlines()] if full_raw is not None else []
    if full_raw is not None and not full_requests:
        p.error("the full-output workload must contain at least one case")
    full_ids = tuple(row["id"] for row in full_requests)
    all_ids = (*case_ids, *full_ids)
    if len(all_ids) != len(set(all_ids)):
        p.error("benchmark cases must have unique IDs across both workloads")
    results = []
    with review_client(args.checkout, args.profile) as (client, engine):
        assert engine.MAX_OUTPUT_TOKENS == TOKEN_LIMIT
        discovery = client.get("/secretary/engines")
        assert discovery.status_code == 200
        assert [(r["id"], r["device"], r["status"], r["transport"]) for r in discovery.json()["engines"]] == [
            (name, "cuda", "configured", "resident") for name in engine.ENGINES
        ]
        for row in (*chosen, *full_requests):
            for name in engine.ENGINES:
                item = measure(client, engine, name, row)
                print(json.dumps(item), flush=True)
                results.append(item)
        measurements = summarize(engine.ENGINES, case_ids, results, TARGET_MS, full_output_case_ids=full_ids)
    receipt = {
        "route": "Wisp ASGI POST /secretary/review via private resident Unix socket",
        "wisp_tree": source,
        "inputs_sha256": sha256(raw).hexdigest(),
        "full_output_inputs_sha256": sha256(full_raw).hexdigest() if full_raw is not None else None,
        "full_output_case_ids": full_ids,
        "benchmark_sha256": sha256(Path(__file__).read_bytes()).hexdigest(),
        "latency_limit_ms": TARGET_MS,
        "max_new_tokens": TOKEN_LIMIT,
        "full_output_budget_required": args.require_full_output_budget,
        "rows": results,
        **measurements,
    }
    with args.output.open("x") as stream:
        json.dump(receipt, stream, indent=2)
        stream.write("\n")
    if not receipt["all_requests_within_limit"]:
        return 2
    if args.require_full_output_budget and not receipt["full_output_budget_within_limit"]:
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
