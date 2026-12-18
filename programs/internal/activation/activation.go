// Package activation is what lp2-activate and lp2-gas share: the request a
// node's two keys sign to claim their one grant of test gas, how it is
// signed and checked, and the networks a grant may be made on.
//
// Both keys, the node key and the operator key, make an EIP-191 personal
// signature (as eth_sign, cast wallet sign or personal_sign make it) over
// the same UTF-8 bytes:
//
//	lp2-activate:v1:<chainId>:<controller>:<node>:<operator>:<issuedAt>
//
// with chainId and issuedAt (Unix seconds) in decimal and the three
// addresses in lowercase 0x hex. The prefix keeps the signature from being
// taken for any other message the keys sign, such as a join.
package activation

import (
	"crypto/ecdsa"
	"errors"
	"fmt"
	"strings"

	"github.com/ethereum/go-ethereum/accounts"
	"github.com/ethereum/go-ethereum/common"
	"github.com/ethereum/go-ethereum/crypto"
)

// Window is how far, in seconds, a request's issuedAt may be from the
// service's clock.
const Window = 600

// MaxBody is the most bytes the service reads of a request.
const MaxBody = 2048

// Networks are the chains a grant may be made on: Arbitrum Sepolia and
// the local test chains. Any other chain is refused by both programs.
var Networks = map[uint64]string{
	421614: "Arbitrum Sepolia",
	31337:  "a local test chain",
	1337:   "a local test chain",
	474747: "the demo's local test chain",
}

// Public is whether chainID is a public network, as opposed to a local
// test chain.
func Public(chainID uint64) bool { return chainID == 421614 }

// Request is the body of POST /activate.
type Request struct {
	ChainID           uint64 `json:"chainId"`
	Controller        string `json:"controller"`
	Node              string `json:"node"`
	Operator          string `json:"operator"`
	IssuedAt          int64  `json:"issuedAt"`
	NodeSignature     string `json:"nodeSignature"`
	OperatorSignature string `json:"operatorSignature"`
}

// Message is the bytes both keys sign.
func Message(chainID uint64, controller, node, operator common.Address, issuedAt int64) []byte {
	return []byte(fmt.Sprintf("lp2-activate:v1:%d:%s:%s:%s:%d", chainID, lower(controller), lower(node), lower(operator), issuedAt))
}

func lower(a common.Address) string { return strings.ToLower(a.Hex()) }

// Sign is key's EIP-191 personal signature of msg: 65 bytes, r, s, then v
// as 27 or 28.
func Sign(key *ecdsa.PrivateKey, msg []byte) ([]byte, error) {
	sig, err := crypto.Sign(accounts.TextHash(msg), key)
	if err != nil {
		return nil, err
	}
	sig[64] += 27
	return sig, nil
}

// Signer recovers the address whose EIP-191 personal signature sig is of
// msg. v may be 27 or 28, or 0 or 1.
func Signer(msg, sig []byte) (common.Address, error) {
	if len(sig) != 65 {
		return common.Address{}, fmt.Errorf("a signature is 65 bytes, not %d", len(sig))
	}
	s := append([]byte(nil), sig...)
	if s[64] >= 27 {
		s[64] -= 27
	}
	if s[64] > 1 {
		return common.Address{}, errors.New("the signature's v is not 27 or 28")
	}
	pub, err := crypto.SigToPub(accounts.TextHash(msg), s)
	if err != nil {
		return common.Address{}, err
	}
	return crypto.PubkeyToAddress(*pub), nil
}

// Address parses a 0x address of 40 hex digits, in any case.
func Address(s string) (common.Address, bool) {
	if len(s) != 42 || !strings.HasPrefix(s, "0x") || !common.IsHexAddress(s) {
		return common.Address{}, false
	}
	return common.HexToAddress(s), true
}
