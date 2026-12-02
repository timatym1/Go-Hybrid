# W-5000 — Checkpoint-budget proof spike

- **Issue:** [#5000](https://github.com/limitlessprojects/Go-Hybrid/issues/5000)
- **Executable artifact:** [spikes/w-checkpoint-budget-5000/](../../spikes/w-checkpoint-budget-5000/)
- **Results:** [RESULTS.md](../../spikes/w-checkpoint-budget-5000/RESULTS.md)
- **Verifier:** `python3 spikes/w-checkpoint-budget-5000/checkpoint_budget_verifier.py --certificate <certificate.json>`

The spike admits only straight-line immutable-input `u8` scalar regions and a fixed device record format. It produces either a minimum-write schedule with a potential lower-bound proof or a closed-set refusal witness. The bootloader-side verifier independently re-derives liveness, feasible edges, and record byte costs (without importing the optimizer's graph builder) and checks the proof without importing the optimizer.

The eight-instruction fixture produces a 14-byte schedule at a 16-work-unit budget; the farthest-affordable greedy baseline writes 16 bytes. At budget 14, the verifier accepts a closed set `{0,1,2,3,4}` that excludes the exit. The reproducible gate and its current pass/fail state are recorded in the spike results; do not treat expected fixture values as measured hardware results.

This is research evidence only. The work-unit profile and atomic ordered-write assumptions are synthetic and have not been measured on target hardware. Compiler emission, `.hy` admission, build-identity signing, and production bootloader integration remain open.
