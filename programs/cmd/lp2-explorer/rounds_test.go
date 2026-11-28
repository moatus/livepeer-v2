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
// matched: the round that disagrees affects no other. Rounds 8 and 9, with
// no claim, have a share mint 1 wei off, the validators' in 8 and the
// treasury's in 9: each disagrees, on its page and on Network.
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
	c8, _ := ceiling(ints("0", "840", "1"), 8)
	c9, _ := ceiling(ints("0", "840", "1"), 9)
	f.logs = append(f.logs, event(claimsAt, "RoundSharesMinted", 605, u(7), partOf(c7, n2(10_000)), partOf(c7, n2(50_000))),
		// Round 8's validators are minted 1 wei over, round 9's treasury 1 wei under.
		event(claimsAt, "RoundSharesMinted", 606, u(8), new(big.Int).Add(partOf(c8, n2(10_000)), n2(1)), partOf(c8, n2(50_000))),
		event(claimsAt, "RoundSharesMinted", 607, u(9), partOf(c9, n2(10_000)), new(big.Int).Sub(partOf(c9, n2(50_000)), n2(1))),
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
	// Round 3 by a claim, rounds 8 and 9 by their share mint.
	for _, r := range []uint64{3, 8, 9} {
		doc, ch := check(r)
		c := doc["computed"].(map[string]any)
		if ch["state"] != checkDisagrees || c["ceiling_wei"] != nil || c["eligible_wei"] != nil || c["never_minted_wei"] != nil ||
			!strings.Contains(fmt.Sprint(doc["unavailable"]), fmt.Sprintf("round %d's computed figures: disagrees with the chain", r)) {
			t.Errorf("round %d: %v, ceiling %v, unavailable %v", r, ch, c["ceiling_wei"], doc["unavailable"])
		}
		for _, n := range doc["nodes"].([]any) {
			if comp := n.(map[string]any)["computed"].(map[string]any); comp["eligible_wei"] != nil {
				t.Errorf("round %d: a node's eligible reward is shown: %v", r, comp)
			}
		}
		page := get(t, h, fmt.Sprintf("/rounds/%d", r))
		if !strings.Contains(page, `role="alert"`) || !strings.Contains(page, "disagrees with the chain") || strings.Contains(page, `class="computed`) {
			t.Errorf("round %d's page has no banner, or shows a computed figure", r)
		}
	}
	net := getJSON(t, h, "/network.json")["computed_check"].(map[string]any)
	if fmt.Sprint(net["disagreeing_rounds"]) != "[3 8 9]" || net["matched"] != 2.0 || net["unchecked"] != 6.0 {
		t.Errorf("network's computed_check: %v", net)
	}
	page := get(t, h, "/network")
	for _, r := range []uint64{3, 8, 9} {
		if !strings.Contains(page, `role="alert"`) || !strings.Contains(page, fmt.Sprintf(`<a href="/rounds/%d">round %d</a>`, r, r)) {
			t.Errorf("Network's page does not name round %d in a banner", r)
		}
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

// counting is a fake chain that counts each view of a round, by round:
// stakeAt, totalStakeAt, and valuesAt of any group.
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
			c.asked[args[1].(*big.Int).Uint64()]++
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
// sends no stakeAt, totalStakeAt or valuesAt of any group for any round
// already in the file, round 660's buy executor in force included, and
// its round pages are those of before.
// At 100 nodes the MFS graph names 8 dots and the budget bar has one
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
	const boughtIn = 660 // a buy, in a round whose line the second cycle writes
	f.logs = append(f.logs, bought(executorAt, boughtIn, 200+boughtIn*10+5, 1))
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
		t.Errorf("at %d nodes the MFS graph names %d dots and the bar has %d others segments", nodes, labels, others)
	}
	if !strings.Contains(page, `<svg class="mfs"`) || !strings.Contains(page, mfsTitle) || !strings.Contains(page, "<th class=\"n\">Reward share</th>") {
		t.Errorf("round %d's page has no MFS graph or no reward share column", now-1)
	}
	// Network: the MFS balance second, after the headline, over the 24
	// rounds read, with its graph, its table of 8 nodes and the others, and
	// a bar for each round linking to its page.
	net := get(t, h, "/network")
	hero, mfs, flow := strings.Index(net, `class="hero"`), strings.Index(net, "MFS balance: how well work and stake match"), strings.Index(net, "Where each dollar of fees goes")
	if hero < 0 || mfs < hero || flow < mfs {
		t.Errorf("Network's MFS section is not second: headline at %d, MFS at %d, fee flow at %d", hero, mfs, flow)
	}
	for _, want := range []string{`<svg class="mfs"`, `class="balancefig"`, `class="mfstable"`, `<svg class="balance"`,
		fmt.Sprintf(`<a href="/rounds/%d">`, now-1), fmt.Sprintf("Rounds %d to %d", now-24, now-1), fmt.Sprintf("%d others", nodes-8)} {
		if !strings.Contains(net, want) {
			t.Errorf("Network lacks %s", want)
		}
	}
	if labels := strings.Count(net, `<text class="label"`); labels != 8 {
		t.Errorf("Network's graph names %d nodes, want 8", labels)
	}
	m, _ := getJSON(t, h, "/network.json")["mfs"].(map[string]any)
	if m == nil || m["from"] != float64(now-24) || m["to"] != float64(now-1) || m["balance_ppm"] == nil ||
		len(m["rounds"].([]any)) != chartRounds || len(m["nodes"].([]any)) != nodes {
		t.Errorf("/network.json's mfs: %v", m)
	}
	if w := httpGet(h, fmt.Sprintf("/rounds/%d.json", now+1)); w.Code != 404 || !strings.Contains(w.Body.String(), "has not started") {
		t.Errorf("round %d: %d %s", now+1, w.Code, w.Body.String())
	}
	if w := httpGet(h, fmt.Sprintf("/rounds/%d", now+1)); w.Code != 404 || !strings.Contains(w.Body.String(), "has not started") {
		t.Errorf("round %d's page: %d", now+1, w.Code)
	}

	// Killed: the last line written cut short, as a kill in its write leaves it.
	held := lineRounds(t, dir)
	if l, _ := e.ix.Line(boughtIn); l == nil || l.Values[index.ExecutorGroup.Name] == nil {
		t.Errorf("round %d, with a buy, has no line holding its executor", boughtIn)
	}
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

// A bought round whose executor in force cannot be read gets no line: it
// stays catching up, the rounds before it still get theirs, and it is read
// again next cycle. Once its line is written it holds the executor, so a
// restart sends no view of any group, and no stake, for any round in
// rounds.jsonl.
func TestABoughtRoundWhoseExecutorFailsIsStoredOnlyWhole(t *testing.T) {
	const now, boughtIn = 40, 35
	f := newFake()
	f.round = now
	nodes := []common.Address{common.HexToAddress("0xb1"), common.HexToAddress("0xb2")}
	for _, a := range nodes {
		f.logs = append(f.logs, registered(a, 101))
	}
	for r := uint64(1); r <= now; r++ {
		f.logs = append(f.logs, started(r, 200+r*10))
	}
	f.logs = append(f.logs, bought(executorAt, boughtIn, 200+boughtIn*10+5, 1))
	f.head = 200 + now*10 + 9
	f.executorFails = map[uint64]bool{boughtIn: true}
	cfg := testConfig
	cfg.node = nil
	dir := t.TempDir()
	c := newCounting(f)
	e := explorerIn(t, dir, c, cfg)
	e.cycle(context.Background())
	held := lineRounds(t, dir)
	if slices.Contains(held, boughtIn) || !slices.Contains(held, boughtIn-1) || !slices.Contains(held, 1) {
		t.Fatalf("with round %d's executor failing, the lines are of rounds %v", boughtIn, held)
	}
	if doc := getJSON(t, handler(e), fmt.Sprintf("/rounds/%d.json", boughtIn)); !strings.Contains(fmt.Sprint(doc["unavailable"]), catchingUp) {
		t.Errorf("round %d, its line not read, is not catching up: %v", boughtIn, doc["unavailable"])
	}

	f.executorFails = nil
	e.cycle(context.Background())
	if l, _ := e.ix.Line(boughtIn); l == nil || l.Values[index.ExecutorGroup.Name] == nil {
		t.Fatalf("read again, round %d has no line holding its executor", boughtIn)
	}
	held = lineRounds(t, dir)
	e.ix.Close()

	c2 := newCounting(f)
	e2 := explorerIn(t, dir, c2, cfg)
	e2.cycle(context.Background())
	for _, r := range held {
		// Round 1's two views are the index's, not a line's: once a start
		// it reads the deployment's executor and pool, valuesAt(10, 1) and
		// valuesAt(9, 1).
		allowed := 0
		if r == 1 {
			allowed = 2
		}
		if k := c2.in(r, r); k != allowed {
			t.Errorf("started again, it sent %d views of round %d, already in rounds.jsonl", k, r)
		}
	}
}

// A request holding the snapshot of one branch never reads a line of the
// branch that replaced it: after a rollback the index has written round
// 2's line again with another stake, and the round's page from the old
// snapshot shows no stake of the new branch under the old block; the next
// snapshot serves the new one.
func TestARoundPageNeverPairsASnapshotWithAnotherBranchsLine(t *testing.T) {
	f := newFake()
	f.logs = deployment()
	e := newTestExplorer(t, f, testConfig)
	e.cycle(context.Background())
	old := e.served()
	stakes := func(d RoundDoc) []string {
		var out []string
		if d.TotalStake != nil {
			out = append(out, "total "+d.TotalStake.big().String())
		}
		if d.Nodes != nil {
			for _, n := range *d.Nodes {
				if n.Stake != nil {
					out = append(out, n.Stake.big().String())
				}
			}
		}
		return out
	}
	before, _, _ := e.roundOf(old, 2)
	if got := fmt.Sprint(stakes(before)); got != "[total 9600000000000000000000 3200000000000000000000 3200000000000000000000]" {
		t.Fatalf("round 2 before the rollback: %s", got)
	}
	f.fork, f.branch, f.head, f.stake = 120, 1, 1001, "123"
	e.cycle(context.Background())
	if e.ix.Rollbacks() != 1 {
		t.Fatalf("no rollback")
	}
	for _, s := range stakes(mustRound(t, e, old, 2)) {
		if strings.HasSuffix(s, " 123") || s == "123" {
			t.Errorf("the old snapshot (block %d) serves round 2 with the new branch's stake: %v", old.snap.block, stakes(mustRound(t, e, old, 2)))
			break
		}
	}
	if got := fmt.Sprint(stakes(mustRound(t, e, e.served(), 2))); got != "[total 9600000000000000000000 123 123]" {
		t.Errorf("the new snapshot serves round 2 with %s", got)
	}
}

func mustRound(t *testing.T, e *explorer, v served, r uint64) RoundDoc {
	t.Helper()
	d, found, why := e.roundOf(v, r)
	if !found {
		t.Fatalf("round %d: %s", r, why)
	}
	return d
}

// A figure not known is never drawn or written as a known one: in the
// current round, whose stakes are not read, a node with fees has no dot
// at a stake share of 0, and the plot says how many are not drawn; a buy
// whose executor in force could not be read is unavailable, never "none".
// A node registered by round 5 with no fees, no stake and no claim has its
// row, eligible for 0.
func TestARoundPageShowsWhatIsNotKnownAsUnavailable(t *testing.T) {
	f := newFake()
	idle := common.HexToAddress("0xa5")
	f.logs = append(deployment(), settled(995, 12, nodeAt, 1_000_000, 500_000, 500_000))
	f.logs = append([]types.Log{registered(idle, 105)}, f.logs...)
	f.stakes = map[common.Address]string{idle: "0"}
	f.executorFails = map[uint64]bool{11: true}
	e := newTestExplorer(t, f, testConfig)
	e.cycle(context.Background())
	h := handler(e)

	page := get(t, h, "/rounds/12")
	if strings.Contains(page, `class="dot"`) || !strings.Contains(page, "not drawn: a share not read") {
		t.Errorf("the current round draws a node whose stake share is not read")
	}
	page = get(t, h, "/rounds/11")
	if !strings.Contains(page, "<dt>Bought</dt><dd>"+unavailable+"</dd>") {
		i := strings.Index(page, "<dt>Bought</dt>")
		t.Errorf("round 11's unread buy is not unavailable: %.80s", page[max(i, 0):])
	}
	if page := get(t, h, "/rounds/10"); !strings.Contains(page, "<dt>Bought</dt><dd>none</dd>") {
		t.Errorf("round 10, with no buy, does not say none")
	}

	doc := getJSON(t, h, "/rounds/5.json")
	var row map[string]any
	for _, n := range doc["nodes"].([]any) {
		if strings.EqualFold(fmt.Sprint(n.(map[string]any)["address"]), idle.Hex()) {
			row = n.(map[string]any)
		}
	}
	if row == nil || row["fees_usdc_micro"] != "0" || row["stake_wei"] != "0" || row["computed"].(map[string]any)["eligible_wei"] != "0" {
		t.Errorf("round 5's row of a node registered with nothing: %v", row)
	}
}
