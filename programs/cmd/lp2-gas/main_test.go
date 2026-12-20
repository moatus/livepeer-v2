package main

import (
	"bytes"
	"context"
	"crypto/ecdsa"
	"encoding/json"
	"errors"
	"math/big"
	"net/http"
	"net/http/httptest"
	"net/netip"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/ethereum/go-ethereum/common"
	"github.com/ethereum/go-ethereum/common/hexutil"
	"github.com/ethereum/go-ethereum/core/types"
	"github.com/ethereum/go-ethereum/crypto"

	"lp2core/programs/internal/activation"
)

const testChain = 31337

var (
	testController = common.HexToAddress("0x00000000000000000000000000000000000000c0")
	gwei           = big.NewInt(1e9)
	grantWei       = big.NewInt(250_000_000_000_000)
)

// memChain is a chain in memory: balances, the gas key's nonce, and the
// transactions it was sent. With mine set a broadcast is mined at once;
// with drop set it is lost, as when the service stops before sending.
type memChain struct {
	mu       sync.Mutex
	key      *ecdsa.PrivateKey
	self     common.Address
	balances map[common.Address]*big.Int
	nonce    uint64
	block    uint64
	receipts map[common.Hash]*types.Receipt
	pool     map[uint64][]byte
	mine     bool
	drop     bool
	calls    int // every call made, to show a refusal asked nothing
}

func newMemChain(t *testing.T) *memChain {
	key, err := crypto.GenerateKey()
	if err != nil {
		t.Fatal(err)
	}
	m := &memChain{key: key, self: crypto.PubkeyToAddress(key.PublicKey), balances: map[common.Address]*big.Int{},
		receipts: map[common.Hash]*types.Receipt{}, pool: map[uint64][]byte{}, mine: true}
	m.balances[m.self] = new(big.Int).Mul(big.NewInt(100), grantWei)
	return m
}

func (m *memChain) bal(a common.Address) *big.Int {
	m.mu.Lock()
	defer m.mu.Unlock()
	if b := m.balances[a]; b != nil {
		return new(big.Int).Set(b)
	}
	return new(big.Int)
}

func (m *memChain) set(a common.Address, wei *big.Int) {
	m.mu.Lock()
	m.balances[a] = new(big.Int).Set(wei)
	m.mu.Unlock()
}

func (m *memChain) Balance(_ context.Context, a common.Address) (*big.Int, error) {
	m.mu.Lock()
	m.calls++
	m.mu.Unlock()
	return m.bal(a), nil
}

func (m *memChain) Nonce(_ context.Context, pending bool) (uint64, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.calls++
	n := m.nonce
	if pending {
		for {
			if _, ok := m.pool[n]; !ok {
				break
			}
			n++
		}
	}
	return n, nil
}

func cost() *big.Int { return new(big.Int).Mul(big.NewInt(21000), gwei) }

func (m *memChain) Cost(context.Context, common.Address) (*big.Int, error) { return cost(), nil }

func (m *memChain) Prepare(_ context.Context, nonce uint64, to common.Address, amount *big.Int) ([]byte, common.Hash, *big.Int, error) {
	tx, err := types.SignNewTx(m.key, types.LatestSignerForChainID(big.NewInt(testChain)), &types.DynamicFeeTx{
		ChainID: big.NewInt(testChain), Nonce: nonce, GasTipCap: big.NewInt(0), GasFeeCap: gwei, Gas: 21000, To: &to, Value: amount})
	if err != nil {
		return nil, common.Hash{}, nil, err
	}
	raw, _ := tx.MarshalBinary()
	return raw, tx.Hash(), cost(), nil
}

func (m *memChain) Broadcast(_ context.Context, raw []byte) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.calls++
	tx := new(types.Transaction)
	if err := tx.UnmarshalBinary(raw); err != nil {
		return err
	}
	if m.drop || tx.Nonce() < m.nonce {
		return nil
	}
	m.pool[tx.Nonce()] = raw
	if m.mine {
		m.mineLocked()
	}
	return nil
}

