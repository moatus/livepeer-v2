package main

import (
	"context"
	"fmt"
	"math/big"
	"strings"
	"testing"

	"github.com/ethereum/go-ethereum/common"
	"github.com/ethereum/go-ethereum/core/types"

	"lp2core/programs/index"
)

// The paid-later grid across a reward-delay change: rounds up to 35 have
// a delay of 4, rounds from 36 a delay of 12. In round 40 the grid has 12
// + 5 columns, rounds 24 to 40, each carrying its own round's delay; every
// cell of every node, on /rounds.json and on each node's own row, has the
// state and claim window rewardState gives with the delay of its own
// round: rounds 34 and 35 are claimable (from 38 and 39), where a delay
// of 7 would leave them waiting. Node 0xa1's claim of round 30 is claimed.
func TestTheGridTakesEachRoundsOwnDelay(t *testing.T) {
	const now = 40
	delay := func(r uint64) int64 {
		if r <= 35 {
			return 4
		}
		return 12
	}
	f := newFake()
	f.round, f.delay = now, delay
	f.logs = []types.Log{registered(nodeAt, 101), registered(validatorAt, 102)}
	for r := uint64(1); r <= now; r++ {
		f.logs = append(f.logs, started(r, 200+r*10))
	}
	f.logs = append(f.logs, claimedLog(nodeAt, 30, 200+36*10+5, 1_000_000, "1"))
	f.head = 200 + now*10 + 9
	cfg := testConfig
	cfg.node = nil
	e := newTestExplorer(t, f, cfg)
	e.cycle(context.Background())
	e.cycle(context.Background()) // the rounds' lines, then a snapshot that takes the delays from them
	if !e.ix.HasLine(30) || !e.ix.HasLine(39) {
		t.Fatalf("the rounds' lines are not read")
	}
	h := handler(e)
	doc := getJSON(t, h, "/rounds.json")
	grid, _ := doc["grid"].(map[string]any)
	if grid == nil {
		t.Fatalf("no grid: %v", doc["unavailable"])
	}
	cols := grid["columns"].([]any)
	if len(cols) != 12+5 || num(cols[0], "round") != 24 || num(cols[len(cols)-1], "round") != now {
		t.Fatalf("the grid's columns are %d, from %v", len(cols), cols[0])
	}
	for _, c := range cols {
		r := num(c, "round")
		if d := c.(map[string]any)["reward_delay"]; d != fmt.Sprint(delay(r)) {
			t.Errorf("column %d carries the reward delay %v, its round's is %d", r, d, delay(r))
		}
	}
	rows := grid["nodes"].([]any)
	nodeRows := map[string]any{}
	for _, n := range []common.Address{nodeAt, validatorAt} {
		node := getJSON(t, h, "/orchestrators/"+n.Hex()+".json")
		nodeRows["node "+n.Hex()] = node["paid_later"]
	}
	if len(rows) != 2 || len(nodeRows) != 2 {
		t.Fatalf("%d rows", len(rows))
	}
	for i, row := range rows {
		nodeRows[fmt.Sprintf("grid row %d", i)] = row
	}
	claimable := 0
	for where, row := range nodeRows {
		m := row.(map[string]any)
		addr := common.HexToAddress(m["address"].(string))
		cells := m["cells"].([]any)
		if len(cells) != len(cols) {
			t.Fatalf("%s: %d cells", where, len(cells))
		}
		for i, c := range cells {
			cell := c.(map[string]any)
			r := num(cols[i], "round")
			claimed := addr == nodeAt && r == 30
			state, from, until := rewardState(r, now, uint64(delay(r)), claimed)
			if num(c, "round") != r || cell["state"] != state || num(c, "claimable_from") != from || num(c, "claimable_until") != until {
				t.Errorf("%s, round %d: %v %v to %v; want %s %d to %d", where, r, cell["state"], cell["claimable_from"],
					cell["claimable_until"], state, from, until)
			}
			if r == 34 || r == 35 {
				if cell["state"] == stateClaimable {
					claimable++
				}
			}
		}
	}
	if claimable != 2*len(nodeRows) {
		t.Errorf("rounds 34 and 35 are claimable in %d cells of %d", claimable, 2*len(nodeRows))
	}
	page := get(t, h, "/rounds")
	if !strings.Contains(page, `title="Round 35, reward delay 4: claimable; claimable in rounds 39 to 60`) ||
		!strings.Contains(page, `title="Round 36, reward delay 12: waiting; claimable in rounds 48 to 69`) {
		t.Errorf("the Rounds page does not draw the cells by their own round's delay")
	}
}

