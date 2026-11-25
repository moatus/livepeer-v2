package main

import (
	"context"
	"encoding/json"
	"fmt"
	"math/big"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"sync"
	"testing"

	"github.com/ethereum/go-ethereum/common"
	"github.com/ethereum/go-ethereum/common/hexutil"
	"github.com/ethereum/go-ethereum/core/types"
	"github.com/ethereum/go-ethereum/rpc"

	"lp2core/programs/index"
)

// eligibleOf is what each of n equal nodes is eligible for in round r of
// the fake deployment, (0, 840, 1) at 94 %: R-08's one division at score
// 10^6, each node's fee share and stake share 1/n.
func eligibleOf(t *testing.T, r uint64, n int64) *big.Int {
	c, err := ceiling(ints("0", "840", "1"), r)
	if err != nil {
		t.Fatal(err)
	}
	return paidAt(c, n2(940_000), n2(1), n2(n), million)
}

func n2(v int64) *big.Int { return big.NewInt(v) }

// Three rounds of three equal nodes: in round 3 one claim pays 1 wei more
// than R-08's division gives, and the round disagrees with the chain:
// every computed figure is null with the reason, and a banner names it on
// its page and on Network. Round 4 has no claim and no share mint, and
// round 5 only claims at score 0, also with no share mint: each is
// unchecked, its figures shown and marked so, never matched. Round 6,
// with a claim that agrees, and round 7, with a share mint that does, are
// matched: the round that disagrees affects no other.
func TestARoundThatDisagreesIsWithheldAndOneUnconstrainedIsUnchecked(t *testing.T) {
	f := newFake()
	third := common.HexToAddress("0xa4")
	nodes := []common.Address{nodeAt, validatorAt, third}
	f.logs = []types.Log{registered(nodeAt, 110), registered(validatorAt, 111), registered(third, 112)}
	f.stake = "3200000000000000000000" // each of the three; totalStakeAt is 9,600 LPT
	for r := uint64(3); r <= 7; r++ {
		for i, a := range nodes {
			f.logs = append(f.logs, settled(100+r*10+uint64(i), r, a, 1_000_000, 500_000, 500_000))
		}
	}
	e3 := eligibleOf(t, 3, 3)
	f.logs = append(f.logs,
		claimedLog(nodeAt, 3, 600, 1_000_000, new(big.Int).Add(e3, n2(1)).String()), // 1 wei over
		claimedLog(validatorAt, 3, 601, 1_000_000, e3.String()),
		claimedLog(nodeAt, 5, 602, 0, "0"), claimedLog(third, 5, 603, 0, "0"),
		claimedLog(nodeAt, 6, 604, 500_000, new(big.Int).Div(eligibleOf(t, 6, 3), n2(2)).String()))
	c7, _ := ceiling(ints("0", "840", "1"), 7)
	f.logs = append(f.logs, event(claimsAt, "RoundSharesMinted", 605, u(7), partOf(c7, n2(10_000)), partOf(c7, n2(50_000))),
		started(11, 900), started(12, 990))
	cfg := testConfig
	cfg.node = nil
	e := newTestExplorer(t, f, cfg)
	e.cycle(context.Background())
	h := handler(e)

	check := func(r uint64) (map[string]any, map[string]any) {
		doc := getJSON(t, h, fmt.Sprintf("/rounds/%d.json", r))
		c, _ := doc["computed"].(map[string]any)
		if c == nil {
			t.Fatalf("round %d: no computed figures: %v", r, doc["unavailable"])
		}
		return doc, c["check"].(map[string]any)
	}
	doc, ch := check(3)
	c := doc["computed"].(map[string]any)
	if ch["state"] != checkDisagrees || c["ceiling_wei"] != nil || c["eligible_wei"] != nil || c["never_minted_wei"] != nil ||
		!strings.Contains(fmt.Sprint(doc["unavailable"]), "round 3's computed figures: disagrees with the chain") {
		t.Errorf("round 3: %v, ceiling %v, unavailable %v", ch, c["ceiling_wei"], doc["unavailable"])
	}
	for _, n := range doc["nodes"].([]any) {
		if comp := n.(map[string]any)["computed"].(map[string]any); comp["eligible_wei"] != nil {
			t.Errorf("round 3: a node's eligible reward is shown: %v", comp)
		}
	}
	page := get(t, h, "/rounds/3")
	if !strings.Contains(page, `role="alert"`) || !strings.Contains(page, "disagrees with the chain") || strings.Contains(page, `class="computed`) {
		t.Errorf("round 3's page has no banner, or shows a computed figure")
	}
	net := getJSON(t, h, "/network.json")["computed_check"].(map[string]any)
	if fmt.Sprint(net["disagreeing_rounds"]) != "[3]" || net["matched"] != 2.0 || net["unchecked"] != 8.0 {
		t.Errorf("network's computed_check: %v", net)
	}
	if page := get(t, h, "/network"); !strings.Contains(page, `role="alert"`) || !strings.Contains(page, `<a href="/rounds/3">round 3</a>`) {
		t.Errorf("Network's page does not name round 3 in a banner")
	}
	for _, r := range []uint64{4, 5} {
		doc, ch := check(r)
		c := doc["computed"].(map[string]any)
		zero := map[uint64]float64{4: 0, 5: 2}[r]
		if ch["state"] != checkUnchecked || ch["zero_score_claims"] != zero || ch["claims_compared"] != 0.0 ||
			c["ceiling_wei"] == nil || c["eligible_wei"] == nil {
			t.Errorf("round %d: %v, ceiling %v", r, ch, c["ceiling_wei"])
		}
		page := get(t, h, fmt.Sprintf("/rounds/%d", r))
		if !strings.Contains(page, "computed, unchecked") || !strings.Contains(page, "unchecked: no payment on chain constrains it yet") ||
			strings.Contains(page, `role="alert"`) {
			t.Errorf("round %d's page does not mark its figures unchecked", r)
		}
	}
	for _, r := range []uint64{6, 7} {
		if doc, ch := check(r); ch["state"] != checkMatched || doc["computed"].(map[string]any)["ceiling_wei"] == nil {
			t.Errorf("round %d: %v", r, ch)
		}
	}
}

