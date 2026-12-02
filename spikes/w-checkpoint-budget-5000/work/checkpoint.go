package main

import (
	"errors"
	"fmt"
	"sync"
)

const recordVersion byte = 1

var ErrPowerCut = errors.New("simulated power cut")

var liveSlots = map[byte][]int{
	1: {0},       // v1
	2: {1},       // v2
	3: {1, 2},    // v2, v3
	4: {1, 2, 3}, // v2, v3, v4
	5: {2, 3, 4}, // v3, v4, v5
	6: {2, 3, 4, 5}, // v3, v4, v5, v6
	7: {2, 4, 6}, // v3, v5, v7
}

type Counters struct {
	ProgramReads  int
	ProgramWrites int
	SnapshotReads int
	DurableReads  int
	DurableWrites int
}

type State struct {
	PC   byte
	V    [8]byte // v1..v7, result
	IO   [2]byte // immutable input_a, input_b
	Stat Counters
}

func (s *State) readValue(index int) byte {
	s.Stat.ProgramReads++
	return s.V[index]
}

func (s *State) readInput(index int) byte {
	s.Stat.ProgramReads++
	return s.IO[index]
}

func (s *State) writeValue(index int, value byte) {
	s.Stat.ProgramWrites++
	s.V[index] = value
}

// ExecuteThrough is the lowered straight-line u8 region. Go uint8 arithmetic
// intentionally wraps exactly as the admitted Hybrid scalar subset specifies.
func (s *State) ExecuteThrough(target byte) error {
	for s.PC < target {
		switch s.PC + 1 {
		case 1:
			s.writeValue(0, s.readInput(0))
		case 2:
			s.writeValue(1, s.readValue(0)+s.readInput(0))
		case 3:
			s.writeValue(2, s.readValue(1)^s.readInput(1))
		case 4:
			s.writeValue(3, s.readValue(2))
		case 5:
			s.writeValue(4, s.readValue(3)+s.readValue(1))
		case 6:
			s.writeValue(5, s.readValue(4)^s.readValue(2))
		case 7:
			s.writeValue(6, s.readValue(5)+s.readValue(3))
		case 8:
			s.writeValue(7, s.readValue(6)+s.readValue(4)+s.readValue(2))
		default:
			return fmt.Errorf("invalid PC %d", s.PC)
		}
		s.PC++
	}
	return nil
}

func (s *State) EncodeCheckpoint() ([]byte, error) {
	// Header = schema version + program counter. Selector publication is a
	// separate atomic durable write counted by Store.Commit.
	record := []byte{recordVersion, s.PC}
	if s.PC == 0 {
		return record, nil
	}
	if s.PC == 8 {
		s.Stat.SnapshotReads++
		return append(record, s.V[7]), nil // published output
	}
	slots, ok := liveSlots[s.PC]
	if !ok {
		return nil, fmt.Errorf("PC %d is not a declared checkpoint", s.PC)
	}
	for _, index := range slots {
		s.Stat.SnapshotReads++
		record = append(record, s.V[index])
	}
	return record, nil
}

func DecodeCheckpoint(record []byte, inputs [2]byte) (State, error) {
	var state State
	if len(record) < 2 || record[0] != recordVersion {
		return state, errors.New("invalid checkpoint header")
	}
	state.PC, state.IO = record[1], inputs
	if state.PC == 0 {
		if len(record) != 2 {
			return state, errors.New("invalid initial record length")
		}
		return state, nil
	}
	if state.PC == 8 {
		if len(record) != 3 {
			return state, errors.New("invalid PC8 record length")
		}
		state.V[7] = record[2]
		return state, nil
	}
	slots, ok := liveSlots[state.PC]
	if !ok || len(record) != 2+len(slots) {
		return state, fmt.Errorf("invalid checkpoint record at PC %d", state.PC)
	}
	for i, index := range slots {
		state.V[index] = record[2+i]
	}
	return state, nil
}

// Store models two durable slots and a one-byte atomic selector. The mutex
// gives indivisible visibility in this process; it does not prove flash-device
// atomic persistent writes or ordering.
type Store struct {
	slots    [2][]byte
	selector byte
	mu       sync.Mutex
	writes   int
	reads    int
}

func NewStore(inputs [2]byte) *Store {
	s := &Store{}
	s.slots[0] = []byte{recordVersion, 0}
	_ = inputs // immutable inputs are supplied again after reboot, not persisted
	return s
}

func (s *Store) Clone() *Store {
	s.mu.Lock()
	defer s.mu.Unlock()
	clone := &Store{selector: s.selector, writes: s.writes, reads: s.reads}
	for i := range s.slots {
		clone.slots[i] = append([]byte(nil), s.slots[i]...)
	}
	return clone
}

// Commit writes the inactive payload first, then atomically publishes its slot.
// crashAfter counts writes within this commit: 0 is before the first byte,
// len(payload)+1 is immediately after selector publication.
func (s *Store) Commit(payload []byte, crashAfter int) error {
	if crashAfter < 0 {
		return errors.New("crashAfter must be non-negative")
	}
	if crashAfter == 0 {
		return ErrPowerCut
	}
	// Serialize commits and reads: the selector transition is visible only
	// after the complete inactive payload has been appended.
	s.mu.Lock()
	defer s.mu.Unlock()
	inactive := 1 - s.selector
	s.slots[inactive] = nil
	for position, value := range payload {
		s.slots[inactive] = append(s.slots[inactive], value)
		s.writes++
		if position+1 == crashAfter {
			return ErrPowerCut
		}
	}
	s.selector = inactive
	s.writes++ // atomic selector publication is one durable write
	if crashAfter == len(payload)+1 {
		return ErrPowerCut
	}
	return nil
}

func (s *Store) Load(inputs [2]byte) (State, error) {
	s.mu.Lock()
	active := s.selector
	record := append([]byte(nil), s.slots[active]...)
	s.reads += 1 + len(record) // selector read plus selected record bytes
	s.mu.Unlock()
	return DecodeCheckpoint(record, inputs)
}

func (s *Store) WriteCount() int {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.writes
}

func (s *Store) ReadCount() int {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.reads
}

func (s *Store) CommitState(state *State, crashAfter int) error {
	payload, err := state.EncodeCheckpoint()
	if err != nil {
		return err
	}
	return s.Commit(payload, crashAfter)
}

func (s *Store) SelectedRecord() []byte {
	s.mu.Lock()
	defer s.mu.Unlock()
	return append([]byte(nil), s.slots[s.selector]...)
}

func DirectResult(inputs [2]byte) (byte, Counters, error) {
	state := State{IO: inputs}
	if err := state.ExecuteThrough(8); err != nil {
		return 0, state.Stat, err
	}
	return state.V[7], state.Stat, nil
}

func RecordCost(pc byte) int {
	if pc == 0 {
		return 0
	}
	if pc == 8 {
		return 2 + 1 + 1
	}
	slots, ok := liveSlots[pc]
	if !ok {
		return -1
	}
	return 2 + 1 + len(slots)
}

var workUnits = []int{8, 7, 1, 0, 15, 0, 1, 1}

func ScheduleFits(path []byte, budget int) bool {
	if len(path) < 2 || path[0] != 0 || path[len(path)-1] != 8 {
		return false
	}
	for i := 1; i < len(path); i++ {
		start, end := int(path[i-1]), int(path[i])
		if start >= end || end > len(workUnits) {
			return false
		}
		work := 0
		for j := start; j < end; j++ {
			work += workUnits[j]
		}
		if work > budget {
			return false
		}
	}
	return true
}
