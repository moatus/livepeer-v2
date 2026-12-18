// lp2-receipt reads, on its standard input, the JSON a payer's signer
// answers a payment request with, and prints the one ticket that payment
// carries:
//
//	{"hash": "0x…", "recipient": "0x…", "payer": "0x…", "face": 20000, "round": 12}
//
// hash is the ticket's hash, the one the Broker's FeeSettled event names when
// the node redeems it, so a paid call and its settlement can be matched from
// the payer's side alone. It holds no key and reads no chain. An answer that
// does not carry exactly one ticket signed by its payer is an error: exit 1, saying why.
package main

import (
	"encoding/json"
	"fmt"
	"io"
	"math/big"
	"os"

	"lp2core/programs/internal/ticket"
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
	t, err := ticket.Read(answer.Payment)
	if err != nil {
		return nil, err
	}
	return &receipt{Hash: t.Hash.Hex(), Recipient: t.Recipient.Hex(), Payer: t.Payer.Hex(), Face: t.Face, Round: t.Round}, nil
}

func main() {
	got, err := read(os.Stdin)
	if err != nil {
		fmt.Fprintln(os.Stderr, "lp2-receipt:", err)
		os.Exit(1)
	}
	json.NewEncoder(os.Stdout).Encode(got)
}
