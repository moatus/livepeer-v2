package index

import (
	"math/big"

	"github.com/ethereum/go-ethereum/common"
)

// Flow is what settled tickets moved: the gross the tickets paid (which can
// be below their face), and the node and network amounts as each
// FeeSettled recorded them.
type Flow struct {
	Gross, Node, Network *big.Int
}

func newFlow() *Flow { return &Flow{new(big.Int), new(big.Int), new(big.Int)} }

func (f *Flow) add(e *Event) {
	f.Gross.Add(f.Gross, e.Int("gross"))
	f.Node.Add(f.Node, e.Int("nodeAmount"))
	f.Network.Add(f.Network, e.Int("networkAmount"))
}

// Payer is one payer's sums: funded (each Funded's deposit and earmark),
// released (each Released's amount) and its fees.
type Payer struct {
	Funded, Released *big.Int
	Fees             *Flow
	ByNode           map[common.Address]*Flow
	ByRound          map[uint64]*Flow
}

// Claim is one Claimed event: the round claimed, the score it applied,
// what it minted, the cut and the pot.
type Claim struct {
	Round                 uint64
	Score, Paid, Cut, Pot *big.Int
	Block                 uint64
	Tx                    common.Hash
}

// Buy is one Bought event of an address the index watches; it counts only
// if its emitter is the executor in force for its round, which the reader
// checks against Parameters.
type Buy struct {
	Executor                  common.Address
	Round, Block              uint64
	Tx                        common.Hash
	USDCIn, LPTBought, Burned *big.Int
}

// FeeShare is a node's fee share as its FeeShareSet events give it (R-24):
// what it keeps of its USDC half, in millionths, as of the last share that
// counted before the pending one (nil: never set, 10^6), and the pending
// one, Next, which counts from round From. Each share counts from the round
// after it is set, so a later setting from a later round finds the pending
// one already counting.
type FeeShare struct {
	Kept, Next *big.Int
	From       uint64
}

// Totals is everything derived from the events: built by folding each
// event once, in chain order, so a start and a rollback build it by the
// same path.
type Totals struct {
	Nodes      []common.Address          // in the order they registered
	Registered map[common.Address]uint64 // the round each registered in
	Payers     []common.Address          // in the order they first appear
	PayerOf    map[common.Address]*Payer
	// Fees is each round's fees by node: the sums of FeeSettled's gross,
	// node and network amounts.
	Fees     map[uint64]map[common.Address]*Flow
	NodeFees map[common.Address]*Flow // every round's
	Claims   map[common.Address]map[uint64]Claim
	Starts   map[uint64]uint64 // the block each round started in
	Buys     []Buy
	// Executors is every value announced for the buyback executor's group;
	// the deployment's own executor is read apart (Index.Watched).
	Executors map[common.Address]bool
	// The holders' share of a node's USDC half (R-24): each node's
	// FeeShareSet events in chain order; its pot of each round, the sum of
	// FeeShared's toPot; what each holder withdrew from its pots, the sum
	// of FeesWithdrawn's amount; and what its stakeless pots paid each
	// payout address, the sum of FeePotsReleased's amount.
	FeeShares map[common.Address]*FeeShare
	FeePots   map[common.Address]map[uint64]*big.Int
	FeesOut   map[common.Address]map[common.Address]*big.Int
	Released  map[common.Address]map[common.Address]*big.Int
}

// ShareAt is what node keeps of its USDC half in round now, and the share
// counting from a later round with that round (nil and 0 when none is
// pending): the last FeeShareSet counting by now, or 10^6, the default.
// Round now is the index's newest, at or after every event folded.
func (t *Totals) ShareAt(node common.Address, now uint64) (kept, next *big.Int, from uint64) {
	kept = big.NewInt(1_000_000)
	s, ok := t.FeeShares[node]
	if !ok {
		return kept, nil, 0
	}
	if s.Kept != nil {
		kept = s.Kept
	}
	if s.From <= now {
		return s.Next, nil, 0
	}
	return kept, s.Next, s.From
}

func addTo[K comparable](m map[common.Address]map[K]*big.Int, a common.Address, k K, v *big.Int) {
	if m[a] == nil {
		m[a] = map[K]*big.Int{}
	}
	if m[a][k] == nil {
		m[a][k] = new(big.Int)
	}
	m[a][k].Add(m[a][k], v)
}

