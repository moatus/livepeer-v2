package index

import (
	"math/big"
	"slices"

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
// released (each Released's amount) and its fees: in all, by node, by
// round, and by round and node.
type Payer struct {
	Funded, Released *big.Int
	Fees             *Flow
	ByNode           map[common.Address]*Flow
	ByRound          map[uint64]*Flow
	ByRoundNode      map[uint64]map[common.Address]*Flow
}

// Claim is one Claimed event: the round claimed, the score it applied,
// what it minted, the cut and the pot, and the round it ran in.
type Claim struct {
	Round                 uint64
	Score, Paid, Cut, Pot *big.Int
	Block                 uint64
	Tx                    common.Hash
	RanIn                 uint64
}

// Shares is a round's RoundSharesMinted: what was minted for its
// validators and its treasury (R-10), and the round the mint ran in.
type Shares struct {
	Validators, Treasury *big.Int
	RanIn                uint64
}

// Credit is the sum of a round's BoughtCredited events: what the executor
// handed to Claims of what it bought and did not burn, and its split
// (R-28 rule 2), by the round the hand-over ran in.
type Credit struct {
	Amount, Treasury, Validators, Nodes *big.Int
}

// BoughtClaim is one BoughtClaimed event: the bought part a node's claim
// of a round paid, its cut, and the round the claim ran in.
type BoughtClaim struct {
	Paid, Cut *big.Int
	RanIn     uint64
}

// Burn is one UnpaidBurned event: what a round's closing burn burned of
// what nodes did not earn of it (R-28 rule 4), and the round it ran in.
type Burn struct {
	Amount *big.Int
	RanIn  uint64
}

// Buy is one Bought event of an address the index watches; it counts only
// if its emitter is the executor in force for its round, which the reader
// checks against Parameters.
type Buy struct {
	Executor                  common.Address
	Round, Block              uint64 // Round is the event's, the round the buy ran in
	Tx                        common.Hash
	USDCIn, LPTBought, Burned *big.Int
}

// Settlement is one FeeSettled event: the ticket it paid, who paid which
// node, the round and the three amounts, and where it is on the chain.
type Settlement struct {
	Ticket       common.Hash
	Payer, Node  common.Address
	Round, Block uint64
	Tx           common.Hash
	Flow         Flow
}

// Trader is an account's trades at the deployment's pool: its swaps, each
// the account a Swap sent its output to, and the depth it added, each Mint
// the account sent, with the round each ran in.
type Trader struct {
	Swaps, Adds []uint64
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
	// Settlements is every FeeSettled in chain order. It is only appended
	// to, so a reader may keep the slice it took.
	Settlements []Settlement
	Claims      map[common.Address]map[uint64]Claim
	Starts      map[uint64]uint64 // the block each round started in
	Buys        []Buy
	// Claims' share mints by the round they are for, what was bought and
	// handed over by the round of the hand-over, each node's bought part
	// by the round claimed, and each closing burn by the round it closes.
	Shares       map[uint64]Shares
	Credits      map[uint64]*Credit
	BoughtClaims map[common.Address]map[uint64]BoughtClaim
	Unpaid       map[uint64]Burn
	// Now is the round of the last RoundStarted folded: the round an event
	// folded next ran in (R-18: a round lasts until the next is started).
	Now uint64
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
	// Holders is each node's holders, in the order the StakeLedger's
	// events first pair them: a Bonded, Unbonded or Rebonded names its
	// node, and a TransferStarted or TransferUnbonded both its nodes. A
	// pair stays once found, whatever its bond is now.
	Holders map[common.Address][]common.Address
	// Traders is each account that traded at the deployment's pool, in
	// the order it first did; TraderOf its trades.
	Traders  []common.Address
	TraderOf map[common.Address]*Trader
}

// trader is a's trades at the pool, a listed once.
func (t *Totals) trader(a common.Address) *Trader {
	x, ok := t.TraderOf[a]
	if !ok {
		x = &Trader{}
		t.TraderOf[a] = x
		t.Traders = append(t.Traders, a)
	}
	return x
}

// pair adds holder to node's holders, once.
func (t *Totals) pair(holder, node common.Address) {
	if !slices.Contains(t.Holders[node], holder) {
		t.Holders[node] = append(t.Holders[node], holder)
	}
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
		Shares: map[uint64]Shares{}, Credits: map[uint64]*Credit{}, BoughtClaims: map[common.Address]map[uint64]BoughtClaim{},
		Unpaid:    map[uint64]Burn{},
		FeeShares: map[common.Address]*FeeShare{}, FeePots: map[common.Address]map[uint64]*big.Int{},
		FeesOut: map[common.Address]map[common.Address]*big.Int{}, Released: map[common.Address]map[common.Address]*big.Int{},
		Holders: map[common.Address][]common.Address{}, TraderOf: map[common.Address]*Trader{}}
}

