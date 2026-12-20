package main

import (
	"crypto/ecdsa"
	"encoding/base64"
	"encoding/json"
	"io"
	"math/big"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/ethereum/go-ethereum/accounts"
	"github.com/ethereum/go-ethereum/common"
	"github.com/ethereum/go-ethereum/crypto"
	"github.com/livepeer/node/pm"
	"github.com/livepeer/node/pm/wire"
)

var node = common.HexToAddress("0x00000000000000000000000000000000000000a1")

// payment is a payment of one ticket to recipient, signed by key, with
// nonce, and the ticket's hash.
func payment(t *testing.T, key *ecdsa.PrivateKey, recipient common.Address, nonce uint32) (string, common.Hash) {
	t.Helper()
	payer := crypto.PubkeyToAddress(key.PublicKey)
	tk := pm.Ticket{Recipient: recipient, PayerAddress: payer, FaceValue: big.NewInt(1_000_000), WinProb: big.NewInt(5),
		TicketNonce: nonce, RecipientRandHash: common.HexToHash("0xaa"), CreationRound: 7, CreationRoundBlockHash: common.HexToHash("0xbb")}
	sig, err := crypto.Sign(accounts.TextHash(tk.Hash().Bytes()), key)
	if err != nil {
		t.Fatal(err)
	}
	sig[64] += 27
	p := wire.Payment{
		TicketParams: wire.TicketParams{Recipient: recipient.Bytes(), FaceValue: tk.FaceValue.Bytes(), WinProb: tk.WinProb.Bytes(),
			RecipientRandHash: tk.RecipientRandHash.Bytes(), Seed: []byte{1}, ExpirationBlock: []byte{9}},
		PayerAddress: payer.Bytes(),
		Expiration:   wire.ExpirationParams{CreationRound: 7, CreationRoundBlockHash: tk.CreationRoundBlockHash.Bytes()},
		PayerParams:  []wire.TicketPayerParams{{TicketNonce: nonce, Sig: sig}},
	}
	return base64.StdEncoding.EncodeToString(wire.EncodePayment(p)), tk.Hash()
}

type lines struct {
	mu  sync.Mutex
	got []line
}

func (l *lines) add(x line) error {
	l.mu.Lock()
	defer l.mu.Unlock()
	l.got = append(l.got, x)
	return nil
}

// all is the lines written, once a moment has passed for one to be
// written after its answer was sent.
func (l *lines) all() []line {
	time.Sleep(50 * time.Millisecond)
	l.mu.Lock()
	defer l.mu.Unlock()
	return append([]line(nil), l.got...)
}

// seen is what the fake node was sent.
type seen struct {
	method, uri, body string
	header            http.Header
}

// fakeNode answers as the test says, and keeps what it was sent.
func fakeNode(t *testing.T, answer func(w http.ResponseWriter, r *http.Request)) (*httptest.Server, *[]seen) {
	var mu sync.Mutex
	var got []seen
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		b, _ := io.ReadAll(r.Body)
		mu.Lock()
		got = append(got, seen{r.Method, r.RequestURI, string(b), r.Header.Clone()})
		mu.Unlock()
		answer(w, r)
	}))
	t.Cleanup(srv.Close)
	return srv, &got
}

func nodeError(w http.ResponseWriter, status int, msg string) {
	b, _ := json.Marshal(map[string]string{"error": msg})
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	w.Write(b)
}

func front(t *testing.T, upstream string) (*httptest.Server, *lines) {
	u, err := loopback(upstream)
	if err != nil {
		t.Fatal(err)
	}
	l := &lines{}
	srv := httptest.NewServer(newObserver(u, node, l, nil))
	t.Cleanup(srv.Close)
	return srv, l
}

func send(t *testing.T, method, target string, body string, header map[string]string) (int, string) {
	t.Helper()
	req, _ := http.NewRequest(method, target, strings.NewReader(body))
	for k, v := range header {
		req.Header.Set(k, v)
	}
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	b, _ := io.ReadAll(resp.Body)
	return resp.StatusCode, string(b)
}

