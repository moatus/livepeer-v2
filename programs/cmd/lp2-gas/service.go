package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math/big"
	"net/http"
	"net/netip"
	"strconv"
	"strings"
	"time"

	"github.com/ethereum/go-ethereum/common"
	"github.com/ethereum/go-ethereum/common/hexutil"
	"github.com/ethereum/go-ethereum/core/types"

	"lp2core/programs/internal/activation"
)

// The refusals. Each is an HTTP status and exactly one of these codes.
const (
	codeBadRequest  = "BAD_REQUEST"
	codeTooLarge    = "TOO_LARGE"
	codeSignature   = "BAD_SIGNATURE"
	codeStale       = "STALE"
	codeNetwork     = "WRONG_NETWORK"
	codeSameKey     = "SAME_KEY"
	codeUsed        = "ALREADY_USED"
	codeRate        = "RATE_LIMITED"
	codeBudget      = "BUDGET_SPENT"
	codeLowFunds    = "LOW_FUNDS"
	codeBusy        = "BUSY"
	codeUnavailable = "UNAVAILABLE"
	codeNotAllowed  = "NOT_ALLOWED"
	codeReverted    = "REVERTED"
)

const day = 24 * time.Hour

var (
	errLowFunds = errors.New("the gas key holds too little test ETH")
	errInFlight = errors.New("a transfer is in flight")
)

// answer is what a request is told: a refusal (code set) or a status.
type answer struct {
	http       int
	retryAfter time.Duration
	Status     string `json:"status,omitempty"`
	Code       string `json:"code,omitempty"`
	Detail     string `json:"detail"`
	Node       *part  `json:"node,omitempty"`
	Operator   *part  `json:"operator,omitempty"`
}

// part is one key's transfer as the client sees it.
type part struct {
	Address string `json:"address"`
	Outcome string `json:"outcome"`
	Amount  string `json:"amountWei"`
	Tx      string `json:"tx,omitempty"`
}

func refuse(status int, code, format string, a ...any) *answer {
	return &answer{http: status, Code: code, Detail: fmt.Sprintf(format, a...)}
}

// service grants each pair of keys that proves itself one grant of test
// ETH. Every send is made under lock, one at a time, and written down
// before it is broadcast.
type service struct {
	l                  ledger
	chainID            uint64
	controller, self   common.Address
	grant, budget      *big.Int
	reserve            *big.Int
	perClient          int
	trusted            []netip.Prefix
	path               string
	receiptWait, every time.Duration
	requestTimeout     time.Duration
	now                func() time.Time
	logf               func(format string, args ...any)
	lock, waiting      chan struct{}
	st                 *state
	paused             string
	write              func(path string, st *state) error // writeState when nil
}

// acquire takes the lock, or fails when too many requests wait for it or
// ctx ends first.
func (s *service) acquire(ctx context.Context) (func(), *answer) {
	select {
	case s.waiting <- struct{}{}:
	default:
		a := refuse(http.StatusServiceUnavailable, codeBusy, "too many activations are waiting; try again shortly")
		a.retryAfter = 30 * time.Second
		return nil, a
	}
	select {
	case s.lock <- struct{}{}:
		return func() { <-s.lock; <-s.waiting }, nil
	case <-ctx.Done():
		<-s.waiting
		a := refuse(http.StatusServiceUnavailable, codeBusy, "the activations ahead took too long; try again shortly")
		a.retryAfter = 30 * time.Second
		return nil, a
	}
}

func (s *service) save() error {
	cut := s.now().Add(-day)
	for _, r := range s.st.Activations {
		if r.At.Before(cut) {
			r.Client = ""
		}
	}
	if s.write != nil {
		return s.write(s.path, s.st)
	}
	return writeState(s.path, s.st)
}

// pause logs why grants wait, once when the wait begins; resume logs its end.
func (s *service) pause(kind, format string, a ...any) {
	if s.paused != kind {
		s.paused = kind
		s.logf("paused, "+kind+": "+format, a...)
	}
}