// counting is a fake chain that counts each view a line of rounds.jsonl
// holds, by round: stakeAt, totalStakeAt, and valuesAt of the groups the
// line holds.
type counting struct {
	*fakeChain
	mu    sync.Mutex
	asked map[uint64]int
}

func newCounting(f *fakeChain) *counting { return &counting{fakeChain: f, asked: map[uint64]int{}} }

func (c *counting) BatchCallContext(ctx context.Context, b []rpc.BatchElem) error {
	c.mu.Lock()
	for _, el := range b {
		if el.Method != "eth_call" {
			continue
		}
		data := el.Args[0].(map[string]any)["data"].(hexutil.Bytes)
		m, err := views.MethodById(data[:4])
		if err != nil {
			continue
		}
		args, _ := m.Inputs.Unpack(data[4:])
		switch m.Name {
		case "stakeAt":
			c.asked[args[1].(*big.Int).Uint64()]++
		case "totalStakeAt":
			c.asked[args[0].(*big.Int).Uint64()]++
		case "valuesAt":
			for _, g := range index.LineGroups {
				if args[0].(*big.Int).Int64() == g.Group {
					c.asked[args[1].(*big.Int).Uint64()]++
				}
			}
		}
	}
	c.mu.Unlock()
	return c.fakeChain.BatchCallContext(ctx, b)
}

// in is how many of those views were sent for rounds from to to.
func (c *counting) in(from, to uint64) int {
	c.mu.Lock()
	defer c.mu.Unlock()
	sum := 0
	for r, k := range c.asked {
		if r >= from && r <= to {
			sum += k
		}
	}
	return sum
}

// lineRounds is the rounds of rounds.jsonl's lines, in the file's order.
func lineRounds(t *testing.T, dir string) []uint64 {
	raw, err := os.ReadFile(filepath.Join(dir, index.RoundsFileName))
	if err != nil {
		t.Fatal(err)
	}
	var out []uint64
	for _, l := range strings.Split(strings.TrimSpace(string(raw)), "\n")[1:] {
		var r struct{ Round uint64 }
		json.Unmarshal([]byte(l), &r)
		out = append(out, r.Round)
	}
	return out
}

