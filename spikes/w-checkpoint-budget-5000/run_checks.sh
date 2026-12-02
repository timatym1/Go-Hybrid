#!/bin/sh
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

python3 -m unittest discover -s "$ROOT/tests" -v
python3 "$ROOT/checkpoint_budget_optimizer.py" --self-test --threshold-sweep --output "$TMP/schedule.json"
python3 "$ROOT/checkpoint_budget_optimizer.py" --budget 14 --output "$TMP/refusal.json"
python3 "$ROOT/checkpoint_budget_verifier.py" --certificate "$TMP/schedule.json"
python3 "$ROOT/checkpoint_budget_verifier.py" --budget 14 --certificate "$TMP/refusal.json"
python3 "$ROOT/checkpoint_budget_verifier.py" --certificate "$ROOT/certificates/budget-16.schedule.json"
python3 "$ROOT/checkpoint_budget_verifier.py" --budget 14 --certificate "$ROOT/certificates/budget-14.refusal.json"
python3 -m compileall -q "$ROOT/checkpoint_budget_model.py" "$ROOT/checkpoint_budget_optimizer.py" "$ROOT/checkpoint_budget_verifier.py" "$ROOT/tests"
(cd "$ROOT/work" && test -z "$(gofmt -d *.go)" && go test -race ./... && go vet ./...)
