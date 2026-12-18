package main

import (
	"context"
	"errors"
	"fmt"
	"maps"
	"math/big"
	"slices"

	"github.com/ethereum/go-ethereum/common"
	"github.com/ethereum/go-ethereum/common/hexutil"
	"github.com/ethereum/go-ethereum/rpc"

	"lp2core/programs/index"
)

// lowGasWei is a key's ETH balance under which the page warns: 0.001 ETH,
// about what one public run of the team's node paid in fees.
var lowGasWei = big.NewInt(1_000_000_000_000_000)

// lowGasSepoliaWei is the warning on Arbitrum Sepolia: 0.00005 ETH, a fifth
// of the faucet's standard grant of 0.00025 ETH there, which is under
// lowGasWei and would warn from the start.
var lowGasSepoliaWei = big.NewInt(50_000_000_000_000)

// lowGasFor is the warning on the chain id; lowGasWei before it is read.
func lowGasFor(chainID *uint64) *big.Int {
	if chainID != nil && *chainID == 421614 {
		return lowGasSepoliaWei
	}
	return lowGasWei
}

// clockHeight is the block number the round clock counts at a block whose
// header is h: Solidity's block.number. On Arbitrum that is the L1 block
// number the header carries (l1BlockNumber), not the L2 block's own; on
// any other chain it is the block's own. ok is false on an Arbitrum chain
// whose provider left l1BlockNumber out: the height is then unknown.
func clockHeight(chainID *uint64, own uint64, l1 *hexutil.Uint64) (height uint64, ok bool) {
	switch {
	case l1 != nil:
		return uint64(*l1), true
	case chainID != nil && (*chainID == 421614 || *chainID == 42161):
		return 0, false
	}
	return own, true
}

// keepBuys is how many of the latest buys a node's page shows.
const keepBuys = 5

// snapshot is every document at one block, the index's last checkpoint:
// views read at that block by its hash, sums from the index through it.
// It names no account: a response names them from the labels it is served
// with (served).
type snapshot struct {
	block, time   uint64
	unavailable   []string
	network       NetworkDoc
	fees          []RoundFlow     // every round's fees, oldest first
	buys          []Buy           // every buy counted, in chain order
	unread        map[uint64]bool // rounds with a buy whose executor in force was not read
	orchestrators []NodeRow
	nodes         map[common.Address]*NodeDoc
	apps          []AppRow
	payers        map[common.Address]*AppDoc
	rounds        map[uint64]*roundFacts // what each round's events give
	// registered is the round each node registered in; linesGen the
	// generation of rounds.jsonl the snapshot was read with, whose lines
	// alone are of its branch.
	registered map[common.Address]uint64
	linesGen   uint64
	// The Rounds page's: the paid-later grid (names not set), each ended
	// round's check and never-minted figure as computedCheck last worked
	// them out, and what was burned in each round, by the round each buy
	// and closing burn ran in.
	grid     *Grid
	checks   map[uint64]checkMemo
	burnedIn map[uint64]*big.Int
	appsGrid *AppsGrid
	// settlements is every FeeSettled through block, in chain order.
	settlements []index.Settlement
	chainID     *uint64
	// operator is the setup status of --node for --operator; nil without
	// --operator (operator.go).
	operator *OperatorStatus
}

// errLeft is a snapshot whose block left the chain while it was read: it
// is not published.
var errLeft = errors.New("the block left the chain while it was read")

// nodeViews are the views read for one node.
type nodeViews struct {
	operator, payout, stake, cut, bond, score, usdc *view
	eth                                             hexutil.Big
	ethReq                                          *rpc.BatchElem
	rows                                            []rowViews
	holders                                         []holderView
}

// holderView is one holder's bond with the node at the snapshot's round.
type holderView struct {
	holder common.Address
	bond   *view
}

type rowViews struct {
	round uint64
	stake *view
	part  *view // only for a claimed round
	// ent is the round's entitlement, read only for a round with no Claimed
	// event that a claim could have executed in: the index missing the
	// event never makes a claimed round unclaimed.
	ent *view
}

