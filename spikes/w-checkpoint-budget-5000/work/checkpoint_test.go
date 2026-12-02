package main

import (
	"errors"
	"testing"
)

func runSchedule(t *testing.T, inputs [2]byte, path []byte) (byte, int, Counters) {
	t.Helper()
	store := NewStore(inputs)
	state := State{IO: inputs}
	var programReads, programWrites, snapshotReads int
	for _, cut := range path[1:] {
		if err := state.ExecuteThrough(cut); err != nil {
			t.Fatal(err)
		}
		programReads += state.Stat.ProgramReads
		programWrites += state.Stat.ProgramWrites
		if err := store.CommitState(&state, 1<<30); err != nil {
			t.Fatal(err)
		}
		snapshotReads += state.Stat.SnapshotReads
		loaded, err := store.Load(inputs)
		if err != nil {
			t.Fatal(err)
		}
		state = loaded
	}
	return state.V[7], store.WriteCount(), Counters{
		ProgramReads: programReads, ProgramWrites: programWrites,
		SnapshotReads: snapshotReads, DurableReads: store.ReadCount(),
		DurableWrites: store.WriteCount(),
	}
}

func TestSchedulesAtBudgetThresholdsMatchDirectExecution(t *testing.T) {
	inputs := [2]byte{201, 73}
	want, _, err := DirectResult(inputs)
	if err != nil {
		t.Fatal(err)
	}
	cases := []struct {
		budget int
		path   []byte
		bytes  int
	}{
		{15, []byte{0, 2, 3, 5, 8}, 19},
		{16, []byte{0, 2, 5, 8}, 14},
		{17, []byte{0, 3, 8}, 9},
	}
	for _, tc := range cases {
		t.Run(string(rune('0'+tc.budget-15)), func(t *testing.T) {
			if !ScheduleFits(tc.path, tc.budget) {
				t.Fatalf("schedule %v does not fit budget %d", tc.path, tc.budget)
			}
			got, writes, counters := runSchedule(t, inputs, tc.path)
			if got != want {
				t.Fatalf("restarted output=%d, direct output=%d", got, want)
			}
			if writes != tc.bytes {
				t.Fatalf("durable writes=%d, model=%d", writes, tc.bytes)
			}
			if counters.ProgramReads == 0 || counters.SnapshotReads == 0 || counters.DurableReads == 0 {
				t.Fatalf("instrumentation did not record reads: %+v", counters)
			}
		})
	}
	if ScheduleFits([]byte{0, 1, 2, 3, 4, 5, 8}, 14) {
		t.Fatal("budget 14 unexpectedly admits a route through the heavy fifth instruction")
	}
}

func TestFarthestGreedyWritesSixteenWhileOptimalScheduleWritesFourteen(t *testing.T) {
	inputs := [2]byte{201, 73}
	greedy := []byte{0, 4, 7, 8}
	optimal := []byte{0, 2, 5, 8}
	if !ScheduleFits(greedy, 16) || !ScheduleFits(optimal, 16) {
		t.Fatal("expected both schedules to fit the 16-unit profile")
	}
	_, greedyWrites, _ := runSchedule(t, inputs, greedy)
	_, optimalWrites, _ := runSchedule(t, inputs, optimal)
	if greedyWrites != 16 || optimalWrites != 14 {
		t.Fatalf("greedy=%d bytes, optimal=%d bytes; want 16 and 14", greedyWrites, optimalWrites)
	}
}

func TestPowerCutAtEveryPayloadAndSelectorWriteKeepsAValidCheckpoint(t *testing.T) {
	inputs := [2]byte{201, 73}
	base0 := NewStore(inputs)
	state2 := State{IO: inputs}
	if err := state2.ExecuteThrough(2); err != nil {
		t.Fatal(err)
	}
	base2 := base0.Clone()
	if err := base2.CommitState(&state2, 1<<30); err != nil {
		t.Fatal(err)
	}

	state5, err := base2.Load(inputs)
	if err != nil {
		t.Fatal(err)
	}
	if err := state5.ExecuteThrough(5); err != nil {
		t.Fatal(err)
	}
	base5 := base2.Clone()
	if err := base5.CommitState(&state5, 1<<30); err != nil {
		t.Fatal(err)
	}

	state8, err := base5.Load(inputs)
	if err != nil {
		t.Fatal(err)
	}
	if err := state8.ExecuteThrough(8); err != nil {
		t.Fatal(err)
	}

	scenarios := []struct {
		name      string
		base      *Store
		candidate State
		oldPC     byte
		newPC     byte
	}{
		{"pc2", base0, state2, 0, 2},
		{"pc5", base2, state5, 2, 5},
		{"pc8", base5, state8, 5, 8},
	}
	want, _, err := DirectResult(inputs)
	if err != nil {
		t.Fatal(err)
	}
	for _, scenario := range scenarios {
		t.Run(scenario.name, func(t *testing.T) {
			payload, err := scenario.candidate.EncodeCheckpoint()
			if err != nil {
				t.Fatal(err)
			}
			for cut := 0; cut <= len(payload)+1; cut++ {
				t.Run(string(rune('A'+cut)), func(t *testing.T) {
					store := scenario.base.Clone()
					if err := store.Commit(payload, cut); !errors.Is(err, ErrPowerCut) {
						t.Fatalf("expected simulated cut at write %d, got %v", cut, err)
					}
					restarted, err := store.Load(inputs)
					if err != nil {
						t.Fatalf("selected checkpoint unreadable: %v", err)
					}
					wantPC := scenario.oldPC
					if cut == len(payload)+1 {
						wantPC = scenario.newPC
					}
					if restarted.PC != wantPC {
						t.Fatalf("selected PC=%d, want %d", restarted.PC, wantPC)
					}
					if err := restarted.ExecuteThrough(8); err != nil {
						t.Fatal(err)
					}
					if restarted.V[7] != want {
						t.Fatalf("recovered output=%d, direct=%d", restarted.V[7], want)
					}
				})
			}
		})
	}
}