func (s *service) resume() {
	if s.paused != "" {
		s.logf("resumed: %s has cleared", s.paused)
		s.paused = ""
	}
}

// ServeHTTP answers POST /activate and nothing else.
func (s *service) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	if r.URL.Path != "/activate" {
		http.NotFound(w, r)
		return
	}
	if r.Method != http.MethodPost {
		w.Header().Set("Allow", http.MethodPost)
		write(w, refuse(http.StatusMethodNotAllowed, codeBadRequest, "POST a signed activation"))
		return
	}
	client, ref := s.client(r)
	if ref != nil {
		write(w, ref)
		return
	}
	if r.ContentLength > activation.MaxBody {
		write(w, refuse(http.StatusRequestEntityTooLarge, codeTooLarge, "a request is at most %d bytes", activation.MaxBody))
		return
	}
	body, err := io.ReadAll(http.MaxBytesReader(w, r.Body, activation.MaxBody))
	if err != nil {
		write(w, refuse(http.StatusRequestEntityTooLarge, codeTooLarge, "a request is at most %d bytes", activation.MaxBody))
		return
	}
	var req activation.Request
	dec := json.NewDecoder(bytes.NewReader(body))
	dec.DisallowUnknownFields()
	if err := dec.Decode(&req); err != nil || dec.More() {
		write(w, refuse(http.StatusBadRequest, codeBadRequest, "the body is not one activation request"))
		return
	}
	if _, err := dec.Token(); err != io.EOF {
		write(w, refuse(http.StatusBadRequest, codeBadRequest, "the body is not one activation request"))
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), s.requestTimeout)
	defer cancel()
	write(w, s.activate(ctx, req, client))
}

// client is the key the per-client limit counts by. With trusted proxies,
// only they are served, and the client is the single address in their
// X-Real-IP header; without, it is the peer. An IPv6 client counts by its
// /64.
func (s *service) client(r *http.Request) (string, *answer) {
	peer, err := netip.ParseAddrPort(r.RemoteAddr)
	if err != nil {
		return "", refuse(http.StatusForbidden, codeNotAllowed, "the peer's address is unknown")
	}
	ip := peer.Addr().Unmap()
	if len(s.trusted) > 0 {
		ok := false
		for _, p := range s.trusted {
			ok = ok || p.Contains(ip)
		}
		if !ok {
			return "", refuse(http.StatusForbidden, codeNotAllowed, "activations are taken only through the ingress")
		}
		h := r.Header.Values("X-Real-IP")
		if len(h) != 1 {
			return "", refuse(http.StatusBadRequest, codeBadRequest, "the ingress sent no single client address")
		}
		if ip, err = netip.ParseAddr(strings.TrimSpace(h[0])); err != nil || ip.Zone() != "" {
			return "", refuse(http.StatusBadRequest, codeBadRequest, "the ingress sent no single client address")
		}
		ip = ip.Unmap()
	}
	if ip.Is6() {
		p, _ := ip.Prefix(64)
		return p.String(), nil
	}
	return ip.String(), nil
}

func write(w http.ResponseWriter, a *answer) {
	w.Header().Set("Content-Type", "application/json")
	w.Header().Set("Cache-Control", "no-store")
	if a.retryAfter > 0 {
		w.Header().Set("Retry-After", strconv.Itoa(int((a.retryAfter+time.Second-1)/time.Second)))
	}
	w.WriteHeader(a.http)
	json.NewEncoder(w).Encode(a)
}

