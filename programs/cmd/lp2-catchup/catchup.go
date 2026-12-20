package main

import (
	"bytes"
	"context"
	"crypto/ecdsa"
	"encoding/hex"
	"errors"
	"fmt"
	"io"
	"math/big"
	"strings"
	"time"

	"github.com/ethereum/go-ethereum/common"
	"github.com/ethereum/go-ethereum/core/types"
	"github.com/ethereum/go-ethereum/crypto"
	"github.com/livepeer/node/pm"
)

// ticketValidity is the Broker's: a ticket is redeemable through its
// creation round + 2.
const ticketValidity = 2

// arbitrum is the chains whose blocks must report l1BlockNumber.
var arbitrum = map[uint64]bool{42161: true, 421614: true}

// maxScan bounds the Broker reads of whether a ticket is used, per payer
// and pass. The other checks need only what the pass read once.
const maxScan = 32

// Exit codes.
const (
	exitOK      = 0
	exitFailed  = 1
	exitRetry   = 2
	exitUsage   = 64
	gasHeadroom = 5 // the gas limit is the estimate and a fifth more
)

type config struct {
	rpcURL                           string
	chainID                          *big.Int
	controller, broker, node, operat common.Address
	payers                           []common.Address
	database                         string
	send                             bool
	maxCost, keep                    *big.Int
	receiptTimeout, poll             time.Duration
}

// pass is one bounded run: read, check, and at most one send.
type pass struct {
	scanStart uint64 // fixed for both the lookup and its recheck
	cfg       config
	chain     chainAPI
	key       *ecdsa.PrivateKey
	out       io.Writer
	readDB    func(context.Context) ([]storedTicket, error)
}

// ticket is a stored row decoded and checked as far as it can be without
// the chain: it is the payer's, for this node, signed and winning.
type ticket struct {
	row    storedTicket
	t      pm.Ticket
	hash   common.Hash
	sig    []byte
	rand   *big.Int
	expiry *big.Int
}

// view is what one pass read from the chain, pinned to one latest block.
type view struct {
	latest, final head
	rounds        common.Address
	round         *big.Int
}

func (p *pass) say(format string, args ...any) {
	fmt.Fprintf(p.out, format+"\n", args...)
}

func (p *pass) fail(err error) string {
	return describe(err, p.cfg.rpcURL)
}

func (p *pass) run(ctx context.Context) int {
	id, err := p.chain.ChainID(ctx)
	if err != nil {
		p.say("could not check: chain id: %s", p.fail(err))
		return exitRetry
	}
	if id.Cmp(p.cfg.chainID) != 0 {
		p.say("refused: the RPC serves chain %s, not %s", id, p.cfg.chainID)
		return exitRetry
	}
	v, err := p.look(ctx)
	if err != nil {
		p.say("could not check: %s", p.fail(err))
		return exitRetry
	}
	rows, err := p.readDB(ctx)
	if err != nil {
		p.say("could not check: %s", err)
		return exitRetry
	}
	p.say("chain %s block %s (L1 %s, finalized %s), round %s; %d stored tickets for %d payers",
		id, v.latest.Number, v.latest.L1, v.final.Number, v.round, len(rows), len(p.cfg.payers))
	p.scanStart = v.latest.Number.Uint64()
	found := 0
	for _, payer := range p.cfg.payers {
		tk, blocker, err := p.pick(ctx, v, payer, rows)
		if err != nil {
			p.say("could not check payer %s: %s", payer.Hex(), p.fail(err))
			return exitRetry
		}
		if tk == nil {
			continue
		}
		found++
		if !p.cfg.send {
			p.say("payer %s row %d ticket %s: would-send (behind row %d, used on chain and not yet final)",
				payer.Hex(), tk.row.Seq, tk.hash.Hex(), blocker.Seq)
			continue
		}
		return p.sendOne(ctx, tk, blocker)
	}
	if found == 0 {
		p.say("nothing to do")
	} else {
		p.say("dry run: %d eligible, nothing sent (--send sends at most one)", found)
	}
	return exitOK
}

