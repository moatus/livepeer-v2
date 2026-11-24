// lp2-keeper starts each round as soon as the round clock allows
// (rulebook R-18). Anyone may start a round; until someone does, a round
// just lasts longer, so a stopped keeper slows the clock and loses no
// money. It asks the clock by a call first and sends a transaction only
// when the call would succeed.
//
// Given --claims-address, it also mints each ended round's validator and
// treasury amounts (R-10): after it starts round R, it mints R - 1's. It
// mints every ended round whose amounts nobody has minted yet, from round
// 1, not only R - 1, so a round it missed while stopped, or one somebody
// else started, is minted when it runs again. Anyone may mint them, once,
// and they never expire, so a late mint pays the same amounts.
//
// With --claims-address it also makes each round's closing burn (R-28):
// once a round's claim window has closed, what its claims did not pay of
// what was bought for its nodes is burned. It sends the burn only for a
// round with something left to burn whose burn has not run, and only
// when the call would succeed: a round whose window is still open
// (CLAIM_TOO_EARLY) waits for a later tick, and a later round whose own
// window has already closed, by a shorter reward delay, is not held up.
// Anyone may make the burn, once, and it never expires. Against a Claims
// that has no closing burn (code from before it) it logs that once and
// sends nothing.
//
// Given --parameters-address, it also tries the buyback each tick (R-16):
// it reads the executor in force for the current round, group 10 of
// Parameters (R-25), so a keeper that is running follows a change of
// executor from the round it counts, with no restart. It asks the
// executor's buy() and then poke() by a call, sends only what would
// succeed, and logs a refusal by its code as an expected outcome, once
// each time the code changes. With no executor in force (address 0) it
// calls nothing. SLIPPAGE between capped buys in a backlog means it is
// waiting for the average price to follow the pool; NOT_DUE and
// TWAP_NOT_READY mean the average is not yet an interval old. A pool the
// executor finds invalid, or one that delivers short, is reported as an
// error: those are faults, not waits.
//
// It signs with a keystore file, as the node does, and finds the clock
// through the Controller under the name the node uses.
package main

import (
	"context"
	"flag"
	"fmt"
	"log"
	"math/big"
	"os"
	"os/signal"
	"syscall"
	"time"

	"github.com/ethereum/go-ethereum/common"
	"github.com/ethereum/go-ethereum/core/types"

	"lp2core/programs/chain"
)

// chainOps is what the keeper asks of the chain; *chain.Session has it.
type chainOps interface {
	Try(ctx context.Context, at common.Address, method string, args ...any) (string, error)
	Send(ctx context.Context, at common.Address, method string, args ...any) (*types.Receipt, error)
	Uint(ctx context.Context, at common.Address, method string, args ...any) (*big.Int, error)
	Bool(ctx context.Context, at common.Address, method string, args ...any) (bool, error)
	Call(ctx context.Context, at common.Address, method string, args ...any) ([]any, error)
}

// executorGroup is R-25's group 10, BUYBACK_EXECUTOR.
var executorGroup = big.NewInt(10)

func main() {
	rpcURL := flag.String("rpc-url", "", "the chain's JSON-RPC URL")
	keystoreFile := flag.String("keystore-file", "", "the keeper's keystore file")
	passwordFile := flag.String("keystore-password-file", "", "the file holding the keystore's password")
	controller := flag.String("controller-address", "", "the Controller the node is given")
	claimsAddr := flag.String("claims-address", "", "Claims (rewards): also mint each ended round's validator and treasury amounts, and make each closing burn")
	paramsAddr := flag.String("parameters-address", "", "Parameters (full system): also buy and poke at the executor in force, when either would succeed")
	every := flag.Duration("poll", 2*time.Second, "how often to ask the clock")
	once := flag.Bool("once", false, "try once and exit: 0 started a round, 3 the round is not over")
	flag.Parse()
	if *rpcURL == "" || *keystoreFile == "" || *passwordFile == "" || !common.IsHexAddress(*controller) {
		fail(fmt.Errorf("--rpc-url, --keystore-file, --keystore-password-file and --controller-address are required"))
	}
	if *claimsAddr != "" && !common.IsHexAddress(*claimsAddr) {
		fail(fmt.Errorf("--claims-address %q is not an address", *claimsAddr))
	}

	if *paramsAddr != "" && !common.IsHexAddress(*paramsAddr) {
		fail(fmt.Errorf("--parameters-address %q is not an address", *paramsAddr))
	}

	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	key, err := chain.LoadKey(*keystoreFile, *passwordFile)
	if err != nil {
		fail(err)
	}
	s, err := chain.Open(ctx, *rpcURL, key)
	if err != nil {
		fail(err)
	}
	clock, err := s.Resolve(ctx, common.HexToAddress(*controller), "RoundsManager")
	if err != nil {
		fail(err)
	}
	log.SetFlags(log.Ltime)
	log.Printf("keeper %s watching the round clock at %s", s.From, clock)
	k := &keeper{ops: s, clock: clock, next: 1}
	if *claimsAddr != "" {
		k.claims = common.HexToAddress(*claimsAddr)
		log.Printf("and minting each ended round's shares at Claims %s", k.claims)
	}
	if *paramsAddr != "" {
		k.params = common.HexToAddress(*paramsAddr)
		log.Printf("and buying and poking at the executor Parameters %s names for each round", k.params)
	}

	for {
		started, err := k.tick(ctx)
		if err != nil {
			log.Printf("%v", err)
		}
		if *once {
			if err != nil {
				os.Exit(1)
			}
			if !started {
				os.Exit(3)
			}
			return
		}
		select {
		case <-ctx.Done():
			return
		case <-time.After(*every):
		}
	}
}