func TestPublishingSelectorBeforePayloadExposesTornRecord(t *testing.T) {
	inputs := [2]byte{201, 73}
	base := NewStore(inputs)
	state := State{IO: inputs}
	if err := state.ExecuteThrough(2); err != nil {
		t.Fatal(err)
	}
	if err := base.CommitState(&state, 1<<30); err != nil {
		t.Fatal(err)
	}
	if err := state.ExecuteThrough(5); err != nil {
		t.Fatal(err)
	}
	payload, err := state.EncodeCheckpoint()
	if err != nil {
		t.Fatal(err)
	}

	bad := base.Clone()
	bad.mu.Lock()
	inactive := byte(1 - bad.selector)
	bad.slots[inactive] = append([]byte(nil), payload[:2]...) // header only, no live values
	bad.selector = inactive                                  // deliberately publish too early
	bad.mu.Unlock()
	if _, err := bad.Load(inputs); err == nil {
		t.Fatal("early selector publication exposed a torn checkpoint without detection")
	}
}

func TestRecordCostsMatchActualEncodedBytes(t *testing.T) {
	expected := map[byte]int{1: 4, 2: 4, 3: 5, 4: 6, 5: 6, 6: 7, 7: 6, 8: 4}
	for pc := byte(1); pc <= 8; pc++ {
		if got := RecordCost(pc); got != expected[pc] {
			t.Errorf("PC %d modeled bytes=%d, expected=%d", pc, got, expected[pc])
		}
		state := State{IO: [2]byte{201, 73}}
		if err := state.ExecuteThrough(pc); err != nil {
			t.Fatal(err)
		}
		payload, err := state.EncodeCheckpoint()
		if err != nil {
			t.Fatal(err)
		}
		store := NewStore(state.IO)
		if err := store.Commit(payload, 1<<30); err != nil {
			t.Fatal(err)
		}
		if got, want := store.WriteCount(), RecordCost(pc); got != want {
			t.Errorf("PC %d actual durable writes=%d, model=%d", pc, got, want)
		}
		restored, err := DecodeCheckpoint(store.SelectedRecord(), state.IO)
		if err != nil {
			t.Fatalf("PC %d did not round-trip: %v", pc, err)
		}
		if restored.PC != pc {
			t.Errorf("PC %d restored as %d", pc, restored.PC)
		}
	}
}

func TestProgramInstrumentationCountsReadsAndWritesWithoutMutatingInputs(t *testing.T) {
	inputs := [2]byte{255, 1}
	state := State{IO: inputs}
	if err := state.ExecuteThrough(8); err != nil {
		t.Fatal(err)
	}
	if state.IO != inputs {
		t.Fatalf("immutable inputs changed: got %v, want %v", state.IO, inputs)
	}
	if state.Stat.ProgramReads == 0 || state.Stat.ProgramWrites != 8 {
		t.Fatalf("unexpected instruction instrumentation: %+v", state.Stat)
	}
}

func TestEveryFeasibleCutSetRecoversAtEveryEdgeThreshold(t *testing.T) {
	inputs := [2]byte{201, 73}
	want, _, err := DirectResult(inputs)
	if err != nil {
		t.Fatal(err)
	}
	work := []int{8, 7, 1, 0, 15, 0, 1, 1}
	budgets := map[int]bool{}
	for start := 0; start < len(work); start++ {
		sum := 0
		for end := start + 1; end <= len(work); end++ {
			sum += work[end-1]
			for _, budget := range []int{max(0, sum-1), sum, sum + 1} {
				budgets[budget] = true
			}
		}
	}
	for budget := range budgets {
		for mask := 0; mask < 1<<7; mask++ {
			path := []byte{0}
			for cut := 1; cut < 8; cut++ {
				if mask&(1<<(cut-1)) != 0 {
					path = append(path, byte(cut))
				}
			}
			path = append(path, 8)
			if !ScheduleFits(path, budget) {
				continue
			}
			got, writes, _ := runSchedule(t, inputs, path)
			if got != want {
				t.Fatalf("budget %d path %v recovered %d, direct result %d", budget, path, got, want)
			}
			expectedWrites := 0
			for _, cut := range path[1:] {
				expectedWrites += RecordCost(cut)
			}
			if writes != expectedWrites {
				t.Fatalf("budget %d path %v wrote %d bytes, model says %d", budget, path, writes, expectedWrites)
			}
		}
	}
}

func TestLoweredU8RegionMatchesIndependentReferenceForEveryInputPair(t *testing.T) {
	for a := 0; a < 256; a++ {
		for b := 0; b < 256; b++ {
			v1 := uint8(a)
			v2 := v1 + uint8(a)
			v3 := v2 ^ uint8(b)
			v4 := v3
			v5 := v4 + v2
			v6 := v5 ^ v3
			v7 := v6 + v4
			want := v7 + v5 + v3

			got, _, err := DirectResult([2]byte{byte(a), byte(b)})
			if err != nil {
				t.Fatal(err)
			}
			if got != want {
				t.Fatalf("input pair (%d,%d): lowered result %d, reference %d", a, b, got, want)
			}
		}
	}
}

func TestWrappingU8Arithmetic(t *testing.T) {
	state := State{IO: [2]byte{255, 1}}
	if err := state.ExecuteThrough(8); err != nil {
		t.Fatal(err)
	}
	if state.V[1] != 254 {
		t.Fatalf("u8 add did not wrap: got %d", state.V[1])
	}
}
