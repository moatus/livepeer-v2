// lp2-receipt reads, on its standard input, the JSON a payer's signer
// answers a payment request with, and prints the one ticket that payment
// carries:
//
//	{"hash": "0x…", "recipient": "0x…", "payer": "0x…", "face": 20000, "round": 12}
//
// hash is the ticket's hash, the one the Broker's FeeSettled event names when
// the node redeems it, so a paid call and its settlement can be matched from
// the payer's side alone. It holds no key and reads no chain. An answer that
// does not carry exactly one signed ticket is an error: exit 1, saying why.
package main

import (
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math/big"
	"os"

	"github.com/ethereum/go-ethereum/common"
	"github.com/livepeer/node/pm"
	"github.com/livepeer/node/pm/wire"
)

// receipt is the ticket as it is printed.
type receipt struct {
	Hash      string   `json:"hash"`
	Recipient string   `json:"recipient"`
	Payer     string   `json:"payer"`
	Face      *big.Int `json:"face"`
	Round     int64    `json:"round"`
}

func read(r io.Reader) (*receipt, error) {
	var answer struct {
		Payment string `json:"payment"`
	}
	if err := json.NewDecoder(r).Decode(&answer); err != nil {
		return nil, fmt.Errorf("not a signer's answer: %w", err)
	}
	raw, err := base64.StdEncoding.DecodeString(answer.Payment)
	if err != nil {
		return nil, fmt.Errorf("the payment is not base64: %w", err)
	}
	paid, err := wire.DecodePayment(raw)
	if err != nil {
		return nil, fmt.Errorf("the payment does not decode: %w", err)
	}
	if n := len(paid.PayerParams); n != 1 {
		return nil, fmt.Errorf("the payment carries %d tickets, not one", n)
	}
	terms, one, made := paid.TicketParams, paid.PayerParams[0], paid.Expiration
	if len(one.Sig) != 65 || made.CreationRound <= 0 {
		return nil, errors.New("the ticket is not signed or names no round")
	}
	ticket := pm.Ticket{
		Recipient: common.BytesToAddress(terms.Recipient), PayerAddress: common.BytesToAddress(paid.PayerAddress),
		FaceValue: new(big.Int).SetBytes(terms.FaceValue), WinProb: new(big.Int).SetBytes(terms.WinProb),
		TicketNonce: one.TicketNonce, RecipientRandHash: common.BytesToHash(terms.RecipientRandHash),
		CreationRound: made.CreationRound, CreationRoundBlockHash: common.BytesToHash(made.CreationRoundBlockHash),
	}
	return &receipt{Hash: ticket.Hash().Hex(), Recipient: ticket.Recipient.Hex(), Payer: ticket.PayerAddress.Hex(),
		Face: ticket.FaceValue, Round: ticket.CreationRound}, nil
}

func main() {
	got, err := read(os.Stdin)
	if err != nil {
		fmt.Fprintln(os.Stderr, "lp2-receipt:", err)
		os.Exit(1)
	}
	json.NewEncoder(os.Stdout).Encode(got)
}
