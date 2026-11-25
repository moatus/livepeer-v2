package main

import (
	"math/big"
	"slices"

	"github.com/ethereum/go-ethereum/common"

	"lp2core/programs/index"
)

// gridRows is how many nodes the paid-later grid draws, and how many
// payers and nodes the payer-by-node grid draws; the rest are counted.
const gridRows = 8

// gridAfter is how many rounds the paid-later grid shows besides the
// reward delay: d + 5 columns, the current round's d. gridMax bounds them.
const (
	gridAfter = 5
	gridMax   = 24
)

// paidLater is the paid-later grid in round now: its columns, the last d +
// gridAfter rounds to now with d the reward delay in force for round now
// (delay gives each round's, nil when not read), and a row of cells for
// each of the first gridRows registered nodes by stake now (rows, in any
// order), the rest counted. Each cell is the node's recent round as its
// page has it (Node.Rounds): its state from the delay in force for that
// round. Each node's row is returned too, by address, for its own page.
// Nil while round now's delay is not read.
func paidLater(now uint64, delay func(uint64) *big.Int, rows []NodeRow, docs map[common.Address]*NodeDoc,
	claims map[common.Address]map[uint64]index.Claim) (*Grid, map[common.Address]GridRow) {
	d := delay(now)
	if d == nil {
		return nil, nil
	}
	count := uint64(gridMax)
	if d.IsUint64() && d.Uint64()+gridAfter < gridMax {
		count = d.Uint64() + gridAfter
	}
	g := &Grid{Columns: []GridColumn{}, Nodes: []GridRow{}, Others: []GridCounts{}}
	for k := firstOf(now, count); k <= now; k++ {
		g.Columns = append(g.Columns, GridColumn{Round: k, RewardDelay: newInt(delay(k))})
	}
	ordered := slices.Clone(rows)
	slices.SortStableFunc(ordered, func(x, y NodeRow) int {
		switch {
		case x.Stake == nil && y.Stake == nil:
		case x.Stake == nil:
			return 1
		case y.Stake == nil:
			return -1
		default:
			if c := y.Stake.big().Cmp(x.Stake.big()); c != 0 {
				return c
			}
		}
		return x.Address.Cmp(y.Address)
	})
	built := map[common.Address]GridRow{}
	for i, r := range ordered {
		row := gridRow(r.Address, r.Stake, g.Columns, docs[r.Address], claims[r.Address])
		built[r.Address] = row
		if i < gridRows {
			g.Nodes = append(g.Nodes, row)
			continue
		}
		c := GridCounts{Named: row.Named, Stake: row.Stake}
		for _, cell := range row.Cells {
			switch {
			case cell.State == nil:
				c.NotRead++
			case *cell.State == stateWaiting:
				c.Waiting++
			case *cell.State == stateClaimable:
				c.Claimable++
			case *cell.State == stateClaimed:
				c.Claimed++
			case *cell.State == stateExpired:
				c.Expired++
			}
		}
		g.Others = append(g.Others, c)
	}
	return g, built
}

// gridRow is node's row of the grid's columns, from its page's recent
// rounds and its Claimed events.
func gridRow(node common.Address, stake *Int, columns []GridColumn, doc *NodeDoc, claims map[uint64]index.Claim) GridRow {
	row := GridRow{Named: Named{Address: node}, Stake: stake, Cells: []GridCell{}}
	for _, col := range columns {
		cell := GridCell{Round: col.Round}
		if doc != nil {
			for _, r := range doc.Node.Rounds {
				if r.Round != col.Round {
					continue
				}
				cell.State, cell.ClaimableFrom, cell.ClaimableUntil, cell.Fees = r.State, r.ClaimableFrom, r.ClaimableUntil, r.Fees
				if r.Claimed != nil && *r.Claimed {
					cell.Paid, cell.Score = r.Paid, r.ClaimScore
					if c, ok := claims[col.Round]; ok {
						in := c.RanIn
						cell.ClaimedIn = &in
					}
				}
			}
		}
		row.Cells = append(row.Cells, cell)
	}
	return row
}

