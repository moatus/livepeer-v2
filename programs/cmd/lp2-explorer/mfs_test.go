package main

import (
	"math/big"
	"regexp"
	"strconv"
	"strings"
	"testing"

	"github.com/ethereum/go-ethereum/common"
)

// svgPoint is a point of the drawn graph, in the SVG's units.
type svgPoint struct{ x, y float64 }

func coord(t *testing.T, s string) float64 {
	t.Helper()
	v, err := strconv.ParseFloat(s, 64)
	if err != nil {
		t.Fatal(err)
	}
	return v
}

func near(a, b float64) bool { return a-b < 0.02 && b-a < 0.02 }

// mfsNode is a node of a round with its two shares in millionths.
func mfsTestNode(label string, fee, stake int64) RoundNode {
	l := label
	return RoundNode{Named: Named{Address: common.BytesToAddress([]byte(label)), Label: &l},
		FeeShare: newInt(n2(fee)), StakeShare: newInt(n2(stake))}
}

// The MFS graph of a node capped by its stake, one capped by its fees and
// one with equal shares puts each ring on the diagonal at the smaller
// share: under the dot for the first, with a dash down to it; left of the
// dot for the second, with a dash left to it; on the dot for the third,
// with no dash. With more than 8 nodes only 8 are named.
func TestTheMFSGraphRingsTheSmallerShare(t *testing.T) {
	nodes := []RoundNode{
		mfsTestNode("Stake-capped", 500_000, 200_000),
		mfsTestNode("Fee-capped", 100_000, 400_000),
		mfsTestNode("Equal", 300_000, 300_000),
	}
	svg := string(mfsGraph(nodes))
	diag := regexp.MustCompile(`<line class="diagonal" x1="([\d.]+)" y1="([\d.]+)" x2="([\d.]+)" y2="([\d.]+)"/>`).FindStringSubmatch(svg)
	if diag == nil {
		t.Fatal("no diagonal")
	}
	x0, y0 := coord(t, diag[1]), coord(t, diag[2])
	circles := map[string]map[string]svgPoint{"dot": {}, "ring": {}}
	for _, m := range regexp.MustCompile(`<circle class="(dot|ring)" cx="([\d.]+)" cy="([\d.]+)" r="[\d.]+"><title>([^:]+):`).FindAllStringSubmatch(svg, -1) {
		circles[m[1]][m[4]] = svgPoint{coord(t, m[2]), coord(t, m[3])}
	}
	var dashes [][4]float64
	for _, m := range regexp.MustCompile(`<line class="dash" x1="([\d.]+)" y1="([\d.]+)" x2="([\d.]+)" y2="([\d.]+)"/>`).FindAllStringSubmatch(svg, -1) {
		dashes = append(dashes, [4]float64{coord(t, m[1]), coord(t, m[2]), coord(t, m[3]), coord(t, m[4])})
	}
	if len(dashes) != 2 {
		t.Fatalf("%d dashes, want 2: none for the node with equal shares", len(dashes))
	}
	dashOf := func(dot svgPoint) *[4]float64 {
		for i, d := range dashes {
			if near(d[0], dot.x) && near(d[1], dot.y) {
				return &dashes[i]
			}
		}
		return nil
	}
	for _, n := range nodes {
		label := *n.Label
		dot, ring := circles["dot"][label], circles["ring"][label]
		// On the diagonal: as far right of its foot as it is up.
		if !near(ring.x-x0, y0-ring.y) {
			t.Errorf("%s's ring at %v is not on the diagonal", label, ring)
		}
		d := dashOf(dot)
		switch label {
		case "Stake-capped": // the ring at the stake share, under the dot
			if !near(ring.x, dot.x) || ring.y <= dot.y {
				t.Errorf("%s's ring %v is not under its dot %v", label, ring, dot)
			}
			if d == nil || !near(d[2], d[0]) || d[3] <= d[1] || !near(d[3], ring.y) {
				t.Errorf("%s's dash %v does not run down from its dot to its ring", label, d)
			}
		case "Fee-capped": // the ring at the fee share, left of the dot
			if !near(ring.y, dot.y) || ring.x >= dot.x {
				t.Errorf("%s's ring %v is not left of its dot %v", label, ring, dot)
			}
			if d == nil || !near(d[3], d[1]) || d[2] >= d[0] || !near(d[2], ring.x) {
				t.Errorf("%s's dash %v does not run left from its dot to its ring", label, d)
			}
		case "Equal":
			if !near(ring.x, dot.x) || !near(ring.y, dot.y) || d != nil {
				t.Errorf("%s: ring %v, dot %v, dash %v: want the ring on the dot and no dash", label, ring, dot, d)
			}
		}
	}
	if !strings.Contains(svg, "reward share 20%, capped by stake") || !strings.Contains(svg, "reward share 10%, capped by fees") ||
		!strings.Contains(svg, "the two shares are equal") {
		t.Errorf("a title lacks the node's reward share or what caps it")
	}

	var many []RoundNode
	for i := range 12 {
		many = append(many, mfsTestNode("Node "+strconv.Itoa(i+1), int64(50_000+i*1000), 80_000))
	}
	svg = string(mfsGraph(many))
	if dots, labels := strings.Count(svg, `<circle class="dot"`), strings.Count(svg, `<text class="label"`); dots != 12 || labels != 8 {
		t.Errorf("12 nodes: %d dots and %d names, want 12 and 8", dots, labels)
	}
}