// An explorer started with an empty rounds.jsonl, on an index at round 700
// with 100 nodes, writes its first 24 lines for rounds 699 down to 676,
// newest first, from 24 × 106 request elements, after which each of those
// rounds' pages serves its figures and the next cycle sends no further
// view of them. Killed (its last line cut short) and started again, it
// sends no stakeAt, totalStakeAt or valuesAt of a group a line holds for
// any round already in the file, and its round pages are those of before.
// At 100 nodes the scatter labels 8 dots and the budget bar has one
// "others" segment; the round after the current one is a 404 with its
// reason.
func TestRoundsAreReadOnceNewestFirst(t *testing.T) {
	const now, nodes = 700, 100
	f := newFake()
	f.round = now
	var addrs []common.Address
	for i := range nodes {
		addrs = append(addrs, common.BigToAddress(big.NewInt(int64(0x1000+i))))
		f.logs = append(f.logs, registered(addrs[i], 101))
	}
	for r := uint64(1); r <= now; r++ {
		f.logs = append(f.logs, started(r, 200+r*10))
		if r > 1 && r >= now-24 {
			c, _ := ceiling(ints("0", "840", "1"), r-1)
			f.logs = append(f.logs, event(claimsAt, "RoundSharesMinted", 200+r*10+1, u(r-1), partOf(c, n2(10_000)), partOf(c, n2(50_000))))
		}
	}
	f.head = 200 + now*10 + 9
	cfg := testConfig
	cfg.node = nil
	// The nodes' fees of the last rounds, folded into the index's totals
	// directly, as it would hold them.
	seed := func(e *explorer) {
		tt := e.ix.Totals()
		for r := uint64(640); r < now; r++ {
			tt.Fees[r] = map[common.Address]*index.Flow{}
			for i, a := range addrs {
				g := n2(int64(1_000_000 + i*1000))
				tt.Fees[r][a] = &index.Flow{Gross: g, Node: g, Network: n2(0)}
			}
		}
	}
	dir := t.TempDir()
	c := newCounting(f)
	e := explorerIn(t, dir, c, cfg)
	e.linesPerCycle = 24 * (nodes + 6)
	seed(e)
	e.cycle(context.Background())
	var want []uint64
	for r := uint64(now - 1); r >= now-24; r-- {
		want = append(want, r)
	}
	if got := lineRounds(t, dir); !slices.Equal(got, want) {
		t.Fatalf("the first lines are of rounds %v", got)
	}
	if sent := c.in(now-24, now-1); sent > 24*(nodes+6) {
		t.Errorf("the 24 lines took %d request elements, over %d", sent, 24*(nodes+6))
	}
	sent := c.in(now-24, now-1)
	e.cycle(context.Background())
	if more := c.in(now-24, now-1) - sent; more != 0 {
		t.Errorf("the next cycle sent %d more views of rounds already in the file", more)
	}
	h := handler(e)
	pages := map[uint64]string{}
	strip := func(doc map[string]any) string {
		for _, k := range []string{"block", "block_time", "rpc", "index", "unavailable"} {
			delete(doc, k)
		}
		b, _ := json.Marshal(doc)
		return string(b)
	}
	for r := uint64(now - 24); r < now; r++ {
		doc := getJSON(t, h, fmt.Sprintf("/rounds/%d.json", r))
		comp, _ := doc["computed"].(map[string]any)
		if doc["values"] == nil || comp == nil || comp["ceiling_wei"] == nil || len(doc["nodes"].([]any)) != nodes ||
			strings.Contains(fmt.Sprint(doc["unavailable"]), catchingUp) {
			t.Errorf("round %d does not serve its figures: %v", r, doc["unavailable"])
		}
		pages[r] = strip(doc)
	}
	page := get(t, h, fmt.Sprintf("/rounds/%d", now-1))
	if labels, others := strings.Count(page, `<text class="label"`), strings.Count(page, `class="seg node others"`); labels != 8 || others != 1 ||
		!strings.Contains(page, fmt.Sprintf("Paid to %d others", nodes-8)) {
		t.Errorf("at %d nodes the scatter labels %d dots and the bar has %d others segments", nodes, labels, others)
	}
	if w := httpGet(h, fmt.Sprintf("/rounds/%d.json", now+1)); w.Code != 404 || !strings.Contains(w.Body.String(), "has not started") {
		t.Errorf("round %d: %d %s", now+1, w.Code, w.Body.String())
	}
	if w := httpGet(h, fmt.Sprintf("/rounds/%d", now+1)); w.Code != 404 || !strings.Contains(w.Body.String(), "has not started") {
		t.Errorf("round %d's page: %d", now+1, w.Code)
	}

	// Killed: the last line written cut short, as a kill in its write leaves it.
	held := lineRounds(t, dir)
	e.ix.Close()
	path := filepath.Join(dir, index.RoundsFileName)
	raw, _ := os.ReadFile(path)
	os.WriteFile(path, append(raw, []byte(`{"round":5,"values":{"fee":["5`)...), 0o644)
	c2 := newCounting(f)
	e2 := explorerIn(t, dir, c2, cfg)
	e2.linesPerCycle = 24 * (nodes + 6)
	seed(e2)
	e2.cycle(context.Background())
	for _, r := range held {
		if k := c2.in(r, r); k != 0 {
			t.Errorf("started again, it sent %d views of round %d, already in rounds.jsonl", k, r)
		}
	}
	h2 := handler(e2)
	for r, before := range pages {
		if after := strip(getJSON(t, h2, fmt.Sprintf("/rounds/%d.json", r))); after != before {
			t.Errorf("round %d's page differs after the restart", r)
		}
	}
	t.Logf("%d lines before the kill, %d after one cycle more", len(held), len(lineRounds(t, dir)))
}