func paidHeaders(pay string, payer common.Address) map[string]string {
	return map[string]string{"Livepeer-Payment": pay, "Livepeer-Segment": "c2Vn", "Livepeer-Payer-Address": payer.Hex()}
}

func TestOnlyTheNodesPublicRoutesPassOn(t *testing.T) {
	up, got := fakeNode(t, func(w http.ResponseWriter, r *http.Request) { w.Write([]byte(`[]`)) })
	obs, l := front(t, up.URL)
	for _, c := range []struct{ method, path string }{
		{"POST", "/runners/heartbeat"}, {"POST", "/runner/light/session/s1/stop"}, {"POST", "/apps/light/session"},
		{"POST", "/apps/light/session/s1/app"}, {"POST", "/refresh-payment"}, {"GET", "/ai/trickle/x"},
		{"GET", "/proxy/p1"}, {"POST", "/run/p1"}, {"GET", "/apps/light/app"}, {"POST", "/apps/other/app"},
		{"POST", "/apps/light/app/../x"}, {"POST", "/apps/light/app/a%2F..%2Fb"}, {"POST", "/apps/light/app//x"},
		{"POST", "/discovery"}, {"GET", "/metrics"}, {"GET", "/"}, {"POST", "/apps/light/apps"},
		{"POST", "/apps/light/app/" + strings.Repeat("a", maxPath)},
	} {
		if code, _ := send(t, c.method, obs.URL+c.path, "", nil); code != 404 {
			t.Errorf("%s %s: HTTP %d, want 404", c.method, c.path, code)
		}
	}
	if len(*got) != 0 {
		t.Fatalf("closed routes reached the node: %+v", *got)
	}
	for _, c := range []struct{ method, path string }{
		{"GET", "/discovery"}, {"HEAD", "/discovery"}, {"POST", "/apps/light/app"}, {"POST", "/apps/light/app/"},
		{"POST", "/apps/media/app/v1/frame"}, {"POST", "/apps/light/app/hello?x=1"},
	} {
		if code, _ := send(t, c.method, obs.URL+c.path, "", nil); code != 200 {
			t.Errorf("%s %s: HTTP %d, want 200", c.method, c.path, code)
		}
	}
	if len(*got) != 6 || (*got)[5].uri != "/apps/light/app/hello?x=1" {
		t.Fatalf("the node was sent %+v", *got)
	}
	if len(l.all()) != 0 {
		t.Fatalf("unpaid requests were recorded: %+v", l.all())
	}
}

func TestAPaidJobIsPassedOnUnchangedAndRecorded(t *testing.T) {
	up, got := fakeNode(t, func(w http.ResponseWriter, r *http.Request) {
		time.Sleep(20 * time.Millisecond)
		w.Header().Set("Content-Type", "application/json")
		w.Write([]byte(`{"ok":true,"echo":"secret words"}`))
	})
	obs, l := front(t, up.URL)
	key, _ := crypto.GenerateKey()
	payer := crypto.PubkeyToAddress(key.PublicKey)
	pay, hash := payment(t, key, node, 1)
	code, body := send(t, "POST", obs.URL+"/apps/light/app/echo?q=private", `{"text":"secret words"}`, paidHeaders(pay, payer))
	if code != 200 || body != `{"ok":true,"echo":"secret words"}` {
		t.Fatalf("answer: %d %s", code, body)
	}
	s := (*got)[0]
	if s.uri != "/apps/light/app/echo?q=private" || s.body != `{"text":"secret words"}` || s.header.Get("Livepeer-Payment") != pay ||
		s.header.Get("Livepeer-Segment") != "c2Vn" || s.header.Get("Livepeer-Payer-Address") != payer.Hex() {
		t.Fatalf("the node was sent %+v", s)
	}
	all := l.all()
	if len(all) != 1 {
		t.Fatalf("lines: %+v", all)
	}
	x := all[0]
	if !regexp.MustCompile(`^[0-9a-f]{32}$`).MatchString(x.ID) || x.Kind != "relay" || x.Worker != "light" ||
		x.Node != strings.ToLower(node.Hex()) || x.Payer != strings.ToLower(payer.Hex()) || x.Ticket != strings.ToLower(hash.Hex()) ||
		x.Status != 200 || x.Latency < 20 || x.Source != "node" || x.Via != "Orchestrator" {
		t.Fatalf("line: %+v", x)
	}
	if _, err := time.Parse(time.RFC3339, x.At); err != nil {
		t.Fatalf("at %q: %v", x.At, err)
	}
	raw, _ := json.Marshal(x)
	for _, private := range []string{"secret", "private", "echo", pay[:20], "c2Vn"} {
		if strings.Contains(string(raw), private) {
			t.Fatalf("the line holds %q: %s", private, raw)
		}
	}
}