// verify checks the request before anything is asked of the chain: the
// network, the addresses, the time and both signatures.
func (s *service) verify(req activation.Request) (node, operator common.Address, ref *answer) {
	ctrl, ok1 := activation.Address(req.Controller)
	node, ok2 := activation.Address(req.Node)
	operator, ok3 := activation.Address(req.Operator)
	if !ok1 || !ok2 || !ok3 {
		return node, operator, refuse(http.StatusBadRequest, codeBadRequest, "controller, node and operator are 0x addresses")
	}
	if req.ChainID != s.chainID || ctrl != s.controller {
		return node, operator, refuse(http.StatusBadRequest, codeNetwork, "this service grants on chain %d for Controller %s only", s.chainID, s.controller)
	}
	if node == operator {
		return node, operator, refuse(http.StatusBadRequest, codeSameKey, "the node and the operator are the same key")
	}
	msg := activation.Message(req.ChainID, ctrl, node, operator, req.IssuedAt)
	for _, k := range []struct {
		who  common.Address
		sig  string
		name string
	}{{node, req.NodeSignature, "node"}, {operator, req.OperatorSignature, "operator"}} {
		sig, err := hexutil.Decode(k.sig)
		if err != nil {
			return node, operator, refuse(http.StatusBadRequest, codeSignature, "the %s signature is not 0x hex", k.name)
		}
		if got, err := activation.Signer(msg, sig); err != nil || got != k.who {
			return node, operator, refuse(http.StatusBadRequest, codeSignature, "the %s signature does not recover the %s", k.name, k.name)
		}
	}
	now := s.now().Unix()
	if req.IssuedAt < now-activation.Window || req.IssuedAt > now+activation.Window {
		return node, operator, refuse(http.StatusBadRequest, codeStale, "issuedAt is more than %d s from the service's clock", activation.Window)
	}
	return node, operator, nil
}

// activate handles a verified request: the pair's activation, settled or
// started.
func (s *service) activate(ctx context.Context, req activation.Request, client string) *answer {
	node, operator, ref := s.verify(req)
	if ref != nil {
		s.logf("refused %s: node %s operator %s", ref.Code, node.Hex(), operator.Hex())
		return ref
	}
	release, ref := s.acquire(ctx)
	if ref != nil {
		return ref
	}
	defer release()

	for _, r := range s.st.Activations {
		if r.Node == node && r.Operator == operator {
			return s.result(r, s.settle(ctx))
		}
		if r.Node == node || r.Operator == node || r.Node == operator || r.Operator == operator {
			s.logf("refused %s: node %s operator %s, an address of the activation of node %s operator %s",
				codeUsed, node.Hex(), operator.Hex(), r.Node.Hex(), r.Operator.Hex())
			return refuse(http.StatusConflict, codeUsed, "a key of this pair was activated before; each key is granted test gas once")
		}
	}
	now := s.now()
	n, oldest := 0, now
	for _, r := range s.st.Activations {
		if r.Client == client && r.At.After(now.Add(-day)) {
			n++
			if r.At.Before(oldest) {
				oldest = r.At
			}
		}
	}
	if n >= s.perClient {
		a := refuse(http.StatusTooManyRequests, codeRate, "%d activations from this address in the last 24 hours, the most allowed", n)
		a.retryAfter = oldest.Add(day).Sub(now)
		return a
	}
	// Anything signed and not yet settled is settled before a new nonce is used.
	if err := s.settle(ctx); err != nil {
		return s.unavailable(err)
	}
	r := &record{Node: node, Operator: operator, At: now, Client: client}
	total := new(big.Int)
	for _, to := range []common.Address{node, operator} {
		bal, err := s.l.Balance(ctx, to)
		if err != nil {
			return s.unavailable(err)
		}
		t := &transfer{To: to, Balance: bal.String(), Amount: "0", Outcome: skipped}
		if bal.Cmp(s.grant) < 0 {
			t.Amount, t.Outcome = new(big.Int).Sub(s.grant, bal).String(), planned
			total.Add(total, t.amount())
		}
		r.Transfers = append(r.Transfers, t)
	}
	if total.Sign() == 0 {
		return &answer{http: http.StatusOK, Status: "funded",
			Detail: fmt.Sprintf("node %s and operator %s each hold %s wei or more already; nothing was sent or recorded", node.Hex(), operator.Hex(), s.grant)}
	}
	used, free := s.spent(now)
	if new(big.Int).Add(used, total).Cmp(s.budget) > 0 {
		s.pause("budget spent", "%s wei granted in the last 24 hours of %s allowed", used, s.budget)
		a := refuse(http.StatusServiceUnavailable, codeBudget, "the service's test gas for the last 24 hours is spent; try again later")
		a.retryAfter = free.Sub(now)
		return a
	}
	if err := s.afford(ctx, total, node); err != nil {
		return s.unavailable(err)
	}
	s.resume()
	s.st.Activations = append(s.st.Activations, r)
	if err := s.save(); err != nil {
		s.st.Activations = s.st.Activations[:len(s.st.Activations)-1]
		return s.unavailable(fmt.Errorf("the state file: %w", err))
	}
	s.logf("activation: node %s operator %s, planned %s wei and %s wei", node.Hex(), operator.Hex(),
		r.Transfers[0].Amount, r.Transfers[1].Amount)
	return s.result(r, s.settle(ctx))
}

