// lp2-catchup redeems, for an operator, a winning ticket its node holds
// back only because an earlier ticket from the same payer is used on chain
// and still waiting for finality. The node redeems one ticket per payer at
// a time and waits for the last to be final; where finality takes longer
// than a ticket stays valid, the tickets behind it expire unpaid. Anyone
// may redeem a ticket at the Broker, which always pays the ticket's own
// recipient and refuses a ticket used before, so this program changes who
// pays the gas and nothing else. The node later finds the ticket used and
// settles it as it settles any.
//
// It reads the node's ticket store read-only through the sqlite3 program,
// on the pinned schema only, and only the tickets of the payers it is
// given. A ticket is redeemed only when every check passes: the payer is
// listed; the recipient is this node; the face is in the sponsored range;
// the payer signed it; it wins; its recipient random matches; its
// parameters have expired, so no new ticket can use that random; its
// creation round is the chain's and still redeemable; it is unused; and an
// earlier ticket of the same payer the node marked mined is used at the
// newest block and not at the finalized one.
//
// One run is one bounded pass. By default it sends nothing and prints
// what it would send. With --send it sends at most one redemption, after
// reading everything again, only while the operator has no pending
// transaction, after a simulation succeeds, under a cap on the gas cost
// and with an amount kept back in the operator's balance; it waits for
// the receipt and reads the Broker's FeeSettled for that ticket. It
// writes no file. A restart cannot send a ticket twice: a ticket mined is
// used on chain, and one still pending holds the operator's nonce.
//
// It prints no signature, recipient random, key or RPC URL.
//
// Exit 0: done (nothing to do, a dry run, or one ticket redeemed). 1: a
// send failed. 2: could not check, or refused to send for now. 64: usage.
package main

import (
	"context"
	"crypto/ecdsa"
	"errors"
	"flag"
	"fmt"
	"io"
	"math/big"
	"os"
	"os/signal"
	"strings"
	"syscall"
	"time"

	"github.com/ethereum/go-ethereum/common"
	"github.com/ethereum/go-ethereum/crypto"

	"lp2core/programs/chain"
)

const maxPayers = 16

var describe = chain.Describe

func main() {
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	os.Exit(run(ctx, os.Args[1:], os.Stdout, os.Stderr))
}

func run(ctx context.Context, args []string, stdout, stderr io.Writer) int {
	cfg, keystoreFile, passwordFile, err := parse(args, stderr)
	if err != nil {
		if !errors.Is(err, flag.ErrHelp) {
			fmt.Fprintln(stderr, "lp2-catchup:", err)
		}
		return exitUsage
	}
	key, err := chain.LoadKey(keystoreFile, passwordFile)
	if err != nil {
		fmt.Fprintln(stderr, "lp2-catchup: the operator keystore could not be opened")
		return exitUsage
	}
	if crypto.PubkeyToAddress(key.PublicKey) != cfg.operat {
		fmt.Fprintln(stderr, "lp2-catchup: the keystore's address is not --operator")
		return exitUsage
	}
	c, err := dialChain(ctx, cfg.rpcURL)
	if err != nil {
		fmt.Fprintln(stdout, "could not check:", describe(err, cfg.rpcURL))
		return exitRetry
	}
	return newPass(cfg, c, key, stdout).run(ctx)
}

func newPass(cfg config, c chainAPI, key *ecdsa.PrivateKey, out io.Writer) *pass {
	return &pass{cfg: cfg, chain: c, key: key, out: out, readDB: func(ctx context.Context) ([]storedTicket, error) {
		return readStore(ctx, cfg.database, cfg.payers)
	}}
}