// look reads the chain once: the newest and the finalized block, that the
// Controller names the Broker given, and the round.
func (p *pass) look(ctx context.Context) (view, error) {
	var v view
	var err error
	if v.latest, err = p.chain.Head(ctx, "latest"); err != nil {
		return v, err
	}
	if v.final, err = p.chain.Head(ctx, "finalized"); err != nil {
		return v, err
	}
	// On Arbitrum the block's own number is far above the L1 clock the
	// tickets' expiry counts in; without l1BlockNumber nothing is safe.
	if arbitrum[p.cfg.chainID.Uint64()] && !v.latest.HasL1 {
		return v, errors.New("the newest block reports no l1BlockNumber")
	}
	broker, err := resolve(ctx, p.chain, v.latest.Hash, p.cfg.controller, "TicketBroker")
	if err != nil {
		return v, err
	}
	if broker != p.cfg.broker {
		return v, fmt.Errorf("the Controller names the Broker %s, not %s", broker.Hex(), p.cfg.broker.Hex())
	}
	if v.rounds, err = resolve(ctx, p.chain, v.latest.Hash, p.cfg.controller, "RoundsManager"); err != nil {
		return v, err
	}
	out, err := p.chain.Call(ctx, v.latest.Hash, v.rounds, "currentRound")
	if err != nil {
		return v, err
	}
	v.round = out[0].(*big.Int)
	return v, nil
}

// pick finds the payer's earliest ticket the node holds back only because
// an earlier ticket of the same payer is used on chain and not yet final.
// It returns nil when there is none, saying why.
func (p *pass) pick(ctx context.Context, v view, payer common.Address, rows []storedTicket) (*ticket, *storedTicket, error) {
	var mine []storedTicket
	for _, r := range rows {
		if strings.EqualFold(r.Payer, payer.Hex()) {
			mine = append(mine, r)
		}
	}
	if len(mine) == 0 {
		return nil, nil, nil
	}
	for _, r := range mine {
		switch r.phase() {
		case "prepared", "broadcast", "submitted":
			p.say("payer %s: skipped, the node is sending row %d", payer.Hex(), r.Seq)
			return nil, nil, nil
		}
	}
	var blocker *storedTicket
	for i, r := range mine {
		if r.phase() != "mined" && r.phase() != "awaiting_finality" {
			continue
		}
		h, ok := ticketHash(r)
		if !ok {
			p.say("payer %s row %d: skipped, the stored ticket does not decode", payer.Hex(), r.Seq)
			continue
		}
		live, err := p.unfinal(ctx, v, h)
		if err != nil {
			return nil, nil, err
		}
		if live {
			blocker = &mine[i]
			break
		}
	}
	if blocker == nil {
		p.say("payer %s: nothing held back (no earlier ticket used on chain and awaiting finality)", payer.Hex())
		return nil, nil, nil
	}
	// Every check but "unused": the row's own, the pass's view, and the
	// hash of a still-redeemable round, read once per round.
	var ready []*ticket
	hashes := map[int64]common.Hash{}
	for _, r := range mine {
		if r.Seq <= blocker.Seq || r.phase() != "" || r.Txs != 0 || r.HasTx != 0 || r.Redeemed != 0 {
			continue
		}
		tk, why := p.decode(r, payer)
		if tk == nil {
			p.say("payer %s row %d: refused, %s", payer.Hex(), r.Seq, why)
			continue
		}
		if why, err := p.onChain(ctx, v, tk, hashes); err != nil {
			return nil, nil, err
		} else if why != "" {
			p.say("payer %s row %d ticket %s: refused, %s", payer.Hex(), r.Seq, tk.hash.Hex(), why)
			continue
		}
		ready = append(ready, tk)
	}
	tk, err := p.firstUnused(ctx, v, payer, ready)
	if err != nil || tk == nil {
		return nil, nil, err
	}
	return tk, blocker, nil
}

// firstUnused spends at most maxScan Broker reads. In a long queue the
// helper's own redemptions form a prefix. Probe 0, 1, 3, 7, … and narrow
// the gap to the first unused row. A separate redeemer can leave holes.
func (p *pass) firstUnused(ctx context.Context, v view, payer common.Address, ready []*ticket) (*ticket, error) {
	reads := 0
	known := map[int]bool{}
	isUsed := func(i int) (bool, error) {
		if u, ok := known[i]; ok {
			return u, nil
		}
		reads++
		u, err := used(ctx, p.chain, v.latest.Hash, p.cfg.broker, ready[i].hash)
		if err == nil && u {
			p.say("payer %s row %d ticket %s: already used on chain; the node settles it", payer.Hex(), ready[i].row.Seq, ready[i].hash.Hex())
		}
		known[i] = u
		return u, err
	}
	last := -1 // the last index read used
	for i, step := 0, 1; len(ready) > maxScan && reads < maxScan; i, step = min(i+step, len(ready)-1), step*2 {
		u, err := isUsed(i)
		if err != nil {
			return nil, err
		}
		if !u {
			for i-last > 1 && reads < maxScan {
				mid := (last + i) / 2
				if u, err := isUsed(mid); err != nil {
					return nil, err
				} else if u {
					last = mid
				} else {
					i = mid
				}
			}
			return ready[i], nil
		}
		last = i
		if i == len(ready)-1 {
			break
		}
	}
	// Read small queues in order. For a long queue with no hit, spend the
	// remaining reads on skipped rows, varying the window across blocks.
	start := 0
	if len(ready) > maxScan {
		start = int(p.scanStart % uint64(len(ready)))
	}
	for j := 0; j < len(ready) && reads < maxScan; j++ {
		i := (start + j) % len(ready)
		if u, err := isUsed(i); err != nil {
			return nil, err
		} else if !u {
			return ready[i], nil
		}
	}
	return nil, nil
}

