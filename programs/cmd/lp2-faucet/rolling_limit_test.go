package main

import (
	"context"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/ethereum/go-ethereum/common"
)

// limitedRun starts a faucet over c and dir with a limit of one grant an
// hour, counted in grantsLog, on the clock *clock.
func limitedRun(t *testing.T, c *fake, dir, grantsLog string, clock *time.Time) *run {
	t.Helper()
	r := start(c, dir, -1, 5000, 0)
	r.f.perWindow, r.f.window, r.f.grantsLog = 1, time.Hour, grantsLog
	r.f.now = func() time.Time { return *clock }
	if err := r.f.loadGrants(); err != nil {
		t.Fatal(err)
	}
	return r
}

func grantLines(t *testing.T, path string) int {
	t.Helper()
	data, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	return strings.Count(string(data), "\n")
}

// A grant made while its record could not be written is not lost from
// the limit: it stays in flight in the journal, and nothing more is
// granted until it is recorded. Recorded after a restart, it counts
// against the limit; resolved again after a crash between its record and
// the journal, it counts once.
func TestAGrantWhoseRecordFailedStillCountsAfterARestart(t *testing.T) {
	c := newFake(t)
	dir := t.TempDir()
	state := filepath.Join(dir, "state")
	grantsLog := filepath.Join(state, "grants.txt") // its folder is missing: the write fails
	clock := time.Unix(1795000000, 0)
	c.register(node(1))
	c.register(node(2))

	r := limitedRun(t, c, dir, grantsLog, &clock)
	if err := r.f.tick(context.Background()); err == nil || !strings.Contains(err.Error(), "could not record the grant") {
		t.Fatalf("tick: %v, want the failed record", err)
	}
	if err := r.f.tick(context.Background()); err == nil {
		t.Fatal("a second poll with the record still failing went on")
	}
	wantGrants(t, c, map[common.Address]int{node(1): 1})
	if e := r.journal(t); e.Outcome != pending || e.Node != node(1) {
		t.Fatalf("journal %s for %s, want the grant to node 1 still in flight", e.Outcome, e.Node)
	}

	// The storage recovers; restarted within a minute.
	if err := os.Mkdir(state, 0o700); err != nil {
		t.Fatal(err)
	}
	clock = clock.Add(30 * time.Second)
	r = limitedRun(t, c, dir, grantsLog, &clock)
	r.tick(t)
	wantGrants(t, c, map[common.Address]int{node(1): 1})
	if e := r.journal(t); e.Outcome != granted {
		t.Fatalf("journal %s, want granted", e.Outcome)
	}
	if got := r.lines("rate limited: "); len(got) != 1 || !strings.Contains(got[0], node(2).Hex()) {
		t.Fatalf("rate limited lines %v, want one naming node 2", got)
	}

	// Killed after the record and before the journal said granted: each
	// restart resolves the grant again and counts it once.
	e := r.journal(t)
	e.Outcome = pending
	if err := writeJournal(r.f.journal, e); err != nil {
		t.Fatal(err)
	}
	for i := 0; i < 2; i++ {
		clock = clock.Add(time.Second)
		r = limitedRun(t, c, dir, grantsLog, &clock)
		r.tick(t)
		if n := len(r.f.recent); n != 1 {
			t.Fatalf("restart %d counts %d grants in the window, want 1", i+1, n)
		}
	}
	wantGrants(t, c, map[common.Address]int{node(1): 1})
	if n := grantLines(t, grantsLog); n != 1 {
		t.Fatalf("grants.txt holds %d lines, want 1", n)
	}

	// An hour after the grant, node 2 is granted.
	clock = time.Unix(1795000000+3600+30, 0)
	r.tick(t)
	wantGrants(t, c, map[common.Address]int{node(1): 1, node(2): 1})
}

// A restart keeps a grant's window to the nanosecond: a grant at .900 of
// a second holds its place until .900 of that second an hour on. A line
// of whole seconds, as earlier faucets wrote, holds it to the end of
// that second.
func TestARestartKeepsTheWholeWindow(t *testing.T) {
	c := newFake(t)
	dir := t.TempDir()
	grantsLog := filepath.Join(dir, "grants.txt")
	start0 := time.Unix(1795000000, 900_000_000)
	clock := start0
	c.register(node(1))
	c.register(node(2))
	r := limitedRun(t, c, dir, grantsLog, &clock)
	r.tick(t)
	wantGrants(t, c, map[common.Address]int{node(1): 1})

	clock = start0.Add(time.Hour - 800*time.Millisecond) // 01:00:00.100
	r = limitedRun(t, c, dir, grantsLog, &clock)
	r.tick(t)
	wantGrants(t, c, map[common.Address]int{node(1): 1})
	clock = start0.Add(time.Hour) // 01:00:00.900
	r.tick(t)
	wantGrants(t, c, map[common.Address]int{node(1): 1, node(2): 1})

	old := filepath.Join(t.TempDir(), "grants.txt")
	if err := os.WriteFile(old, []byte("1795000000 "+strings.ToLower(node(1).Hex())+"\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	for _, c := range []struct {
		at   time.Time
		held int
	}{{time.Unix(1795003600, 999_999_999), 1}, {time.Unix(1795003601, 0), 0}} {
		clock = c.at
		f := &faucet{perWindow: 1, window: time.Hour, grantsLog: old, now: func() time.Time { return clock }}
		f.init()
		if err := f.loadGrants(); err != nil || len(f.recent) != c.held {
			t.Fatalf("an earlier faucet's line read at %s: %d held, %v; want %d", c.at, len(f.recent), err, c.held)
		}
	}
}