// mineLocked mines the pool's transactions in nonce order.
func (m *memChain) mineLocked() {
	for {
		raw, ok := m.pool[m.nonce]
		if !ok {
			return
		}
		delete(m.pool, m.nonce)
		tx := new(types.Transaction)
		tx.UnmarshalBinary(raw)
		fee := new(big.Int).Mul(big.NewInt(21000), gwei)
		m.balances[m.self] = new(big.Int).Sub(new(big.Int).Sub(m.balances[m.self], tx.Value()), fee)
		to := *tx.To()
		if m.balances[to] == nil {
			m.balances[to] = new(big.Int)
		}
		m.balances[to] = new(big.Int).Add(m.balances[to], tx.Value())
		m.block++
		m.receipts[tx.Hash()] = &types.Receipt{Status: types.ReceiptStatusSuccessful, TxHash: tx.Hash(), BlockNumber: new(big.Int).SetUint64(m.block)}
		m.nonce++
	}
}

func (m *memChain) Receipt(_ context.Context, h common.Hash) (*types.Receipt, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.calls++
	return m.receipts[h], nil
}

// sends is how many transfers the chain has mined.
func (m *memChain) sends() int {
	m.mu.Lock()
	defer m.mu.Unlock()
	return len(m.receipts)
}

type clock struct{ t time.Time }

func (c *clock) now() time.Time { return c.t }

func newService(t *testing.T, m *memChain, dir string, c *clock) *service {
	t.Helper()
	path := filepath.Join(dir, "activations.json")
	st, err := readState(path, testChain, testController, m.self)
	if err != nil {
		t.Fatal(err)
	}
	return &service{l: m, chainID: testChain, controller: testController, self: m.self,
		grant: grantWei, budget: new(big.Int).Mul(big.NewInt(4), grantWei), reserve: new(big.Int), perClient: 10,
		path: path, receiptWait: 20 * time.Millisecond, every: 5 * time.Millisecond, requestTimeout: 5 * time.Second,
		now: c.now, logf: t.Logf, lock: make(chan struct{}, 1), waiting: make(chan struct{}, 4), st: st}
}

type pair struct{ node, operator *ecdsa.PrivateKey }

func newPair(t *testing.T) pair {
	n, _ := crypto.GenerateKey()
	o, _ := crypto.GenerateKey()
	return pair{n, o}
}

func addr(k *ecdsa.PrivateKey) common.Address { return crypto.PubkeyToAddress(k.PublicKey) }

func request(t *testing.T, p pair, issuedAt int64) activation.Request {
	msg := activation.Message(testChain, testController, addr(p.node), addr(p.operator), issuedAt)
	ns, err := activation.Sign(p.node, msg)
	if err != nil {
		t.Fatal(err)
	}
	opSig, err := activation.Sign(p.operator, msg)
	if err != nil {
		t.Fatal(err)
	}
	return activation.Request{ChainID: testChain, Controller: strings.ToLower(testController.Hex()),
		Node: strings.ToLower(addr(p.node).Hex()), Operator: strings.ToLower(addr(p.operator).Hex()), IssuedAt: issuedAt,
		NodeSignature: hexutil.Encode(ns), OperatorSignature: hexutil.Encode(opSig)}
}

// post sends req to the service as a client at ip would, through the
// handler, and gives the status and the decoded answer.
func post(t *testing.T, s *service, body []byte, peer string, header map[string]string) (int, answer) {
	t.Helper()
	r := httptest.NewRequest(http.MethodPost, "/activate", bytes.NewReader(body))
	r.RemoteAddr = peer
	for k, v := range header {
		r.Header.Set(k, v)
	}
	w := httptest.NewRecorder()
	s.ServeHTTP(w, r)
	var a answer
	if err := json.Unmarshal(w.Body.Bytes(), &a); err != nil {
		t.Fatalf("answer %q: %v", w.Body.String(), err)
	}
	return w.Code, a
}