// read reads the snapshot at the checkpoint (through, hash).
func (e *explorer) read(ctx context.Context, through uint64, hash common.Hash) (*snapshot, error) {
	c, t := e.contracts, e.ix.Totals()
	r := &reasons{list: []string{}, rpcURL: e.cfg.rpcURL}
	blk := at(hash)

	var hdr struct {
		Hash common.Hash     `json:"hash"`
		Time hexutil.Uint64  `json:"timestamp"`
		L1   *hexutil.Uint64 `json:"l1BlockNumber"` // Arbitrum's only
	}
	reqs := []rpc.BatchElem{{Method: "eth_getBlockByHash", Args: []any{hash, false}, Result: &hdr}}
	e.src.Send(ctx, "the snapshot's block", reqs)
	if reqs[0].Error != nil {
		return nil, fmt.Errorf("block %d: %w", through, reqs[0].Error)
	}
	if hdr.Hash != hash {
		return nil, errLeft
	}
	s := &snapshot{block: through, time: uint64(hdr.Time), nodes: map[common.Address]*NodeDoc{}, payers: map[common.Address]*AppDoc{},
		settlements: t.Settlements, chainID: e.chainID}

	// What needs no round.
	round := &view{what: "the current round", to: c.Clock, method: "currentRound"}
	length := &view{what: "the round length", to: c.Clock, method: "roundLength", keep: always}
	held := &view{what: "the network share held", to: c.Broker, method: "networkHeld"}
	validatorSet := &view{what: "the deployment's validator set contract", to: e.cfg.params, method: "valuesAt",
		args: []any{big.NewInt(groupScoreSource), big.NewInt(0)}, keep: always}
	vs := []*view{round, length, held, validatorSet}
	var supply *view
	if e.cfg.lpt != nil {
		supply = &view{what: "LPT's supply", to: *e.cfg.lpt, method: "totalSupply"}
		vs = append(vs, supply)
	}
	e.call(ctx, blk, vs...)
	if round.err != nil {
		return nil, fmt.Errorf("%s: %w", round.what, round.err)
	}
	now := round.out[0].(*big.Int).Uint64()
	rn := new(big.Int).SetUint64(now)
	net := &s.network
	net.Round = &now
	if h, ok := clockHeight(e.chainID, through, hdr.L1); ok {
		net.ClockBlock = &h
	} else {
		r.add(fmt.Sprintf("the round clock's block at block %d", through), errors.New("the provider gave no l1BlockNumber"))
	}
	if v := r.int(length); v != nil {
		l := v.big().Uint64()
		net.RoundLength = &l
	}
	net.NetworkHeld = r.int(held)
	if supply != nil {
		net.LPTSupply = r.int(supply)
	} else {
		r.add("LPT's supply", errors.New("no --lpt-address given"))
	}
	setAddress := asAddress(r.first(validatorSet))

	// What needs the round.
	executor := &view{what: "the buyback executor in force", to: e.cfg.params, method: "valuesAt",
		args: []any{big.NewInt(groupExecutor), rn}, keep: always}
	source := &view{what: "the score source in force", to: e.cfg.params, method: "valuesAt",
		args: []any{big.NewInt(groupScoreSource), rn}, keep: always}
	totalStake := &view{what: "the total stake this round", to: e.cfg.ledger, method: "totalStakeAt", args: []any{rn}, keep: always}
	burnNow := &view{what: "the burn share this round", to: e.cfg.params, method: "valuesAt",
		args: []any{big.NewInt(groupBuyback), rn}, keep: always}
	vs = []*view{executor, source, totalStake, burnNow}
	// What an ended round's line of rounds.jsonl holds is taken from it,
	// never read again: its stakes, its reward delay and its burn share.
	for k := range e.lines {
		if k+recentRounds+1 < now {
			delete(e.lines, k)
		}
	}
	lineOf := func(k uint64) *index.RoundLine {
		if k >= now {
			return nil
		}
		return e.recentLine(k)
	}
	var burnLast *view
	if l := lineOf(now - 1); now > 1 && l != nil {
		burnLast = &view{what: fmt.Sprintf("round %d's burn share", now-1), out: []any{l.Values["buyback_cuts"]}}
	} else if now > 1 {
		burnLast = &view{what: fmt.Sprintf("round %d's burn share", now-1), to: e.cfg.params, method: "valuesAt",
			args: []any{big.NewInt(groupBuyback), new(big.Int).SetUint64(now - 1)}, keep: always}
		vs = append(vs, burnLast)
	}
	delays := map[uint64]*view{}
	delay := func(n uint64) *view {
		if v, ok := delays[n]; ok {
			return v
		}
		if l := lineOf(n); l != nil {
			v := &view{what: fmt.Sprintf("round %d's reward delay", n), out: []any{l.Values["reward_delay"]}}
			delays[n] = v
			return v
		}
		v := &view{what: fmt.Sprintf("round %d's reward delay", n), to: e.cfg.params, method: "valuesAt",
			args: []any{big.NewInt(groupRewardDelay), new(big.Int).SetUint64(n)}, keep: always}
		delays[n] = v
		vs = append(vs, v)
		return v
	}
	delay(now)                    // the paid-later grid's columns are counted from it
	inForce := map[uint64]*view{} // the executor named for each round with a buy
	for _, b := range t.Buys {
		if _, ok := inForce[b.Round]; !ok {
			v := &view{what: fmt.Sprintf("round %d's buyback executor", b.Round), to: e.cfg.params, method: "valuesAt",
				args: []any{big.NewInt(groupExecutor), new(big.Int).SetUint64(b.Round)}, keep: always}
			inForce[b.Round] = v
			if _, ok := e.kept[v.key()]; !ok && b.Round < now {
				// An ended round's line holds it, when the round had a buy
				// as it was read: kept from there, never read again.
				if l, err := e.ix.Line(b.Round); err == nil && l != nil {
					if x, ok := l.Values[index.ExecutorGroup.Name]; ok {
						e.kept[v.key()] = []any{x}
					}
				}
			}
			vs = append(vs, v)
		}
	}
	nodes := slices.Clone(t.Nodes)
	if e.cfg.node != nil && !slices.Contains(nodes, *e.cfg.node) {
		nodes = append(nodes, *e.cfg.node)
	}
	nv := map[common.Address]*nodeViews{}
	var eths []rpc.BatchElem
	for _, n := range nodes {
		w := &nodeViews{
			operator: &view{what: "the operator of " + n.Hex(), to: c.Registry, method: "operatorOf", args: []any{n}},
			payout:   &view{what: "the payout address of " + n.Hex(), to: c.Registry, method: "payoutOf", args: []any{n}},
			stake:    &view{what: "the stake this round of " + n.Hex(), to: e.cfg.ledger, method: "stakeAt", args: []any{n, rn}, keep: always},
			cut:      &view{what: "the reward cut this round of " + n.Hex(), to: e.cfg.ledger, method: "cutAt", args: []any{n, rn}, keep: always},
			bond:     &view{what: "the own bond this round of " + n.Hex(), to: e.cfg.ledger, method: "bondAt", args: []any{n, n, rn}, keep: always},
		}
		vs = append(vs, w.operator, w.payout, w.stake, w.cut, w.bond)
		// Each holder the ledger's events pair with the node but the node
		// itself, whose own bond is w.bond: its bond at the same round as
		// the node's stake, which counts it from that round's start.
		for _, h := range t.Holders[n] {
			if h == n {
				continue
			}
			v := &view{what: "the bond this round of " + h.Hex() + " with " + n.Hex(), to: e.cfg.ledger, method: "bondAt",
				args: []any{h, n, rn}, keep: always}
			w.holders = append(w.holders, holderView{holder: h, bond: v})
			vs = append(vs, v)
		}
		for k := now; k >= 1 && k+recentRounds >= now; k-- {
			kn := new(big.Int).SetUint64(k)
			row := rowViews{round: k, stake: &view{what: fmt.Sprintf("round %d's stake of %s", k, n.Hex()), to: e.cfg.ledger,
				method: "stakeAt", args: []any{n, kn}, keep: always}}
			if l := lineOf(k); l != nil {
				st, ok := l.Stake[n]
				if !ok {
					st = new(big.Int)
				}
				row.stake.out = []any{st}
			} else {
				vs = append(vs, row.stake)
			}
			delay(k)
			if _, ok := t.Claims[n][k]; ok {
				row.part = partView(c.Claims, n, k)
				vs = append(vs, row.part)
			}
			w.rows = append(w.rows, row)
		}
		eths = append(eths, rpc.BatchElem{Method: "eth_getBalance", Args: []any{n, blk}, Result: &w.eth})
		nv[n] = w
	}
	var op *operatorViews
	if e.cfg.operator != nil && e.cfg.node != nil {
		op = newOperatorViews(c.Registry, e.cfg.ledger, *e.cfg.node, *e.cfg.operator, now)
		vs = append(vs, op.uri, op.next)
		eths = append(eths, rpc.BatchElem{Method: "eth_getBalance", Args: []any{*e.cfg.operator, blk}, Result: &op.eth})
	}
	deposits := map[common.Address]*view{}
	for _, p := range t.Payers {
		deposits[p] = &view{what: "the deposit of " + p.Hex(), to: c.Broker, method: "earmarkOf", args: []any{p, common.Address{}}}
		vs = append(vs, deposits[p])
	}
	e.call(ctx, blk, vs...)
	e.src.Send(ctx, "the nodes' ETH", eths)
	for i, n := range nodes {
		nv[n].ethReq = &eths[i]
	}
	if op != nil {
		op.ethErr = eths[len(nodes)].Error
	}
	start, started := t.Starts[now]
	var startTime *uint64
	if started {
		if b, err := e.blockFacts(ctx, start); err == nil {
			startTime = &b.time
			if h, ok := clockHeight(e.chainID, start, b.l1); ok {
				net.RoundClockStart = &h
			} else {
				r.add(fmt.Sprintf("the round clock's block at block %d, where round %d started", start, now),
					errors.New("the provider gave no l1BlockNumber"))
			}
		} else {
			r.add(fmt.Sprintf("the time of block %d, where round %d started", start, now), err)
		}
		net.RoundStartBlock, net.RoundStartTime = &start, startTime
	} else {
		r.add("the round's start", fmt.Errorf("no RoundStarted event for round %d from block %d", now, e.cfg.first))
	}

	// What needs the score source, the validator set and the payouts.
	sourceAddr := asAddress(r.first(source))
	vs = nil
	var members *view
	if setAddress != nil {
		members = &view{what: "the validator set", to: *setAddress, method: "membersAt", args: []any{rn}}
		vs = append(vs, members)
	}
	for _, n := range nodes {
		w := nv[n]
		if sourceAddr != nil {
			w.score = &view{what: "the score of " + n.Hex(), to: *sourceAddr, method: "scoreOf", args: []any{n}}
			vs = append(vs, w.score)
		}
		if w.payout.err == nil {
			w.usdc = &view{what: "test USDC at the payout address of " + n.Hex(), to: e.cfg.usdc, method: "balanceOf",
				args: []any{w.payout.out[0].(common.Address)}}
			vs = append(vs, w.usdc)
		}
	}
	for _, n := range nodes {
		for i := range nv[n].rows {
			row := &nv[n].rows[i]
			if _, ok := t.Claims[n][row.round]; ok {
				continue
			}
			expired := false
			if d := delays[row.round]; d.err == nil && len(d.out[0].([]*big.Int)) > 0 {
				from := row.round + d.out[0].([]*big.Int)[0].Uint64()
				if now < from {
					continue // waiting: no claim of it can have executed
				}
				expired = now > from+claimWindow // no claim of it can execute any more
			}
			row.ent = &view{what: fmt.Sprintf("round %d's entitlement of %s", row.round, n.Hex()), to: c.Claims,
				method: "entitlementOf", args: []any{n, new(big.Int).SetUint64(row.round)},
				keep: func(out []any) bool { return out[0].(bool) || expired }}
			vs = append(vs, row.ent)
		}
	}
	e.call(ctx, blk, vs...)

	// A round Claims says is claimed, with no Claimed event in the index:
	// its part, which the first read did not ask for.
	vs = nil
	for _, n := range nodes {
		for i := range nv[n].rows {
			row := &nv[n].rows[i]
			if row.ent != nil && row.ent.err == nil && row.ent.out[0].(bool) {
				row.part = partView(c.Claims, n, row.round)
				vs = append(vs, row.part)
			}
		}
	}
	if len(vs) > 0 {
		e.call(ctx, blk, vs...)
	}

	// The snapshot's block is still the chain's: nothing read is from a
	// branch the chain left.
	if hs, err := e.hashOf(ctx, through); err != nil {
		return nil, err
	} else if hs != hash {
		return nil, errLeft
	}

	// The network.
	net.Executor = asAddress(r.first(executor))
	net.Traders = []PoolTrader{}
	for _, a := range t.Traders {
		if !slices.Contains(e.ix.Watched(), a) {
			x := t.TraderOf[a]
			net.Traders = append(net.Traders, PoolTrader{Named: Named{Address: a},
				Swaps: append([]uint64{}, x.Swaps...), Adds: append([]uint64{}, x.Adds...)})
		}
	}
	net.TotalStake = r.int(totalStake)
	var validators *[]common.Address
	if members != nil {
		if members.err == nil {
			m := members.out[0].([]common.Address)
			validators = &m
			named := make([]Named, len(m))
			for i, a := range m {
				named[i] = Named{Address: a}
			}
			net.Validators = &named
		} else {
			r.add(members.what, members.err)
		}
	}
	// A buy whose round's executor was not read may or may not count:
	// its round is unread, and every figure it would be in is null.
	var buys []Buy
	unread := map[uint64]bool{}
	for _, b := range t.Buys {
		if unread[b.Round] {
			continue
		}
		named := asAddress(r.first(inForce[b.Round]))
		if named == nil {
			unread[b.Round] = true
			continue
		}
		if *named != b.Executor {
			continue // not the executor in force for its round
		}
		buys = append(buys, Buy{Round: b.Round, Block: b.Block, Tx: b.Tx, Executor: b.Executor,
			USDCIn: newInt(b.USDCIn), LPTBought: newInt(b.LPTBought), Burned: newInt(b.Burned)})
	}
	if buys == nil {
		buys = []Buy{}
	}
	fees := []RoundFlow{}
	for k := range t.Fees {
		fees = append(fees, RoundFlow{Round: k, Flow: sumFlows(t.Fees[k])})
	}
	slices.SortFunc(fees, func(a, b RoundFlow) int { return int(a.Round) - int(b.Round) })
	s.fees, s.buys, s.unread = fees, buys, unread
	s.rounds = factsOf(t, buys, unread)
	s.registered, s.linesGen = maps.Clone(t.Registered), e.ix.LinesGeneration()
	net.ComputedCheck = e.computedCheck(now, s.rounds)
	net.MFS = e.mfs(now, s.rounds, s.linesGen)
	s.checks = map[uint64]checkMemo{}
	for k, m := range e.checks {
		if k < now {
			s.checks[k] = m
		}
	}
	s.burnedIn = map[uint64]*big.Int{}
	burn := func(k uint64, v *big.Int) {
		if s.burnedIn[k] == nil {
			s.burnedIn[k] = new(big.Int)
		}
		s.burnedIn[k].Add(s.burnedIn[k], v)
	}
	for _, b := range buys {
		burn(b.Round, b.Burned.big())
	}
	for _, u := range t.Unpaid {
		burn(u.RanIn, u.Amount)
	}
	net.TotalFees = feesOf(t, now, nil)
	economy(net, t, buys, unread, now, r.first(burnNow), burnLast, r)
	var latestBuys *[]Buy
	if len(unread) == 0 {
		latest := make([]Buy, 0, keepBuys)
		for i := len(buys) - 1; i >= 0 && len(latest) < keepBuys; i-- {
			latest = append(latest, buys[i])
		}
		latestBuys = &latest
	}
	testnet := Testnet{Round: &now, RoundStartBlock: net.RoundStartBlock, RoundStartTime: startTime,
		TotalFees: net.TotalFees, Validators: validators, Executor: net.Executor, Buys: latestBuys}

	// The nodes.
	for _, n := range nodes {
		w := nv[n]
		_, registered := t.Registered[n]
		node := Node{Address: n, Registered: &registered, Operator: r.address(w.operator), Payout: r.address(w.payout),
			Bond: r.int(w.bond), Stake: r.int(w.stake), Cut: r.int(w.cut), LowGasWei: newInt(lowGasFor(e.chainID))}
		if w.score != nil {
			node.ScoreNow = r.int(w.score)
		}
		if w.usdc != nil {
			node.PayoutUSDC = r.int(w.usdc)
		}
		if w.ethReq.Error == nil {
			node.ETH = newInt(w.eth.ToInt())
			low := w.eth.ToInt().Cmp(lowGasFor(e.chainID)) < 0
			node.LowGas = &low
		} else {
			r.add("the ETH of "+n.Hex(), w.ethReq.Error)
		}
		for _, row := range w.rows {
			out := Round{Round: row.round, Fees: feesOf(t, row.round, &n), Stake: r.int(row.stake)}
			claim, claimed := t.Claims[n][row.round]
			known := true
			switch {
			case claimed:
				out.ClaimScore, out.Paid, out.Pot = newInt(claim.Score), newInt(claim.Paid), newInt(claim.Pot)
			case row.ent == nil:
				out.Paid, out.Pot = newInt(new(big.Int)), newInt(new(big.Int))
			case row.ent.err != nil:
				known = false
				r.add(row.ent.what, row.ent.err)
			case row.ent.out[0].(bool):
				// Claims says claimed, and the index has no Claimed event
				// for it: what it paid is the view's, its score is unknown.
				claimed = true
				out.Paid, out.Pot = newInt(row.ent.out[1].(*big.Int)), newInt(row.ent.out[2].(*big.Int))
				r.add(fmt.Sprintf("round %d's claim score of %s", row.round, n.Hex()),
					fmt.Errorf("no Claimed event for the node from block %d", e.cfg.first))
			default:
				out.Paid, out.Pot = newInt(new(big.Int)), newInt(new(big.Int))
			}
			if known {
				out.Claimed = &claimed
			}
			if claimed {
				if row.part.err == nil {
					withdrawn := row.part.out[1].(bool)
					out.Part, out.PartWithdrawn = newInt(row.part.out[0].(*big.Int)), &withdrawn
				} else {
					r.add(row.part.what, row.part.err)
				}
			}
			if d := r.first(delays[row.round]); d != nil {
				state, from, until := rewardState(row.round, now, d.Uint64(), claimed)
				out.ClaimableFrom, out.ClaimableUntil = &from, &until
				if known {
					out.State = &state
				}
			}
			node.Rounds = append(node.Rounds, out)
		}
		holders := []Holder{}
		for _, h := range w.holders {
			holders = append(holders, Holder{Named: Named{Address: h.holder}, Bond: r.int(h.bond)})
		}
		doc := &NodeDoc{Node: node, Testnet: testnet, Holders: &holders}
		byPayer, byRound, claims := []NamedFlow{}, []RoundFlow{}, []ClaimRow{}
		for _, p := range t.Payers {
			if f, ok := t.PayerOf[p].ByNode[n]; ok {
				byPayer = append(byPayer, NamedFlow{Named: Named{Address: p}, Flow: flow(f)})
			}
		}
		for k, m := range t.Fees {
			if f, ok := m[n]; ok {
				byRound = append(byRound, RoundFlow{Round: k, Flow: flow(f)})
			}
		}
		slices.SortFunc(byRound, func(a, b RoundFlow) int { return int(a.Round) - int(b.Round) })
		paid := new(big.Int)
		for _, cl := range t.Claims[n] {
			claims = append(claims, ClaimRow{Round: cl.Round, Score: newInt(cl.Score), Paid: newInt(cl.Paid), Cut: newInt(cl.Cut),
				Pot: newInt(cl.Pot), Block: cl.Block, Tx: cl.Tx})
			paid.Add(paid, cl.Paid)
		}
		slices.SortFunc(claims, func(a, b ClaimRow) int { return int(a.Round) - int(b.Round) })
		doc.FeesByPayer, doc.FeesByRound, doc.Claims = &byPayer, &byRound, &claims
		doc.Fees = nodeFees(t, n, now)
		doc.LatestClaim = latestClaim(t, n)
		s.nodes[n] = doc
		if !registered {
			continue
		}
		reg := t.Registered[n]
		var all Flow
		if f, ok := t.NodeFees[n]; ok {
			all = flow(f)
		} else {
			all = flow(nil)
		}
		row := NodeRow{Named: Named{Address: n}, RegisteredRound: &reg, Stake: node.Stake, Cut: node.Cut,
			ScoreNow: node.ScoreNow, FeesThisRound: feesOf(t, now, &n), Flow: all, Claims: len(claims), LPTPaid: newInt(paid),
			FeeShareKept: doc.Fees.Kept, LatestClaim: doc.LatestClaim}
		if validators != nil {
			seated := slices.Contains(*validators, n)
			row.Seated = &seated
		}
		if node.Stake != nil && net.TotalStake != nil {
			row.StakeShare = newInt(ppmOf(node.Stake.big(), net.TotalStake.big()))
		}
		s.orchestrators = append(s.orchestrators, row)
	}
	if s.orchestrators == nil {
		s.orchestrators = []NodeRow{}
	}

	// The paid-later grid, each round's delay as the nodes' rows took it,
	// and each node's own row of it.
	delayOf := func(k uint64) *big.Int {
		v, ok := delays[k]
		if !ok || v.err != nil || len(v.out[0].([]*big.Int)) == 0 {
			return nil
		}
		return v.out[0].([]*big.Int)[0]
	}
	grid, rows := paidLater(now, delayOf, s.orchestrators, s.nodes, t.Claims)
	s.grid = grid
	if grid != nil {
		for n, doc := range s.nodes {
			row, ok := rows[n]
			if !ok { // a node with a page and no registration
				row = gridRow(n, doc.Node.Stake, grid.Columns, doc, t.Claims[n])
			}
			doc.PaidLater = &row
		}
	}
	s.appsGrid = appsGrid(t, now)

	// The payers.
	for _, p := range t.Payers {
		pt := t.PayerOf[p]
		row := AppRow{Named: Named{Address: p}, Funded: newInt(pt.Funded), Released: newInt(pt.Released), Flow: flow(pt.Fees)}
		if v := deposits[p]; v.err == nil {
			row.Deposit, row.DepositPending = newInt(v.out[0].(*big.Int)), newInt(v.out[1].(*big.Int))
		} else {
			r.add(v.what, v.err)
		}
		doc := &AppDoc{AppRow: row, FeesByRound: []RoundFlow{}, ByNode: []NamedFlow{}}
		for k, f := range pt.ByRound {
			doc.FeesByRound = append(doc.FeesByRound, RoundFlow{Round: k, Flow: flow(f)})
		}
		slices.SortFunc(doc.FeesByRound, func(a, b RoundFlow) int { return int(a.Round) - int(b.Round) })
		for _, n := range t.Nodes {
			if f, ok := pt.ByNode[n]; ok {
				doc.ByNode = append(doc.ByNode, NamedFlow{Named: Named{Address: n}, Flow: flow(f)})
			}
		}
		s.apps = append(s.apps, row)
		s.payers[p] = doc
	}
	if s.apps == nil {
		s.apps = []AppRow{}
	}
	if op != nil {
		s.operator = op.status(s, r)
	}
	s.unavailable = r.list
	return s, nil
}