func TestWhatIsRecorded(t *testing.T) {
	key, _ := crypto.GenerateKey()
	other, _ := crypto.GenerateKey()
	payer := crypto.PubkeyToAddress(key.PublicKey)
	runnerFailed := func(w http.ResponseWriter, _ *http.Request) {
		w.Header().Set("Content-Type", "text/plain")
		w.WriteHeader(500)
		w.Write([]byte("boom"))
	}
	runnerJSONError := func(w http.ResponseWriter, _ *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		w.Header().Set("Server", "BaseHTTP/0.6 Python/3.12")
		w.WriteHeader(400)
		w.Write([]byte(`{"error": "stale"}`))
	}
	for _, c := range []struct {
		name     string
		answer   func(http.ResponseWriter, *http.Request)
		recorded int // the status written, 0 for no line
	}{
		{"the node refuses the payment", func(w http.ResponseWriter, _ *http.Request) { nodeError(w, 403, "invalid payment") }, 0},
		{"the node's price changed", func(w http.ResponseWriter, _ *http.Request) {
			nodeError(w, 409, "runner price changed; request a new payment challenge")
		}, 0},
		{"the node is at capacity", func(w http.ResponseWriter, _ *http.Request) { nodeError(w, 503, "server busy") }, 0},
		{"the node took the payment and the balance was short", func(w http.ResponseWriter, _ *http.Request) {
			nodeError(w, 402, "insufficient payment balance")
		}, 402},
		{"the runner could not be reached", func(w http.ResponseWriter, _ *http.Request) {
			nodeError(w, 502, "runner destination unavailable")
		}, 502},
		{"the runner failed", runnerFailed, 500},
		{"the runner answered an error of its own", runnerJSONError, 400},
	} {
		up, _ := fakeNode(t, c.answer)
		obs, l := front(t, up.URL)
		pay, _ := payment(t, key, node, 1)
		code, _ := send(t, "POST", obs.URL+"/apps/media/app", "{}", paidHeaders(pay, payer))
		all := l.all()
		switch {
		case c.recorded == 0 && len(all) != 0:
			t.Errorf("%s (HTTP %d): recorded %+v", c.name, code, all)
		case c.recorded != 0 && (len(all) != 1 || all[0].Status != c.recorded || all[0].Kind != "media"):
			t.Errorf("%s (HTTP %d): recorded %+v, want one media line of status %d", c.name, code, all, c.recorded)
		}
	}

	up, got := fakeNode(t, func(w http.ResponseWriter, _ *http.Request) { w.Write([]byte("ok")) })
	obs, l := front(t, up.URL)
	toOther, _ := payment(t, key, common.HexToAddress("0x00000000000000000000000000000000000000b2"), 1)
	forged, _ := payment(t, other, node, 1)
	raw, _ := base64.StdEncoding.DecodeString(forged)
	d, _ := wire.DecodePayment(raw)
	d.PayerAddress = payer.Bytes()
	forged = base64.StdEncoding.EncodeToString(wire.EncodePayment(d))
	good, _ := payment(t, key, node, 2)
	for name, h := range map[string]map[string]string{
		"a ticket for another node":        paidHeaders(toOther, payer),
		"a ticket not signed by its payer": paidHeaders(forged, payer),
		"no segment":                       {"Livepeer-Payment": good},
		"a payment that does not decode":   paidHeaders("AAAA", payer),
	} {
		if code, _ := send(t, "POST", obs.URL+"/apps/light/app", "{}", h); code != 200 {
			t.Errorf("%s: not passed on as it came: HTTP %d", name, code)
		}
		if n := len(l.all()); n != 0 {
			t.Fatalf("%s: recorded %+v", name, l.all())
		}
	}
	if len(*got) != 4 {
		t.Fatalf("the node was sent %d of 4", len(*got))
	}
	// The node takes a paid request whatever payer the header names; the
	// line names the payer that signed.
	send(t, "POST", obs.URL+"/apps/light/app", "{}", paidHeaders(good, crypto.PubkeyToAddress(other.PublicKey)))
	send(t, "POST", obs.URL+"/apps/light/app", "{}", paidHeaders(good, payer))
	if all := l.all(); len(all) != 1 || all[0].Payer != strings.ToLower(payer.Hex()) {
		t.Fatalf("one ticket sent twice: %+v", all)
	}
}

