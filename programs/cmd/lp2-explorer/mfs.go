package main

import (
	"fmt"
	"html/template"
	"math"
	"math/big"
	"slices"
	"strings"

	"github.com/ethereum/go-ethereum/common"
)

// The MFS graph (Min-Fee-Stake): each node of a round at its share of the
// stake (across) and of the fees (up). Its reward share is the smaller of
// the two (R-08), a ring on the diagonal where the two are equal; a dashed
// line runs from the node's dot to its ring, the part of its larger share
// that earns nothing: down when its stake caps it, left when its fees do.
// Drawn on the server, with no script.

// mfsTitle is the graph's heading, on every page that shows it.
const mfsTitle = "MFS (Min-Fee-Stake): the smaller share sets the reward"

// mfsRounds is how many ended rounds Network's MFS balance is of.
const mfsRounds = 24

// rewardShare is the smaller of a node's two shares: null while either is.
func rewardShare(n RoundNode) *Int {
	if n.FeeShare == nil || n.StakeShare == nil {
		return nil
	}
	if n.FeeShare.big().Cmp(n.StakeShare.big()) < 0 {
		return n.FeeShare
	}
	return n.StakeShare
}

// capsIt says which share caps a node's reward, in words.
func capsIt(n RoundNode) string {
	switch c := cappedBy(n); c {
	case "fees", "stake":
		return "capped by " + c
	case "equal shares":
		return "the two shares are equal"
	default:
		return c
	}
}

// cappedBy is the share that caps a node's reward, in one word.
func cappedBy(n RoundNode) string {
	switch {
	case n.FeeShare == nil || n.StakeShare == nil:
		return "not read"
	case n.FeeShare.big().Cmp(n.StakeShare.big()) == 0:
		return "equal shares"
	case n.FeeShare.big().Cmp(n.StakeShare.big()) < 0:
		return "fees"
	}
	return "stake"
}

// The graph's geometry, in the SVG's own units: a square plot, so the
// diagonal runs at 45 degrees, with room at the left and foot for the
// ticks and the axis titles.
const (
	mfsLeft, mfsTop, mfsSide = 62.0, 14.0, 380.0
	mfsRight, mfsBottom      = 22.0, 54.0
	mfsW                     = mfsLeft + mfsSide + mfsRight
	mfsH                     = mfsTop + mfsSide + mfsBottom
	mfsLabelSize             = 13.0 // a node's name, bold
	mfsCaptionSize           = 11.0
)

// mfsScale is the axes' common top and the step between grid lines: steps
// of 5 % up to a largest share of 20 %, 10 % up to 40 %, 20 % above, the
// top the first step at or above the largest share.
func mfsScale(largest float64) (top, step float64) {
	switch {
	case largest <= 0.2:
		step = 0.05
	case largest <= 0.4:
		step = 0.1
	default:
		step = 0.2
	}
	top = math.Ceil(largest/step-1e-9) * step
	return max(top, step), step
}

// textWidth is a generous estimate of a text's width: the graph places
// names by it, so too wide only leaves more room.
func textWidth(s string, size float64) float64 {
	return float64(len([]rune(s))) * size * 0.64
}

// box is a rectangle in the SVG's units.
type box struct{ x0, y0, x1, y1 float64 }

func (a box) overlaps(b box) bool { return a.x0 < b.x1 && b.x0 < a.x1 && a.y0 < b.y1 && b.y0 < a.y1 }
func (a box) holds(x, y float64) bool {
	return x > a.x0 && x < a.x1 && y > a.y0 && y < a.y1
}

