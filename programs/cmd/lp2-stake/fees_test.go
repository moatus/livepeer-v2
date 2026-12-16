package main

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"math/big"
	"net/http/httptest"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/ethereum/go-ethereum/common"
	"github.com/ethereum/go-ethereum/common/hexutil"
	"github.com/ethereum/go-ethereum/core/types"
	"github.com/ethereum/go-ethereum/crypto"
	"github.com/ethereum/go-ethereum/rpc"
)

func TestParseGivesTheFeeActionsTheirCalls(t *testing.T) {
	for _, c := range []struct {
		words  []string
		method string
	}{
		{[]string{"set-fee-share", node, "500000"}, "setFeeShare"},
		{[]string{"withdraw-fees", node, "2,3"}, "withdrawFees"},
		{[]string{"release-fee-pots", node, "2"}, "releaseFeePots"},
	} {
		a, err := parse(c.words)
		if err != nil || a.target != "broker" || a.method != c.method || len(a.args) != 2 {
			t.Errorf("parse(%v) = %s.%s with %d args, %v", c.words, a.target, a.method, len(a.args), err)
		}
	}
	for _, words := range [][]string{{"set-fee-share", node}, {"withdraw-fees", node, "2,"}, {"release-fee-pots", "N", "2"}} {
		if _, err := parse(words); err == nil {
			t.Errorf("parse(%v) accepted", words)
		}
	}
}

func fee(n uint64, pot, stake, part int64) feeFacts {
	return feeFacts{n: n, pot: big.NewInt(pot), stake: big.NewInt(stake), part: big.NewInt(part)}
}

// A holder's part is withdrawn once a round is over; a stakeless round's
// pot is released once; nothing of the current round is taken, and it
// keeps the cursor.
func TestChooseFeesTakesOnlyRoundsOverOnce(t *testing.T) {
	withdrawn := fee(4, 100, 50, 30)
	withdrawn.withdrawn = true
	released := fee(5, 100, 0, 0)
	released.released = true
	p := chooseFees(9, []feeFacts{
		fee(0, 100, 50, 30), // no round
		fee(3, 0, 50, 0),    // no pot
		withdrawn,
		released,
		fee(6, 100, 50, 30), // a part: withdraw
		fee(7, 100, 50, 0),  // no part (no bond): nothing
		fee(8, 100, 0, 0),   // stakeless: release
		fee(9, 100, 50, 30), // the current round: not over
	})
	if !reflect.DeepEqual(p.withdraw, []uint64{6}) || !reflect.DeepEqual(p.release, []uint64{8}) || p.next != 9 {
		t.Fatalf("withdraw %v release %v next %d; want [6] [8] 9", p.withdraw, p.release, p.next)
	}
}

// fakeChain answers the JSON-RPC calls lp2-stake makes, as a chain whose
// Broker is the code before the fee share (base: every call it does not
// know reverts with no data) or the code with it, which refuses each fee
// action with the code in refuse. It counts the transactions sent.
type fakeChain struct {
	mu     sync.Mutex
	base   bool
	refuse map[string]string // selector of a fee action, as hex, to its code
	sent   int
	asked  []string
	// round is currentRound (3 when 0); potRound, when not 0, is the one
	// round whose fee pot is not empty.
	round, potRound int64
	// uri is every node's service URI; nil is a Registry from before the
	// listing.
	uri *string
}

type reverted struct{ data string }

func (r reverted) Error() string  { return "execution reverted" }
func (r reverted) ErrorCode() int { return 3 }
func (r reverted) ErrorData() any { return r.data }

func selector(signature string) string {
	return hexutil.Encode(crypto.Keccak256([]byte(signature))[:4])
}

func word(v int64) string { return common.BigToHash(big.NewInt(v)).Hex()[2:] }

type fakeEth struct{ f *fakeChain }

func (e fakeEth) ChainId() *hexutil.Big                                     { return (*hexutil.Big)(big.NewInt(474747)) }
func (e fakeEth) BlockNumber() hexutil.Uint64                               { return 100 }
func (e fakeEth) GasPrice() *hexutil.Big                                    { return (*hexutil.Big)(big.NewInt(1)) }
func (e fakeEth) MaxPriorityFeePerGas() *hexutil.Big                        { return (*hexutil.Big)(big.NewInt(1)) }
func (e fakeEth) GetTransactionCount(common.Address, string) hexutil.Uint64 { return 0 }
func (e fakeEth) GetBalance(common.Address, json.RawMessage) *hexutil.Big {
	return (*hexutil.Big)(big.NewInt(5))
}
func (e fakeEth) GetBlockByNumber(string, bool) *types.Header {
	return &types.Header{Number: big.NewInt(100), Difficulty: new(big.Int), BaseFee: big.NewInt(1), Time: 1795000000}
}
func (e fakeEth) EstimateGas(json.RawMessage) hexutil.Uint64   { return 100000 }
func (e fakeEth) GetCode(common.Address, string) hexutil.Bytes { return hexutil.Bytes{1} }
func (e fakeEth) SendRawTransaction(hexutil.Bytes) (common.Hash, error) {
	e.f.mu.Lock()
	defer e.f.mu.Unlock()
	e.f.sent++
	return common.Hash{}, errors.New("this test chain takes no transaction")
}