// Three rounds, two nodes, the same stakes (300 and 100 of 400), and the
// first node's fee share falling from 75 % to 50 % to 25 %: the rounds'
// balances are the sums of the smaller shares (100 %, 50 % + 25 %, 25 % +
// 25 %), the window's their mean, 75 %; over the window each node has 5
// of 10 in fees, 50 %, and 900 of 1,200 or 300 of 1,200 in stake, so the
// first is capped by fees at 50 % and the second by stake at 25 %. A
// round with no fees in the chart leaves a gap, and one before the window
// is charted and not counted.
func TestTheMFSBalanceIsTheMeanOfTheRounds(t *testing.T) {
	a, b := common.HexToAddress("0xa"), common.HexToAddress("0xb")
	round := func(r uint64, feeA, feeB int64) roundShares {
		return roundShares{round: r, fees: map[common.Address]*big.Int{a: n2(feeA), b: n2(feeB)},
			stake: map[common.Address]*big.Int{a: n2(300), b: n2(100)}, totalStake: n2(400)}
	}
	rounds := map[uint64]roundShares{
		9:  round(9, 1, 0), // before the window
		10: round(10, 3, 1),
		11: round(11, 1, 1),
		12: {round: 12, fees: map[common.Address]*big.Int{}, stake: map[common.Address]*big.Int{a: n2(300)}, totalStake: n2(300)},
		13: round(13, 1, 3),
	}
	m := mfsBalance(rounds, 8, 13, 10)
	if m == nil {
		t.Fatal("no balance")
	}
	want := map[uint64]string{8: "", 9: "750000", 10: "1000000", 11: "750000", 12: "", 13: "500000"}
	if len(m.Rounds) != 6 {
		t.Fatalf("%d rounds charted, want 6", len(m.Rounds))
	}
	for _, r := range m.Rounds {
		got := ""
		if r.Balance != nil {
			got = r.Balance.big().String()
		}
		if got != want[r.Round] {
			t.Errorf("round %d's balance %q, want %q", r.Round, got, want[r.Round])
		}
	}
	if m.From != 10 || m.To != 13 || m.Counted != 3 || m.Balance.big().Int64() != 750_000 {
		t.Errorf("window %d to %d, %d rounds, balance %v: want 10 to 13, 3, 750000", m.From, m.To, m.Counted, m.Balance)
	}
	shares := map[common.Address][3]int64{a: {500_000, 750_000, 500_000}, b: {500_000, 250_000, 250_000}}
	if len(m.Nodes) != 2 || m.Nodes[0].Address != a {
		t.Fatalf("nodes %v, want the first node first", m.Nodes)
	}
	for _, n := range m.Nodes {
		w := shares[n.Address]
		if n.FeeShare.big().Int64() != w[0] || n.StakeShare.big().Int64() != w[1] || n.RewardShare.big().Int64() != w[2] {
			t.Errorf("%s: fee %v stake %v reward %v, want %v", n.Address, n.FeeShare, n.StakeShare, n.RewardShare, w)
		}
	}
	if mfsBalance(map[uint64]roundShares{9: round(9, 1, 1)}, 8, 13, 10) != nil {
		t.Error("a window with no round with fees and stake has a balance")
	}
}