func postReq(t *testing.T, s *service, req activation.Request) (int, answer) {
	body, _ := json.Marshal(req)
	return post(t, s, body, "192.0.2.1:5000", nil)
}

var t0 = time.Unix(1_795_000_000, 0)

func TestGrantsEachKeyOnceAndAnswersTheSamePairAgain(t *testing.T) {
	m, c, dir := newMemChain(t), &clock{t0}, t.TempDir()
	s := newService(t, m, dir, c)
	p := newPair(t)
	code, a := postReq(t, s, request(t, p, t0.Unix()))
	if code != 200 || a.Status != "granted" {
		t.Fatalf("first activation: %d %+v", code, a)
	}
	for _, k := range []*ecdsa.PrivateKey{p.node, p.operator} {
		if got := m.bal(addr(k)); got.Cmp(grantWei) != 0 {
			t.Errorf("%s holds %s, want %s", addr(k), got, grantWei)
		}
	}
	// Asked again, even by a restarted service, it is told the outcome and nothing is sent.
	s = newService(t, m, dir, c)
	code, a = postReq(t, s, request(t, p, t0.Unix()+5))
	if code != 200 || a.Status != "granted" || a.Node.Tx == "" || m.sends() != 2 {
		t.Fatalf("same pair again: %d %+v, %d sends", code, a, m.sends())
	}
}

func TestRefusesAKeyActivatedBeforeInAnyPairing(t *testing.T) {
	m, c := newMemChain(t), &clock{t0}
	s := newService(t, m, t.TempDir(), c)
	p := newPair(t)
	if code, a := postReq(t, s, request(t, p, t0.Unix())); code != 200 {
		t.Fatalf("first: %d %+v", code, a)
	}
	other := newPair(t)
	for name, q := range map[string]pair{
		"swapped":      {p.operator, p.node},
		"node, new op": {p.node, other.operator},
		"new node, op": {other.node, p.operator},
		"op as node":   {p.operator, other.operator},
		"node as op":   {other.node, p.node},
	} {
		if code, a := postReq(t, s, request(t, q, t0.Unix())); code != http.StatusConflict || a.Code != codeUsed {
			t.Errorf("%s: %d %+v, want 409 %s", name, code, a, codeUsed)
		}
	}
	if m.sends() != 2 {
		t.Errorf("%d sends, want 2", m.sends())
	}
}

func TestRefusalsAskTheChainNothing(t *testing.T) {
	m, c := newMemChain(t), &clock{t0}
	s := newService(t, m, t.TempDir(), c)
	p := newPair(t)
	good := request(t, p, t0.Unix())
	cases := map[string]func(r *activation.Request){
		"stale":           func(r *activation.Request) { *r = request(t, p, t0.Unix()-601) },
		"future":          func(r *activation.Request) { *r = request(t, p, t0.Unix()+601) },
		"wrong chain":     func(r *activation.Request) { r.ChainID = 421614 },
		"wrong ctrl":      func(r *activation.Request) { r.Controller = "0x00000000000000000000000000000000000000c1" },
		"node sig":        func(r *activation.Request) { r.NodeSignature = r.OperatorSignature },
		"operator sig":    func(r *activation.Request) { r.OperatorSignature = r.NodeSignature },
		"other issuedAt":  func(r *activation.Request) { r.IssuedAt++ },
		"short signature": func(r *activation.Request) { r.NodeSignature = "0x1234" },
		"bad address":     func(r *activation.Request) { r.Node = "0x1234" },
		"same key":        func(r *activation.Request) { *r = request(t, pair{p.node, p.node}, t0.Unix()) },
	}
	for name, f := range cases {
		r := good
		f(&r)
		if code, a := postReq(t, s, r); code != http.StatusBadRequest || a.Code == "" {
			t.Errorf("%s: %d %+v, want a 400 refusal", name, code, a)
		}
	}
	body, _ := json.Marshal(good)
	raw := map[string]string{
		"extra field": strings.Replace(string(body), "{", `{"x":1,`, 1),
		"two objects": string(body) + string(body),
		"not json":    "hello",
		"too large":   `{"node":"` + strings.Repeat("a", 3000) + `"}`,
	}
	for name, b := range raw {
		if code, a := post(t, s, []byte(b), "192.0.2.1:5000", nil); code < 400 || code >= 500 || a.Code == "" {
			t.Errorf("%s: %d %+v, want a 4xx refusal", name, code, a)
		}
	}
	if m.calls != 0 || len(s.st.Activations) != 0 {
		t.Errorf("refusals made %d chain calls and %d records", m.calls, len(s.st.Activations))
	}
}

