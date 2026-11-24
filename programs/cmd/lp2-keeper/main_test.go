package main

import (
	"context"
	"fmt"
	"log"
	"math/big"
	"os"
	"slices"
	"strings"
	"testing"

	"github.com/ethereum/go-ethereum/common"
	"github.com/ethereum/go-ethereum/core/types"
)

var (
	clockAt   = common.HexToAddress("0xc1")
	claimsAt  = common.HexToAddress("0xc2")
	buybackAt = common.HexToAddress("0xc3")
	paramsAt  = common.HexToAddress("0xc4")
	movedTo   = common.HexToAddress("0xc5")
)

// fakeChain is a round clock, Claims' share mint and Parameters' group 10,
// as the rulebook has them: a round starts only once it is over (R-18), a
// round's shares may be minted once, by anyone, any time after it has
// ended (R-10), and the executor in force is group 10's for the round
// (R-25): buybackAt, or movedTo from the round moveAt when it is set.
type fakeChain struct {
	round  uint64
	over   bool               // the current round has lasted its length
	minted map[uint64]bool    // rounds whose shares are minted
	sent   []string           // every transaction, in order
	refuse map[string]string  // the executor's refusal of buy or poke, if any
	moveAt uint64             // the round movedTo is in force from; 0 never
	none   bool               // group 10 is address 0
	bought map[uint64]*bought // what Claims was handed in each round; nil: a Claims with no boughtOf
	closes map[uint64]uint64  // a round's d + 21 where its reward delay is not 7
}

// bought is a round's N(R), paid(R) and whether its closing burn has run
// (R-28).
type bought struct {
	nodes, paid int64
	burned      bool
}

// closesAfter is d + 21: a round's closing burn may run once the current
// round is more than this past it (R-28 rule 4, with d = 7).
const closesAfter = 28

// executorAt is group 10's value in round r.
func (f *fakeChain) executorAt(r uint64) common.Address {
	switch {
	case f.none:
		return common.Address{}
	case f.moveAt != 0 && r >= f.moveAt:
		return movedTo
	}
	return buybackAt
}

func (f *fakeChain) Try(_ context.Context, at common.Address, method string, args ...any) (string, error) {
	switch {
	case at == clockAt && method == "initializeRound":
		if !f.over {
			return "ROUND_NOT_OVER", nil
		}
		return "", nil
	case at == claimsAt && method == "mintRoundShares":
		r := args[0].(*big.Int).Uint64()
		if r >= f.round {
			return "CLAIM_TOO_EARLY", nil
		}
		if f.minted[r] {
			return "ALREADY_CLAIMED", nil
		}
		return "", nil
	case at == claimsAt && method == "burnUnpaid" && f.bought != nil:
		r := args[0].(*big.Int).Uint64()
		after := uint64(closesAfter)
		if c, ok := f.closes[r]; ok {
			after = c
		}
		if f.round-r <= after {
			return "CLAIM_TOO_EARLY", nil
		}
		if b := f.bought[r]; b != nil && b.burned {
			return "ALREADY_CLAIMED", nil
		}
		return "", nil
	case (at == buybackAt || at == movedTo) && (method == "buy" || method == "poke"):
		if at != f.executorAt(f.round) {
			return "NOT_AUTHORIZED", nil
		}
		return f.refuse[method], nil
	}
	return "", fmt.Errorf("unexpected Try %s", method)
}

func (f *fakeChain) Send(ctx context.Context, at common.Address, method string, args ...any) (*types.Receipt, error) {
	if code, err := f.Try(ctx, at, method, args...); err != nil || code != "" {
		return nil, fmt.Errorf("%s refused: %s %v", method, code, err)
	}
	switch method {
	case "initializeRound":
		f.round++
		f.over = false
		f.sent = append(f.sent, fmt.Sprintf("start %d", f.round))
	case "mintRoundShares":
		r := args[0].(*big.Int).Uint64()
		f.minted[r] = true
		f.sent = append(f.sent, fmt.Sprintf("mint %d", r))
	case "burnUnpaid":
		r := args[0].(*big.Int).Uint64()
		if f.bought[r] == nil {
			f.bought[r] = &bought{}
		}
		f.bought[r].burned = true
		f.sent = append(f.sent, fmt.Sprintf("burn %d", r))
	case "buy", "poke":
		f.sent = append(f.sent, fmt.Sprintf("%s %s", method, strings.ToLower(at.Hex()[40:])))
	}
	return &types.Receipt{BlockNumber: big.NewInt(1)}, nil
}

