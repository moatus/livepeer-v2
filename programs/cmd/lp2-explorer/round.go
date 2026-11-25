package main

import (
	"context"
	"fmt"
	"math/big"
	"slices"

	"github.com/ethereum/go-ethereum/common"

	"lp2core/programs/index"
)

// roundFacts is what the index's events give of one round, copied at the
// snapshot: a request reads it while the loop folds more events.
type roundFacts struct {
	fees   map[common.Address]*big.Int // FeeSettled's gross, by node
	claims map[common.Address]index.Claim
	bought map[common.Address]index.BoughtClaim
	shares *index.Shares
	credit *index.Credit
	unpaid *index.Burn
	buys   []Buy // the buys of the executor in force for the round
	unread bool  // a buy whose executor in force was not read
}

// factsOf is every round's facts, by round.
func factsOf(t *index.Totals, buys []Buy, unread map[uint64]bool) map[uint64]*roundFacts {
	out := map[uint64]*roundFacts{}
	of := func(r uint64) *roundFacts {
		f, ok := out[r]
		if !ok {
			f = &roundFacts{fees: map[common.Address]*big.Int{}, claims: map[common.Address]index.Claim{},
				bought: map[common.Address]index.BoughtClaim{}}
			out[r] = f
		}
		return f
	}
	for r, m := range t.Fees {
		f := of(r)
		for n, fl := range m {
			f.fees[n] = new(big.Int).Set(fl.Gross)
		}
	}
	for n, m := range t.Claims {
		for r, c := range m {
			of(r).claims[n] = c
		}
	}
	for n, m := range t.BoughtClaims {
		for r, c := range m {
			of(r).bought[n] = c
		}
	}
	for r, sh := range t.Shares {
		sh := sh
		of(r).shares = &sh
	}
	for r, c := range t.Credits {
		of(r).credit = &index.Credit{Amount: new(big.Int).Set(c.Amount), Treasury: new(big.Int).Set(c.Treasury),
			Validators: new(big.Int).Set(c.Validators), Nodes: new(big.Int).Set(c.Nodes)}
	}
	for r, u := range t.Unpaid {
		u := u
		of(r).unpaid = &u
	}
	for _, b := range buys {
		f := of(b.Round)
		f.buys = append(f.buys, b)
	}
	for r := range unread {
		of(r).unread = true
	}
	return out
}

