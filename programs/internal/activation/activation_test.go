package activation

import (
	"testing"

	"github.com/ethereum/go-ethereum/common"
	"github.com/ethereum/go-ethereum/crypto"
)

func TestMessageAndSignature(t *testing.T) {
	ctrl := common.HexToAddress("0x5FbDB2315678afecb367f032d93F642f64180aa3")
	node := common.HexToAddress("0x70997970C51812dc3A010C7d01b50e0d17dc79C8")
	op := common.HexToAddress("0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC")
	want := "lp2-activate:v1:421614:0x5fbdb2315678afecb367f032d93f642f64180aa3:0x70997970c51812dc3a010c7d01b50e0d17dc79c8:0x3c44cdddb6a900fa2b585dd299e03d12fa4293bc:1795000000"
	if got := string(Message(421614, ctrl, node, op, 1795000000)); got != want {
		t.Fatalf("message %q, want %q", got, want)
	}
	k, _ := crypto.GenerateKey()
	msg := Message(421614, ctrl, node, op, 1795000000)
	sig, err := Sign(k, msg)
	if err != nil || (sig[64] != 27 && sig[64] != 28) {
		t.Fatalf("sig v %d, %v", sig[64], err)
	}
	if a, err := Signer(msg, sig); err != nil || a != crypto.PubkeyToAddress(k.PublicKey) {
		t.Errorf("recovered %s, %v", a, err)
	}
	if a, _ := Signer(Message(421614, ctrl, op, node, 1795000000), sig); a == crypto.PubkeyToAddress(k.PublicKey) {
		t.Error("a signature of one pair recovers for the swapped pair")
	}
	if _, ok := Address("0x70997970c51812dc3a010c7d01b50e0d17dc79c"); ok {
		t.Error("a 39-digit address parsed")
	}
}
