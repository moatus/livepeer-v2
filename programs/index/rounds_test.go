package index

import (
	"math/big"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/ethereum/go-ethereum/common"
)

func line(r uint64) RoundLine {
	vs := map[string][]*big.Int{}
	for _, g := range LineGroups {
		vs[g.Name] = []*big.Int{big.NewInt(g.Group)}
	}
	return RoundLine{Round: r, Values: vs, TotalStake: big.NewInt(400), Stake: map[common.Address]*big.Int{nodeA: big.NewInt(400)}}
}

// rounds.jsonl keeps events.jsonl's first line and a line a round, read
// back as written; a last line cut short by a kill is dropped on open; a
// rollback empties it with events.jsonl; a first line not events.jsonl's
// empties it.
func TestRoundsFileFollowsTheIndex(t *testing.T) {
	f := newChain(&clock{})
	busy(f)
	dir := t.TempDir()
	ix := open(t, dir, 1000)
	catchUp(t, ix, source(f, 1000), 1000)
	for _, r := range []uint64{3, 2} {
		if err := ix.WriteLine(line(r)); err != nil {
			t.Fatal(err)
		}
	}
	path := filepath.Join(dir, RoundsFileName)
	whole, _ := os.ReadFile(path)
	events, _ := os.ReadFile(filepath.Join(dir, FileName))
	if first := strings.SplitAfter(string(whole), "\n")[0]; first != strings.SplitAfter(string(events), "\n")[0] {
		t.Errorf("rounds.jsonl's first line %q is not events.jsonl's", first)
	}
	ix.Close()
	os.WriteFile(path, append(whole, []byte(`{"round":1,"values":{"fee"`)...), 0o644)
	ix = open(t, dir, 1000)
	got, err := ix.Line(2)
	if err != nil || got == nil || got.TotalStake.Int64() != 400 || got.Stake[nodeA].Int64() != 400 ||
		got.Values["schedule"][0].Int64() != 3 || ix.HasLine(1) || len(ix.rounds.at) != 2 {
		t.Fatalf("after the kill: line 2 %+v, %v; %d lines", got, err, len(ix.rounds.at))
	}
	if raw, _ := os.ReadFile(path); string(raw) != string(whole) {
		t.Errorf("the cut-off line was not dropped")
	}

	// A rollback empties it to its first line.
	f.fork, f.branch = 440, "other"
	f.add(started(460, 3))
	f.head = 1100
	catchUp(t, ix, source(f, 1000), 1100)
	if raw, _ := os.ReadFile(path); ix.Rollbacks() != 1 || len(ix.rounds.at) != 0 || strings.Count(string(raw), "\n") != 1 {
		t.Errorf("after a rollback: %d rollbacks, %d lines:\n%s", ix.Rollbacks(), len(ix.rounds.at), raw)
	}

	// A first line that is not events.jsonl's empties it.
	ix.WriteLine(line(2))
	ix.Close()
	raw, _ := os.ReadFile(path)
	os.WriteFile(path, []byte(strings.Replace(string(raw), `"chain_id":1337`, `"chain_id":1`, 1)), 0o644)
	ix = open(t, dir, 1000)
	if len(ix.rounds.at) != 0 || ix.HasLine(2) {
		t.Errorf("a file of another first line kept %d lines", len(ix.rounds.at))
	}
}

// A kill in a rollback, between emptying one file and the other, never
// leaves lines of the branch left beside an events.jsonl that reads the
// replacement from the start: started again on the new branch, the index
// holds no line of the old one.
func TestAKillInARollbackKeepsNoLineOfTheBranchLeft(t *testing.T) {
	f := newChain(&clock{})
	busy(f)
	dir := t.TempDir()
	ix := open(t, dir, 1000)
	catchUp(t, ix, source(f, 1000), 1000)
	for _, r := range []uint64{3, 2} {
		if err := ix.WriteLine(line(r)); err != nil {
			t.Fatal(err)
		}
	}
	// rounds.jsonl cannot be written: the reset stops at it, as a kill
	// there would.
	ix.rounds.file.Close()
	if ix.reset() == nil {
		t.Fatal("the reset did not stop")
	}
	ix.Close()

	f.fork, f.branch = 440, "other"
	f.add(started(460, 3))
	f.head = 1100
	ix = open(t, dir, 1000)
	catchUp(t, ix, source(f, 1000), 1100)
	if ix.HasLine(2) || ix.HasLine(3) {
		raw, _ := os.ReadFile(filepath.Join(dir, RoundsFileName))
		t.Errorf("started again on the new branch, the index keeps lines of the branch left:\n%s", raw)
	}
}
