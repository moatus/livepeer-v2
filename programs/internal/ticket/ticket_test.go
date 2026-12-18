package ticket

import (
	"crypto/ecdsa"
	"encoding/base64"
	"math/big"
	"strings"
	"testing"

	"github.com/ethereum/go-ethereum/accounts"
	"github.com/ethereum/go-ethereum/common"
	"github.com/ethereum/go-ethereum/crypto"
	"github.com/livepeer/node/pm"
	"github.com/livepeer/node/pm/wire"
)

// payment is a payment of n tickets to recipient, each signed by key, with
// its round in the payment's own expiration or, with inTerms, in the
// ticket terms' copy only.
func payment(t *testing.T, key *ecdsa.PrivateKey, recipient common.Address, n int, inTerms bool) (string, common.Hash) {
	t.Helper()
	payer := crypto.PubkeyToAddress(key.PublicKey)
	made := wire.ExpirationParams{CreationRound: 7, CreationRoundBlockHash: common.HexToHash("0xbb").Bytes()}
	terms := wire.TicketParams{Recipient: recipient.Bytes(), FaceValue: big.NewInt(1_000_000).Bytes(),
		WinProb: big.NewInt(5).Bytes(), RecipientRandHash: common.HexToHash("0xaa").Bytes(), Seed: []byte{1}, ExpirationBlock: []byte{9}}
	p := wire.Payment{TicketParams: terms, PayerAddress: payer.Bytes(), ExpectedPrice: wire.PriceInfo{PricePerUnit: 1, UnitsPerPrice: 1}}
	if inTerms {
		p.TicketParams.Expiration = made
	} else {
		p.Expiration = made
	}
	var first common.Hash
	for i := 0; i < n; i++ {
		tk := pm.Ticket{Recipient: recipient, PayerAddress: payer, FaceValue: big.NewInt(1_000_000), WinProb: big.NewInt(5),
			TicketNonce: uint32(i + 1), RecipientRandHash: common.HexToHash("0xaa"), CreationRound: 7,
			CreationRoundBlockHash: common.HexToHash("0xbb")}
		sig, err := crypto.Sign(accounts.TextHash(tk.Hash().Bytes()), key)
		if err != nil {
			t.Fatal(err)
		}
		sig[64] += 27
		if i == 0 {
			first = tk.Hash()
		}
		p.PayerParams = append(p.PayerParams, wire.TicketPayerParams{TicketNonce: uint32(i + 1), Sig: sig})
	}
	return base64.StdEncoding.EncodeToString(wire.EncodePayment(p)), first
}

func TestRead(t *testing.T) {
	key, _ := crypto.GenerateKey()
	other, _ := crypto.GenerateKey()
	node := common.HexToAddress("0x00000000000000000000000000000000000000a1")
	for _, inTerms := range []bool{false, true} {
		pay, hash := payment(t, key, node, 1, inTerms)
		got, err := Read(pay)
		if err != nil {
			t.Fatalf("one signed ticket (round in terms %v): %v", inTerms, err)
		}
		if got.Hash != hash || got.Recipient != node || got.Payer != crypto.PubkeyToAddress(key.PublicKey) ||
			got.Face.Int64() != 1_000_000 || got.Round != 7 {
			t.Fatalf("read %+v, want hash %s", got, hash)
		}
	}
	two, _ := payment(t, key, node, 2, false)
	// A ticket signed by another key than the payer it names.
	forged := func() string {
		p, _ := payment(t, other, node, 1, false)
		raw, _ := base64.StdEncoding.DecodeString(p)
		d, _ := wire.DecodePayment(raw)
		d.PayerAddress = crypto.PubkeyToAddress(key.PublicKey).Bytes()
		return base64.StdEncoding.EncodeToString(wire.EncodePayment(d))
	}()
	for name, c := range map[string]struct{ payment, want string }{
		"two tickets":   {two, "carries 2 tickets"},
		"not base64":    {"!!", "not base64"},
		"forged":        {forged, "not signed by the payer"},
		"no tickets":    {base64.StdEncoding.EncodeToString(wire.EncodePayment(wire.Payment{})), "carries 0 tickets"},
		"far too large": {strings.Repeat("A", MaxPayment+4), "too long"},
	} {
		if _, err := Read(c.payment); err == nil || !strings.Contains(err.Error(), c.want) {
			t.Errorf("%s: got %v, want an error saying %q", name, err, c.want)
		}
	}
}
