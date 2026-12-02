#!/usr/bin/env python3
"""Checkpoint schedule optimizer and experiment harness for Hybrid issue #5000."""
from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

from checkpoint_budget_model import ModelError, SCHEMA_VERSION, digest, feasible_edges, load_json_file, validate_model
from checkpoint_budget_verifier import verify_certificate


def _path_rank(path: tuple[int, ...]) -> tuple:
    # Stable tie break: fewer checkpoint transitions, then farthest cuts first.
    return (len(path), tuple(-position for position in path))


def optimize(region: dict, profile: dict) -> dict:
    """Find a minimum-write path through the budget-feasible checkpoint DAG."""
    live = validate_model(region, profile)
    graph = feasible_edges(region, profile, live)
    n = len(region["instructions"])
    distances: list[int | None] = [None] * (n + 1)
    paths: list[tuple[int, ...] | None] = [None] * (n + 1)
    distances[0], paths[0] = 0, (0,)
    edge_costs = {start: {target: cost for target, cost in outgoing} for start, outgoing in graph.items()}

    for end in range(1, n + 1):
        candidates = []
        for start in range(end):
            if distances[start] is None:
                continue
            edge = edge_costs[start].get(end)
            if edge is not None:
                candidate_path = paths[start] + (end,)
                candidates.append((distances[start] + edge, _path_rank(candidate_path), candidate_path))
        if candidates:
            best = min(candidates, key=lambda item: (item[0], item[1]))
            distances[end], paths[end] = best[0], best[2]

    binding = {
        "schema_version": SCHEMA_VERSION,
        "region_sha256": digest(region),
        "profile_sha256": digest(profile),
        "record_format_sha256": digest(profile["record_format"]),
    }
    if distances[n] is not None:
        return {
            **binding,
            "kind": "schedule",
            "path": list(paths[n]),
            "total_bytes": distances[n],
            "lower_bounds": distances,
        }

    reachable = {0}
    pending = [0]
    while pending:
        current = pending.pop()
        for target, _ in graph[current]:
            if target not in reachable:
                reachable.add(target)
                pending.append(target)
    return {**binding, "kind": "refusal", "closed_positions": sorted(reachable)}


def farthest_affordable_schedule(region: dict, profile: dict) -> dict | None:
    """Reference greedy baseline: always take the farthest feasible next cut."""
    live = validate_model(region, profile)
    graph = feasible_edges(region, profile, live)
    n, current, path, total = len(region["instructions"]), 0, [0], 0
    while current != n:
        if not graph[current]:
            return None
        target, cost = graph[current][-1]
        path.append(target)
        total += cost
        current = target
    return {"path": path, "total_bytes": total}


def _brute_force(region: dict, profile: dict) -> int | None:
    live = validate_model(region, profile)
    graph = feasible_edges(region, profile, live)
    n = len(region["instructions"])
    best: int | None = None
    for mask in range(1 << max(0, n - 1)):
        path = [0] + [i for i in range(1, n) if mask & (1 << (i - 1))] + [n]
        cost, valid = 0, True
        for start, end in zip(path, path[1:]):
            edge = next((value for target, value in graph[start] if target == end), None)
            if edge is None:
                valid = False
                break
            cost += edge
        if valid and (best is None or cost < best):
            best = cost
    return best


def exhaustive_cross_check(seed: int = 42, cases: int = 2000) -> bool:
    """Compare DP and certificates against exhaustive cuts on seeded SSA models."""
    rng = random.Random(seed)
    for _ in range(cases):
        n = rng.randint(1, 8)
        variables = {"input": "u8", **{f"v{i}": "u8" for i in range(1, n + 1)}}
        instructions, available = [], ["input"]
        for i in range(1, n + 1):
            if i == 1 or rng.random() < 0.35:
                op, uses = "u8_copy", [rng.choice(available)]
            elif len(available) >= 3 and rng.random() < 0.2:
                op, uses = "u8_add3", rng.sample(available, 3)
            else:
                op = rng.choice(["u8_add", "u8_xor"])
                uses = [rng.choice(available), rng.choice(available)]
            instructions.append({"op": op, "defs": [f"v{i}"], "uses": uses, "work": rng.randint(0, 8)})
            available.append(f"v{i}")
        region = {
            "region_id": f"generated-{n}",
            "variables": variables,
            "immutable_inputs": ["input"],
            "instructions": instructions,
            "output": f"v{n}",
        }
        profile = {
            "profile_id": "generated",
            "work_budget": rng.randint(0, 18),
            "ordered_durable_writes": True,
            "selector_atomic": True,
            "record_format": {"header_bytes": 2, "selector_bytes": 1, "u8_bytes": 1, "output_bytes": 1},
        }
        expected, actual = _brute_force(region, profile), optimize(region, profile)
        if (expected is None) != (actual["kind"] == "refusal"):
            return False
        if expected is not None and actual["total_bytes"] != expected:
            return False
        if not verify_certificate(region, profile, actual):
            return False
    return True


def threshold_sweep(region: dict, profile: dict) -> list[dict]:
    """Verify certificates one unit below, at, and above every edge threshold."""
    validate_model(region, profile)
    work = [ins["work"] for ins in region["instructions"]]
    prefix = [0]
    for amount in work:
        prefix.append(prefix[-1] + amount)
    thresholds = sorted({
        prefix[end] - prefix[start]
        for start in range(len(work))
        for end in range(start + 1, len(work) + 1)
    })
    results = []
    for threshold in thresholds:
        for budget in sorted({max(0, threshold - 1), threshold, threshold + 1}):
            candidate_profile = {**profile, "work_budget": budget}
            certificate = optimize(region, candidate_profile)
            if not verify_certificate(region, candidate_profile, certificate):
                raise AssertionError(f"invalid certificate at budget {budget}")
            results.append({
                "budget": budget,
                "kind": certificate["kind"],
                "total_bytes": certificate.get("total_bytes"),
            })
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--region", type=Path, default=Path(__file__).parent / "fixtures" / "eight_instruction.json")
    parser.add_argument("--profile", type=Path, default=Path(__file__).parent / "fixtures" / "device_profile.json")
    parser.add_argument("--budget", type=int, help="override device work budget")
    parser.add_argument("--output", type=Path, help="write generated certificate to this path")
    parser.add_argument("--self-test", action="store_true", help="run 2,000 seeded exhaustive cross-checks")
    parser.add_argument("--threshold-sweep", action="store_true", help="verify certificates at ±1 around every edge threshold")
    args = parser.parse_args(argv)
    try:
        region = load_json_file(args.region)
        profile = load_json_file(args.profile)
    except (OSError, UnicodeError, json.JSONDecodeError, ModelError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    if args.budget is not None:
        profile["work_budget"] = args.budget
    certificate = optimize(region, profile)
    if not verify_certificate(region, profile, certificate):
        print("ERROR: independent bootloader verifier rejected generated certificate", file=sys.stderr)
        return 2
    rendered = json.dumps(certificate, indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.write_text(rendered, encoding="utf-8")
        print(f"wrote {args.output}")
    else:
        print(rendered, end="")
    if args.self_test and not exhaustive_cross_check():
        print("ERROR: exhaustive cross-check failed", file=sys.stderr)
        return 1
    if args.threshold_sweep:
        sweep = threshold_sweep(region, profile)
        print(f"threshold_sweep_cases={len(sweep)} all_certificates_verified=true")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