func (e fakeEth) Call(args map[string]any, _ json.RawMessage) (hexutil.Bytes, error) {
	input, _ := args["input"].(string)
	if input == "" {
		input, _ = args["data"].(string)
	}
	sel := input[:10]
	e.f.mu.Lock()
	e.f.asked = append(e.f.asked, sel)
	e.f.mu.Unlock()
	round := e.f.round
	if round == 0 {
		round = 3
	}
	answer := map[string]string{
		selector("getContract(bytes32)"):            word(0xb0),
		selector("currentRound()"):                  word(round),
		selector("isRegistered(address)"):           word(1),
		selector("operatorOf(address)"):             word(0xa1),
		selector("proposedOperatorOf(address)"):     word(0),
		selector("balanceOf(address)"):              word(7),
		selector("stayingOf(address,address)"):      word(11),
		selector("bondAt(address,address,uint256)"): word(13),
		selector("feesOf(uint256,address)"):         word(1_000_000),
		selector("stakeAt(address,uint256)"):        word(1000),
		selector("valuesAt(uint256,uint256)"):       word(32) + word(1) + word(7),
		selector("entitlementOf(address,uint256)"):  word(0) + word(0) + word(0),
	}
	if !e.f.base {
		answer[selector("stakeLedger()")] = word(0xa0)
		answer[selector("feeShareOf(address)")] = word(1_000_000) + word(1_000_000) + word(0)
		answer[selector("feePotOf(uint256,address)")] = word(150) + word(0)
		if e.f.potRound != 0 && sel == selector("feePotOf(uint256,address)") && input[10:74] != word(e.f.potRound) {
			answer[selector("feePotOf(uint256,address)")] = word(0) + word(0)
		}
		answer[selector("feePartOf(address,address,uint256)")] = word(20) + word(0)
	}
	if e.f.uri != nil {
		padded := make([]byte, (len(*e.f.uri)+31)/32*32)
		copy(padded, *e.f.uri)
		answer[selector("getServiceURI(address)")] = word(32) + word(int64(len(*e.f.uri))) + common.Bytes2Hex(padded)
	}
	if out, ok := answer[sel]; ok {
		return hexutil.MustDecode("0x" + out), nil
	}
	if code, ok := e.f.refuse[sel]; ok && !e.f.base {
		return nil, reverted{selector(code + "()")}
	}
	if (sel == selector("setFeeShare(address,uint256)") || sel == selector("setServiceURI(address,string)")) && !e.f.base {
		return hexutil.Bytes{}, nil // accepted
	}
	return nil, reverted{"0x"}
}

// serve starts the fake chain and a keystore for the key that sends.
func serve(t *testing.T, f *fakeChain) config {
	srv := rpc.NewServer()
	if err := srv.RegisterName("eth", fakeEth{f}); err != nil {
		t.Fatal(err)
	}
	h := httptest.NewServer(srv)
	t.Cleanup(h.Close)
	dir := t.TempDir()
	pw := filepath.Join(dir, "password")
	if err := os.WriteFile(pw, []byte("not-printed"), 0o600); err != nil {
		t.Fatal(err)
	}
	ks := filepath.Join(dir, "key.json")
	if _, err := newKey(ks, pw); err != nil {
		t.Fatal(err)
	}
	return config{rpcURL: h.URL, keystoreFile: ks, passwordFile: pw, controller: other, ledger: other, claims: other,
		params: other, registry: other}
}

// printed runs the action against the fake chain and returns what it
// printed, whether it was refused and its error.
func printed(t *testing.T, c config, words ...string) (string, bool, error) {
	a, err := parse(words)
	if err != nil {
		t.Fatal(err)
	}
	r, w, err := os.Pipe()
	if err != nil {
		t.Fatal(err)
	}
	stdout := os.Stdout
	os.Stdout = w
	ctx, cancel := context.WithTimeout(context.Background(), 20*time.Second)
	defer cancel()
	refused, err := dispatch(ctx, a, c)
	os.Stdout = stdout
	w.Close()
	out, _ := io.ReadAll(r)
	return string(out), refused, err
}

var feeActions = []struct {
	words []string
	sig   string
	code  string
}{
	{[]string{"set-fee-share", node, "1000001"}, "setFeeShare(address,uint256)", "CUT_OUT_OF_RANGE"},
	{[]string{"withdraw-fees", node, "2,2"}, "withdrawFees(address,uint256[])", "ALREADY_CLAIMED"},
	{[]string{"release-fee-pots", node, "3"}, "releaseFeePots(address,uint256[])", "CLAIM_TOO_EARLY"},
}