func newTotals() *Totals {
	return &Totals{Registered: map[common.Address]uint64{}, PayerOf: map[common.Address]*Payer{},
		Fees: map[uint64]map[common.Address]*Flow{}, NodeFees: map[common.Address]*Flow{},
		Claims: map[common.Address]map[uint64]Claim{}, Starts: map[uint64]uint64{}, Executors: map[common.Address]bool{},
		FeeShares: map[common.Address]*FeeShare{}, FeePots: map[common.Address]map[uint64]*big.Int{},
		FeesOut: map[common.Address]map[common.Address]*big.Int{}, Released: map[common.Address]map[common.Address]*big.Int{}}
}

func (t *Totals) payer(a common.Address) *Payer {
	p, ok := t.PayerOf[a]
	if !ok {
		p = &Payer{Funded: new(big.Int), Released: new(big.Int), Fees: newFlow(),
			ByNode: map[common.Address]*Flow{}, ByRound: map[uint64]*Flow{}}
		t.PayerOf[a] = p
		t.Payers = append(t.Payers, a)
	}
	return p
}

func flowOf[K comparable](m map[K]*Flow, k K) *Flow {
	f, ok := m[k]
	if !ok {
		f = newFlow()
		m[k] = f
	}
	return f
}

// fold adds one event.
func (t *Totals) fold(e *Event) {
	switch e.Name {
	case "NodeRegistered":
		n := e.Addr("node")
		if _, ok := t.Registered[n]; !ok {
			t.Registered[n] = e.Int("round").Uint64()
			t.Nodes = append(t.Nodes, n)
		}
	case "Funded":
		p := t.payer(e.Addr("payer"))
		p.Funded.Add(p.Funded, e.Int("deposit"))
		p.Funded.Add(p.Funded, e.Int("earmark"))
	case "Released":
		p := t.payer(e.Addr("payer"))
		p.Released.Add(p.Released, e.Int("amount"))
	case "FeeSettled":
		round, node := e.Int("round").Uint64(), e.Addr("node")
		p := t.payer(e.Addr("payer"))
		p.Fees.add(e)
		flowOf(p.ByNode, node).add(e)
		flowOf(p.ByRound, round).add(e)
		if t.Fees[round] == nil {
			t.Fees[round] = map[common.Address]*Flow{}
		}
		flowOf(t.Fees[round], node).add(e)
		flowOf(t.NodeFees, node).add(e)
	case "Claimed":
		node := e.Addr("node")
		if t.Claims[node] == nil {
			t.Claims[node] = map[uint64]Claim{}
		}
		r := e.Int("round").Uint64()
		t.Claims[node][r] = Claim{Round: r, Score: e.Int("score"), Paid: e.Int("paid"), Cut: e.Int("cut"), Pot: e.Int("pot"),
			Block: e.Block, Tx: e.Tx}
	case "FeeShareSet":
		n, from := e.Addr("node"), e.Int("fromRound").Uint64()
		s, ok := t.FeeShares[n]
		if !ok {
			s = &FeeShare{}
			t.FeeShares[n] = s
		} else if s.From < from {
			s.Kept = s.Next // set in an earlier round: counting by now
		}
		s.Next, s.From = e.Int("kept"), from
	case "FeeShared":
		addTo(t.FeePots, e.Addr("node"), e.Int("round").Uint64(), e.Int("toPot"))
	case "FeesWithdrawn":
		addTo(t.FeesOut, e.Addr("node"), e.Addr("holder"), e.Int("amount"))
	case "FeePotsReleased":
		addTo(t.Released, e.Addr("node"), e.Addr("payout"), e.Int("amount"))
	case "RoundStarted":
		t.Starts[e.Int("round").Uint64()] = e.Block
	case "Announced":
		if e.Int("group").Cmp(big.NewInt(GroupExecutor)) == 0 {
			for _, v := range e.Fields["values"].([]*big.Int) {
				t.Executors[common.BigToAddress(v)] = true
			}
		}
	case "Bought":
		t.Buys = append(t.Buys, Buy{Executor: e.Address, Round: e.Int("round").Uint64(), Block: e.Block, Tx: e.Tx,
			USDCIn: e.Int("usdcIn"), LPTBought: e.Int("lptBought"), Burned: e.Int("burned")})
	}
}