// spent is what was granted in the last 24 hours, and when the oldest of
// it stops counting.
func (s *service) spent(now time.Time) (*big.Int, time.Time) {
	used, free := new(big.Int), now.Add(day)
	for _, r := range s.st.Activations {
		if !r.At.After(now.Add(-day)) {
			continue
		}
		if r.At.Add(day).Before(free) {
			free = r.At.Add(day)
		}
		for _, t := range r.Transfers {
			used.Add(used, t.amount())
		}
	}
	return used, free
}

// afford is nil when the gas key holds total, the gas of two transfers and
// the reserve.
func (s *service) afford(ctx context.Context, total *big.Int, to common.Address) error {
	held, err := s.l.Balance(ctx, s.self)
	if err != nil {
		return err
	}
	cost, err := s.l.Cost(ctx, to)
	if err != nil && strings.Contains(err.Error(), "insufficient funds") {
		s.pause("low funds", "the gas key %s holds %s wei and the chain refused a transfer's estimate", s.self.Hex(), held)
		return errLowFunds
	}
	if err != nil {
		return err
	}
	need := new(big.Int).Add(total, s.reserve)
	need.Add(need, new(big.Int).Mul(cost, big.NewInt(2)))
	if held.Cmp(need) < 0 {
		s.pause("low funds", "the gas key %s holds %s wei, below the %s wei a grant needs with gas and the reserve", s.self.Hex(), held, need)
		return errLowFunds
	}
	return nil
}

func (s *service) unavailable(err error) *answer {
	switch {
	case errors.Is(err, errLowFunds):
		a := refuse(http.StatusServiceUnavailable, codeLowFunds, "the service is out of test gas for now and resumes when it is refilled")
		a.retryAfter = 10 * time.Minute
		return a
	case errors.Is(err, errInFlight):
		a := refuse(http.StatusServiceUnavailable, codeBusy, "an earlier grant is still being mined; try again shortly")
		a.retryAfter = time.Minute
		return a
	}
	s.logf("unavailable: %v", err)
	a := refuse(http.StatusServiceUnavailable, codeUnavailable, "the service could not reach the chain; try again later")
	a.retryAfter = time.Minute
	return a
}

