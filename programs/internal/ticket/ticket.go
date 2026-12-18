// Package ticket reads the one ticket a payment carries: the base64
// Livepeer-Payment a payer's signer makes and a node is sent. It holds no
// key and reads no chain, so what it says is the payer's word, checked only
// as far as the payment itself can check it: one ticket, signed by the payer
// it names, in a round.
package ticket

import (
	"encoding/base64"
	"errors"
	"fmt"
	"math/big"

	"github.com/ethereum/go-ethereum/common"
	"github.com/livepeer/node/pm"
	"github.com/livepeer/node/pm/wire"
)

// Ticket is what a payment's one ticket says. Hash is the hash the Broker's
// FeeSettled event names when the node redeems it.
type Ticket struct {
	Hash      common.Hash
	Recipient common.Address
	Payer     common.Address
	Face      *big.Int
	Round     int64
}

// MaxPayment is the longest payment, in base64, that is read.
const MaxPayment = 64 << 10

// Read reads a payment that carries exactly one ticket, whose signature is
// the payer's own. Anything else is an error saying why.
func Read(payment string) (*Ticket, error) {
	if len(payment) > MaxPayment {
		return nil, errors.New("the payment is too long")
	}
	raw, err := base64.StdEncoding.DecodeString(payment)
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
	terms, one := paid.TicketParams, paid.PayerParams[0]
	// The node takes the round from either copy of the expiration, the
	// payment's own first (orchestrator.authenticatePayment).
	made := paid.Expiration
	if made.CreationRound == 0 && len(made.CreationRoundBlockHash) == 0 {
		made = terms.Expiration
	}
	if len(terms.Recipient) != common.AddressLength || len(paid.PayerAddress) != common.AddressLength {
		return nil, errors.New("the ticket names no recipient or payer")
	}
	if len(one.Sig) != 65 || made.CreationRound <= 0 {
		return nil, errors.New("the ticket is not signed or names no round")
	}
	t := pm.Ticket{
		Recipient: common.BytesToAddress(terms.Recipient), PayerAddress: common.BytesToAddress(paid.PayerAddress),
		FaceValue: new(big.Int).SetBytes(terms.FaceValue), WinProb: new(big.Int).SetBytes(terms.WinProb),
		TicketNonce: one.TicketNonce, RecipientRandHash: common.BytesToHash(terms.RecipientRandHash),
		CreationRound: made.CreationRound, CreationRoundBlockHash: common.BytesToHash(made.CreationRoundBlockHash),
	}
	hash := t.Hash()
	if !(pm.DefaultSigVerifier{}).Verify(t.PayerAddress, hash.Bytes(), one.Sig) {
		return nil, errors.New("the ticket is not signed by the payer it names")
	}
	return &Ticket{Hash: hash, Recipient: t.Recipient, Payer: t.PayerAddress, Face: t.FaceValue, Round: t.CreationRound}, nil
}