// unfinal is true when the ticket is used at the newest block and not at
// the finalized one: mined, and still waiting for finality.
func (p *pass) unfinal(ctx context.Context, v view, h common.Hash) (bool, error) {
	atLatest, err := used(ctx, p.chain, v.latest.Hash, p.cfg.broker, h)
	if err != nil || !atLatest {
		return false, err
	}
	atFinal, err := used(ctx, p.chain, v.final.Hash, p.cfg.broker, h)
	return !atFinal, err
}

// onChain checks what only the chain can say: the ticket's parameters have
// expired (so no new ticket can use its recipient random), and its
// creation round is real and still redeemable. "" means it passes. A
// round's hash is read once into hashes; only the rounds still
// redeemable, at most ticketValidity + 1, are read.
func (p *pass) onChain(ctx context.Context, v view, tk *ticket, hashes map[int64]common.Hash) (string, error) {
	if tk.expiry.Cmp(v.latest.L1) > 0 {
		return fmt.Sprintf("its parameters expire at L1 block %s, now %s", tk.expiry, v.latest.L1), nil
	}
	created := big.NewInt(tk.t.CreationRound)
	if v.round.Cmp(new(big.Int).Add(created, big.NewInt(ticketValidity))) > 0 {
		return fmt.Sprintf("its creation round %d has expired (round %s)", tk.t.CreationRound, v.round), nil
	}
	if created.Cmp(v.round) > 0 {
		return fmt.Sprintf("its creation round %d has not begun (round %s)", tk.t.CreationRound, v.round), nil
	}
	h, ok := hashes[tk.t.CreationRound]
	if !ok {
		out, err := p.chain.Call(ctx, v.latest.Hash, v.rounds, "blockHashForRound", created)
		if err != nil {
			return "", err
		}
		h = common.Hash(out[0].([32]byte))
		hashes[tk.t.CreationRound] = h
	}
	if h != tk.t.CreationRoundBlockHash || tk.t.CreationRoundBlockHash == (common.Hash{}) {
		return fmt.Sprintf("its creation round %d hash is not the chain's", tk.t.CreationRound), nil
	}
	return "", nil
}

// ticketHash is a stored row's ticket hash, as the Broker computes it.
func ticketHash(r storedTicket) (common.Hash, bool) {
	t, ok := toTicket(r)
	if !ok {
		return common.Hash{}, false
	}
	return t.Hash(), true
}

func toTicket(r storedTicket) (pm.Ticket, bool) {
	face, ok1 := hexInt(r.Face)
	prob, ok2 := hexInt(r.WinProb)
	if !ok1 || !ok2 || !common.IsHexAddress(r.Payer) || !common.IsHexAddress(r.Recipient) ||
		!isHash(r.RandHash) || !isHash(r.RoundHash) || r.Nonce < 0 || r.Nonce > 1<<32-1 || r.Round <= 0 {
		return pm.Ticket{}, false
	}
	return pm.Ticket{
		Recipient: common.HexToAddress(r.Recipient), PayerAddress: common.HexToAddress(r.Payer),
		FaceValue: face, WinProb: prob, TicketNonce: uint32(r.Nonce),
		RecipientRandHash: common.HexToHash(r.RandHash), CreationRound: r.Round,
		CreationRoundBlockHash: common.HexToHash(r.RoundHash),
	}, true
}