func TestSendsOnlyWhatAKeyLacks(t *testing.T) {
	m, c := newMemChain(t), &clock{t0}
	s := newService(t, m, t.TempDir(), c)
	funded := newPair(t)
	m.set(addr(funded.node), grantWei)
	m.set(addr(funded.operator), new(big.Int).Mul(grantWei, big.NewInt(3)))
	code, a := postReq(t, s, request(t, funded, t0.Unix()))
	if code != 200 || a.Status != "funded" || len(s.st.Activations) != 0 || m.sends() != 0 {
		t.Fatalf("both funded: %d %+v, %d records, %d sends", code, a, len(s.st.Activations), m.sends())
	}
	half := newPair(t)
	m.set(addr(half.node), big.NewInt(100_000_000_000_000))
	code, a = postReq(t, s, request(t, half, t0.Unix()))
	if code != 200 || a.Node.Outcome != sent || a.Node.Amount != "150000000000000" || a.Operator.Amount != grantWei.String() {
		t.Fatalf("part funded: %d %+v %+v", code, a.Node, a.Operator)
	}
	if m.bal(addr(half.node)).Cmp(grantWei) != 0 {
		t.Errorf("node holds %s, want %s", m.bal(addr(half.node)), grantWei)
	}
	one := newPair(t)
	m.set(addr(one.operator), grantWei)
	code, a = postReq(t, s, request(t, one, t0.Unix()))
	if code != 200 || a.Operator.Outcome != skipped || a.Node.Outcome != sent || m.sends() != 3 {
		t.Fatalf("operator funded: %d %+v %+v, %d sends", code, a.Node, a.Operator, m.sends())
	}
}

func TestBudgetRollsOverADay(t *testing.T) {
	m, c := newMemChain(t), &clock{t0}
	s := newService(t, m, t.TempDir(), c) // budget: two pairs
	for i := 0; i < 2; i++ {
		if code, a := postReq(t, s, request(t, newPair(t), c.t.Unix())); code != 200 {
			t.Fatalf("pair %d: %d %+v", i, code, a)
		}
	}
	p := newPair(t)
	code, a := postReq(t, s, request(t, p, c.t.Unix()))
	if code != http.StatusServiceUnavailable || a.Code != codeBudget {
		t.Fatalf("over budget: %d %+v", code, a)
	}
	c.t = c.t.Add(day + time.Second)
	if code, a := postReq(t, s, request(t, p, c.t.Unix())); code != 200 {
		t.Fatalf("a day later: %d %+v", code, a)
	}
}