type keeper struct {
	ops     chainOps
	clock   common.Address
	claims  common.Address  // zero: payments, no shares to mint
	next    uint64          // the first round whose shares it has not seen minted
	burnAt  uint64          // every round below it is burned, or has nothing to burn
	settled map[uint64]bool // rounds from burnAt on that are burned, or have nothing to burn
	noBurn  bool            // Claims answers no boughtOf: logged once

	params   common.Address    // zero: no buyback to call
	executor common.Address    // the executor in force at the last tick
	waiting  map[string]string // the expected refusal last logged, by method
}

// tick starts the next round if the current one is over, then mints the
// shares of every ended round not yet minted, then buys and pokes.
func (k *keeper) tick(ctx context.Context) (bool, error) {
	started, err := k.startRound(ctx)
	if err != nil {
		return started, err
	}
	if k.claims != (common.Address{}) {
		err = k.mintDue(ctx)
		if err == nil {
			err = k.burnDue(ctx)
		}
	}
	if err == nil && k.params != (common.Address{}) {
		err = k.buyAndPoke(ctx)
	}
	return started, err
}

// expected are the executor's refusals that mean "not now": nothing to
// buy, already bought this round, or the average not ready or not yet
// following the pool.
var expected = map[string]string{
	"ALREADY_BOUGHT": "this round's buy is made",
	"NOTHING_HELD":   "nothing held to buy with",
	"NO_LIQUIDITY":   "the pool is empty",
	"TWAP_NOT_READY": "the average is not an interval old",
	"SLIPPAGE":       "waiting for the average to follow",
	"NOT_DUE":        "the average was recorded less than an interval ago",
}

// buyAndPoke reads the executor in force for the current round, then
// tries its buy() and then poke(), sending each only when its call would
// succeed. A change of executor is logged once. An expected refusal is
// logged when it differs from the last one logged for that method; any
// other refusal is an error.
func (k *keeper) buyAndPoke(ctx context.Context) error {
	round, err := k.ops.Uint(ctx, k.clock, "currentRound")
	if err != nil {
		return err
	}
	out, err := k.ops.Call(ctx, k.params, "valuesAt", executorGroup, round)
	if err != nil {
		return err
	}
	values, ok := out[0].([]*big.Int)
	if !ok || len(values) != 1 {
		return fmt.Errorf("valuesAt(10, %s) is not one address", round)
	}
	executor := common.BigToAddress(values[0])
	if k.waiting == nil || executor != k.executor {
		if executor == (common.Address{}) {
			log.Printf("round %s: no buyback executor in force", round)
		} else {
			log.Printf("round %s: buying and poking at executor %s", round, executor)
		}
		k.executor = executor
		k.waiting = map[string]string{}
	}
	if executor == (common.Address{}) {
		return nil
	}
	for _, method := range []string{"buy", "poke"} {
		code, err := k.ops.Try(ctx, executor, method)
		if err != nil {
			return err
		}
		if code != "" {
			why, ok := expected[code]
			if !ok {
				return fmt.Errorf("%s refused: %s", method, code)
			}
			if k.waiting[method] != code {
				log.Printf("%s refused %s, as expected: %s", method, code, why)
				k.waiting[method] = code
			}
			continue
		}
		receipt, err := k.ops.Send(ctx, executor, method)
		if err != nil {
			return err
		}
		delete(k.waiting, method)
		log.Printf("%s at block %d", method, receipt.BlockNumber)
	}
	return nil
}