// decode checks a row without the chain. A refusal's reason names no
// secret field's value.
func (p *pass) decode(r storedTicket, payer common.Address) (*ticket, string) {
	t, ok := toTicket(r)
	if !ok {
		return nil, "the stored ticket does not decode"
	}
	if t.PayerAddress != payer {
		return nil, "the payer is not on the list"
	}
	if t.Recipient != p.cfg.node {
		return nil, "the recipient is not this node"
	}
	// Only catch up tickets in the testnet sponsor's price range.
	if !t.FaceValue.IsUint64() || t.FaceValue.Uint64() < 2 || t.FaceValue.Uint64() > 10_000_000 {
		return nil, "face value outside 2 to 10000000 micro-USDC"
	}
	if t.WinProb.Sign() <= 0 || t.WinProb.BitLen() > 256 {
		return nil, "the win probability is out of range"
	}
	expiry, ok := new(big.Int).SetString(r.Expiry, 10)
	if !ok || expiry.Sign() < 0 {
		return nil, "the parameters' expiration block does not decode"
	}
	sig, err := hex.DecodeString(r.Sig)
	if err != nil || len(sig) != 65 {
		return nil, "the signature is not 65 bytes"
	}
	rb, err := hex.DecodeString(r.Rand)
	if err != nil || len(rb) > 32 {
		return nil, "the recipient random does not decode"
	}
	rand32 := common.LeftPadBytes(rb, 32)
	if crypto.Keccak256Hash(rand32) != t.RecipientRandHash {
		return nil, "the recipient random does not match its hash"
	}
	hash := t.Hash()
	if !(pm.DefaultSigVerifier{}).Verify(t.PayerAddress, hash.Bytes(), sig) {
		return nil, "the signature is not the payer's"
	}
	if new(big.Int).SetBytes(crypto.Keccak256(sig, rand32)).Cmp(t.WinProb) >= 0 {
		return nil, "the ticket does not win"
	}
	return &ticket{row: r, t: t, hash: hash, sig: sig, rand: new(big.Int).SetBytes(rand32), expiry: expiry}, ""
}

// sendOne redeems one ticket: rechecks, simulates, caps the cost, sends,
// waits for the receipt and reads the Broker's FeeSettled for it.
func (p *pass) sendOne(ctx context.Context, tk *ticket, blocker *storedTicket) int {
	who := fmt.Sprintf("payer %s row %d ticket %s", tk.t.PayerAddress.Hex(), tk.row.Seq, tk.hash.Hex())
	// Read everything again, so that what the node did meanwhile counts.
	v, err := p.look(ctx)
	if err != nil {
		p.say("%s: could not recheck: %s", who, p.fail(err))
		return exitRetry
	}
	rows, err := p.readDB(ctx)
	if err != nil {
		p.say("%s: could not recheck: %s", who, err)
		return exitRetry
	}
	again, againBlocker, err := p.pick(ctx, v, tk.t.PayerAddress, rows)
	if err != nil {
		p.say("%s: could not recheck: %s", who, p.fail(err))
		return exitRetry
	}
	if again == nil || again.hash != tk.hash || againBlocker.Seq != blocker.Seq {
		p.say("%s: not sent, it is no longer eligible", who)
		return exitOK
	}
	from := p.cfg.operat
	latest, pending, err := p.chain.Nonces(ctx, from)
	if err != nil {
		p.say("%s: could not check the operator's nonce: %s", who, p.fail(err))
		return exitRetry
	}
	if pending != latest {
		p.say("%s: not sent, the operator has a pending transaction (nonce %d, pending %d)", who, latest, pending)
		return exitRetry
	}
	data, err := redeemData(tk)
	if err != nil {
		p.say("%s: %s", who, err)
		return exitFailed
	}
	code, err := p.chain.Simulate(ctx, from, p.cfg.broker, data)
	if err != nil {
		p.say("%s: could not simulate: %s", who, p.fail(err))
		return exitRetry
	}
	if code != "" {
		p.say("%s: not sent, the Broker would refuse it: %s", who, code)
		return exitFailed
	}
	gas, err := p.chain.Estimate(ctx, from, p.cfg.broker, data)
	if err != nil {
		p.say("%s: could not estimate gas: %s", who, p.fail(err))
		return exitRetry
	}
	gas += gas / gasHeadroom
	base, tip, err := p.chain.Fees(ctx)
	if err != nil {
		p.say("%s: could not read fees: %s", who, p.fail(err))
		return exitRetry
	}
	feeCap := new(big.Int).Add(new(big.Int).Mul(base, big.NewInt(2)), tip)
	cost := new(big.Int).Mul(feeCap, new(big.Int).SetUint64(gas))
	if cost.Cmp(p.cfg.maxCost) > 0 {
		p.say("%s: not sent, it could cost %s wei, above the cap of %s", who, cost, p.cfg.maxCost)
		return exitRetry
	}
	balance, err := p.chain.Balance(ctx, from)
	if err != nil {
		p.say("%s: could not read the operator's balance: %s", who, p.fail(err))
		return exitRetry
	}
	if need := new(big.Int).Add(cost, p.cfg.keep); balance.Cmp(need) < 0 {
		p.say("%s: not sent, the operator holds %s wei and needs %s (cost cap and the amount kept)", who, balance, need)
		return exitRetry
	}
	tx, err := types.SignNewTx(p.key, types.LatestSignerForChainID(p.cfg.chainID), &types.DynamicFeeTx{
		ChainID: p.cfg.chainID, Nonce: latest, GasTipCap: tip, GasFeeCap: feeCap, Gas: gas, To: &p.cfg.broker, Data: data,
	})
	if err != nil {
		p.say("%s: could not sign: %s", who, err)
		return exitFailed
	}
	if err := p.chain.SendTransaction(ctx, tx); err != nil {
		p.say("%s: send failed: %s", who, p.fail(err))
		return exitFailed
	}
	p.say("%s: sent %s (gas %d, fee cap %s wei)", who, tx.Hash().Hex(), gas, feeCap)
	receipt, err := p.wait(ctx, tx.Hash())
	if err != nil {
		p.say("%s: no receipt for %s: %s; the next pass refuses until it is mined", who, tx.Hash().Hex(), p.fail(err))
		return exitFailed
	}
	if receipt.Status != types.ReceiptStatusSuccessful {
		p.say("%s: %s reverted in block %s", who, tx.Hash().Hex(), receipt.BlockNumber)
		return exitFailed
	}
	gross, ok := feeSettled(receipt, p.cfg.broker, tk)
	if !ok {
		p.say("%s: %s succeeded but logged no FeeSettled for this ticket", who, tx.Hash().Hex())
		return exitFailed
	}
	p.say("%s: redeemed in %s, block %s, FeeSettled gross %s", who, tx.Hash().Hex(), receipt.BlockNumber, gross)
	return exitOK
}

