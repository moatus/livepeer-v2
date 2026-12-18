package main

import (
	"bytes"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/ethereum/go-ethereum/accounts/keystore"
	"github.com/ethereum/go-ethereum/common"
	"github.com/ethereum/go-ethereum/common/hexutil"
	"github.com/ethereum/go-ethereum/crypto"

	"lp2core/programs/internal/activation"
)

var controller = common.HexToAddress("0x00000000000000000000000000000000000000c0")

// keys writes two throwaway keystores and their password file.
func keys(t *testing.T) (node, operator, password string, n, o common.Address) {
	dir := t.TempDir()
	password = filepath.Join(dir, "password")
	os.WriteFile(password, []byte("test only\n"), 0o600)
	write := func(name string) (string, common.Address) {
		k, err := crypto.GenerateKey()
		if err != nil {
			t.Fatal(err)
		}
		blob, err := keystore.EncryptKey(&keystore.Key{Address: crypto.PubkeyToAddress(k.PublicKey), PrivateKey: k},
			"test only", 1<<4, 1) // a throwaway key: the cheapest scrypt
		if err != nil {
			t.Fatal(err)
		}
		p := filepath.Join(dir, name)
		os.WriteFile(p, blob, 0o600)
		return p, crypto.PubkeyToAddress(k.PublicKey)
	}
	node, n = write("node.json")
	operator, o = write("operator.json")
	return
}

func TestSignsWithBothKeysAndReadsTheAnswer(t *testing.T) {
	node, operator, password, n, o := keys(t)
	now := time.Unix(1_795_000_000, 0)
	var got activation.Request
	status := http.StatusOK
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		body, _ := io.ReadAll(r.Body)
		dec := json.NewDecoder(bytes.NewReader(body))
		dec.DisallowUnknownFields()
		if r.URL.Path != "/activate" || r.Method != http.MethodPost || dec.Decode(&got) != nil {
			t.Errorf("request %s %s %s", r.Method, r.URL.Path, body)
		}
		w.WriteHeader(status)
		w.Write([]byte(`{"status":"granted","code":"ALREADY_USED","detail":"line\nbreak"}`))
	}))
	defer srv.Close()
	args := []string{"--url", srv.URL + "/activate", "--chain-id", "31337", "--controller-address", controller.Hex(),
		"--node-key", node, "--operator-key", operator, "--password-file", password}
	var out bytes.Buffer
	if code := run(args, &out, func() time.Time { return now }); code != exitDone {
		t.Fatalf("exit %d: %s", code, out.String())
	}
	msg := activation.Message(31337, controller, n, o, now.Unix())
	for who, sig := range map[common.Address]string{n: got.NodeSignature, o: got.OperatorSignature} {
		b, _ := hexutil.Decode(sig)
		if signer, err := activation.Signer(msg, b); err != nil || signer != who {
			t.Errorf("signature recovers %s (%v), want %s", signer, err, who)
		}
	}
	if got.IssuedAt != now.Unix() || got.Node != strings.ToLower(n.Hex()) || got.Operator != strings.ToLower(o.Hex()) {
		t.Errorf("request %+v", got)
	}
	if strings.Contains(out.String(), got.NodeSignature) || strings.Count(out.String(), "\n") != 1 {
		t.Errorf("printed %q", out.String())
	}
	for st, want := range map[int]int{409: exitRefused, 400: exitRefused, 429: exitLater, 503: exitLater, 202: exitLater} {
		status = st
		out.Reset()
		if code := run(args, &out, func() time.Time { return now }); code != want {
			t.Errorf("HTTP %d: exit %d, want %d", st, code, want)
		}
	}
}

func TestRefusesOtherNetworksAndPlainHTTP(t *testing.T) {
	node, operator, password, _, _ := keys(t)
	for _, c := range [][]string{
		{"--url", "https://example.test/activate", "--chain-id", "1"},
		{"--url", "https://example.test/activate", "--chain-id", "42161"},
		{"--url", "http://example.test/activate", "--chain-id", "421614"},
		{"--url", "ftp://example.test/activate", "--chain-id", "421614"},
	} {
		var out bytes.Buffer
		args := append(c, "--controller-address", controller.Hex(), "--node-key", node, "--operator-key", operator, "--password-file", password)
		if code := run(args, &out, time.Now); code != exitUsage {
			t.Errorf("%v: exit %d (%s)", c, code, out.String())
		}
	}
	for _, ok := range []string{"https://example.test/activate", "http://127.0.0.1:35200/activate", "http://localhost/activate", "http://[::1]/activate"} {
		if _, err := checkURL(ok); err != nil {
			t.Errorf("%s: %v", ok, err)
		}
	}
}

func TestUnreachableIsTemporary(t *testing.T) {
	node, operator, password, _, _ := keys(t)
	var out bytes.Buffer
	args := []string{"--url", "http://127.0.0.1:35299/activate", "--chain-id", "421614", "--controller-address", controller.Hex(),
		"--node-key", node, "--operator-key", operator, "--password-file", password, "--timeout", "2s"}
	if code := run(args, &out, time.Now); code != exitLater {
		t.Errorf("exit %d: %s", code, out.String())
	}
}