func parse(args []string, stderr io.Writer) (config, string, string, error) {
	fs := flag.NewFlagSet("lp2-catchup", flag.ContinueOnError)
	fs.SetOutput(stderr)
	rpcURL := fs.String("rpc-url", "", "the chain's JSON-RPC URL")
	chainID := fs.Uint64("chain-id", 0, "the chain the RPC must serve")
	controller := fs.String("controller-address", "", "the Controller the node is given")
	broker := fs.String("broker-address", "", "the Broker; must be the one the Controller names")
	node := fs.String("node", "", "the node's address, the tickets' recipient")
	operator := fs.String("operator", "", "the operator's address, which pays the gas; never the node's")
	keystoreFile := fs.String("keystore-file", "", "the operator's keystore file")
	passwordFile := fs.String("keystore-password-file", "", "the file holding the keystore's password")
	database := fs.String("database", "", "the node's ticket store (payments.sqlite), read only")
	payers := fs.String("payers", "", "comma-separated payer addresses whose tickets may be redeemed")
	send := fs.Bool("send", false, "send at most one redemption; without it nothing is sent")
	maxCost := fs.String("max-gas-cost-wei", "100000000000000", "the most one redemption may cost in gas, gas limit x fee cap")
	keep := fs.String("keep-wei", "50000000000000", "what the operator's balance keeps beyond the cost cap")
	receiptTimeout := fs.Duration("receipt-timeout", 3*time.Minute, "how long to wait for the receipt")
	if err := fs.Parse(args); err != nil {
		return config{}, "", "", err
	}
	if fs.NArg() != 0 {
		return config{}, "", "", fmt.Errorf("unexpected argument %q", fs.Arg(0))
	}
	cfg := config{rpcURL: *rpcURL, database: *database, send: *send, receiptTimeout: *receiptTimeout, poll: 2 * time.Second}
	if *rpcURL == "" || *chainID == 0 || *keystoreFile == "" || *passwordFile == "" || *database == "" {
		return cfg, "", "", errors.New("--rpc-url, --chain-id, --keystore-file, --keystore-password-file and --database are required")
	}
	cfg.chainID = new(big.Int).SetUint64(*chainID)
	for _, a := range []struct {
		name string
		in   string
		out  *common.Address
	}{{"--controller-address", *controller, &cfg.controller}, {"--broker-address", *broker, &cfg.broker},
		{"--node", *node, &cfg.node}, {"--operator", *operator, &cfg.operat}} {
		addr, err := address(a.in)
		if err != nil {
			return cfg, "", "", fmt.Errorf("%s: %w", a.name, err)
		}
		*a.out = addr
	}
	if cfg.operat == cfg.node {
		return cfg, "", "", errors.New("--operator must not be the node's key")
	}
	seen := map[common.Address]bool{}
	for _, s := range strings.Split(*payers, ",") {
		addr, err := address(strings.TrimSpace(s))
		if err != nil {
			return cfg, "", "", fmt.Errorf("--payers: %w", err)
		}
		if !seen[addr] {
			seen[addr] = true
			cfg.payers = append(cfg.payers, addr)
		}
	}
	if len(cfg.payers) > maxPayers {
		return cfg, "", "", fmt.Errorf("--payers: at most %d", maxPayers)
	}
	var ok1, ok2 bool
	cfg.maxCost, ok1 = new(big.Int).SetString(*maxCost, 10)
	cfg.keep, ok2 = new(big.Int).SetString(*keep, 10)
	if !ok1 || !ok2 || cfg.maxCost.Sign() <= 0 || cfg.keep.Sign() < 0 {
		return cfg, "", "", errors.New("--max-gas-cost-wei must be a positive and --keep-wei a non-negative whole number")
	}
	if cfg.receiptTimeout <= 0 {
		return cfg, "", "", errors.New("--receipt-timeout must be positive")
	}
	return cfg, *keystoreFile, *passwordFile, nil
}

func address(s string) (common.Address, error) {
	if !common.IsHexAddress(s) || !strings.HasPrefix(s, "0x") {
		return common.Address{}, fmt.Errorf("%q is not an address", s)
	}
	a := common.HexToAddress(s)
	if a == (common.Address{}) {
		return a, errors.New("the zero address")
	}
	return a, nil
}