// chartRounds is how many ended rounds the Network page charts.
const chartRounds = 48

// economy sets the Network page's headline, fee flow and chart from the
// index's events, the counted buys, and the views read: LPT's supply and
// the network share held, set already, and the burn shares. Every stage
// is a sum of events; none is worked out from a rule. A figure a buy of
// an unread round would be in is null: never a sum that may miss it.
func economy(net *NetworkDoc, t *index.Totals, buys []Buy, unread map[uint64]bool, now uint64, burnNow *big.Int, burnLast *view, r *reasons) {
	all := flowIn(t, buys, nil)
	if len(unread) > 0 {
		all.Spent, all.Bought, all.Burned = nil, nil, nil
	}
	all.BurnPPM = newInt(burnNow)
	net.FeeFlow.AllTime = &AllTimeFlow{FeeFlow: all, Held: net.NetworkHeld}
	h := &net.Headline
	h.Fees, h.Supply = all.Fees, net.LPTSupply
	if now > 1 {
		last := now - 1
		f := flowIn(t, buys, &last)
		if unread[last] {
			f.Spent, f.Bought, f.Burned = nil, nil, nil
		}
		f.BurnPPM = newInt(r.first(burnLast))
		net.FeeFlow.LastRound = &RoundFeeFlow{Round: last, FeeFlow: f}
		h.FeesLastRound = f.Fees
	}

	// Minted and burned, in all, and by the round each ran in for the
	// charted rounds, the last chartRounds ended.
	minted, burned := new(big.Int), new(big.Int)
	type ran struct{ nodes, validators, treasury, burned big.Int }
	var chart []ran
	var from, to uint64
	if now > 1 {
		to = now - 1
		from = firstOf(to, chartRounds)
		chart = make([]ran, to-from+1)
	}
	var none ran // where a round outside the chart is summed, and dropped
	in := func(k uint64) *ran {
		if k < from || k > to || chart == nil {
			return &none
		}
		return &chart[k-from]
	}
	for _, claims := range t.Claims {
		for _, c := range claims {
			minted.Add(minted, c.Paid)
			x := in(c.RanIn)
			x.nodes.Add(&x.nodes, c.Paid)
		}
	}
	for _, sh := range t.Shares {
		minted.Add(minted, sh.Validators)
		minted.Add(minted, sh.Treasury)
		x := in(sh.RanIn)
		x.validators.Add(&x.validators, sh.Validators)
		x.treasury.Add(&x.treasury, sh.Treasury)
	}
	for _, b := range buys {
		burned.Add(burned, b.Burned.big())
		x := in(b.Round)
		x.burned.Add(&x.burned, b.Burned.big())
	}
	for _, u := range t.Unpaid {
		burned.Add(burned, u.Amount)
		x := in(u.RanIn)
		x.burned.Add(&x.burned, u.Amount)
	}
	h.Minted = newInt(minted)
	if len(unread) == 0 {
		h.Burned, h.Net = newInt(burned), newInt(new(big.Int).Sub(minted, burned))
	}

	net.Minted.Minted = []MintedRound{}
	if chart != nil {
		net.Minted.From, net.Minted.To = &from, &to
		for i := range chart {
			k, x := from+uint64(i), &chart[i]
			m := MintedRound{Round: k, Nodes: newInt(&x.nodes), Validators: newInt(&x.validators),
				Treasury: newInt(&x.treasury), Burned: newInt(&x.burned)}
			if unread[k] {
				m.Burned = nil
			}
			net.Minted.Minted = append(net.Minted.Minted, m)
		}
	}
}