func TestPerClientLimitThroughTrustedIngress(t *testing.T) {
	m, c := newMemChain(t), &clock{t0}
	s := newService(t, m, t.TempDir(), c)
	s.perClient = 1
	s.budget = new(big.Int).Mul(big.NewInt(100), grantWei)
	s.trusted = []netip.Prefix{netip.MustParsePrefix("10.0.0.5/32")}
	via := func(peer, realIP string) (int, answer) {
		body, _ := json.Marshal(request(t, newPair(t), c.t.Unix()))
		h := map[string]string{}
		if realIP != "" {
			h["X-Real-IP"] = realIP
		}
		return post(t, s, body, peer, h)
	}
	if code, a := via("203.0.113.9:4000", "198.51.100.1"); code != http.StatusForbidden || a.Code != codeNotAllowed {
		t.Errorf("not through the ingress: %d %+v", code, a)
	}
	if code, a := via("10.0.0.5:4000", ""); code != http.StatusBadRequest {
		t.Errorf("no X-Real-IP: %d %+v", code, a)
	}
	if code, a := via("10.0.0.5:4000", "198.51.100.1, 198.51.100.2"); code != http.StatusBadRequest {
		t.Errorf("a list in X-Real-IP: %d %+v", code, a)
	}
	if code, a := via("10.0.0.5:4000", "198.51.100.1"); code != 200 {
		t.Fatalf("first from a client: %d %+v", code, a)
	}
	if code, a := via("10.0.0.5:4000", "198.51.100.1"); code != http.StatusTooManyRequests || a.Code != codeRate {
		t.Errorf("second from a client: %d %+v", code, a)
	}
	if code, a := via("10.0.0.5:4000", "198.51.100.2"); code != 200 {
		t.Errorf("another client: %d %+v", code, a)
	}
	if code, a := via("10.0.0.5:4000", "2001:db8:1:2::1"); code != 200 {
		t.Errorf("an IPv6 client: %d %+v", code, a)
	}
	if code, a := via("10.0.0.5:4000", "2001:db8:1:2::99"); code != http.StatusTooManyRequests {
		t.Errorf("the same IPv6 /64: %d %+v", code, a)
	}
	c.t = c.t.Add(day + time.Second)
	if code, a := via("10.0.0.5:4000", "198.51.100.1"); code != 200 {
		t.Errorf("a day later: %d %+v", code, a)
	}
}

func TestPausesOnLowFundsAndResumes(t *testing.T) {
	m, c := newMemChain(t), &clock{t0}
	s := newService(t, m, t.TempDir(), c)
	m.set(m.self, grantWei) // less than a pair and its gas
	p := newPair(t)
	code, a := postReq(t, s, request(t, p, c.t.Unix()))
	if code != http.StatusServiceUnavailable || a.Code != codeLowFunds || len(s.st.Activations) != 0 {
		t.Fatalf("low funds: %d %+v, %d records", code, a, len(s.st.Activations))
	}
	m.set(m.self, new(big.Int).Mul(grantWei, big.NewInt(10)))
	if code, a := postReq(t, s, request(t, p, c.t.Unix())); code != 200 || a.Status != "granted" {
		t.Fatalf("refilled: %d %+v", code, a)
	}
}

func TestARecordedGrantWaitsForFundsThenIsSent(t *testing.T) {
	m, c, dir := newMemChain(t), &clock{t0}, t.TempDir()
	s := newService(t, m, dir, c)
	p := newPair(t)
	// Funds drain between the check and the send (another use of the key).
	m.drop = true
	code, a := postReq(t, s, request(t, p, c.t.Unix()))
	if code != http.StatusAccepted {
		t.Fatalf("in flight: %d %+v", code, a)
	}
	m.mu.Lock()
	m.drop, m.nonce = false, m.nonce+1 // the signed nonce went to another transaction
	m.mu.Unlock()
	m.set(m.self, big.NewInt(1))
	s = newService(t, m, dir, c)
	if err := s.settle(context.Background()); !errors.Is(err, errLowFunds) {
		t.Fatalf("settle with no funds: %v", err)
	}
	if s.st.Activations[0].Transfers[0].Outcome != planned {
		t.Fatalf("the lost transfer is %s, want planned", s.st.Activations[0].Transfers[0].Outcome)
	}
	m.set(m.self, new(big.Int).Mul(grantWei, big.NewInt(10)))
	if err := s.settle(context.Background()); err != nil {
		t.Fatal(err)
	}
	if m.bal(addr(p.node)).Cmp(grantWei) != 0 || m.bal(addr(p.operator)).Cmp(grantWei) != 0 || m.sends() != 2 {
		t.Errorf("after refill: node %s operator %s, %d sends", m.bal(addr(p.node)), m.bal(addr(p.operator)), m.sends())
	}
}