// num is a whole number field of a decoded JSON object.
func num(v any, key string) uint64 {
	f, _ := v.(map[string]any)[key].(float64)
	return uint64(f)
}

// A claim that paid a bought part (BoughtClaimed) beside its emission
// (Claimed) shows each apart and the whole: Claimed paid 10 LPT (cut 1,
// pot 9), BoughtClaimed 4 LPT (cut 0.5, pot 3.5), in all 14 LPT (cut 1.5,
// pot 12.5). The JSON keeps the events' own figures.
func TestTheLatestClaimShowsItsBoughtPartBesideItsEmission(t *testing.T) {
	f := newFake()
	f.round, f.head = 20, 400
	f.logs = []types.Log{registered(nodeAt, 110)}
	cfg := testConfig
	cfg.node = nil
	e := newTestExplorer(t, f, cfg)
	e.cycle(context.Background())
	lpt := func(tenths int64) *big.Int { return new(big.Int).Mul(n(tenths), n(1e17)) }
	tt := e.ix.Totals()
	tt.Claims[nodeAt] = map[uint64]index.Claim{
		3: {Round: 3, Score: n(1_000_000), Paid: lpt(20), Cut: lpt(2), Pot: lpt(18), Block: 300, RanIn: 10},
		5: {Round: 5, Score: n(1_000_000), Paid: lpt(100), Cut: lpt(10), Pot: lpt(90), Block: 320, RanIn: 12}}
	tt.BoughtClaims[nodeAt] = map[uint64]index.BoughtClaim{5: {Paid: lpt(40), Cut: lpt(5), RanIn: 12}}
	e.cycle(context.Background())
	h := handler(e)

	c := getJSON(t, h, nodePath)["latest_claim"].(map[string]any)
	if got := fmt.Sprint([]any{c["round"], c["paid_wei"], c["cut_wei"], c["pot_wei"], c["bought_paid_wei"], c["bought_cut_wei"]}); got !=
		fmt.Sprint([]any{5, lpt(100), lpt(10), lpt(90), lpt(40), lpt(5)}) {
		t.Errorf("latest_claim is not the events' figures: %s", got)
	}
	page := get(t, h, "/orchestrators/"+nodeAt.Hex())
	for _, want := range []string{
		"<dt>Paid in all</dt><dd>14 LPT: the node's cut 1.5 LPT, the holders' pot 12.5 LPT</dd>",
		"<dt>Emission (Claimed)</dt><dd>10 LPT: the node's cut 1 LPT, the holders' pot 9 LPT</dd>",
		"<dt>Bought and not burned (BoughtClaimed)</dt><dd>4 LPT: the node's cut 0.5 LPT, the holders' pot 3.5 LPT</dd>",
	} {
		if !strings.Contains(page, want) {
			t.Errorf("the node's page has not %q:\n%s", want, page[strings.Index(page, "Its latest claim"):strings.Index(page, "Rewards are paid later")])
		}
	}
	list := get(t, h, "/orchestrators")
	claims := get(t, h, "/orchestrators?view=claims")
	if !strings.Contains(list, `href="/orchestrators?view=claims"`) || strings.Contains(list, `class="show-claims"`) ||
		!strings.Contains(claims, `id="claim-details" class="show-claims"`) || !strings.Contains(claims, `class="activity-control claims-view" href="/orchestrators"`) {
		t.Error("each view of the nodes must keep its selection on refresh and link back to the other")
	}
	for _, want := range []string{
		"r5: node 1.5 · holders 12.5 · with bought 4",
		"emission (Claimed) 10 LPT, cut 1 LPT, holders&#39; pot 9 LPT; and bought and not burned (BoughtClaimed) 4 LPT, cut 0.5 LPT, holders&#39; pot 3.5 LPT; in all 14 LPT, cut 1.5 LPT, holders&#39; pot 12.5 LPT",
		`<span class="fill" style="width:10.71%"></span><span class="pot" style="width:89.29%"></span>`,
	} {
		if !strings.Contains(list, want) {
			t.Errorf("the Orchestrators page's split has not %q:\n%s", want, list[strings.Index(list, "claimsplit"):][:min(700, len(list)-strings.Index(list, "claimsplit"))])
		}
	}
	if strings.Contains(page+list, "of it bought") {
		t.Errorf("a page still says the bought part is of the emission")
	}
}