// mfsGraph draws the graph of a round's nodes. The first drawn are named;
// every dot's and ring's title gives the node's figures. A node with a
// share not known (not read) has no dot: a note under the plot counts
// them.
func mfsGraph(all []RoundNode) template.HTML {
	var nodes []RoundNode
	for _, n := range all {
		if n.FeeShare != nil && n.StakeShare != nil {
			nodes = append(nodes, n)
		}
	}
	note := ""
	if k := len(all) - len(nodes); k > 0 {
		note = fmt.Sprintf(`<p class="empty">%d node%s not drawn: a share not read</p>`, k, map[bool]string{true: "", false: "s"}[k == 1])
	}
	if len(nodes) == 0 {
		return template.HTML(note)
	}
	frac := func(n *Int) float64 { return share(n.big(), million) }
	largest := 0.0
	for _, n := range nodes {
		largest = max(largest, frac(n.FeeShare), frac(n.StakeShare))
	}
	top, step := mfsScale(largest)
	x := func(v float64) float64 { return mfsLeft + mfsSide*v/top }
	y := func(v float64) float64 { return mfsTop + mfsSide - mfsSide*v/top }
	plot := box{x(0), y(top), x(top), y(0)}
	esc := template.HTMLEscapeString

	var b strings.Builder
	fmt.Fprintf(&b, `<svg class="mfs" viewBox="0 0 %g %g" role="img" aria-label="Each node by its share of the stake and its share of the fees; its reward share is the smaller">`, mfsW, mfsH)
	steps := int(math.Round(top / step))
	for i := 0; i <= steps; i++ {
		v := float64(i) * step
		class := "grid"
		if i == 0 {
			class = "axis"
		}
		fmt.Fprintf(&b, `<line class="%s" x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f"/><line class="%s" x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f"/>`,
			class, x(v), y(0), x(v), y(top), class, x(0), y(v), x(top), y(v))
		fmt.Fprintf(&b, `<text class="tick" x="%.2f" y="%.2f" text-anchor="middle">%.0f%%</text><text class="tick" x="%.2f" y="%.2f" text-anchor="end">%.0f%%</text>`,
			x(v), y(0)+16, v*100, x(0)-7, y(v)+4, v*100)
	}
	fmt.Fprintf(&b, `<text class="axistitle" x="%.2f" y="%.2f" text-anchor="middle">Share of the round's stake</text>`, x(top/2), mfsH-8)
	fmt.Fprintf(&b, `<text class="axistitle" x="14" y="%.2f" text-anchor="middle" transform="rotate(-90 14 %.2f)">Share of the round's fees</text>`, y(top/2), y(top/2))
	fmt.Fprintf(&b, `<line class="diagonal" x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f"/>`, x(0), y(0), x(top), y(top))

	// What a name must not cover: the diagonal and its label, the two
	// captions, each dash, dot and ring, and the names already placed.
	type point struct{ x, y, weight float64 }
	var pts []point
	along := func(x1, y1, x2, y2, weight float64) {
		n := max(1, int(math.Ceil(math.Hypot(x2-x1, y2-y1)/4)))
		for q := 0; q <= n; q++ {
			t := float64(q) / float64(n)
			pts = append(pts, point{x1 + (x2-x1)*t, y1 + (y2-y1)*t, weight})
		}
	}
	around := func(cx, cy, r, weight float64) {
		pts = append(pts, point{cx, cy, weight})
		for q := range 8 {
			a := float64(q) * math.Pi / 4
			pts = append(pts, point{cx + r*math.Cos(a), cy + r*math.Sin(a), weight})
		}
	}
	along(x(0), y(0), x(top), y(top), 1)
	var placed []box

	// The diagonal's label, along it near the top, just above it.
	dl := "fee share = stake share"
	lx, ly := x(top*0.78), y(top*0.78)
	fmt.Fprintf(&b, `<text class="caption" x="%.2f" y="%.2f" text-anchor="middle" transform="rotate(-45 %.2f %.2f)">%s</text>`, lx-4, ly-4, lx-4, ly-4, dl)
	half := textWidth(dl, mfsCaptionSize) / 2 / math.Sqrt2
	along(lx-4-half-6, ly-4+half+6, lx-4+half+6, ly-4-half-6, 2)
	along(lx-10-half-6, ly-10+half+6, lx-10+half+6, ly-10-half-6, 2)

	// The captions: above the line at its top left, below it at its foot right.
	caption := func(cx, cy float64, anchor, strong, plain string) {
		fmt.Fprintf(&b, `<text class="caption strong" x="%.2f" y="%.2f" text-anchor="%s">%s</text><text class="caption" x="%.2f" y="%.2f" text-anchor="%s">%s</text>`,
			cx, cy, anchor, strong, cx, cy+14, anchor, plain)
		w := max(textWidth(strong, mfsCaptionSize), textWidth(plain, mfsCaptionSize))
		x0 := cx
		if anchor == "end" {
			x0 = cx - w
		}
		placed = append(placed, box{x0 - 2, cy - mfsCaptionSize - 1, x0 + w + 2, cy + 14 + 3})
	}
	caption(x(0)+10, y(top)+18, "start", "More work than stake:", "capped by stake")
	caption(x(top)-10, y(0)-24, "end", "More stake than work:", "capped by fees")

	type mark struct {
		n              RoundNode
		cx, cy, rx, ry float64
		dash           bool
		title          string
	}
	marks := make([]mark, len(nodes))
	for i, n := range nodes {
		f, s, r := frac(n.FeeShare), frac(n.StakeShare), frac(rewardShare(n))
		m := mark{n: n, cx: x(s), cy: y(f), rx: x(r), ry: y(r), dash: n.FeeShare.big().Cmp(n.StakeShare.big()) != 0}
		m.title = fmt.Sprintf("%s: fee share %s, stake share %s, reward share %s, %s",
			esc(name(n.Named)), pct(n.FeeShare), pct(n.StakeShare), pct(rewardShare(n)), capsIt(n))
		marks[i] = m
		if m.dash {
			along(m.cx, m.cy, m.rx, m.ry, 1)
		}
		around(m.cx, m.cy, 6, 4)
		around(m.rx, m.ry, 5, 3)
	}
	for _, m := range marks {
		if m.dash {
			fmt.Fprintf(&b, `<line class="dash" x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f"/>`, m.cx, m.cy, m.rx, m.ry)
		}
	}
	for _, m := range marks {
		fmt.Fprintf(&b, `<circle class="ring" cx="%.2f" cy="%.2f" r="5"><title>%s</title></circle>`, m.rx, m.ry, m.title)
	}
	for _, m := range marks {
		fmt.Fprintf(&b, `<circle class="dot" cx="%.2f" cy="%.2f" r="6"><title>%s</title></circle>`, m.cx, m.cy, m.title)
	}

	// Each of the first names takes the spot around its dot that covers
	// least: never outside the graph, rarely outside the plot.
	svg := box{0, 0, mfsW, mfsH}
	for i, m := range marks {
		if i >= drawn {
			break
		}
		label := name(m.n.Named)
		w, off := textWidth(label, mfsLabelSize), 10.0
		spots := []struct {
			x, y   float64
			anchor string
		}{
			{m.cx + off, m.cy + 4.5, "start"}, {m.cx + off, m.cy - 7, "start"}, {m.cx + off, m.cy + 17, "start"},
			{m.cx - off, m.cy - 7, "end"}, {m.cx - off, m.cy + 17, "end"}, {m.cx - off, m.cy + 4.5, "end"},
			{m.cx, m.cy - 12, "middle"}, {m.cx, m.cy + 23, "middle"},
		}
		best, bestCost := box{}, math.Inf(1)
		bx, by, banchor := 0.0, 0.0, ""
		for _, s := range spots {
			x0 := s.x
			switch s.anchor {
			case "end":
				x0 -= w
			case "middle":
				x0 -= w / 2
			}
			at := box{x0 - 2, s.y - mfsLabelSize, x0 + w + 2, s.y + 3}
			cost := 0.0
			for _, p := range pts {
				if at.holds(p.x, p.y) {
					cost += p.weight
				}
			}
			for _, o := range placed {
				if at.overlaps(o) {
					cost += 40
				}
			}
			if at.x0 < plot.x0 || at.x1 > plot.x1+4 || at.y0 < plot.y0 || at.y1 > plot.y1 {
				cost += 60
			}
			if at.x0 < svg.x0 || at.x1 > svg.x1 || at.y0 < svg.y0 || at.y1 > svg.y1 {
				cost += 10000
			}
			if cost < bestCost {
				best, bestCost, bx, by, banchor = at, cost, s.x, s.y, s.anchor
			}
		}
		placed = append(placed, best)
		fmt.Fprintf(&b, `<text class="label" x="%.2f" y="%.2f" text-anchor="%s">%s</text>`, bx, by, banchor, esc(label))
	}
	b.WriteString(`</svg>`)
	b.WriteString(note)
	return template.HTML(b.String())
}

