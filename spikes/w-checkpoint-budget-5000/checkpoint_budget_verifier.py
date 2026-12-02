#!/usr/bin/env python3
"""Independent bootloader-side verifier for #5000 schedule/refusal certificates.

This module imports the strict schema validator only. It independently derives
live values, feasible edges, checkpoint costs, and proof obligations; it never
imports the optimizer, its dynamic program, greedy baseline, or exhaustive oracle.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from checkpoint_budget_model import ModelError, SCHEMA_VERSION, digest, load_json_file, validate_model


def _reconstruct_edges(region: dict, profile: dict) -> dict[int, list[tuple[int, int]]]:
    """Re-derive liveness, work-feasible edges, and record bytes checker-side."""
    instructions = region["instructions"]
    count = len(instructions)
    definitions = {name: 0 for name in region["immutable_inputs"]}
    uses: dict[str, list[int]] = {name: [] for name in region["variables"]}
    for position, instruction in enumerate(instructions, 1):
        for name in instruction["uses"]:
            uses[name].append(position)
        definitions[instruction["defs"][0]] = position
    uses[region["output"]].append(count + 1)

    live_after: dict[int, list[str]] = {}
    for cut in range(count):
        live_after[cut] = [
            name for name, definition in definitions.items()
            if name not in region["immutable_inputs"]
            and definition <= cut
            and any(use_position > cut for use_position in uses[name])
        ]
    live_after[count] = []  # final output is a separate record field

    prefix_work = [0]
    for instruction in instructions:
        prefix_work.append(prefix_work[-1] + instruction["work"])
    record = profile["record_format"]
    fixed_bytes = record["header_bytes"] + record["selector_bytes"]
    graph: dict[int, list[tuple[int, int]]] = {position: [] for position in range(count + 1)}
    for start in range(count):
        for end in range(start + 1, count + 1):
            if prefix_work[end] - prefix_work[start] > profile["work_budget"]:
                continue
            payload = record["output_bytes"] if end == count else len(live_after[end]) * record["u8_bytes"]
            graph[start].append((end, fixed_bytes + payload))
    return graph


def verify_certificate(region: dict, profile: dict, certificate: dict) -> bool:
    """Replay a schedule lower-bound proof or a closed-set refusal witness."""
    try:
        validate_model(region, profile)
        n = len(region["instructions"])
        graph = _reconstruct_edges(region, profile)
        if not isinstance(certificate, dict) or certificate.get("schema_version") != SCHEMA_VERSION:
            return False
        if certificate.get("region_sha256") != digest(region):
            return False
        if certificate.get("profile_sha256") != digest(profile):
            return False
        if certificate.get("record_format_sha256") != digest(profile["record_format"]):
            return False

        if certificate.get("kind") == "schedule":
            allowed = {"schema_version", "region_sha256", "profile_sha256", "record_format_sha256", "kind", "path", "total_bytes", "lower_bounds"}
            if set(certificate) != allowed:
                return False
            path = certificate.get("path")
            bounds = certificate.get("lower_bounds")
            total = certificate.get("total_bytes")
            if not isinstance(path, list) or not path or path[0] != 0 or path[-1] != n:
                return False
            if any(isinstance(p, bool) or not isinstance(p, int) for p in path):
                return False
            if any(a >= b for a, b in zip(path, path[1:])):
                return False
            if not isinstance(bounds, list) or len(bounds) != n + 1 or bounds[0] != 0:
                return False
            if any(x is not None and (isinstance(x, bool) or not isinstance(x, int)) for x in bounds):
                return False
            if isinstance(total, bool) or not isinstance(total, int) or total < 0:
                return False
            path_cost = 0
            for start, end in zip(path, path[1:]):
                if start < 0 or end > n:
                    return False
                cost = next((value for target, value in graph[start] if target == end), None)
                if cost is None:
                    return False
                path_cost += cost
            if path_cost != total or bounds[n] != total:
                return False

            # Reachability is reconstructed from feasible edges, not trusted from
            # the certificate. Every reachable edge must preserve the potential.
            reachable, pending = {0}, [0]
            while pending:
                start = pending.pop()
                if bounds[start] is None:
                    return False
                for end, cost in graph[start]:
                    if bounds[end] is None or bounds[end] > bounds[start] + cost:
                        return False
                    if end not in reachable:
                        reachable.add(end)
                        pending.append(end)
            if any(bounds[i] is not None for i in range(n + 1) if i not in reachable):
                return False
            return True

        if certificate.get("kind") == "refusal":
            allowed = {"schema_version", "region_sha256", "profile_sha256", "record_format_sha256", "kind", "closed_positions"}
            if set(certificate) != allowed:
                return False
            closed = certificate.get("closed_positions")
            if not isinstance(closed, list) or not closed:
                return False
            if any(isinstance(p, bool) or not isinstance(p, int) for p in closed):
                return False
            closed_set = set(closed)
            if len(closed_set) != len(closed) or 0 not in closed_set or n in closed_set:
                return False
            if any(p < 0 or p > n for p in closed_set):
                return False
            for start in closed_set:
                if any(end not in closed_set for end, _ in graph[start]):
                    return False
            return True
        return False
    except (ModelError, KeyError, TypeError, ValueError):
        return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--region", type=Path, default=Path(__file__).parent / "fixtures" / "eight_instruction.json")
    parser.add_argument("--profile", type=Path, default=Path(__file__).parent / "fixtures" / "device_profile.json")
    parser.add_argument("--budget", type=int, help="override device work budget before verification")
    parser.add_argument("--certificate", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        region = load_json_file(args.region)
        profile = load_json_file(args.profile)
    except (OSError, UnicodeError, json.JSONDecodeError, ModelError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    if args.budget is not None:
        profile["work_budget"] = args.budget
    try:
        certificate = load_json_file(args.certificate)
    except (OSError, UnicodeError, json.JSONDecodeError, ModelError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    if not verify_certificate(region, profile, certificate):
        print("REJECTED: certificate does not prove this region/profile", file=sys.stderr)
        return 1
    print("VERIFIED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