func (t *Totals) payer(a common.Address) *Payer {
	p, ok := t.PayerOf[a]
	if !ok {
		p = &Payer{Funded: new(big.Int), Released: new(big.Int), Fees: newFlow(),
			ByNode: map[common.Address]*Flow{}, ByRound: map[uint64]*Flow{}, ByRoundNode: map[uint64]map[common.Address]*Flow{}}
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
		if p.ByRoundNode[round] == nil {
			p.ByRoundNode[round] = map[common.Address]*Flow{}
		}
		flowOf(p.ByRoundNode[round], node).add(e)
		if t.Fees[round] == nil {
			t.Fees[round] = map[common.Address]*Flow{}
		}
		flowOf(t.Fees[round], node).add(e)
		flowOf(t.NodeFees, node).add(e)
		t.Settlements = append(t.Settlements, Settlement{Ticket: e.Fields["ticketHash"].(common.Hash), Payer: e.Addr("payer"),
			Node: node, Round: round, Block: e.Block, Tx: e.Tx,
			Flow: Flow{Gross: e.Int("gross"), Node: e.Int("nodeAmount"), Network: e.Int("networkAmount")}})
	case "Claimed":
		node := e.Addr("node")
		if t.Claims[node] == nil {
			t.Claims[node] = map[uint64]Claim{}
		}
		r := e.Int("round").Uint64()
		t.Claims[node][r] = Claim{Round: r, Score: e.Int("score"), Paid: e.Int("paid"), Cut: e.Int("cut"), Pot: e.Int("pot"),
			Block: e.Block, Tx: e.Tx, RanIn: t.Now}
	case "RoundSharesMinted":
		t.Shares[e.Int("round").Uint64()] = Shares{Validators: e.Int("validators"), Treasury: e.Int("treasury"), RanIn: t.Now}
	case "BoughtCredited":
		r := e.Int("round").Uint64()
		c, ok := t.Credits[r]
		if !ok {
			c = &Credit{new(big.Int), new(big.Int), new(big.Int), new(big.Int)}
			t.Credits[r] = c
		}
		c.Amount.Add(c.Amount, e.Int("amount"))
		c.Treasury.Add(c.Treasury, e.Int("treasury"))
		c.Validators.Add(c.Validators, e.Int("validators"))
		c.Nodes.Add(c.Nodes, e.Int("nodes"))
	case "BoughtClaimed":
		node := e.Addr("node")
		if t.BoughtClaims[node] == nil {
			t.BoughtClaims[node] = map[uint64]BoughtClaim{}
		}
		t.BoughtClaims[node][e.Int("round").Uint64()] = BoughtClaim{Paid: e.Int("paid"), Cut: e.Int("cut"), RanIn: t.Now}
	case "UnpaidBurned":
		t.Unpaid[e.Int("round").Uint64()] = Burn{Amount: e.Int("amount"), RanIn: t.Now}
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
	case "Bonded", "Unbonded", "Rebonded":
		t.pair(e.Addr("holder"), e.Addr("node"))
	case "TransferStarted", "TransferUnbonded":
		t.pair(e.Addr("holder"), e.Addr("from"))
		t.pair(e.Addr("holder"), e.Addr("to"))
	case "RoundStarted":
		r := e.Int("round").Uint64()
		t.Starts[r] = e.Block
		t.Now = max(t.Now, r)
	case "Announced":
		if e.Int("group").Cmp(big.NewInt(GroupExecutor)) == 0 {
			for _, v := range e.Fields["values"].([]*big.Int) {
				t.Executors[common.BigToAddress(v)] = true
			}
		}
	case "Swap":
		x := t.trader(e.Addr("to"))
		x.Swaps = append(x.Swaps, t.Now)
	case "Mint":
		x := t.trader(e.Addr("sender"))
		x.Adds = append(x.Adds, t.Now)
	case "Bought":
		t.Buys = append(t.Buys, Buy{Executor: e.Address, Round: e.Int("round").Uint64(), Block: e.Block, Tx: e.Tx,
			USDCIn: e.Int("usdcIn"), LPTBought: e.Int("lptBought"), Burned: e.Int("burned")})
	}
}