// roundShares is what a round's balance is worked out from: each node's
// fees in it (FeeSettled) and its stake and the total stake (rounds.jsonl).
type roundShares struct {
	round      uint64
	fees       map[common.Address]*big.Int
	stake      map[common.Address]*big.Int
	totalStake *big.Int
}

// balance is the sum of the round's reward shares, each the smaller of a
// node's fee share and stake share in millionths, floored (R-08): a
// million when every node's share of the work is its share of the stake.
// False when the round had no fees or no stake.
func (r roundShares) balance() (*big.Int, bool) {
	totalFee := new(big.Int)
	for _, f := range r.fees {
		totalFee.Add(totalFee, f)
	}
	if totalFee.Sign() <= 0 || r.totalStake == nil || r.totalStake.Sign() <= 0 {
		return nil, false
	}
	sum := new(big.Int)
	for a := range union(r.fees, r.stake) {
		f, s := ppmOf(orZero(r.fees[a]), totalFee), ppmOf(orZero(r.stake[a]), r.totalStake)
		if f.Cmp(s) < 0 {
			sum.Add(sum, f)
		} else {
			sum.Add(sum, s)
		}
	}
	return sum, true
}

func union(a, b map[common.Address]*big.Int) map[common.Address]bool {
	out := map[common.Address]bool{}
	for k := range a {
		out[k] = true
	}
	for k := range b {
		out[k] = true
	}
	return out
}