// flowIn is the fee flow of one round, by the round each event carries,
// or with round nil of every round.
func flowIn(t *index.Totals, buys []Buy, round *uint64) FeeFlow {
	at := func(k uint64) bool { return round == nil || k == *round }
	sum := func() *big.Int { return new(big.Int) }
	fees, node, network := sum(), sum(), sum()
	for k, m := range t.Fees {
		if at(k) {
			for _, f := range m {
				fees.Add(fees, f.Gross)
				node.Add(node, f.Node)
				network.Add(network, f.Network)
			}
		}
	}
	spent, bought, burned := sum(), sum(), sum()
	for _, b := range buys {
		if at(b.Round) {
			spent.Add(spent, b.USDCIn.big())
			bought.Add(bought, b.LPTBought.big())
			burned.Add(burned, b.Burned.big())
		}
	}
	notBurned, treasury, validators, nodes := sum(), sum(), sum(), sum()
	for k, c := range t.Credits {
		if at(k) {
			notBurned.Add(notBurned, c.Amount)
			treasury.Add(treasury, c.Treasury)
			validators.Add(validators, c.Validators)
			nodes.Add(nodes, c.Nodes)
		}
	}
	paid := sum()
	for _, m := range t.BoughtClaims {
		for k, c := range m {
			if at(k) {
				paid.Add(paid, c.Paid)
			}
		}
	}
	unpaid := sum()
	for k, u := range t.Unpaid {
		if at(k) {
			unpaid.Add(unpaid, u.Amount)
		}
	}
	return FeeFlow{Fees: newInt(fees), Node: newInt(node), Network: newInt(network), Spent: newInt(spent),
		Bought: newInt(bought), Burned: newInt(burned), NotBurned: newInt(notBurned), ToTreasury: newInt(treasury),
		ToValidators: newInt(validators), ToNodes: newInt(nodes), NodesPaid: newInt(paid), NodesBurned: newInt(unpaid)}
}