// roundDoc is round's document in round now from its line of rounds.jsonl
// (nil while not read, lineErr when it could not be), its facts and the
// round each node registered in, with the reason for each figure that is
// null. It names no account.
func roundDoc(round, now uint64, line *index.RoundLine, lineErr error, f *roundFacts, registered map[common.Address]uint64) (RoundDoc, []string) {
	if f == nil {
		f = &roundFacts{}
	}
	why := []string{}
	ended := round < now
	doc := RoundDoc{Round: round, Ended: &ended}
	if round > 1 {
		p := round - 1
		doc.Previous = &p
	}
	if round < now {
		n := round + 1
		doc.Next = &n
	}
	totalFee := new(big.Int)
	for _, v := range f.fees {
		totalFee.Add(totalFee, v)
	}
	doc.Fees = newInt(totalFee)
	minted := new(big.Int)
	for _, c := range f.claims {
		minted.Add(minted, c.Paid)
	}
	if f.shares != nil {
		doc.Shares = &SharesMinted{Validators: newInt(f.shares.Validators), Treasury: newInt(f.shares.Treasury), InRound: f.shares.RanIn}
		minted.Add(minted, f.shares.Validators).Add(minted, f.shares.Treasury)
	}
	doc.Minted = newInt(minted)
	switch {
	case f.unread:
		why = append(why, fmt.Sprintf("round %d's buy: its buyback executor in force was not read", round))
	case len(f.buys) > 0:
		b := RoundBuy{Buys: len(f.buys)}
		var in, lpt, burned total
		for _, x := range f.buys {
			in.add(x.USDCIn)
			lpt.add(x.LPTBought)
			burned.add(x.Burned)
		}
		b.USDCIn, b.LPTBought, b.Burned = in.sum(), lpt.sum(), burned.sum()
		doc.Buy = &b
	}
	if c := f.credit; c != nil {
		paid := new(big.Int)
		for _, b := range f.bought {
			paid.Add(paid, b.Paid)
		}
		burned := new(big.Int)
		if f.unpaid != nil {
			burned = f.unpaid.Amount
		}
		doc.Bought = &RoundBought{NotBurned: newInt(c.Amount), ToTreasury: newInt(c.Treasury), ToValidators: newInt(c.Validators),
			ToNodes: newInt(c.Nodes), NodesPaid: newInt(paid), NodesBurned: newInt(burned)}
	}

	// Every node registered by the round, and any other with fees, stake or
	// a claim in it.
	var addrs []common.Address
	seen := map[common.Address]bool{}
	note := func(a common.Address) {
		if !seen[a] {
			seen[a] = true
			addrs = append(addrs, a)
		}
	}
	for a, r := range registered {
		if r <= round {
			note(a)
		}
	}
	for a := range f.fees {
		note(a)
	}
	for a := range f.claims {
		note(a)
	}
	if line != nil {
		for a := range line.Stake {
			note(a)
		}
	}
	nodes := make([]RoundNode, len(addrs))
	for i, a := range addrs {
		fee := f.fees[a]
		if fee == nil {
			fee = new(big.Int)
		}
		nodes[i] = RoundNode{Named: Named{Address: a}, Fees: newInt(fee), FeeShare: newInt(ppmOf(fee, totalFee))}
		if c, ok := f.claims[a]; ok {
			cl := &RoundClaim{InRound: c.RanIn, Score: newInt(c.Score), Paid: newInt(c.Paid), Cut: newInt(c.Cut), Pot: newInt(c.Pot)}
			if b, ok := f.bought[a]; ok {
				cl.BoughtPaid = newInt(b.Paid)
			}
			nodes[i].Claim = cl
		}
	}
	doc.Nodes = &nodes
	byFees := func() {
		slices.SortStableFunc(nodes, func(x, y RoundNode) int {
			if c := y.Fees.big().Cmp(x.Fees.big()); c != 0 {
				return c
			}
			return x.Address.Cmp(y.Address)
		})
	}

	switch {
	case !ended:
		why = append(why, fmt.Sprintf("round %d's values, stakes and computed figures: the round has not ended", round))
		byFees()
		return doc, why
	case lineErr != nil:
		why = append(why, fmt.Sprintf("round %d's values and stakes: %v", round, lineErr))
		byFees()
		return doc, why
	case line == nil:
		why = append(why, fmt.Sprintf("round %d's values and stakes: %s", round, catchingUp))
		byFees()
		return doc, why
	}

	ints := func(vs []*big.Int) []*Int {
		out := make([]*Int, len(vs))
		for i, v := range vs {
			out[i] = newInt(v)
		}
		return out
	}
	doc.Values = &RoundValues{Fee: ints(line.Values["fee"]), Emission: ints(line.Values["emission"]),
		Schedule: ints(line.Values["schedule"]), RewardDelay: ints(line.Values["reward_delay"]),
		BuybackCuts: ints(line.Values["buyback_cuts"])}
	totalStake := line.TotalStake
	doc.TotalStake = newInt(totalStake)
	stakeOf := func(a common.Address) *big.Int {
		if s, ok := line.Stake[a]; ok {
			return s
		}
		return new(big.Int)
	}
	type part struct{ a, b *big.Int }
	parts := make([]part, len(nodes))
	for i := range nodes {
		st := stakeOf(nodes[i].Address)
		nodes[i].Stake, nodes[i].StakeShare = newInt(st), newInt(ppmOf(st, totalStake))
		nodes[i].RewardShare = rewardShare(nodes[i])
		binds, a, b := binding(nodes[i].Fees.big(), totalFee, st, totalStake)
		nodes[i].Binds = &binds
		parts[i] = part{a, b}
	}

	emissionShares, delay := line.Values["emission"], line.Values["reward_delay"]
	c, err := ceiling(line.Values["schedule"], round)
	if err == nil && (len(emissionShares) != 3 || len(delay) != 1) {
		err = fmt.Errorf("the emission shares or the reward delay are not as R-25 gives them")
	}
	if err != nil {
		why = append(why, fmt.Sprintf("round %d's computed figures: %v", round, err))
		byFees()
		return doc, why
	}
	nShare, vShare, tShare, d := emissionShares[0], emissionShares[1], emissionShares[2], delay[0].Uint64()

	// The figures, and every payment on chain compared with them.
	check := Check{}
	disagrees := false
	eligible := make([]*big.Int, len(nodes))
	sumEligible, withheld, unclaimed, expired := new(big.Int), new(big.Int), new(big.Int), new(big.Int)
	for i := range nodes {
		eligible[i] = paidAt(c, nShare, parts[i].a, parts[i].b, million)
		sumEligible.Add(sumEligible, eligible[i])
		cl, claimed := f.claims[nodes[i].Address]
		state, _, _ := rewardState(round, now, d, claimed)
		nodes[i].State = &state
		nodes[i].Computed = &NodeComputed{Eligible: newInt(eligible[i])}
		switch {
		case claimed:
			want := paidAt(c, nShare, parts[i].a, parts[i].b, cl.Score)
			if cl.Score.Sign() == 0 {
				check.ZeroScoreClaims++
			} else {
				check.ClaimsCompared++
			}
			if want.Cmp(cl.Paid) != 0 {
				disagrees = true
			}
			w := new(big.Int).Sub(eligible[i], cl.Paid)
			nodes[i].Computed.Withheld = newInt(w)
			withheld.Add(withheld, w)
		case state == stateExpired:
			expired.Add(expired, eligible[i])
		default:
			unclaimed.Add(unclaimed, eligible[i])
		}
	}
	constrains := false
	if sh := f.shares; sh != nil {
		check.SharesCompared = true
		constrains = vShare.Sign() > 0 || tShare.Sign() > 0
		if partOf(c, vShare).Cmp(sh.Validators) != 0 || partOf(c, tShare).Cmp(sh.Treasury) != 0 {
			disagrees = true
		}
	}
	switch {
	case disagrees:
		check.State = checkDisagrees
	case constrains || check.ClaimsCompared > 0:
		check.State = checkMatched
	default:
		check.State = checkUnchecked
	}
	out := &RoundComputed{Check: check}
	doc.Computed = out
	if disagrees {
		why = append(why, fmt.Sprintf("round %d's computed figures: disagrees with the chain", round))
		for i := range nodes {
			nodes[i].Computed = &NodeComputed{}
		}
		byFees()
		return doc, why
	}
	out.Ceiling, out.Eligible = newInt(c), newInt(sumEligible)
	if sh := f.shares; sh != nil {
		nodePart := new(big.Int).Sub(c, sh.Validators)
		nodePart.Sub(nodePart, sh.Treasury)
		out.NodePart = newInt(nodePart)
		out.Capped = newInt(new(big.Int).Sub(nodePart, sumEligible))
		out.Withheld, out.Unclaimed, out.Expired = newInt(withheld), newInt(unclaimed), newInt(expired)
		out.NeverMinted = newInt(new(big.Int).Sub(c, minted))
		out.Final = now > round+d+claimWindow
	} else {
		why = append(why, fmt.Sprintf("round %d's never-minted figures: shares not minted yet", round))
	}
	slices.SortStableFunc(nodes, func(x, y RoundNode) int {
		if c := y.Computed.Eligible.big().Cmp(x.Computed.Eligible.big()); c != 0 {
			return c
		}
		if c := y.Fees.big().Cmp(x.Fees.big()); c != 0 {
			return c
		}
		return x.Address.Cmp(y.Address)
	})
	return doc, why
}