func orZero(n *big.Int) *big.Int {
	if n == nil {
		return new(big.Int)
	}
	return n
}

// mfsBalance is Network's MFS balance from the rounds read of from to to,
// the last chartRounds ended (a round not given leaves a gap). Its window
// is the rounds from windowFrom on that had fees and stake: the balance is
// the mean of theirs, floored; a node's fee share is its fees over the
// window out of all fees over it, its stake share its stake summed over
// the window's rounds out of the total stake summed the same way, and its
// reward share the smaller. Nodes are by reward share, largest first. Nil
// when no round of the window had fees and stake.
func mfsBalance(rounds map[uint64]roundShares, from, to, windowFrom uint64) *MFSBalance {
	out := &MFSBalance{Rounds: []RoundBalance{}, Nodes: []MFSNode{}}
	sum, counted := new(big.Int), 0
	fees, stakes := map[common.Address]*big.Int{}, map[common.Address]*big.Int{}
	allFees, allStake := new(big.Int), new(big.Int)
	add := func(m map[common.Address]*big.Int, a common.Address, v *big.Int) {
		if m[a] == nil {
			m[a] = new(big.Int)
		}
		m[a].Add(m[a], v)
	}
	for k := from; k <= to; k++ {
		rb := RoundBalance{Round: k}
		r, read := rounds[k]
		if b, ok := r.balance(); read && ok {
			rb.Balance = newInt(b)
			if k >= windowFrom {
				if counted == 0 {
					out.From = k
				}
				out.To, counted = k, counted+1
				sum.Add(sum, b)
				for a, f := range r.fees {
					add(fees, a, f)
					allFees.Add(allFees, f)
				}
				for a, s := range r.stake {
					add(stakes, a, s)
				}
				allStake.Add(allStake, r.totalStake)
			}
		}
		out.Rounds = append(out.Rounds, rb)
	}
	if counted == 0 {
		return nil
	}
	out.Counted = counted
	out.Balance = newInt(sum.Div(sum, big.NewInt(int64(counted))))
	for a := range union(fees, stakes) {
		n := MFSNode{Named: Named{Address: a}, FeeShare: newInt(ppmOf(orZero(fees[a]), allFees)),
			StakeShare: newInt(ppmOf(orZero(stakes[a]), allStake))}
		if n.FeeShare.big().Sign() == 0 && n.StakeShare.big().Sign() == 0 {
			continue
		}
		n.RewardShare = rewardShare(n.node())
		out.Nodes = append(out.Nodes, n)
	}
	slices.SortFunc(out.Nodes, func(x, y MFSNode) int {
		if c := y.RewardShare.big().Cmp(x.RewardShare.big()); c != 0 {
			return c
		}
		return x.Address.Cmp(y.Address)
	})
	return out
}