func (p *pass) wait(ctx context.Context, h common.Hash) (*types.Receipt, error) {
	ctx, cancel := context.WithTimeout(ctx, p.cfg.receiptTimeout)
	defer cancel()
	for {
		r, err := p.chain.Receipt(ctx, h)
		if err == nil && r != nil {
			return r, nil
		}
		select {
		case <-ctx.Done():
			if err == nil {
				err = ctx.Err()
			}
			return nil, err
		case <-time.After(p.cfg.poll):
		}
	}
}

// brokerTicket is the Broker's Ticket struct, for packing.
type brokerTicket struct {
	Recipient         common.Address
	Sender            common.Address
	FaceValue         *big.Int
	WinProb           *big.Int
	SenderNonce       *big.Int
	RecipientRandHash [32]byte
	AuxData           []byte
}

func redeemData(tk *ticket) ([]byte, error) {
	return parsedABI.Pack("redeemWinningTicket", brokerTicket{
		Recipient: tk.t.Recipient, Sender: tk.t.PayerAddress, FaceValue: tk.t.FaceValue, WinProb: tk.t.WinProb,
		SenderNonce: new(big.Int).SetUint64(uint64(tk.t.TicketNonce)), RecipientRandHash: tk.t.RecipientRandHash,
		AuxData: tk.t.AuxData(),
	}, tk.sig, tk.rand)
}

// feeSettled finds the Broker's FeeSettled log for this ticket, to this
// node from this payer, and returns what it paid.
func feeSettled(r *types.Receipt, broker common.Address, tk *ticket) (*big.Int, bool) {
	ev := parsedABI.Events["FeeSettled"]
	for _, l := range r.Logs {
		if l.Address != broker || len(l.Topics) != 4 || l.Topics[0] != ev.ID ||
			l.Topics[2] != common.BytesToHash(tk.t.Recipient.Bytes()) || l.Topics[3] != common.BytesToHash(tk.t.PayerAddress.Bytes()) {
			continue
		}
		out, err := ev.Inputs.NonIndexed().Unpack(l.Data)
		if err != nil || len(out) != 5 {
			continue
		}
		if h, ok := out[0].([32]byte); ok && bytes.Equal(h[:], tk.hash[:]) {
			return out[1].(*big.Int), true
		}
	}
	return nil, false
}

func hexInt(s string) (*big.Int, bool) {
	b, err := hex.DecodeString(s)
	if err != nil || len(b) > 32 {
		return nil, false
	}
	return new(big.Int).SetBytes(b), true
}

func isHash(s string) bool {
	if len(s) != 66 || !strings.HasPrefix(s, "0x") {
		return false
	}
	_, err := hex.DecodeString(s[2:])
	return err == nil
}
