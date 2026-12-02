# W-5000 spike results

**Issue:** #5000  
**Run date:** 2026-12-02  
**Scope:** independent model/optimizer/verifier plus an instrumented Go lowering and restart simulator. No production compiler integration.

The bootloader-side verifier independently re-derives live values, feasible edges, and checkpoint byte costs from the validated region/profile. It does not import the optimizer or its graph builder; the shared code is limited to strict schema validation and canonical hashing.

## Pre-registered hypotheses

| Gate | Falsifiable expectation | Result |
|---|---|---|
| H1 — optimal schedule | At budget 16, the verifier accepts a schedule costing 14 bytes and a lower-bound potential proving no cheaper feasible schedule exists. | **PASS** |
| H2 — refusal proof | At budget 14, the verifier accepts a closed set containing start `0`, excluding exit `8`, with no feasible edge leaving it. | **PASS** |
| H3 — independent checking | Mutated path costs, potentials, profile hashes, record formats, and closed-set witnesses are rejected. | **PASS** |
| H4 — independent oracle | DP results agree with exhaustive cut enumeration on 2,000 seeded small SSA regions and budgets. | **PASS** |
| H5 — lowering/recovery | Go record writes match the model; rebooted execution equals uninterrupted execution; every payload/selector cut leaves a valid selected checkpoint. | **PASS** in the simulator |
| H6 — threshold sensitivity | Certificates verify at one unit below, exactly at, and one unit above every distinct edge-work threshold. | **PASS** — 44 budget cases |

## Main fixture

The eight-instruction fixture uses immutable inputs, `u8` scalar operations, and a fixed record format: 2 header bytes, 1 selector byte, 1 byte per live `u8`, and 1 output byte.

| Work budget | Optimizer result | Writes |
|---:|---|---:|
| 14 | Refusal; closed positions `{0,1,2,3,4}` | — |
| 15 | Schedule `[0,2,3,5,8]` | 19 bytes |
| 16 | Schedule `[0,2,5,8]` | **14 bytes** |
| 17 | Schedule `[0,3,8]` | 9 bytes |

At budget 16, the farthest-affordable greedy baseline chooses `[0,4,7,8]` and writes **16 bytes**. The DP schedule writes **14 bytes**, a 12.5% reduction in successful-pass writes for this fixture. This is a synthetic fixture measurement, not a universal improvement claim.

At budget 16, checkpoint costs are `4 + 6 + 4 = 14` bytes. At budget 14, the reachable set is `{0,1,2,3,4}`; the fifth instruction costs 15 work units, so no feasible edge leaves that set for positions `5..8`.

## Go lowering and crash checks

- Tested schedules at budgets 15, 16, and 17; all fit their per-boot work budgets and reproduce uninterrupted output after cold restart.
- Instrumented scalar program reads/writes, snapshot reads, durable record reads, and durable writes.
- Actual durable writes equal the model's byte costs for every checkpoint position.
- Injected simulated power cuts before the first payload byte, after every payload byte, and after selector publication for checkpoints at PCs 2, 5, and 8. Every reboot selected a decodable old or new checkpoint and completed to the same output as uninterrupted execution.
- Go race detector and `go vet` passed.

## Commands actually run

Environment: Python 3.13.5; Go 1.23.2 linux/amd64. The repository's pinned Go toolchain is 1.26.9; this local spike run did not use that pinned toolchain.

```text
python3 -m unittest discover -s tests -v                 23/23 PASS
python3 checkpoint_budget_optimizer.py --self-test       2,000 seeded exhaustive comparisons PASS
python3 checkpoint_budget_optimizer.py --threshold-sweep 44 cases; all certificates independently verified
python3 checkpoint_budget_verifier.py --certificate ...  schedule certificate VERIFIED
python3 checkpoint_budget_verifier.py --budget 14 ...    refusal certificate VERIFIED
go test -v ./...                                         PASS
go test -race ./...                                     PASS
go vet ./...                                             PASS
python3 -m compileall -q ...                              PASS
```

## What this does not prove

1. Work units are synthetic. No energy, latency, brownout, flash-wear, or target-device measurements were made.
2. The storage simulator assumes ordered durable byte writes and an atomic one-byte selector. A mutex only models atomic visibility in the Go process; it is not a hardware durability proof.
3. The region is a strict JSON IR fixture, not parsed `.hy` source. Compiler admission, lowering correctness, build identity integration, certificate signing, and deployment-tool integration remain future work.
4. The byte objective counts successful planned writes. Retries and repeated brownout cycles add wear.
5. The checker is scoped to the fixed schema and straight-line `u8` subset. Extending types, control flow, pointers, or foreign effects requires a new proof model and negative tests.
6. The local Go test used 1.23.2, not the repository-pinned 1.26.9. Re-run in the project's pinned environment and hosted CI before treating the spike as upstream-verified.

**Verdict:** the mathematical certificate contract is executable and falsifiable for the admitted subset. The evidence supports a research spike, not a claim that Hybrid now emits production checkpoint certificates or that a physical bootloader can safely install them.
