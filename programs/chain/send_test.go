package chain

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"sync"
	"testing"

	"github.com/ethereum/go-ethereum/accounts/abi/bind"
	"github.com/ethereum/go-ethereum/common"
	"github.com/ethereum/go-ethereum/crypto"
)

// Send refuses a destination that holds no code, as the binding does when
// it estimates the gas itself, and sends nothing: a chain estimates a call
// to such an address as a plain transfer, which would succeed without
// running the method.
func TestSendRefusesADestinationWithNoCode(t *testing.T) {
	var mu sync.Mutex
	var asked []string
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		var req struct {
			ID     json.RawMessage `json:"id"`
			Method string          `json:"method"`
		}
		if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
			http.Error(w, err.Error(), http.StatusBadRequest)
			return
		}
		mu.Lock()
		asked = append(asked, req.Method)
		mu.Unlock()
		result := map[string]string{
			"eth_chainId":     `"0x7a69"`,
			"eth_getCode":     `"0x"`,
			"eth_estimateGas": `"0x5208"`,
		}[req.Method]
		if result == "" {
			// Anything further (a nonce, a fee, the send itself) is
			// answered so that the send would go through.
			result = `"0x1"`
		}
		w.Header().Set("Content-Type", "application/json")
		w.Write([]byte(`{"jsonrpc":"2.0","id":` + string(req.ID) + `,"result":` + result + `}`))
	}))
	defer srv.Close()

	key, err := crypto.GenerateKey()
	if err != nil {
		t.Fatal(err)
	}
	ctx := context.Background()
	s, err := Open(ctx, srv.URL, key)
	if err != nil {
		t.Fatal(err)
	}
	_, err = s.Send(ctx, common.HexToAddress("0x00000000000000000000000000000000000000aa"), "register")
	mu.Lock()
	defer mu.Unlock()
	for _, m := range asked {
		if m == "eth_estimateGas" || m == "eth_sendRawTransaction" {
			t.Errorf("Send asked %s of an address with no code (asked %v)", m, asked)
		}
	}
	if !errors.Is(err, bind.ErrNoCode) {
		t.Errorf("Send to an address with no code: got %v, want %v", err, bind.ErrNoCode)
	}
}
