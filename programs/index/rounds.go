package index

import (
	"bufio"
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"math/big"
	"os"
	"slices"
	"sync"

	"github.com/ethereum/go-ethereum/common"
)

// RoundsFileName is the second file in the index's folder: what each ended
// round fixes that only views give, one line a round, written once. Its
// first line is the same as events.jsonl's:
//
//	{"format":2,"chain_id":…,"controller":"0x…","first_block":…}
//	{"round":2,"values":{"fee":["500000","500000"],"emission":[…],"schedule":[…],"reward_delay":[…],"buyback_cuts":[…]},
//	 "total_stake_wei":"…","stake_wei":{"0x…":"…"}}
//
// Each values entry is valuesAt(group, round) of R-25's groups 1, 2, 3, 4
// and 8, and of group 10 as "executor" for a round with a buy; stake_wei lists every node with stake at the start of the round,
// and the others had none. Neither can change once the round has started
// (a value counts from 7 rounds after its announcement, and stake from the
// round after a bond). The file is derived and disposable like
// events.jsonl: emptied to its first line when events.jsonl is (a
// rollback, or a rebuild), and emptied when its first line is not
// events.jsonl's. A last line cut short by a kill is dropped on open, and
// so is every line from the first that cannot be read.
const RoundsFileName = "rounds.jsonl"

// LineGroup is one of R-25's groups a line holds, by the name it gives it.
type LineGroup struct {
	Name  string
	Group int64
}

// LineGroups are the groups every line holds.
var LineGroups = []LineGroup{{"fee", 1}, {"emission", 2}, {"schedule", 3}, {"reward_delay", 4}, {"buyback_cuts", 8}}

// ExecutorGroup is the buyback executor in force, R-25's group 10, which a
// line holds only for a round with a buy when it was read: the round page
// counts a buy only if its executor is the one in force for its round.
var ExecutorGroup = LineGroup{"executor", 10}

// RoundLine is one line of rounds.jsonl.
type RoundLine struct {
	Round      uint64
	Values     map[string][]*big.Int // by LineGroups' names, and ExecutorGroup's when held
	TotalStake *big.Int
	Stake      map[common.Address]*big.Int // the nodes with stake above 0
}

type roundLineJSON struct {
	Round      *uint64             `json:"round"`
	Values     map[string][]string `json:"values"`
	TotalStake string              `json:"total_stake_wei"`
	Stake      map[string]string   `json:"stake_wei"`
}

// MarshalJSON writes the line, each number a decimal string.
func (l RoundLine) MarshalJSON() ([]byte, error) {
	out := roundLineJSON{Round: &l.Round, Values: map[string][]string{}, TotalStake: l.TotalStake.String(), Stake: map[string]string{}}
	for _, g := range LineGroups {
		vs := make([]string, len(l.Values[g.Name]))
		for i, v := range l.Values[g.Name] {
			vs[i] = v.String()
		}
		out.Values[g.Name] = vs
	}
	if ex, ok := l.Values[ExecutorGroup.Name]; ok {
		vs := make([]string, len(ex))
		for i, v := range ex {
			vs[i] = v.String()
		}
		out.Values[ExecutorGroup.Name] = vs
	}
	for a, s := range l.Stake {
		out.Stake[a.Hex()] = s.String()
	}
	return json.Marshal(out)
}

// UnmarshalJSON reads a line, refusing one with a group, a number or an
// address missing or malformed.
func (l *RoundLine) UnmarshalJSON(raw []byte) error {
	var in roundLineJSON
	if err := json.Unmarshal(raw, &in); err != nil {
		return err
	}
	if in.Round == nil || *in.Round == 0 {
		return fmt.Errorf("a line with no round")
	}
	num := func(s string) (*big.Int, error) { return number(json.RawMessage(fmt.Sprintf("%q", s))) }
	out := RoundLine{Round: *in.Round, Values: map[string][]*big.Int{}, Stake: map[common.Address]*big.Int{}}
	for _, g := range append(slices.Clone(LineGroups), ExecutorGroup) {
		vs, ok := in.Values[g.Name]
		if !ok && g != ExecutorGroup {
			return fmt.Errorf("round %d's line has no %s", out.Round, g.Name)
		}
		for _, s := range vs {
			v, err := num(s)
			if err != nil {
				return fmt.Errorf("round %d's %s: %w", out.Round, g.Name, err)
			}
			out.Values[g.Name] = append(out.Values[g.Name], v)
		}
		if ok && out.Values[g.Name] == nil {
			out.Values[g.Name] = []*big.Int{}
		}
	}
	var err error
	if out.TotalStake, err = num(in.TotalStake); err != nil {
		return fmt.Errorf("round %d's total stake: %w", out.Round, err)
	}
	for a, s := range in.Stake {
		if !common.IsHexAddress(a) {
			return fmt.Errorf("round %d's stake of %q", out.Round, a)
		}
		if out.Stake[common.HexToAddress(a)], err = num(s); err != nil {
			return fmt.Errorf("round %d's stake of %s: %w", out.Round, a, err)
		}
	}
	*l = out
	return nil
}