// A service stopped after writing a signed transfer down, before or after
// broadcasting it, sends it once when it runs again.
func TestRestartMidTransferSendsOnce(t *testing.T) {
	for _, broadcast := range []bool{false, true} {
		m, c, dir := newMemChain(t), &clock{t0}, t.TempDir()
		s := newService(t, m, dir, c)
		p := newPair(t)
		m.mine = false // broadcast and kept in the pool, unmined
		m.drop = !broadcast
		code, a := postReq(t, s, request(t, p, c.t.Unix()))
		if code != http.StatusAccepted || a.Status != "pending" {
			t.Fatalf("broadcast %v: %d %+v", broadcast, code, a)
		}
		data, _ := os.ReadFile(filepath.Join(dir, "activations.json"))
		if !bytes.Contains(data, []byte(`"outcome": "signed"`)) {
			t.Fatalf("the state file holds no signed transfer:\n%s", data)
		}
		m.mu.Lock()
		m.mine, m.drop = true, false
		m.mineLocked()
		m.mu.Unlock()
		s = newService(t, m, dir, c)
		code, a = postReq(t, s, request(t, p, c.t.Unix()))
		if code != 200 || a.Status != "granted" {
			t.Fatalf("broadcast %v, after restart: %d %+v", broadcast, code, a)
		}
		if m.sends() != 2 || m.bal(addr(p.node)).Cmp(grantWei) != 0 || m.bal(addr(p.operator)).Cmp(grantWei) != 0 {
			t.Errorf("broadcast %v: %d sends, node %s, operator %s", broadcast, m.sends(), m.bal(addr(p.node)), m.bal(addr(p.operator)))
		}
	}
}

// Even after a restart sees a renamed file, no grant may leave the
// service until the signed transaction is durable.
func TestAFailedSaveSendsNothingAndGrantsOnce(t *testing.T) {
	for _, renamed := range []bool{false, true} {
		for _, restart := range []bool{false, true} {
			m, c, dir := newMemChain(t), &clock{t0}, t.TempDir()
			s := newService(t, m, dir, c)
			failing := true
			s.write = func(path string, st *state) error {
				if !failing || !bytes.Contains(must(json.Marshal(st)), []byte(`"outcome":"signed"`)) {
					return writeState(path, st)
				}
				if renamed {
					if err := writeState(path, st); err != nil {
						return err
					}
				}
				return errors.New("the disk failed")
			}
			p := newPair(t)
			for i := 0; i < 3; i++ {
				code, a := postReq(t, s, request(t, p, c.t.Unix()))
				if code == http.StatusOK {
					t.Fatalf("renamed %v: granted while saves fail: %+v", renamed, a)
				}
				s.settle(context.Background())
			}
			if n := m.sends(); n != 0 {
				t.Fatalf("renamed %v: %d transfers mined while saves fail", renamed, n)
			}
			if restart {
				write := s.write
				s = newService(t, m, dir, c)
				s.write = write
				if err := s.settle(context.Background()); err == nil || m.sends() != 0 {
					t.Fatalf("renamed %v: restart with failed saves: %v, %d sends", renamed, err, m.sends())
				}
			}
			failing = false
			if code, a := postReq(t, s, request(t, p, c.t.Unix())); code != 200 || a.Status != "granted" {
				t.Fatalf("renamed %v restart %v: %d %+v", renamed, restart, code, a)
			}
			if m.sends() != 2 || m.bal(addr(p.node)).Cmp(grantWei) != 0 || m.bal(addr(p.operator)).Cmp(grantWei) != 0 {
				t.Errorf("renamed %v restart %v: %d sends, node %s, operator %s", renamed, restart, m.sends(), m.bal(addr(p.node)), m.bal(addr(p.operator)))
			}
		}
	}
}

