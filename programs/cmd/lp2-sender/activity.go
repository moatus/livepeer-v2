package main

import (
	"crypto/rand"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"math/big"
	"os"
	"strings"
	"sync"
	"syscall"
	"time"

	"github.com/ethereum/go-ethereum/common"
	"github.com/livepeer/node/pm"
	"github.com/livepeer/node/pm/wire"
)

// activity appends a line for each paid request the sender sends to the
// file --activity names, in the form lp2-explorer's Activity page reads:
//
//	{"id": "<32 hex>", "at": "<RFC 3339>", "kind": "relay", "node": "0x…", "payer": "0x…",
//	 "ticket": "0x…", "latency_ms": 412, "status": 200, "source": "script", "worker": "light"}
//
// ticket is the hash of the one ticket the request carried, the hash the
// Broker's FeeSettled event names when the node redeems it, read from the
// signed payment itself. status is the node's HTTP status, 0 when it gave
// none (the connection failed or the attempt ran out of time), and worker,
// the runner's app, is written only with a 2xx. No request or answer body,
// header, URL or payment is written. Each line is one write to a file
// opened for appending, so a line never interleaves with another's.
type activity struct {
	mu     sync.Mutex
	path   string
	payer  common.Address
	worker string
	now    func() time.Time
}

// openActivity checks that path can be appended to: a regular file, or
// none yet, in a folder that exists.
func openActivity(path string, payer common.Address, worker string) (*activity, error) {
	a := &activity{path: path, payer: payer, worker: worker, now: time.Now}
	f, err := a.open()
	if err != nil {
		return nil, fmt.Errorf("--activity %s: %w", path, err)
	}
	return a, f.Close()
}

func (a *activity) open() (*os.File, error) {
	f, err := os.OpenFile(a.path, os.O_WRONLY|os.O_APPEND|os.O_CREATE|syscall.O_NOFOLLOW, 0o644)
	if err != nil {
		return nil, err
	}
	if info, err := f.Stat(); err != nil || !info.Mode().IsRegular() {
		f.Close()
		return nil, errors.New("not a regular file")
	}
	return f, nil
}

// ticket is the hash of the one ticket a signed payment carries. The
// payment must carry exactly one signed ticket, paying node, from the
// sender's payer: otherwise the request is not sent, so every line names
// a ticket that is this payer's to this node.
func (a *activity) ticket(payment string, node common.Address) (common.Hash, error) {
	raw, err := base64.StdEncoding.DecodeString(payment)
	if err != nil {
		return common.Hash{}, fmt.Errorf("the payment is not base64: %w", err)
	}
	paid, err := wire.DecodePayment(raw)
	if err != nil {
		return common.Hash{}, fmt.Errorf("the payment does not decode: %w", err)
	}
	if n := len(paid.PayerParams); n != 1 {
		return common.Hash{}, fmt.Errorf("the payment carries %d tickets, not one", n)
	}
	terms, one, made := paid.TicketParams, paid.PayerParams[0], paid.Expiration
	if len(one.Sig) != 65 || made.CreationRound <= 0 || len(terms.Recipient) != common.AddressLength ||
		len(paid.PayerAddress) != common.AddressLength {
		return common.Hash{}, errors.New("the ticket is not signed, names no round, or names no recipient or payer")
	}
	t := pm.Ticket{
		Recipient: common.BytesToAddress(terms.Recipient), PayerAddress: common.BytesToAddress(paid.PayerAddress),
		FaceValue: new(big.Int).SetBytes(terms.FaceValue), WinProb: new(big.Int).SetBytes(terms.WinProb),
		TicketNonce: one.TicketNonce, RecipientRandHash: common.BytesToHash(terms.RecipientRandHash),
		CreationRound: made.CreationRound, CreationRoundBlockHash: common.BytesToHash(made.CreationRoundBlockHash),
	}
	if t.Recipient != node || t.PayerAddress != a.payer {
		return common.Hash{}, fmt.Errorf("the ticket pays %s from %s, not %s from %s", t.Recipient, t.PayerAddress, node, a.payer)
	}
	return t.Hash(), nil
}

// record appends the line of one paid request.
func (a *activity) record(node common.Address, ticket common.Hash, status int, latency time.Duration) error {
	var id [16]byte
	if _, err := rand.Read(id[:]); err != nil {
		return err
	}
	line := map[string]any{"id": hex.EncodeToString(id[:]), "at": a.now().UTC().Format(time.RFC3339), "kind": "relay",
		"node": strings.ToLower(node.Hex()), "payer": strings.ToLower(a.payer.Hex()), "ticket": ticket.Hex(),
		"latency_ms": latency.Milliseconds(), "status": status, "source": "script"}
	if status/100 == 2 {
		line["worker"] = a.worker
	}
	b, err := json.Marshal(line)
	if err != nil {
		return err
	}
	a.mu.Lock()
	defer a.mu.Unlock()
	f, err := a.open()
	if err != nil {
		return err
	}
	if _, err := f.Write(append(b, '\n')); err != nil {
		f.Close()
		return err
	}
	return f.Close()
}