// latestClaim is node's claim of the latest round it claimed, with the
// bought part it paid; nil before its first claim.
func latestClaim(t *index.Totals, node common.Address) *LatestClaim {
	var last *index.Claim
	for _, c := range t.Claims[node] {
		if last == nil || c.Round > last.Round {
			c := c
			last = &c
		}
	}
	if last == nil {
		return nil
	}
	out := &LatestClaim{Round: last.Round, InRound: last.RanIn, Score: newInt(last.Score), Paid: newInt(last.Paid),
		Cut: newInt(last.Cut), Pot: newInt(last.Pot)}
	if b, ok := t.BoughtClaims[node][last.Round]; ok {
		out.BoughtPaid, out.BoughtCut = newInt(b.Paid), newInt(b.Cut)
	}
	return out
}

// appsGrid is the payer-by-node grid in round now, from FeeSettled's
// gross: the first gridRows payers by all-time fees by the first gridRows
// nodes by all-time fees, each with the others summed.
func appsGrid(t *index.Totals, now uint64) *AppsGrid {
	g := &AppsGrid{Payers: []Named{}, Nodes: []Named{}, Rows: []AppsGridRow{}}
	var last uint64
	if now > 1 {
		last = now - 1
		g.LastRound = &last
	}
	byFees := func(addrs []common.Address, fees func(common.Address) *big.Int) []common.Address {
		out := slices.Clone(addrs)
		slices.SortStableFunc(out, func(x, y common.Address) int {
			if c := fees(y).Cmp(fees(x)); c != 0 {
				return c
			}
			return x.Cmp(y)
		})
		return out
	}
	gross := func(f *index.Flow) *big.Int {
		if f == nil {
			return new(big.Int)
		}
		return f.Gross
	}
	var nodes []common.Address
	for n := range t.NodeFees {
		nodes = append(nodes, n)
	}
	nodes = byFees(nodes, func(n common.Address) *big.Int { return gross(t.NodeFees[n]) })
	payers := byFees(t.Payers, func(p common.Address) *big.Int { return gross(t.PayerOf[p].Fees) })
	drawnNodes, drawnPayers := nodes[:min(len(nodes), gridRows)], payers[:min(len(payers), gridRows)]
	g.OtherNodes, g.OtherPayers = len(nodes)-len(drawnNodes), len(payers)-len(drawnPayers)
	for _, n := range drawnNodes {
		g.Nodes = append(g.Nodes, Named{Address: n})
	}
	for _, p := range drawnPayers {
		g.Payers = append(g.Payers, Named{Address: p})
	}

	// cells is the row of the payers given: a cell per drawn node, then
	// the other nodes'.
	cells := func(of []common.Address) []PairFees {
		all, lastRound := make([]*big.Int, len(drawnNodes)+1), make([]*big.Int, len(drawnNodes)+1)
		for i := range all {
			all[i], lastRound[i] = new(big.Int), new(big.Int)
		}
		for _, p := range of {
			pt := t.PayerOf[p]
			for n, f := range pt.ByNode {
				i := slices.Index(drawnNodes, n)
				if i < 0 {
					i = len(drawnNodes)
				}
				all[i].Add(all[i], f.Gross)
			}
			if now > 1 {
				for n, f := range pt.ByRoundNode[last] {
					i := slices.Index(drawnNodes, n)
					if i < 0 {
						i = len(drawnNodes)
					}
					lastRound[i].Add(lastRound[i], f.Gross)
				}
			}
		}
		out := []PairFees{}
		for i := range all {
			if i == len(drawnNodes) && g.OtherNodes == 0 {
				break
			}
			c := PairFees{AllTime: newInt(all[i])}
			if i < len(drawnNodes) {
				n := drawnNodes[i]
				c.Node = &n
			}
			if now > 1 {
				c.LastRound = newInt(lastRound[i])
			}
			out = append(out, c)
		}
		return out
	}
	for _, p := range drawnPayers {
		p := p
		g.Rows = append(g.Rows, AppsGridRow{Payer: &p, Cells: cells([]common.Address{p})})
	}
	if g.OtherPayers > 0 {
		g.Rows = append(g.Rows, AppsGridRow{Cells: cells(payers[len(drawnPayers):])})
	}
	return g
}