// lineBudget is how many request elements one cycle spends at most on
// rounds.jsonl's lines: a cycle's worth at the provider's rate. A cycle
// reads one line at least.
func (e *explorer) lineBudget() int {
	if e.linesPerCycle > 0 {
		return e.linesPerCycle
	}
	return e.src.PerSecond() * int(e.every.Seconds())
}

// readLines reads the lines of rounds.jsonl not yet written, newest ended
// round first, at the checkpoint (hash): each round's values of R-25's
// groups 1, 2, 3, 4 and 8, its total stake and every node's stake, nodes +
// 6 request elements a round, and for a round with a buy its executor in
// force (group 10), one more, until the cycle's budget is spent. A round
// has ended once the index has read the next one's start, so its nodes
// and fees are known. A line is written whole or not at all: a bought
// round whose executor is not read gets no line, stays catching up and is
// read again next cycle, so a stored line is never read again after a
// restart. The rounds before it do not wait on it.
func (e *explorer) readLines(ctx context.Context, hash common.Hash) error {
	t := e.ix.Totals()
	if t.Now < 2 {
		return nil
	}
	nodes := slices.Clone(t.Nodes)
	cost := len(nodes) + 1 + len(index.LineGroups)
	bought := map[uint64]bool{}
	for _, b := range t.Buys {
		bought[b.Round] = true
	}
	used, wrote := 0, 0
	for r := t.Now - 1; r >= 1; r-- {
		if e.ix.HasLine(r) {
			continue
		}
		cost := cost
		if bought[r] {
			cost++ // its executor in force, R-25's group 10
		}
		if wrote > 0 && used+cost > e.lineBudget() {
			return nil
		}
		rn := new(big.Int).SetUint64(r)
		var vs []*view
		groups := make([]*view, len(index.LineGroups))
		for i, g := range index.LineGroups {
			groups[i] = &view{what: fmt.Sprintf("round %d's values of group %d", r, g.Group), to: e.cfg.params, method: "valuesAt",
				args: []any{big.NewInt(g.Group), rn}}
			vs = append(vs, groups[i])
		}
		var executor *view
		if bought[r] {
			executor = &view{what: fmt.Sprintf("round %d's buyback executor", r), to: e.cfg.params, method: "valuesAt",
				args: []any{big.NewInt(index.ExecutorGroup.Group), rn}}
			vs = append(vs, executor)
		}
		totalStake := &view{what: fmt.Sprintf("round %d's total stake", r), to: e.cfg.ledger, method: "totalStakeAt", args: []any{rn}}
		vs = append(vs, totalStake)
		stakes := make([]*view, len(nodes))
		for i, n := range nodes {
			stakes[i] = &view{what: fmt.Sprintf("round %d's stake of %s", r, n.Hex()), to: e.cfg.ledger, method: "stakeAt", args: []any{n, rn}}
			vs = append(vs, stakes[i])
		}
		e.call(ctx, at(hash), vs...)
		used += cost
		for _, v := range vs {
			if v.err != nil && v != executor {
				return fmt.Errorf("%s: %w", v.what, v.err)
			}
		}
		if executor != nil && executor.err != nil {
			continue // the snapshot, reading it too, gives the reason
		}
		line := index.RoundLine{Round: r, Values: map[string][]*big.Int{}, TotalStake: totalStake.out[0].(*big.Int),
			Stake: map[common.Address]*big.Int{}}
		for i, g := range index.LineGroups {
			line.Values[g.Name] = groups[i].out[0].([]*big.Int)
		}
		if executor != nil {
			line.Values[index.ExecutorGroup.Name] = executor.out[0].([]*big.Int)
		}
		for i, n := range nodes {
			if s := stakes[i].out[0].(*big.Int); s.Sign() > 0 {
				line.Stake[n] = s
			}
		}
		if err := e.ix.WriteLine(line); err != nil {
			return err
		}
		wrote++
	}
	return nil
}