func (f *fakeChain) Uint(_ context.Context, at common.Address, method string, _ ...any) (*big.Int, error) {
	if at == clockAt && method == "currentRound" {
		return new(big.Int).SetUint64(f.round), nil
	}
	return nil, fmt.Errorf("unexpected Uint %s", method)
}

func (f *fakeChain) Call(_ context.Context, at common.Address, method string, args ...any) ([]any, error) {
	if at == paramsAt && method == "valuesAt" && args[0].(*big.Int).Cmp(big.NewInt(10)) == 0 {
		e := f.executorAt(args[1].(*big.Int).Uint64())
		return []any{[]*big.Int{new(big.Int).SetBytes(e.Bytes())}}, nil
	}
	if at == claimsAt && method == "boughtOf" && f.bought != nil {
		b := f.bought[args[0].(*big.Int).Uint64()]
		if b == nil {
			b = &bought{}
		}
		return []any{big.NewInt(b.nodes), big.NewInt(0), big.NewInt(b.paid), b.burned}, nil
	}
	return nil, fmt.Errorf("unexpected Call %s", method)
}

func (f *fakeChain) Bool(_ context.Context, at common.Address, method string, args ...any) (bool, error) {
	if at == claimsAt && method == "sharesMinted" {
		return f.minted[args[0].(*big.Int).Uint64()], nil
	}
	return false, fmt.Errorf("unexpected Bool %s", method)
}

func newKeeper(f *fakeChain, claims common.Address) *keeper {
	return &keeper{ops: f, clock: clockAt, claims: claims, next: 1}
}

func tick(t *testing.T, k *keeper) {
	t.Helper()
	if _, err := k.tick(context.Background()); err != nil {
		t.Fatal(err)
	}
}

func TestAfterStartingRoundRItMintsRMinus1(t *testing.T) {
	f := &fakeChain{round: 1, minted: map[uint64]bool{}}
	k := newKeeper(f, claimsAt)
	tick(t, k) // round 1 not over: nothing to do
	f.over = true
	tick(t, k)
	f.over = true
	tick(t, k)
	tick(t, k) // nothing new: nothing sent twice
	want := []string{"start 2", "mint 1", "start 3", "mint 2"}
	if !slices.Equal(f.sent, want) {
		t.Fatalf("sent %v, want %v", f.sent, want)
	}
}

// A keeper that was stopped while somebody else started rounds 3 and 4
// mints rounds 2 and 3 when it runs again: the shares were delayed, not
// lost. One that minted only R - 1 after starting R itself would mint
// neither.
func TestARestartedKeeperMintsEveryRoundItMissed(t *testing.T) {
	f := &fakeChain{round: 4, minted: map[uint64]bool{1: true}}
	k := newKeeper(f, claimsAt)
	tick(t, k)
	want := []string{"mint 2", "mint 3"}
	if !slices.Equal(f.sent, want) {
		t.Fatalf("sent %v, want %v", f.sent, want)
	}
	if !f.minted[2] || !f.minted[3] || f.minted[4] {
		t.Fatalf("minted %v, want 1 to 3 and not the current round", f.minted)
	}
}

func TestSharesSomebodyElseMintedAreNotSentAgain(t *testing.T) {
	f := &fakeChain{round: 3, minted: map[uint64]bool{1: true, 2: true}}
	k := newKeeper(f, claimsAt)
	tick(t, k)
	if len(f.sent) != 0 {
		t.Fatalf("sent %v, want nothing", f.sent)
	}
}