// Each fee action asks the Broker first and prints the code it refuses
// with, sending nothing.
func TestEachFeeActionPrintsTheBrokersRefusalAndSendsNothing(t *testing.T) {
	refuse := map[string]string{}
	for _, f := range feeActions {
		refuse[selector(f.sig)] = f.code
	}
	for _, f := range feeActions {
		chain := &fakeChain{refuse: refuse}
		out, refused, err := printed(t, serve(t, chain), f.words...)
		if err != nil || !refused || !strings.HasPrefix(out, "refused: "+f.code+" at block 100 (") || chain.sent != 0 {
			t.Errorf("%s: printed %q, refused %v, error %v, %d sent; want refused: %s at block 100 and nothing sent",
				f.words[0], out, refused, err, chain.sent, f.code)
		}
	}
}

// Against the Broker's code before the fee share, whose stakeLedger() does
// not answer, each fee action says so and sends nothing: it never asks
// the Broker for the action itself.
func TestAgainstTheBaseBrokerTheFeeActionsSendNothing(t *testing.T) {
	for _, f := range feeActions {
		chain := &fakeChain{base: true}
		out, refused, err := printed(t, serve(t, chain), f.words...)
		if !errors.Is(err, errNotShared) || refused || !strings.HasPrefix(out, "not shared: the Broker at ") || chain.sent != 0 {
			t.Errorf("%s: printed %q, refused %v, error %v, %d sent; want not shared and nothing sent",
				f.words[0], out, refused, err, chain.sent)
		}
		for _, s := range chain.asked {
			if s == selector(f.sig) {
				t.Errorf("%s: asked the base Broker for %s", f.words[0], f.sig)
			}
		}
	}
}

// withdraw-due covers the fee pots where the Broker shares fees, printing
// its refusal, and against the base Broker sends nothing for them.
func TestWithdrawDueCoversTheFeePots(t *testing.T) {
	chain := &fakeChain{refuse: map[string]string{selector("withdrawFees(address,uint256[])"): "ALREADY_CLAIMED"}}
	out, _, err := printed(t, serve(t, chain), "withdraw-due", node)
	if err != nil || !strings.Contains(out, "parts to withdraw [1 2], stakeless pots to release []") ||
		!strings.Contains(out, "refused: ALREADY_CLAIMED at block 100 (withdraw-fees of rounds [1 2]") || chain.sent != 0 {
		t.Errorf("printed %q, error %v, %d sent", out, err, chain.sent)
	}
	base := &fakeChain{base: true}
	out, _, err = printed(t, serve(t, base), "withdraw-due", node)
	if err != nil || !strings.Contains(out, "does not share fees with holders; nothing to withdraw or release") || base.sent != 0 {
		t.Errorf("against the base Broker: printed %q, error %v, %d sent", out, err, base.sent)
	}
}

// set-fee-share sends nothing when the share from the next round is
// already the one asked for.
func TestSetFeeShareIsDoneAlready(t *testing.T) {
	chain := &fakeChain{}
	out, refused, err := printed(t, serve(t, chain), "set-fee-share", node, "1000000")
	if err != nil || refused || !strings.HasPrefix(out, "done already: ") || chain.sent != 0 {
		t.Errorf("printed %q, refused %v, error %v, %d sent", out, refused, err, chain.sent)
	}
}

// An unchanged share still meets the Broker's refusal first: a key that
// may not set it is told so, never "done already".
func TestAnUnchangedShareStillPrintsTheRefusal(t *testing.T) {
	for _, code := range []string{"NOT_AUTHORIZED", "NOT_REGISTERED"} {
		chain := &fakeChain{refuse: map[string]string{selector("setFeeShare(address,uint256)"): code}}
		out, refused, err := printed(t, serve(t, chain), "set-fee-share", node, "1000000")
		if err != nil || !refused || !strings.HasPrefix(out, "refused: "+code+" at block 100 (") || chain.sent != 0 {
			t.Errorf("%s: printed %q, refused %v, error %v, %d sent", code, out, refused, err, chain.sent)
		}
	}
}

// A fee part never expires: with no cursor, withdraw-due finds a pot far
// older than the reward claim horizon (round 10 in round 900).
func TestWithdrawDueFindsAnOldPotWithNoCursor(t *testing.T) {
	chain := &fakeChain{round: 900, potRound: 10,
		refuse: map[string]string{selector("withdrawFees(address,uint256[])"): "ALREADY_CLAIMED"}}
	out, _, err := printed(t, serve(t, chain), "withdraw-due", node)
	if err != nil || !strings.Contains(out, "parts to withdraw [10], stakeless pots") {
		t.Errorf("printed %q, error %v", out, err)
	}
}

// state run with the flags it took before the fee share still prints
// every line it printed then, with no --usdc-address.
func TestStateRunsWithItsEarlierFlags(t *testing.T) {
	c := serve(t, &fakeChain{base: true})
	c.claims, c.params, c.registry, c.lpt = "", "", "", other
	out, _, err := printed(t, c, "state", node, other)
	if err != nil {
		t.Fatalf("state with its earlier flags: %v", err)
	}
	for _, line := range []string{"chain_id=474747", "round=3", "registered=true", "node_lpt=7", "holder_lpt=7",
		"staying=11", "bond_now=13", "node_eth=5", "holder_eth=5", "shares_fees=false"} {
		if !strings.Contains(out, line+"\n") {
			t.Errorf("no %s in\n%s", line, out)
		}
	}
}
