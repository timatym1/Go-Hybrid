# W-5000 spike results

**Issue:** [#5000](https://github.com/limitlessprojects/Go-Hybrid/issues/5000)  
**Scope:** bounded mathematical model, independent certificate checker, and instrumented Go restart simulator. This is not compiler or production bootloader integration.

## Verification status

**Pending hosted CI for this branch.** No test result is marked PASS in this document until the dedicated `W-5000 checkpoint-budget spike` GitHub Actions workflow has run against this exact revision. The workflow runs `sh spikes/w-checkpoint-budget-5000/run_checks.sh` with the repository-pinned Go 1.26.9 toolchain.

## Expected fixture outcomes (asserted by tests, not yet CI-confirmed)

| Work budget | Expected result | Expected durable writes |
|---:|---|---:|
| 14 | Refusal witness; closed positions `{0,1,2,3,4}` | — |
| 15 | Schedule `[0,2,3,5,8]` | 19 bytes |
| 16 | Schedule `[0,2,5,8]` | **14 bytes** |
| 17 | Schedule `[0,3,8]` | 9 bytes |

At budget 16, the farthest-affordable greedy baseline is expected to choose `[0,4,7,8]` and write 16 bytes. These are synthetic fixture values, not device measurements.

## Reproducible gate

From the repository root:

```sh
sh spikes/w-checkpoint-budget-5000/run_checks.sh
```

The gate is intended to:
- run the Python unit tests;
- compare the dynamic-programming optimum with exhaustive cut enumeration on 2,000 seeded small models;
- verify schedules and refusal witnesses at one unit below, at, and one unit above every distinct edge-work threshold;
- verify both checked-in, hash-bound certificates independently;
- exercise all 65,536 input pairs against an independent wrapping-u8 reference and all feasible checkpoint subsets around each distinct Go work-edge threshold;
- compile the Python sources;
- check Go formatting, then run Go tests with the race detector and `go vet`.

The Actions log is the authoritative record of actual pass/fail counts. Update this section only from that run; do not copy historical numbers from the issue's attached experiments.

## Go lowering/recovery experiment

The Go program hand-lowers the eight-instruction fixture and instruments scalar reads/writes, snapshot reads, durable record reads/writes, cold restart, and simulated power cuts. Tests inject cuts before the first payload byte, after each payload byte, and immediately after selector publication. A mutex models atomic selector visibility within this process only; it does **not** prove physical flash atomicity, durability ordering, or power-fail behavior on a target.

## Known limits and falsifiers

1. Work units are synthetic. No energy, latency, brownout, flash-wear, or target-device measurements have been made.
2. The storage model assumes ordered durable payload writes and an atomic selector. A target device that violates either assumption falsifies the profile.
3. The input is a strict JSON IR fixture, not parsed `.hy` source. Compiler admission, lowering correctness, generated Go, build-identity binding, certificate signing, and installer/bootloader integration remain future work.
4. The byte objective counts successful planned writes; retries and repeated brownouts add wear.
5. The checker caps JSON files at 256 KiB, identifiers at 128 characters, regions at 256 instructions, 512 declared values, and 64 immutable inputs so parsing and quadratic edge reconstruction have explicit resource bounds.
6. Schema v1 fixes the record layout to a 2-byte header, 1-byte selector, and 1-byte u8/output fields; alternate layouts are rejected rather than silently simulated with mismatched Go code.
7. This spike demonstrates a proof contract for a narrow subset only. It does not establish a production-ready checkpoint feature.