// node is n as the graph draws it.
func (n MFSNode) node() RoundNode {
	return RoundNode{Named: n.Named, FeeShare: n.FeeShare, StakeShare: n.StakeShare, RewardShare: n.RewardShare}
}

// mfs is Network's MFS balance, from the index: each of the last
// chartRounds ended rounds' fees and its line of the snapshot's branch.
func (e *explorer) mfs(now uint64, facts map[uint64]*roundFacts, gen uint64) *MFSBalance {
	if now < 2 {
		return nil
	}
	to := now - 1
	from := firstOf(to, chartRounds)
	rounds := map[uint64]roundShares{}
	for k := from; k <= to; k++ {
		f := facts[k]
		if f == nil || len(f.fees) == 0 {
			continue
		}
		line, err := e.ix.LineOf(k, gen)
		if err != nil || line == nil {
			continue
		}
		rounds[k] = roundShares{round: k, fees: f.fees, stake: line.Stake, totalStake: line.TotalStake}
	}
	return mfsBalance(rounds, from, to, firstOf(to, mfsRounds))
}

// mfsRow is one row of the table beside Network's graph.
type mfsRow struct {
	Label                            string
	Named                            *Named
	Fee, Stake, Reward               *Int
	FeeSmaller, StakeSmaller, Others bool
	Caps                             string
}

// mfsTable is the rows of Network's table: the first drawn nodes by reward
// share, and the rest as one row.
func mfsTable(nodes []MFSNode) (rows []mfsRow) {
	var rest total
	others := 0
	for i, m := range nodes {
		if i >= drawn {
			rest.add(m.RewardShare)
			others++
			continue
		}
		n := m.node()
		c := n.FeeShare.big().Cmp(n.StakeShare.big())
		rows = append(rows, mfsRow{Named: &nodes[i].Named, Fee: n.FeeShare, Stake: n.StakeShare, Reward: n.RewardShare,
			FeeSmaller: c <= 0, StakeSmaller: c >= 0, Caps: cappedBy(n)})
	}
	if others > 0 {
		rows = append(rows, mfsRow{Label: fmt.Sprintf("%d others", others), Reward: rest.sum(), Others: true})
	}
	return rows
}

// balanceChart is the balance of each round of the chart, a bar of its
// balance out of a million linking to the round's page; a round with no
// fees or no stake leaves a gap.
func balanceChart(rows []RoundBalance) template.HTML {
	if len(rows) == 0 {
		return ""
	}
	const h = 100.0
	var b strings.Builder
	fmt.Fprintf(&b, `<svg class="balance" viewBox="0 0 %d %g" preserveAspectRatio="none" role="img" aria-label="The MFS balance of each round">`, chartRounds*10, h+2)
	fmt.Fprintf(&b, `<line class="full" x1="0" y1="1" x2="%d" y2="1"/><line class="base" x1="0" y1="%g" x2="%d" y2="%g"/>`, chartRounds*10, h+1, chartRounds*10, h+1)
	for i, r := range rows {
		x := float64(i*10 + 1)
		if r.Balance == nil {
			fmt.Fprintf(&b, `<g><title>Round %d: no fees or no stake</title><rect class="slot" x="%.0f" y="0" width="10" height="%g"/></g>`, r.Round, x-1, h+2)
			continue
		}
		v := share(r.Balance.big(), million)
		fmt.Fprintf(&b, `<a href="/rounds/%d"><title>Round %d: balance %s</title><rect class="slot" x="%.0f" y="0" width="10" height="%g"/><rect class="col" x="%.0f" y="%.2f" width="8" height="%.2f"/></a>`,
			r.Round, r.Round, pct(r.Balance), x-1, h+2, x, 1+h*(1-v), h*v)
	}
	b.WriteString(`</svg>`)
	fmt.Fprintf(&b, `<div class="axis"><div style="width:%.4f%%"><span>Round %d</span><span>Round %d</span></div></div>`,
		100*float64(len(rows))/chartRounds, rows[0].Round, rows[len(rows)-1].Round)
	return template.HTML(b.String())
}