func TestWithoutClaimsItOnlyStartsRounds(t *testing.T) {
	f := &fakeChain{round: 1, over: true, minted: map[uint64]bool{}}
	k := newKeeper(f, common.Address{})
	tick(t, k)
	if !slices.Equal(f.sent, []string{"start 2"}) {
		t.Fatalf("sent %v, want only the round start", f.sent)
	}
}

func newBuybackKeeper(f *fakeChain) *keeper {
	return &keeper{ops: f, clock: clockAt, next: 1, params: paramsAt}
}

// logged runs fn and returns what it logged.
func logged(fn func()) string {
	var b strings.Builder
	log.SetOutput(&b)
	defer log.SetOutput(os.Stderr)
	fn()
	return b.String()
}

func TestItBuysAndPokesWhenBothWouldSucceed(t *testing.T) {
	f := &fakeChain{round: 1, refuse: map[string]string{}}
	tick(t, newBuybackKeeper(f))
	if !slices.Equal(f.sent, []string{"buy c3", "poke c3"}) {
		t.Fatalf("sent %v, want buy then poke", f.sent)
	}
}

// In a backlog, SLIPPAGE between capped buys is a wait, not a fault: the
// keeper sends nothing it would see refused, still pokes when poke would
// succeed, and logs the wait once, not every tick.
func TestSlippageIsAnExpectedWaitLoggedOnce(t *testing.T) {
	f := &fakeChain{round: 1, refuse: map[string]string{"buy": "SLIPPAGE", "poke": "NOT_DUE"}}
	k := newBuybackKeeper(f)
	out := logged(func() {
		tick(t, k)
		tick(t, k)
		f.refuse["poke"] = ""
		tick(t, k)
	})
	if !slices.Equal(f.sent, []string{"poke c3"}) {
		t.Fatalf("sent %v, want only the poke that would succeed", f.sent)
	}
	if n := strings.Count(out, "buy refused SLIPPAGE, as expected: waiting for the average to follow"); n != 1 {
		t.Fatalf("logged the SLIPPAGE wait %d times, want once:\n%s", n, out)
	}
	if n := strings.Count(out, "poke refused NOT_DUE, as expected"); n != 1 {
		t.Fatalf("logged NOT_DUE %d times, want once:\n%s", n, out)
	}
}

// A pool the Buyback finds invalid, or one that delivers short, is a
// fault: the tick fails, naming the code, and nothing is sent.
func TestAFaultyPoolIsAnError(t *testing.T) {
	for _, code := range []string{"POOL_INVALID", "LPT_SHORT"} {
		f := &fakeChain{round: 1, refuse: map[string]string{"buy": code}}
		_, err := newBuybackKeeper(f).tick(context.Background())
		if err == nil || !strings.Contains(err.Error(), code) {
			t.Fatalf("%s: tick returned %v, want an error naming it", code, err)
		}
		if len(f.sent) != 0 {
			t.Fatalf("%s: sent %v, want nothing", code, f.sent)
		}
	}
}

// A keeper that is running follows a change of executor: from the
// round group 10 names another, it buys and pokes there and no longer at
// the executor it started with, whose buy the Broker would refuse.
func TestARunningKeeperFollowsAMoveOfTheExecutor(t *testing.T) {
	f := &fakeChain{round: 1, refuse: map[string]string{}, moveAt: 2}
	k := newBuybackKeeper(f)
	out := logged(func() {
		tick(t, k)
		f.over = true
		tick(t, k)
		tick(t, k)
	})
	want := []string{"buy c3", "poke c3", "start 2", "buy c5", "poke c5", "buy c5", "poke c5"}
	if !slices.Equal(f.sent, want) {
		t.Fatalf("sent %v, want %v", f.sent, want)
	}
	if n := strings.Count(out, "buying and poking at executor"); n != 2 {
		t.Fatalf("logged the executor %d times, want once each:\n%s", n, out)
	}
}