// nodeFees is the holders' share of node's USDC half in round now, from
// the index: each pot by round and each holder and payout address by
// address.
func nodeFees(t *index.Totals, node common.Address, now uint64) *NodeFees {
	kept, next, from := t.ShareAt(node, now)
	f := &NodeFees{Kept: newInt(kept), Pots: []FeePot{}, Holders: []NamedAmount{}, Released: []NamedAmount{}}
	if next != nil {
		f.Next, f.NextFrom = newInt(next), &from
	}
	for r, pot := range t.FeePots[node] {
		f.Pots = append(f.Pots, FeePot{Round: r, Pot: newInt(pot)})
	}
	slices.SortFunc(f.Pots, func(a, b FeePot) int { return int(a.Round) - int(b.Round) })
	byAddress := func(m map[common.Address]*big.Int) []NamedAmount {
		out := []NamedAmount{}
		for a, v := range m {
			out = append(out, NamedAmount{Named: Named{Address: a}, Amount: newInt(v)})
		}
		slices.SortFunc(out, func(a, b NamedAmount) int { return a.Address.Cmp(b.Address) })
		return out
	}
	f.Holders, f.Released = byAddress(t.FeesOut[node]), byAddress(t.Released[node])
	return f
}

// flow is the index's sums as figures; none is zero.
func flow(f *index.Flow) Flow {
	if f == nil {
		return Flow{newInt(new(big.Int)), newInt(new(big.Int)), newInt(new(big.Int))}
	}
	return Flow{newInt(f.Gross), newInt(f.Node), newInt(f.Network)}
}