// result is what the pair's activation is now. One still open is pending:
// it is settled in the background, and asking again tells the outcome.
func (s *service) result(r *record, settleErr error) *answer {
	a := &answer{http: http.StatusOK, Status: "granted"}
	parts := []*part{}
	for _, t := range r.Transfers {
		p := &part{Address: strings.ToLower(t.To.Hex()), Outcome: t.Outcome, Amount: t.Amount}
		if t.Outcome != planned && t.Outcome != skipped {
			p.Tx = t.Tx.Hex()
		}
		parts = append(parts, p)
		if t.Outcome == reverted {
			a = refuse(http.StatusBadGateway, codeReverted, "a grant's transfer reverted on chain; it is not tried again")
		}
	}
	a.Node, a.Operator = parts[0], parts[1]
	if a.Code != "" {
		return a
	}
	if r.open() {
		a.http, a.Status = http.StatusAccepted, "pending"
		a.retryAfter = 30 * time.Second
		a.Detail = "the grant is recorded and is being sent; ask again for its outcome"
		if errors.Is(settleErr, errLowFunds) {
			a.Detail = "the grant is recorded and waits for the service to be refilled; it is sent then"
			a.retryAfter = 10 * time.Minute
		}
		return a
	}
	a.Detail = fmt.Sprintf("node %s and operator %s hold their test gas grant", r.Node.Hex(), r.Operator.Hex())
	return a
}

// settle drives every open activation's transfers to an outcome, in the
// order they were recorded, one at a time. It stops at the first that
// cannot be settled now, so the gas key's nonces are used in order.
func (s *service) settle(ctx context.Context) error {
	for _, r := range s.st.Activations {
		for _, t := range r.Transfers {
			if !t.open() {
				continue
			}
			if err := s.settleOne(ctx, r, t); err != nil {
				return err
			}
		}
	}
	return nil
}

func (s *service) settleOne(ctx context.Context, r *record, t *transfer) error {
	for attempt := 0; attempt < 3; attempt++ {
		if t.Outcome == planned {
			if err := s.sign(ctx, t); err != nil {
				return err
			}
			if err := s.save(); err != nil {
				// Not known to be written down, so never sent: it is planned
				// again and signed afresh, at the same unused nonce, next time.
				t.Outcome, t.Nonce, t.Tx, t.Raw = planned, 0, common.Hash{}, nil
				return fmt.Errorf("the state file: %w", err)
			}
			s.resolveSent(ctx, t, true)
		} else if attempt == 0 {
			// Signed before a restart: it may never have been broadcast.
			s.resolveSent(ctx, t, false)
		}
		done, err := s.resolve(ctx, r, t)
		if err != nil || done {
			return err
		}
	}
	return errInFlight
}

// sign signs the planned transfer at the next nonce, once the gas key can
// pay for it, and marks it signed. Nothing is saved or sent.
func (s *service) sign(ctx context.Context, t *transfer) error {
	nonce, err := s.l.Nonce(ctx, true)
	if err != nil {
		return err
	}
	held, err := s.l.Balance(ctx, s.self)
	if err != nil {
		return err
	}
	raw, hash, cost, err := s.l.Prepare(ctx, nonce, t.To, t.amount())
	if err != nil && strings.Contains(err.Error(), "insufficient funds") {
		s.pause("low funds", "the gas key %s holds %s wei and the chain refused a transfer's estimate", s.self.Hex(), held)
		return errLowFunds
	}
	if err != nil {
		return err
	}
	need := new(big.Int).Add(t.amount(), cost)
	if held.Cmp(need) < 0 {
		s.pause("low funds", "the gas key %s holds %s wei and a recorded grant needs %s wei with gas", s.self.Hex(), held, need)
		return errLowFunds
	}
	s.resume()
	t.Outcome, t.Nonce, t.Tx, t.Raw = signed, nonce, hash, raw
	return nil
}

// resolveSent broadcasts a signed transfer while its nonce is unused.
func (s *service) resolveSent(ctx context.Context, t *transfer, first bool) {
	used, err := s.l.Nonce(ctx, false)
	if err != nil || used > t.Nonce {
		return
	}
	err = s.l.Broadcast(ctx, t.Raw)
	word := "sent"
	if !first {
		word = "sent again"
	}
	why := ""
	if err != nil {
		why = fmt.Sprintf(" (the chain answered: %v)", err)
	}
	s.logf("%s: %s wei to %s, nonce %d, tx %s%s", word, t.Amount, t.To.Hex(), t.Nonce, t.Tx.Hex(), why)
}

