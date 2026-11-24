package main

import (
	"context"
	"errors"
	"fmt"
	"math/big"
	"os"
	"strconv"
	"strings"

	"github.com/ethereum/go-ethereum/common"
	"github.com/ethereum/go-ethereum/rpc"

	"lp2core/programs/chain"
)

// errNotShared is a fee action against a Broker that does not share a
// node's USDC half with its holders: nothing was sent (exit 4).
var errNotShared = errors.New("the Broker does not share fees")

// sharesFees says whether the Broker at broker shares a node's USDC half
// with its holders (R-24): its stakeLedger() answers with an address, at
// block at (nil: the newest). The Broker's code before the fee share has
// no such function, and the call reverts; a Broker whose StakeLedger is not
// set forms no pot. A failure to reach the chain is an error.
func sharesFees(ctx context.Context, s *chain.Session, broker common.Address, at *big.Int) (bool, error) {
	out, err := s.CallAt(ctx, at, broker, "stakeLedger")
	if err != nil {
		var re rpc.Error
		if errors.As(err, &re) && strings.Contains(strings.ToLower(re.Error()), "revert") {
			return false, nil
		}
		return false, err
	}
	return out[0].(common.Address) != (common.Address{}), nil
}

// mustShareFees prints that nothing is sent, and returns errNotShared, when
// the Broker does not share fees.
func mustShareFees(ctx context.Context, s *chain.Session, broker common.Address) error {
	ok, err := sharesFees(ctx, s, broker, nil)
	if err != nil {
		return err
	}
	if !ok {
		fmt.Printf("not shared: the Broker at %s does not share fees with holders (its stakeLedger() does not answer); nothing sent\n", broker)
		return errNotShared
	}
	return nil
}

// feeFacts is what the chain says of node's fee pot of round n, for the
// holder.
type feeFacts struct {
	n         uint64
	pot       *big.Int // Broker feePotOf(n, node)
	released  bool
	stake     *big.Int // StakeLedger stakeAt(node, n)
	part      *big.Int // Broker feePartOf(holder, node, n)
	withdrawn bool
}

// feePlan is what is due of the fee pots in round now: the rounds whose
// part to withdraw, the stakeless rounds whose pot to release, and the
// first round that may still need either once the plan is done.
type feePlan struct {
	withdraw, release []uint64
	next              uint64
}

// chooseFees decides, for each round, in round now: a round not over may
// still grow its pot, and nothing of it can be taken yet; a round over
// with no pot is settled; with no stake at its start its pot is released
// to the payout once, and no holder has a part of it; otherwise the
// holder's part is withdrawn once, when above zero (R-24). The rounds in
// withdraw and release count as done for next.
func chooseFees(now uint64, rounds []feeFacts) feePlan {
	p := feePlan{next: now}
	for _, r := range rounds {
		switch {
		case r.n == 0:
			continue
		case r.n >= now:
			p.next = min(p.next, r.n)
		case r.pot.Sign() == 0:
		case r.stake.Sign() == 0:
			if !r.released {
				p.release = append(p.release, r.n)
			}
		case r.part.Sign() > 0 && !r.withdrawn:
			p.withdraw = append(p.withdraw, r.n)
		}
	}
	return p
}

// readFees reads the fee pots of rounds from to now, for node and holder,
// each at the newest block; a round's stake only where its pot is not
// empty.
func readFees(ctx context.Context, s *chain.Session, broker, ledger, node, holder common.Address, from, now uint64) ([]feeFacts, error) {
	var out []feeFacts
	for n := from; n <= now; n++ {
		f := feeFacts{n: n, stake: new(big.Int), part: new(big.Int)}
		round := new(big.Int).SetUint64(n)
		pot, err := s.Call(ctx, broker, "feePotOf", round, node)
		if err != nil {
			return nil, err
		}
		f.pot, f.released = pot[0].(*big.Int), pot[1].(bool)
		if f.pot.Sign() > 0 {
			if f.stake, err = s.Uint(ctx, ledger, "stakeAt", node, round); err != nil {
				return nil, err
			}
		}
		if f.pot.Sign() > 0 && f.stake.Sign() > 0 {
			part, err := s.Call(ctx, broker, "feePartOf", holder, node, round)
			if err != nil {
				return nil, err
			}
			f.part, f.withdrawn = part[0].(*big.Int), part[1].(bool)
		}
		out = append(out, f)
	}
	return out, nil
}

// dueFees withdraws the holder's fee parts and releases the stakeless pots
// that are due, as the session's key, reading the rounds from the one in
// cursorFile, or from round 1, since a fee part never expires (R-24), and
// writes there the first round that may still need either. With a Broker
// that does not share fees, it sends nothing and writes nothing.
func dueFees(ctx context.Context, s *chain.Session, a map[string]common.Address, node common.Address, now uint64, cursorFile string) error {
	broker := a["broker"]
	ok, err := sharesFees(ctx, s, broker, nil)
	if err != nil {
		return err
	}
	if !ok {
		fmt.Printf("fees: the Broker at %s does not share fees with holders; nothing to withdraw or release\n", broker)
		return nil
	}
	from := uint64(1)
	if cursorFile != "" {
		if raw, err := os.ReadFile(cursorFile); err == nil {
			if n, err := strconv.ParseUint(strings.TrimSpace(string(raw)), 10, 64); err == nil && n >= 1 && n <= now {
				from = n
			}
		}
	}
	facts, err := readFees(ctx, s, broker, a["ledger"], node, s.From, from, now)
	if err != nil {
		return err
	}
	p := chooseFees(now, facts)
	fmt.Printf("fees: rounds %d to %d read; parts to withdraw %v, stakeless pots to release %v; rounds before %d settled\n",
		from, now, p.withdraw, p.release, p.next)
	refused := false
	for _, step := range []struct {
		name, method string
		rounds       []uint64
	}{{"withdraw-fees", "withdrawFees", p.withdraw}, {"release-fee-pots", "releaseFeePots", p.release}} {
		if len(step.rounds) == 0 {
			continue
		}
		var list []*big.Int
		for _, n := range step.rounds {
			list = append(list, new(big.Int).SetUint64(n))
		}
		code, block, err := s.TryAt(ctx, broker, step.method, node, list)
		if err != nil {
			return err
		}
		if code != "" {
			fmt.Printf("refused: %s at block %d (%s of rounds %v by %s)\n", code, block, step.name, step.rounds, s.From)
			refused = true
			continue
		}
		r, err := s.Send(ctx, broker, step.method, node, list)
		if err != nil {
			return err
		}
		fmt.Printf("sent: %s of rounds %v by %s (block %d, tx %s)\n", step.name, step.rounds, s.From, r.BlockNumber, r.TxHash)
	}
	if cursorFile != "" && !refused {
		return writeCursor(cursorFile, p.next)
	}
	return nil
}