// rounds is rounds.jsonl and where each line is in it. The explorer's loop
// writes it and its requests read it, so it holds its own lock. gen counts
// the times it was emptied: a reader holding what it read of one branch
// asks for a line of that generation, never of the branch that replaced it.
type rounds struct {
	mu   sync.RWMutex
	file *os.File
	at   map[uint64][2]int64 // each round's line: its offset and length
	end  int64
	gen  uint64
}

func openRounds(path string) (*rounds, error) {
	f, err := os.OpenFile(path, os.O_CREATE|os.O_RDWR, 0o644)
	if err != nil {
		return nil, err
	}
	return &rounds{file: f, at: map[uint64][2]int64{}}, nil
}

// load reads the file when its first line is first; otherwise, or with no
// first line to match, it empties it and writes first, if any.
func (r *rounds) load(first []byte) error {
	r.mu.Lock()
	defer r.mu.Unlock()
	r.at = map[uint64][2]int64{}
	if _, err := r.file.Seek(0, io.SeekStart); err != nil {
		return err
	}
	br := bufio.NewReaderSize(r.file, 1<<20)
	head, err := br.ReadBytes('\n')
	if first == nil || err != nil || !bytes.Equal(head, first) {
		return r.emptyLocked(first)
	}
	offset := int64(len(head))
	for {
		line, err := br.ReadBytes('\n')
		if err == io.EOF {
			break // a last line with no end is a write cut short: dropped
		}
		if err != nil {
			return err
		}
		var l RoundLine
		if json.Unmarshal(line, &l) != nil {
			break // and every line after it
		}
		if _, dup := r.at[l.Round]; !dup {
			r.at[l.Round] = [2]int64{offset, int64(len(line))}
		}
		offset += int64(len(line))
	}
	r.end = offset
	if err := r.file.Truncate(offset); err != nil {
		return err
	}
	_, err = r.file.Seek(offset, io.SeekStart)
	return err
}

// empty keeps only first, the file's first line (nothing when nil).
func (r *rounds) empty(first []byte) error {
	r.mu.Lock()
	defer r.mu.Unlock()
	return r.emptyLocked(first)
}

func (r *rounds) emptyLocked(first []byte) error {
	r.at, r.end = map[uint64][2]int64{}, 0
	r.gen++
	if err := r.file.Truncate(0); err != nil {
		return err
	}
	if _, err := r.file.Seek(0, io.SeekStart); err != nil {
		return err
	}
	if first != nil {
		if _, err := r.file.Write(first); err != nil {
			return err
		}
		r.end = int64(len(first))
	}
	return r.file.Sync()
}

// HasLine says whether round's line is written.
func (ix *Index) HasLine(round uint64) bool {
	r := ix.rounds
	r.mu.RLock()
	defer r.mu.RUnlock()
	_, ok := r.at[round]
	return ok
}

// LinesGeneration is the file's generation: it changes each time the file
// is emptied (a rollback, a rebuild).
func (ix *Index) LinesGeneration() uint64 {
	r := ix.rounds
	r.mu.RLock()
	defer r.mu.RUnlock()
	return r.gen
}

// Line reads round's line from the file: nil when it has none.
func (ix *Index) Line(round uint64) (*RoundLine, error) {
	return ix.LineOf(round, ix.LinesGeneration())
}

// LineOf reads round's line as the file held it in generation gen: nil
// when it has none, or when the file has been emptied since, so a line of
// another branch is never paired with what was read of this one.
func (ix *Index) LineOf(round, gen uint64) (*RoundLine, error) {
	r := ix.rounds
	r.mu.RLock()
	defer r.mu.RUnlock()
	at, ok := r.at[round]
	if !ok || r.gen != gen {
		return nil, nil
	}
	buf := make([]byte, at[1])
	if _, err := r.file.ReadAt(buf, at[0]); err != nil {
		return nil, err
	}
	var l RoundLine
	if err := json.Unmarshal(buf, &l); err != nil {
		return nil, fmt.Errorf("%s, round %d: %w", RoundsFileName, round, err)
	}
	return &l, nil
}

// WriteLine appends a round's line and syncs it. A round already written
// keeps its line; the file has no first line before Begin.
func (ix *Index) WriteLine(l RoundLine) error {
	r := ix.rounds
	r.mu.Lock()
	defer r.mu.Unlock()
	if _, ok := r.at[l.Round]; ok {
		return nil
	}
	if ix.header == nil {
		return fmt.Errorf("%s has no first line yet", RoundsFileName)
	}
	b, err := json.Marshal(l)
	if err != nil {
		return err
	}
	b = append(b, '\n')
	if _, err := r.file.WriteAt(b, r.end); err != nil {
		return err
	}
	if err := r.file.Sync(); err != nil {
		return err
	}
	r.at[l.Round] = [2]int64{r.end, int64(len(b))}
	r.end += int64(len(b))
	return nil
}
