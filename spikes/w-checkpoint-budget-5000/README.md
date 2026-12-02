# W-5000 — Checkpoint-budget certificates

**Issue:** [#5000 — Let a bootloader verify a Hybrid pipeline's checkpoint budget](https://github.com/limitlessprojects/Go-Hybrid/issues/5000)  
**Status:** executable research spike; not a compiler or production bootloader integration.

This spike tests the core contract: for a fixed straight-line scalar region and a declared device profile, produce either (a) a minimum-write checkpoint schedule with an independently checkable lower-bound certificate, or (b) a checkable proof that the exit cannot be reached within one boot's work budget.

## Admitted model

- Straight-line SSA-like operations: `u8_copy`, `u8_add`, `u8_add3`, and `u8_xor`.
- Exactly one `u8` result per instruction; immutable `u8` inputs.
- Pointers, branches, loops, I/O, foreign calls, mutable inputs, and non-`u8` values are excluded. Unknown schema fields and operations fail closed. Schema v1 fixes the record to a 2-byte header, 1-byte selector, and 1-byte scalar/output payload fields.
- Device profile explicitly asserts ordered durable writes and an atomic selector. Those are assumptions to be measured on a target, not inferred by this spike.
- A checkpoint stores the fixed header, selector, and exactly the values defined by that position that are read later. The final checkpoint stores the published output instead of a live-value payload.

For instruction positions `0..n`, an edge `i -> j` exists iff the sum of work units for instructions `i+1..j` is at most the profile budget. Its weight is the number of bytes written by the checkpoint at `j`.

## Proof formats

### Successful schedule

The optimizer runs shortest path over the reconstructed DAG. A certificate carries the strictly increasing path from `0` to `n`, total write bytes, a potential `d` for every position with `d(0)=0`, and SHA-256 bindings for the region fixture, full device profile, and record format.

The bootloader verifier independently re-derives liveness, feasible edges, and record byte costs from the validated input model; it does not import the optimizer or its graph builder. It checks `d(j) <= d(i) + bytes(j)` for every edge leaving a reachable position, validates every submitted path edge, and requires the final potential to equal the submitted path cost. Therefore the path is feasible and no feasible path can be cheaper. The verifier is a separate module and does not import the optimizer. Its input parser is capped at 256 KiB; the proof model is capped at 256 instructions, 512 declared values, and 64 immutable inputs.

### Refusal

A refusal certificate carries a set containing position `0` and excluding `n`. The verifier checks that no feasible edge leaves the set. No path can therefore reach the exit.

## Reproduce

From this directory:

```sh
sh run_checks.sh
python3 checkpoint_budget_optimizer.py --output /tmp/budget-16.json
python3 checkpoint_budget_optimizer.py --budget 14 --output /tmp/budget-14.json
python3 checkpoint_budget_verifier.py --certificate /tmp/budget-16.json
python3 checkpoint_budget_verifier.py --budget 14 --certificate /tmp/budget-14.json
```

Checked-in certificates are in `certificates/`.

## Experiment boundary

The Go tests exhaustively compare the lowered arithmetic against a separate reference for all 65,536 input pairs and exercise every feasible checkpoint subset around the distinct work-edge thresholds. The Go program is a deterministic lowering/storage simulator. It instruments scalar reads/writes, snapshot reads, durable record reads/writes, cold restart, and power cuts at each payload-byte and selector-write boundary. Its mutex models indivisible visibility of a one-byte selector inside this process; it does **not** prove that a physical flash controller provides atomic persistent byte writes or ordered durability. The profile must be measured on the target device before deployment.

The Python and Go fixtures are a research model, not yet a `.hy` parser, Hybrid compiler pass, generated Go emitter, cryptographic signing scheme, or production installation gate. No energy measurements or target-hardware claims are made. See [RESULTS.md](RESULTS.md) for verified outcomes and remaining falsifiers.