func sumFlows(m map[common.Address]*index.Flow) Flow {
	sum := &index.Flow{Gross: new(big.Int), Node: new(big.Int), Network: new(big.Int)}
	for _, f := range m {
		sum.Gross.Add(sum.Gross, f.Gross)
		sum.Node.Add(sum.Node, f.Node)
		sum.Network.Add(sum.Network, f.Network)
	}
	return flow(sum)
}

// feesOf is a round's fees, the sum of FeeSettled.gross: a node's, or with
// node nil every node's.
func feesOf(t *index.Totals, round uint64, node *common.Address) *Int {
	sum := new(big.Int)
	for n, f := range t.Fees[round] {
		if node == nil || n == *node {
			sum.Add(sum, f.Gross)
		}
	}
	return newInt(sum)
}

// blockFact is what is kept of a block's header: its time and, on
// Arbitrum, its L1 block number.
type blockFact struct {
	time uint64
	l1   *hexutil.Uint64
}

// blockFacts is a block's time and L1 block number, read once.
func (e *explorer) blockFacts(ctx context.Context, n uint64) (blockFact, error) {
	if b, ok := e.times[n]; ok {
		return b, nil
	}
	var h struct {
		Time hexutil.Uint64  `json:"timestamp"`
		L1   *hexutil.Uint64 `json:"l1BlockNumber"`
	}
	req := []rpc.BatchElem{{Method: "eth_getBlockByNumber", Args: []any{hexutil.EncodeUint64(n), false}, Result: &h}}
	e.src.Send(ctx, "a block's time", req)
	if req[0].Error != nil {
		return blockFact{}, req[0].Error
	}
	b := blockFact{time: uint64(h.Time), l1: h.L1}
	e.times[n] = b
	return b, nil
}

// hashOf is the hash the chain has at block n.
func (e *explorer) hashOf(ctx context.Context, n uint64) (common.Hash, error) {
	var h struct {
		Hash common.Hash `json:"hash"`
	}
	req := []rpc.BatchElem{{Method: "eth_getBlockByNumber", Args: []any{hexutil.EncodeUint64(n), false}, Result: &h}}
	e.src.Send(ctx, "the snapshot's block", req)
	if req[0].Error != nil {
		return common.Hash{}, fmt.Errorf("block %d: %w", n, req[0].Error)
	}
	return h.Hash, nil
}

// partView is node's own part of its round's pot, kept once withdrawn.
func partView(claims, node common.Address, round uint64) *view {
	return &view{what: fmt.Sprintf("round %d's part of %s", round, node.Hex()), to: claims, method: "partOf",
		args: []any{node, node, new(big.Int).SetUint64(round)}, keep: func(out []any) bool { return out[1].(bool) }}
}