func TestNoAnswerFromTheNodeIsNotRecorded(t *testing.T) {
	up, _ := fakeNode(t, nil)
	addr := up.URL
	up.Close()
	obs, l := front(t, addr)
	key, _ := crypto.GenerateKey()
	pay, _ := payment(t, key, node, 1)
	if code, _ := send(t, "POST", obs.URL+"/apps/light/app", "{}", paidHeaders(pay, crypto.PubkeyToAddress(key.PublicKey))); code != 502 {
		t.Fatalf("HTTP %d, want 502", code)
	}
	if len(l.all()) != 0 {
		t.Fatalf("recorded %+v", l.all())
	}
}

func TestATooLargeBodyIsRefused(t *testing.T) {
	up, got := fakeNode(t, func(w http.ResponseWriter, _ *http.Request) { w.Write([]byte("ok")) })
	obs, _ := front(t, up.URL)
	if code, _ := send(t, "POST", obs.URL+"/apps/light/app", strings.Repeat("x", maxBody+1), nil); code != 413 {
		t.Fatalf("HTTP %d, want 413", code)
	}
	if len(*got) != 0 {
		t.Fatal("the node was sent it")
	}
}

func TestSetup(t *testing.T) {
	act := filepath.Join(t.TempDir(), "activity.jsonl")
	if _, err := setup("0.0.0.0:8935", "http://127.0.0.1:18935", node.Hex(), act, ""); err != nil {
		t.Fatal(err)
	}
	if _, err := setup("0.0.0.0:8935", "http://[::1]:18935/", node.Hex(), act, ""); err != nil {
		t.Fatal(err)
	}
	for _, up := range []string{"http://10.0.0.1:18935", "http://localhost:18935", "https://127.0.0.1:18935", "http://127.0.0.1",
		"http://127.0.0.1:18935/x", "http://u:p@127.0.0.1:18935", "http://127.0.0.1:18935?x=1", "127.0.0.1:18935"} {
		if _, err := setup("0.0.0.0:8935", up, node.Hex(), act, ""); err == nil {
			t.Errorf("--upstream %s was taken", up)
		}
	}
	for _, n := range []string{"", "0x12", "a1" + strings.Repeat("0", 38)} {
		if _, err := setup("0.0.0.0:8935", "http://127.0.0.1:18935", n, act, ""); err == nil {
			t.Errorf("--node %q was taken", n)
		}
	}
}

func TestTheFileGetsWholeLines(t *testing.T) {
	path := filepath.Join(t.TempDir(), "activity.jsonl")
	f := &file{path: path}
	var wg sync.WaitGroup
	for i := 0; i < 50; i++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			f.add(line{ID: newID(), Kind: "relay"})
		}()
	}
	wg.Wait()
	b, _ := os.ReadFile(path)
	rows := strings.Split(strings.TrimSuffix(string(b), "\n"), "\n")
	if len(rows) != 50 {
		t.Fatalf("%d lines", len(rows))
	}
	for _, r := range rows {
		var l line
		if err := json.Unmarshal([]byte(r), &l); err != nil {
			t.Fatalf("%q: %v", r, err)
		}
	}
}