// resolve settles a signed transfer. While its nonce is unused it is sent
// (again) and its receipt awaited. Once the nonce is used, its receipt
// says how it ended; with none, another transaction took the nonce, so
// this one can never be mined, and it is planned again. done is false
// while it is still in flight or planned again.
func (s *service) resolve(ctx context.Context, r *record, t *transfer) (done bool, err error) {
	if t.Outcome != signed {
		return !t.open(), nil
	}
	rc, err := s.awaitReceipt(ctx, t.Tx)
	if err != nil {
		return false, err
	}
	if rc == nil {
		s.resolveSent(ctx, t, false)
		if rc, err = s.awaitReceipt(ctx, t.Tx); err != nil {
			return false, err
		}
	}
	if rc == nil {
		used, err := s.l.Nonce(ctx, false)
		if err != nil {
			return false, err
		}
		if used <= t.Nonce {
			if ctx.Err() == nil {
				s.logf("in flight: no receipt for tx %s within %s; it is kept and sent again", t.Tx.Hex(), s.receiptWait)
			}
			return false, errInFlight
		}
		// The nonce is used. A last look for the receipt, since a provider
		// behind a balancer can answer the nonce from a newer node.
		if rc, err = s.l.Receipt(ctx, t.Tx); err != nil {
			return false, err
		}
		if rc == nil {
			s.logf("not sent: nonce %d went to another transaction, not tx %s; the grant to %s is signed again", t.Nonce, t.Tx.Hex(), t.To.Hex())
			t.Outcome, t.Nonce, t.Tx, t.Raw = planned, 0, common.Hash{}, nil
			return false, s.save()
		}
	}
	if rc.Status != types.ReceiptStatusSuccessful {
		t.Outcome, t.Block = reverted, rc.BlockNumber.Uint64()
		s.logf("reverted: %s wei to %s, tx %s in block %d; not tried again", t.Amount, t.To.Hex(), t.Tx.Hex(), t.Block)
		return true, s.save()
	}
	t.Outcome, t.Block = sent, rc.BlockNumber.Uint64()
	s.logf("granted: %s wei to %s (activation of node %s), tx %s, block %d", t.Amount, t.To.Hex(), r.Node.Hex(), t.Tx.Hex(), t.Block)
	return true, s.save()
}

// awaitReceipt asks for the receipt every s.every until it comes,
// s.receiptWait passes or ctx ends; nil when none came.
func (s *service) awaitReceipt(ctx context.Context, h common.Hash) (*types.Receipt, error) {
	end := time.Now().Add(s.receiptWait)
	for {
		r, err := s.l.Receipt(ctx, h)
		if err != nil && ctx.Err() == nil {
			return nil, err
		}
		if r != nil || ctx.Err() != nil || !time.Now().Before(end) {
			return r, nil
		}
		select {
		case <-ctx.Done():
			return nil, nil
		case <-time.After(s.every):
		}
	}
}

// background settles open activations every poll, so a grant recorded
// before a restart, or waiting for funds, is sent with nobody asking.
func (s *service) background(ctx context.Context, poll time.Duration) {
	for {
		open := false
		release, _ := s.acquireWait(ctx)
		if release == nil {
			return
		}
		for _, r := range s.st.Activations {
			open = open || r.open()
		}
		if open {
			c, cancel := context.WithTimeout(ctx, s.requestTimeout)
			if err := s.settle(c); err != nil && !errors.Is(err, errLowFunds) && !errors.Is(err, errInFlight) && ctx.Err() == nil {
				s.logf("settling: %v", err)
			}
			cancel()
		}
		release()
		select {
		case <-ctx.Done():
			return
		case <-time.After(poll):
		}
	}
}

// acquireWait takes the lock for the background, waiting behind requests.
func (s *service) acquireWait(ctx context.Context) (func(), error) {
	select {
	case s.lock <- struct{}{}:
		return func() { <-s.lock }, nil
	case <-ctx.Done():
		return nil, ctx.Err()
	}
}
