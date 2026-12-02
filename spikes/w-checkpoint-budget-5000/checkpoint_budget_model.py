#!/usr/bin/env python3
"""Shared, strict input model for the #5000 checkpoint-budget spike."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
MAX_INSTRUCTIONS = 256  # keeps the independent O(n^2) checker resource-bounded
MAX_VARIABLES = 512
MAX_IMMUTABLE_INPUTS = 64
MAX_U32 = (1 << 32) - 1
MAX_IDENTIFIER_LENGTH = 128
MAX_JSON_BYTES = 256 * 1024
FIXED_RECORD_FORMAT = {"header_bytes": 2, "selector_bytes": 1, "u8_bytes": 1, "output_bytes": 1}
ALLOWED_OPS = {"u8_copy", "u8_add", "u8_add3", "u8_xor"}


class ModelError(ValueError):
    """The supplied region or device profile is outside the admitted model."""


def canonical_json(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def digest(value: Any) -> str:
    return hashlib.sha256(canonical_json(value)).hexdigest()


def load_json_file(path: Path) -> dict:
    if path.stat().st_size > MAX_JSON_BYTES:
        raise ModelError(f"{path}: JSON input exceeds the {MAX_JSON_BYTES}-byte limit")
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ModelError(f"{path}: top-level JSON value must be an object")
    return value


def load_fixture(directory: Path) -> tuple[dict, dict]:
    return (
        load_json_file(directory / "eight_instruction.json"),
        load_json_file(directory / "device_profile.json"),
    )


def _only_keys(value: dict, allowed: set[str], label: str) -> None:
    extra = set(value) - allowed
    if extra:
        raise ModelError(f"{label} contains unsupported fields: {sorted(extra)}")


def _nonnegative_int(value: Any, label: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0 or value > MAX_U32:
        raise ModelError(f"{label} must be an unsigned 32-bit integer")


def validate_model(region: dict, profile: dict) -> dict[int, list[str]]:
    """Validate the closed subset and return live scalar names at each cut.

    Position 0 is the initial state; position j is immediately after instruction j.
    Immutable inputs are never persisted. The final output is published separately,
    so it is not duplicated in the final checkpoint's live-value payload.
    """
    if not isinstance(region, dict) or not isinstance(profile, dict):
        raise ModelError("region and profile must be JSON objects")
    _only_keys(region, {"region_id", "variables", "immutable_inputs", "instructions", "output"}, "region")
    _only_keys(profile, {"profile_id", "work_budget", "record_format", "ordered_durable_writes", "selector_atomic"}, "profile")
    if not isinstance(region.get("region_id"), str) or not region["region_id"] or len(region["region_id"]) > MAX_IDENTIFIER_LENGTH:
        raise ModelError(f"region_id must be a non-empty string of at most {MAX_IDENTIFIER_LENGTH} characters")
    if not isinstance(profile.get("profile_id"), str) or not profile["profile_id"] or len(profile["profile_id"]) > MAX_IDENTIFIER_LENGTH:
        raise ModelError(f"profile_id must be a non-empty string of at most {MAX_IDENTIFIER_LENGTH} characters")
    if profile.get("ordered_durable_writes") is not True or profile.get("selector_atomic") is not True:
        raise ModelError("profile must guarantee ordered durable writes and an atomic selector")
    instructions = region.get("instructions")
    variables = region.get("variables")
    inputs = region.get("immutable_inputs")
    output = region.get("output")
    if not isinstance(instructions, list) or not instructions:
        raise ModelError("region must contain at least one instruction")
    if len(instructions) > MAX_INSTRUCTIONS:
        raise ModelError(f"region exceeds the {MAX_INSTRUCTIONS}-instruction verifier limit")
    if not isinstance(variables, dict) or not isinstance(inputs, list) or not isinstance(output, str):
        raise ModelError("variables, immutable_inputs, and output are required")
    if len(variables) > MAX_VARIABLES:
        raise ModelError(f"region exceeds the {MAX_VARIABLES}-variable verifier limit")
    if any(not isinstance(name, str) or not name or len(name) > MAX_IDENTIFIER_LENGTH for name in variables):
        raise ModelError(f"variable names must be non-empty strings of at most {MAX_IDENTIFIER_LENGTH} characters")
    if any(kind != "u8" for kind in variables.values()):
        raise ModelError("only u8 scalar values are admitted; pointers and other types are excluded")
    if any(not isinstance(name, str) or not name for name in inputs):
        raise ModelError("immutable_inputs must contain non-empty variable names")
    if len(set(inputs)) != len(inputs) or any(name not in variables for name in inputs):
        raise ModelError("immutable_inputs must be unique declared variables")
    if not inputs:
        raise ModelError("the first subset requires immutable input")
    if len(inputs) > MAX_IMMUTABLE_INPUTS:
        raise ModelError(f"region exceeds the {MAX_IMMUTABLE_INPUTS}-input verifier limit")

    record = profile.get("record_format")
    if not isinstance(record, dict):
        raise ModelError("profile.record_format is required")
    _only_keys(record, {"header_bytes", "selector_bytes", "u8_bytes", "output_bytes"}, "record_format")
    for field in ("header_bytes", "selector_bytes", "u8_bytes", "output_bytes"):
        _nonnegative_int(record.get(field), f"record_format.{field}")
    if record != FIXED_RECORD_FORMAT:
        raise ModelError("schema v1 requires the fixed 2-byte header, 1-byte selector, and 1-byte u8/output fields")
    _nonnegative_int(profile.get("work_budget"), "work_budget")
    max_live_payload = max(0, len(variables) - len(inputs)) * record["u8_bytes"]
    max_record_bytes = record["header_bytes"] + record["selector_bytes"] + max(max_live_payload, record["output_bytes"])
    if max_record_bytes > MAX_U32:
        raise ModelError("record format can exceed the unsigned 32-bit byte-count range")

    defined_at = {name: 0 for name in inputs}
    uses_at: dict[str, list[int]] = {name: [] for name in variables}
    total_work = 0
    for position, ins in enumerate(instructions, 1):
        if not isinstance(ins, dict) or not isinstance(ins.get("op"), str) or ins.get("op") not in ALLOWED_OPS:
            raise ModelError(f"instruction {position}: unsupported operation")
        _only_keys(ins, {"op", "defs", "uses", "work"}, f"instruction {position}")
        defs, uses = ins.get("defs"), ins.get("uses")
        if not isinstance(defs, list) or len(defs) != 1 or not isinstance(uses, list):
            raise ModelError(f"instruction {position}: exactly one scalar def and a uses list are required")
        if any(not isinstance(name, str) or not name for name in defs + uses):
            raise ModelError(f"instruction {position}: variable references must be non-empty strings")
        if any(name not in variables for name in defs + uses):
            raise ModelError(f"instruction {position}: undeclared variable")
        target = defs[0]
        if target in defined_at:
            raise ModelError(f"instruction {position}: SSA value {target!r} is redefined")
        if target in inputs:
            raise ModelError(f"instruction {position}: immutable input cannot be assigned")
        expected_uses = {"u8_copy": 1, "u8_add": 2, "u8_add3": 3, "u8_xor": 2}[ins["op"]]
        if len(uses) != expected_uses:
            raise ModelError(f"instruction {position}: {ins['op']} requires {expected_uses} operands")
        for name in uses:
            if name not in defined_at:
                raise ModelError(f"instruction {position}: {name!r} is used before definition")
            uses_at[name].append(position)
        _nonnegative_int(ins.get("work"), f"instruction {position}.work")
        total_work += ins["work"]
        if total_work > MAX_U32:
            raise ModelError("total region work exceeds the unsigned 32-bit profile range")
        defined_at[target] = position

    if output not in defined_at or output in inputs:
        raise ModelError("output must be a value defined by the region")
    if set(defined_at) != set(variables):
        raise ModelError("every declared variable must be an immutable input or a defined SSA value")
    uses_at[output].append(len(instructions) + 1)  # virtual publication after the final cut

    live: dict[int, list[str]] = {}
    for cut in range(len(instructions) + 1):
        names = [
            name for name, definition in defined_at.items()
            if name not in inputs and definition <= cut and any(use > cut for use in uses_at[name])
        ]
        live[cut] = sorted(names)
    live[len(instructions)] = []  # final record contains the published output instead
    return live


def checkpoint_bytes(cut: int, count: int, live: dict[int, list[str]], profile: dict) -> int:
    record = profile["record_format"]
    fixed = record["header_bytes"] + record["selector_bytes"]
    if cut == count:
        return fixed + record["output_bytes"]
    return fixed + len(live[cut]) * record["u8_bytes"]


def feasible_edges(region: dict, profile: dict, live: dict[int, list[str]]) -> dict[int, list[tuple[int, int]]]:
    work = [ins["work"] for ins in region["instructions"]]
    prefix = [0]
    for amount in work:
        prefix.append(prefix[-1] + amount)
    n, budget = len(work), profile["work_budget"]
    graph: dict[int, list[tuple[int, int]]] = {i: [] for i in range(n + 1)}
    for start in range(n):
        for end in range(start + 1, n + 1):
            if prefix[end] - prefix[start] <= budget:
                graph[start].append((end, checkpoint_bytes(end, n, live, profile)))
    return graph