// With group 10 address 0, a deployment with no executor, it calls nothing.
func TestWithNoExecutorItCallsNothing(t *testing.T) {
	f := &fakeChain{round: 1, refuse: map[string]string{}, none: true}
	tick(t, newBuybackKeeper(f))
	if len(f.sent) != 0 {
		t.Fatalf("sent %v, want nothing", f.sent)
	}
}

// The closing burn is sent only for a round whose window has closed, whose
// burn has not run and which has something left to burn: round 5 and
// round 11, whose window closes in round 40; not round 8, whose claims
// paid all its slice, nor round 9, burned already by somebody else, nor
// round 12, whose window is still open in round 40 and which is burned in
// round 41. Nothing is sent twice.
func TestItBurnsOnlyWhatAClosedWindowLeft(t *testing.T) {
	minted := map[uint64]bool{}
	for r := uint64(1); r < 40; r++ {
		minted[r] = true
	}
	f := &fakeChain{round: 40, minted: minted, bought: map[uint64]*bought{
		5: {nodes: 10, paid: 4}, 8: {nodes: 10, paid: 10}, 9: {nodes: 7, burned: true},
		11: {nodes: 3}, 12: {nodes: 5}}}
	k := newKeeper(f, claimsAt)
	tick(t, k)
	tick(t, k)
	if want := []string{"burn 5", "burn 11"}; !slices.Equal(f.sent, want) {
		t.Fatalf("sent %v, want %v", f.sent, want)
	}
	f.over = true
	tick(t, k)
	if want := []string{"burn 5", "burn 11", "start 41", "mint 40", "burn 12"}; !slices.Equal(f.sent, want) {
		t.Fatalf("sent %v, want %v", f.sent, want)
	}
}

// Against a Claims from before the closing burn, which answers no
// boughtOf, the keeper still mints, logs once that there is no closing
// burn, and sends no burn.
func TestAgainstAClaimsWithNoClosingBurnItOnlyMints(t *testing.T) {
	f := &fakeChain{round: 40, minted: map[uint64]bool{}}
	k := newKeeper(f, claimsAt)
	out := logged(func() {
		tick(t, k)
		tick(t, k)
	})
	if len(f.sent) != 39 || slices.ContainsFunc(f.sent, func(s string) bool { return strings.HasPrefix(s, "burn") }) {
		t.Fatalf("sent %v, want the 39 mints and no burn", f.sent)
	}
	if n := strings.Count(out, "answers no boughtOf"); n != 1 {
		t.Fatalf("logged it %d times, want once:\n%s", n, out)
	}
}

// Each round's window closes by its own reward delay. After the delay is
// shortened, round 11's (delay 79: closes after 100 rounds) is still open
// in round 42 while round 12's (delay 7) has closed: round 12 is burned at
// once, and round 11 when its own window closes, in round 112. Each once.
func TestALaterWindowClosingFirstIsNotHeldUp(t *testing.T) {
	minted := map[uint64]bool{}
	for r := uint64(1); r < 200; r++ {
		minted[r] = true
	}
	f := &fakeChain{round: 42, minted: minted, closes: map[uint64]uint64{11: 100},
		bought: map[uint64]*bought{11: {nodes: 4}, 12: {nodes: 6}}}
	k := newKeeper(f, claimsAt)
	tick(t, k)
	tick(t, k)
	if want := []string{"burn 12"}; !slices.Equal(f.sent, want) {
		t.Fatalf("round 42: sent %v, want %v", f.sent, want)
	}
	f.round = 111
	tick(t, k)
	if want := []string{"burn 12"}; !slices.Equal(f.sent, want) {
		t.Fatalf("round 111: sent %v, want %v", f.sent, want)
	}
	f.round = 112
	tick(t, k)
	tick(t, k)
	if want := []string{"burn 12", "burn 11"}; !slices.Equal(f.sent, want) {
		t.Fatalf("round 112: sent %v, want %v", f.sent, want)
	}
}