// recentLine is round's line, kept in memory while the round is among the
// ones the snapshot reads; nil when it has none.
func (e *explorer) recentLine(round uint64) *index.RoundLine {
	if l, ok := e.lines[round]; ok {
		return l
	}
	l, err := e.ix.Line(round)
	if err != nil || l == nil {
		return nil
	}
	e.lines[round] = l
	return l
}

// checkMemo is a round's check, kept until its claims or its share mint
// change.
type checkMemo struct {
	claims int
	shares bool
	state  string
	// never is what was never minted for the round, null for the reason
	// in null.
	never *big.Int
	null  string
}

// computedCheck counts the ended rounds by their check, from what each
// round's facts and line give, worked out again for a round only when a
// claim or its share mint has arrived since.
func (e *explorer) computedCheck(now uint64, facts map[uint64]*roundFacts) *ComputedCheck {
	out := &ComputedCheck{Disagreeing: []uint64{}}
	for r := uint64(1); r < now; r++ {
		f := facts[r]
		claims, shares := 0, false
		if f != nil {
			claims, shares = len(f.claims), f.shares != nil
		}
		m, ok := e.checks[r]
		if !ok || m.claims != claims || m.shares != shares {
			line, err := e.ix.Line(r)
			if err != nil || line == nil {
				out.CatchingUp++
				continue
			}
			doc, _ := roundDoc(r, now, line, nil, f, e.ix.Totals().Registered)
			m = checkMemo{claims: claims, shares: shares, null: "not computed"}
			if c := doc.Computed; c != nil {
				m.state = c.Check.State
				switch {
				case m.state == checkDisagrees:
					m.null = "disagrees with the chain"
				case c.NeverMinted == nil:
					m.null = "shares not minted yet"
				default:
					m.never, m.null = c.NeverMinted.big(), ""
				}
			}
			e.checks[r] = m
		}
		switch m.state {
		case checkMatched:
			out.Matched++
		case checkUnchecked:
			out.Unchecked++
		case checkDisagrees:
			out.Disagreeing = append(out.Disagreeing, r)
		}
	}
	return out
}

// roundOf is round's document as served: 404, with its reason, for a round
// that has not started.
func (e *explorer) roundOf(v served, round uint64) (doc RoundDoc, found bool, reason string) {
	doc = RoundDoc{Head: v.Head, Round: round}
	if v.snap == nil || v.snap.network.Round == nil {
		return doc, true, ""
	}
	now := *v.snap.network.Round
	if round > now {
		return doc, false, fmt.Sprintf("round %d has not started: the current round is %d", round, now)
	}
	var line *index.RoundLine
	var err error
	if round < now {
		// Only a line of the snapshot's branch: after a rollback the file
		// holds the replacement's, which waits for the next snapshot.
		line, err = e.ix.LineOf(round, v.snap.linesGen)
	}
	d, why := roundDoc(round, now, line, err, v.snap.rounds[round], v.snap.registered)
	d.Head = v.Head
	d.Unavailable = append(slices.Clone(v.Head.Unavailable), why...)
	if d.Nodes != nil {
		named := all(v.names, *d.Nodes, func(n *RoundNode) *Named { return &n.Named })
		d.Nodes = &named
	}
	return d, true, ""
}