func (k *keeper) startRound(ctx context.Context) (bool, error) {
	code, err := k.ops.Try(ctx, k.clock, "initializeRound")
	if err != nil {
		return false, err
	}
	if code == "ROUND_NOT_OVER" {
		return false, nil
	}
	if code != "" {
		return false, fmt.Errorf("initializeRound refused: %s", code)
	}
	receipt, err := k.ops.Send(ctx, k.clock, "initializeRound")
	if err != nil {
		return false, err
	}
	round, err := k.ops.Uint(ctx, k.clock, "currentRound")
	if err != nil {
		return true, err
	}
	log.Printf("started round %s at block %d", round, receipt.BlockNumber)
	return true, nil
}

// mintDue mints the shares of each round from k.next up to the one before
// the current round, skipping any somebody else has minted. It stops at
// the first error and tries that round again on the next tick.
func (k *keeper) mintDue(ctx context.Context) error {
	current, err := k.ops.Uint(ctx, k.clock, "currentRound")
	if err != nil {
		return err
	}
	for ; k.next < current.Uint64(); k.next++ {
		r := new(big.Int).SetUint64(k.next)
		minted, err := k.ops.Bool(ctx, k.claims, "sharesMinted", r)
		if err != nil {
			return err
		}
		if minted {
			continue
		}
		code, err := k.ops.Try(ctx, k.claims, "mintRoundShares", r)
		if err != nil {
			return err
		}
		if code == "ALREADY_CLAIMED" {
			continue
		}
		if code != "" {
			return fmt.Errorf("mintRoundShares(%d) refused: %s", k.next, code)
		}
		receipt, err := k.ops.Send(ctx, k.claims, "mintRoundShares", r)
		if err != nil {
			return err
		}
		log.Printf("minted round %d's validator and treasury amounts at block %d", k.next, receipt.BlockNumber)
	}
	return nil
}

// burnDue makes the closing burn of each ended round from k.burnAt on that
// has something left to burn and whose window has closed. Each round's
// window closes by its own reward delay (R-28 rule 4), so a later round's
// can close before an earlier one's when the delay is shortened: a round
// whose window is still open (CLAIM_TOO_EARLY) stays pending and is asked
// again next tick, and the rounds after it are still tried. A round that
// has ended holds all it will ever be bought, and its claims only add to
// what was paid, so one with nothing left to burn never needs it; one
// already burned, by anyone, is refused ALREADY_CLAIMED. k.burnAt moves
// past each round so settled, and k.settled holds those settled above it.
func (k *keeper) burnDue(ctx context.Context) error {
	current, err := k.ops.Uint(ctx, k.clock, "currentRound")
	if err != nil {
		return err
	}
	if k.burnAt == 0 {
		k.burnAt = 1
	}
	if k.settled == nil {
		k.settled = map[uint64]bool{}
	}
	defer func() {
		for k.settled[k.burnAt] {
			delete(k.settled, k.burnAt)
			k.burnAt++
		}
	}()
	for round := k.burnAt; round < current.Uint64(); round++ {
		if k.settled[round] {
			continue
		}
		r := new(big.Int).SetUint64(round)
		out, err := k.ops.Call(ctx, k.claims, "boughtOf", r)
		if err != nil {
			if !k.noBurn {
				log.Printf("Claims %s answers no boughtOf (%v): no closing burns", k.claims, err)
				k.noBurn = true
			}
			return nil
		}
		k.noBurn = false
		nodes, paid := out[0].(*big.Int), out[2].(*big.Int)
		if nodes.Cmp(paid) <= 0 {
			k.settled[round] = true
			continue
		}
		code, err := k.ops.Try(ctx, k.claims, "burnUnpaid", r)
		if err != nil {
			return err
		}
		switch code {
		case "CLAIM_TOO_EARLY":
			continue
		case "ALREADY_CLAIMED":
			k.settled[round] = true
			continue
		case "":
		default:
			return fmt.Errorf("burnUnpaid(%d) refused: %s", round, code)
		}
		receipt, err := k.ops.Send(ctx, k.claims, "burnUnpaid", r)
		if err != nil {
			return err
		}
		k.settled[round] = true
		log.Printf("burned round %d's unpaid %s wei at block %d", round, new(big.Int).Sub(nodes, paid), receipt.BlockNumber)
	}
	return nil
}

func fail(err error) {
	fmt.Fprintln(os.Stderr, "lp2-keeper:", err)
	os.Exit(1)
}