func must(b []byte, err error) []byte {
	if err != nil {
		panic(err)
	}
	return b
}

func TestStateFileOfAnotherKeyIsRefused(t *testing.T) {
	m, c, dir := newMemChain(t), &clock{t0}, t.TempDir()
	s := newService(t, m, dir, c)
	if code, _ := postReq(t, s, request(t, newPair(t), c.t.Unix())); code != 200 {
		t.Fatal(code)
	}
	path := filepath.Join(dir, "activations.json")
	if _, err := readState(path, testChain, testController, common.HexToAddress("0x01")); err == nil {
		t.Error("a state file read for another gas key")
	}
	data, _ := os.ReadFile(path)
	bad := bytes.Replace(data, []byte(`"amountWei": "250000000000000"`), []byte(`"amountWei": "250000000000001"`), 1)
	os.WriteFile(path, bad, 0o600)
	if _, err := readState(path, testChain, testController, m.self); err == nil {
		t.Error("a state file whose amount differs from its signed transaction was read")
	}
}

func TestDeploymentKeysAreRefused(t *testing.T) {
	dir := t.TempDir()
	deployer := common.HexToAddress("0x00000000000000000000000000000000000000d1")
	gas := common.HexToAddress("0x00000000000000000000000000000000000000a5")
	manifest := func(accounts string) string {
		p := filepath.Join(dir, "m.json")
		os.WriteFile(p, []byte(`{"contracts":[{"contract":"Controller","address":"`+testController.Hex()+`"}],
		 "deployment":{"chain_id":31337,"deployer":"`+deployer.Hex()+`","accounts":{`+accounts+`},"services":{"gas":"`+gas.Hex()+`"}},"keys":{"pauser":null}}`), 0o600)
		return p
	}
	if err := checkDeployment(manifest(`"N":"0x0000000000000000000000000000000000000001"`), testChain, testController, gas); err != nil {
		t.Errorf("a key of its own: %v", err)
	}
	if err := checkDeployment(manifest(""), testChain, testController, deployer); err == nil {
		t.Error("the deployer's key was accepted")
	}
	if err := checkDeployment(manifest(`"Keeper":"`+strings.ToLower(gas.Hex())+`"`), testChain, testController, gas); err == nil {
		t.Error("an account's key was accepted")
	}
	if err := checkDeployment(manifest(""), 421614, testController, gas); err == nil {
		t.Error("a manifest of another chain was accepted")
	}
	if err := checkDeployment(manifest(""), testChain, common.HexToAddress("0x02"), gas); err == nil {
		t.Error("a manifest of another Controller was accepted")
	}
}

func TestFlagsRefuseOtherNetworks(t *testing.T) {
	base := []string{"--rpc-url", "http://127.0.0.1:1", "--controller-address", testController.Hex(),
		"--keystore-file", "k", "--keystore-password-file", "p", "--state-dir", "d"}
	for _, id := range []string{"1", "42161", "11155111"} {
		if _, err := parseFlags(append([]string{"--chain-id", id}, base...)); err == nil {
			t.Errorf("chain %s accepted", id)
		}
	}
	if _, err := parseFlags(append([]string{"--chain-id", "421614"}, base...)); err == nil {
		t.Error("Arbitrum Sepolia accepted with no --deployment")
	}
	c, err := parseFlags(append([]string{"--chain-id", "31337", "--trusted-proxy", "10.0.0.5, 10.1.0.0/16"}, base...))
	if err != nil || len(c.trusted) != 2 || c.grant.Cmp(grantWei) != 0 {
		t.Errorf("a local chain: %+v %v", c, err)
	}
}
