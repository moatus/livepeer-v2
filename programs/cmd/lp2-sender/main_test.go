package main

import (
	"bytes"
	"context"
	"crypto/ecdsa"
	"encoding/base64"
	"encoding/binary"
	"encoding/json"
	"errors"
	"fmt"
	"math/big"
	"net"
	"net/http"
	"net/http/httptest"
	"net/netip"
	"os"
	"path/filepath"
	"runtime/debug"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"
	"unicode"

	"github.com/ethereum/go-ethereum/accounts"
	"github.com/ethereum/go-ethereum/common"
	"github.com/ethereum/go-ethereum/common/hexutil"
	"github.com/ethereum/go-ethereum/crypto"
	"github.com/livepeer/node/destination"
	"github.com/livepeer/node/pm/wire"
)

// The node's packages the sender uses, its destination policy and its
// decoder of the payment parameters, are those of the node the demo runs.
func TestTheNodeModuleIsThePinnedNode(t *testing.T) {
	var manifest struct{ Node struct{ Commit string } }
	data, err := os.ReadFile("../../../deployments/rewards-local.json")
	if err != nil || json.Unmarshal(data, &manifest) != nil || len(manifest.Node.Commit) < 12 {
		t.Fatalf("the rewards manifest's node commit: %v", err)
	}
	info, ok := debug.ReadBuildInfo()
	if !ok {
		t.Fatal("no build information")
	}
	for _, d := range info.Deps {
		if d.Path == "github.com/livepeer/node" {
			if !strings.HasSuffix(d.Version, "-"+manifest.Node.Commit[:12]) {
				t.Fatalf("go.mod requires the node at %s, the manifest pins %s", d.Version, manifest.Node.Commit)
			}
			return
		}
	}
	t.Fatal("the sender does not use the node's module")
}

// --- the signed bytes and their signature -------------------------------------

// The example in the package comment, byte for byte.
func TestJoinMessageIsTheDocumentedBytes(t *testing.T) {
	got := joinMessage(big.NewInt(474747), common.HexToAddress("0x5FbDB2315678afecb367f032d93F642f64180aa3"),
		common.HexToAddress("0x70997970C51812dc3A010C7d01b50e0d17dc79C8"), "https://node.example:8935", 1795000000)
	want := "lp2-join:v1:474747:0x5fbdb2315678afecb367f032d93f642f64180aa3:0x70997970c51812dc3a010c7d01b50e0d17dc79c8:https://node.example:8935:1795000000"
	if string(got) != want {
		t.Fatalf("got  %s\nwant %s", got, want)
	}
	doc, err := os.ReadFile("main.go")
	if err != nil {
		t.Fatal(err)
	}
	if !bytes.Contains(doc, []byte("//\t"+want+"\n")) {
		t.Fatal("the package comment does not show the example's bytes")
	}
}

func personalSign(t *testing.T, key *ecdsa.PrivateKey, msg []byte) []byte {
	t.Helper()
	sig, err := crypto.Sign(accounts.TextHash(msg), key)
	if err != nil {
		t.Fatal(err)
	}
	sig[64] += 27
	return sig
}

func TestSignerRecoversThePersonalSignature(t *testing.T) {
	key, _ := crypto.GenerateKey()
	addr := crypto.PubkeyToAddress(key.PublicKey)
	msg := joinMessage(big.NewInt(1), common.Address{1}, addr, "http://a.example", 10)
	sig := personalSign(t, key, msg)
	if got, err := signer(msg, sig); err != nil || got != addr {
		t.Fatalf("v 27/28: got %s, %v; want %s", got, err, addr)
	}
	low := append([]byte(nil), sig...)
	low[64] -= 27
	if got, err := signer(msg, low); err != nil || got != addr {
		t.Fatalf("v 0/1: got %s, %v; want %s", got, err, addr)
	}
	if _, err := signer(msg, sig[:64]); err == nil {
		t.Fatal("a 64-byte signature was read")
	}
	// Not the plain hash: the EIP-191 prefix is part of what is signed.
	plain, _ := crypto.Sign(crypto.Keccak256(msg), key)
	plain[64] += 27
	if got, _ := signer(msg, plain); got == addr {
		t.Fatal("a signature without the EIP-191 prefix recovered the node")
	}
}

// --- the URL policy -------------------------------------------------------------

func TestURLPolicy(t *testing.T) {
	names := map[string][]netip.Addr{
		"public.example":  {netip.MustParseAddr("93.184.216.34")},
		"mixed.example":   {netip.MustParseAddr("93.184.216.34"), netip.MustParseAddr("10.1.2.3")},
		"private.example": {netip.MustParseAddr("192.168.1.5")},
	}
	resolve := func(_ context.Context, host string) ([]netip.Addr, error) {
		if a, ok := names[host]; ok {
			return a, nil
		}
		return nil, errors.New("no such host")
	}
	cases := []struct {
		url          string
		allowPrivate bool
		want         string
	}{
		{"https://public.example", false, ""},
		{"http://public.example:8935/base/", false, ""},
		{"http://93.184.216.34:8935", false, ""},
		{"http://[2606:2800:220:1::1]:8935", false, ""},
		{"http://127.0.0.1:8935", false, codeURLNotAllowed},
		{"http://localhost.invalid:8935", false, codeUnreachable},
		{"http://private.example", false, codeURLNotAllowed},
		{"http://mixed.example", false, codeURLNotAllowed},
		{"http://public.example/a\u0085b", false, codeURLNotAllowed},
		{"http://public.example/a\u00a0b", false, codeURLNotAllowed},
		{"ftp://public.example", false, codeURLNotAllowed},
		{"public.example:8935", false, codeURLNotAllowed},
		{"http://user:pw@public.example", false, codeURLNotAllowed},
		{"http://public.example/?x=1", false, codeURLNotAllowed},
		{"http://public.example/#x", false, codeURLNotAllowed},
		{"http://public.example/a b", false, codeURLNotAllowed},
		{"http:///nohost", false, codeURLNotAllowed},
		{"", false, codeURLNotAllowed},
		{"https://public.example/" + strings.Repeat("a", 600), false, codeURLNotAllowed},
		// The local demo's flag lets private addresses through, and nothing else.
		{"http://127.0.0.1:8935", true, ""},
		{"http://192.168.0.10", true, ""},
		{"ftp://127.0.0.1", true, codeURLNotAllowed},
		{"http://127.0.0.1/?x", true, codeURLNotAllowed},
	}
	for _, c := range cases {
		got, err := checkURL(context.Background(), c.url, c.allowPrivate, resolve)
		if got != c.want {
			t.Errorf("checkURL(%q, private %t) = %q (%v), want %q", c.url, c.allowPrivate, got, err, c.want)
		}
	}
}

// The client to nodes dials through the node's destination policy: a name
// that resolves to any address that is not public is refused when it is
// dialled, whatever the other addresses, and no redirect is followed.
func TestNodeClientRefusesPrivateAddressesAndRedirects(t *testing.T) {
	var hits atomic.Int32
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		hits.Add(1)
		if r.URL.Path == "/moved" {
			http.Redirect(w, r, "/discovery", http.StatusFound)
			return
		}
		w.Write([]byte("[]"))
	}))
	defer srv.Close()
	_, port, _ := strings.Cut(strings.TrimPrefix(srv.URL, "http://"), ":")
	p := nodePolicy(false)
	p.Lookup = func(_ context.Context, host string) ([]net.IPAddr, error) {
		switch host {
		case "loop.example":
			return []net.IPAddr{{IP: net.ParseIP("127.0.0.1")}}, nil
		case "mixed.example":
			return []net.IPAddr{{IP: net.ParseIP("93.184.216.34")}, {IP: net.ParseIP("127.0.0.1")}}, nil
		}
		return nil, errors.New("no such host")
	}
	for _, u := range []string{srv.URL, "http://loop.example:" + port, "http://mixed.example:" + port} {
		if _, err := nodeClient(p, time.Second).Get(u + "/discovery"); !errors.Is(err, destination.ErrDeniedAddress) {
			t.Errorf("%s without the flag: %v, want the policy's refusal", u, err)
		}
	}
	if hits.Load() != 0 {
		t.Fatalf("the loopback server was reached %d times without the flag", hits.Load())
	}
	resp, err := nodeClient(nodePolicy(true), time.Second).Get(srv.URL + "/moved")
	if err != nil {
		t.Fatal(err)
	}
	resp.Body.Close()
	if resp.StatusCode != http.StatusFound {
		t.Fatalf("the redirect was followed: HTTP %d", resp.StatusCode)
	}
}

// --- the list file --------------------------------------------------------------

var (
	nodeA = common.HexToAddress("0x00000000000000000000000000000000000000aa")
	nodeB = common.HexToAddress("0x00000000000000000000000000000000000000bb")
)

func TestListParsesWhatItWrites(t *testing.T) {
	in := []entry{{nodeA, "http://a.example:8935", 100, 0, 0}, {nodeB, "https://b.example/base", 200, 7, 7}}
	out, err := parseList(formatList(in))
	if err != nil {
		t.Fatal(err)
	}
	if fmt.Sprint(out) != fmt.Sprint(in) {
		t.Fatalf("got %v, want %v", out, in)
	}
	text := "# comment\n\n  0x00000000000000000000000000000000000000AA http://a.example 100 3  \n"
	out, err = parseList([]byte(text))
	if err != nil || len(out) != 1 || out[0].Node != nodeA || out[0].URL != "http://a.example" || out[0].IssuedAt != 100 || out[0].PaidRound != 3 {
		t.Fatalf("got %v, %v", out, err)
	}
}

func TestListRefusesALineItCannotRead(t *testing.T) {
	for _, text := range []string{
		"0x00000000000000000000000000000000000000aa http://a.example 100\n",
		"0x00000000000000000000000000000000000000aa http://a.example 100 3 extra\n",
		"0xnotanaddress http://a.example 100 3\n",
		"0x00000000000000000000000000000000000000aa http://a.example -1 3\n",
		"0x00000000000000000000000000000000000000aa http://a.example 100 x\n",
		"# ok\n0x00000000000000000000000000000000000000aa http://a.example 100 3\n0x00000000000000000000000000000000000000AA http://b.example 101 3\n",
	} {
		if _, err := parseList([]byte(text)); err == nil || !strings.Contains(err.Error(), "line ") {
			t.Errorf("parseList(%q): %v, want an error naming the line", text, err)
		}
	}
}

// Every URL the join's policy accepts is read back from the list file as
// it was written, so an accepted join can never leave a list the sender
// cannot read when it restarts. Each Unicode character in turn is put in a
// URL the policy would otherwise accept.
func TestEveryAcceptedURLSurvivesTheListFile(t *testing.T) {
	accepted := 0
	for r := rune(0); r <= unicode.MaxRune; r++ {
		u := "http://127.0.0.1:8935/a" + string(r) + "b"
		if code, _ := checkURL(context.Background(), u, true, nil); code != "" {
			continue
		}
		accepted++
		got, err := parseList(formatList([]entry{{nodeA, u, 1, 0, 0}}))
		if err != nil || len(got) != 1 || got[0].URL != u {
			t.Fatalf("U+%04X: accepted, and read back from the list as %v, %v", r, got, err)
		}
	}
	if accepted < 60 {
		t.Fatalf("only %d characters accepted in a URL path", accepted)
	}
}

// The list is written beside itself and renamed into place, so no
// temporary file is left beside it.
func TestListIsWrittenAtomically(t *testing.T) {
	dir := t.TempDir()
	path := filepath.Join(dir, "nodes.txt")
	for v := uint64(0); v < 2; v++ {
		if err := writeList(path, []entry{{nodeA, "http://n.example", 1, v, v}}); err != nil {
			t.Fatal(err)
		}
	}
	if got, err := readList(path); err != nil || len(got) != 1 || got[0].PaidRound != 1 {
		t.Fatalf("read back %v, %v; want the last list written", got, err)
	}
	files, _ := os.ReadDir(dir)
	if len(files) != 1 {
		t.Fatalf("the folder holds %d files, want the list alone", len(files))
	}
}

// --- the once-per-round rule ----------------------------------------------------

func TestIsDueOncePerRound(t *testing.T) {
	for _, c := range []struct {
		paid, round uint64
		want        bool
	}{{0, 1, true}, {4, 5, true}, {5, 5, false}, {6, 5, false}} {
		if got := isDue(entry{PaidRound: c.paid}, c.round); got != c.want {
			t.Errorf("isDue(paid %d, round %d) = %t, want %t", c.paid, c.round, got, c.want)
		}
	}
}

// fake stands in for the node, the chain and the signer.
type fake struct {
	path                         string
	recipient                    common.Address
	round                        uint64
	challengeErr, relayErr       error
	funded, signed, relayed      int
	paidRoundOnFileAtRelay       uint64
	blockRelay                   bool
	fundDelay, relayDelay        time.Duration // each waits this long, or until its context ends
	relayAnswered                int
	challengeCalls, relayStarted atomic.Int32
}

func wait(ctx context.Context, d time.Duration) error {
	select {
	case <-time.After(d):
		return nil
	case <-ctx.Done():
		return ctx.Err()
	}
}

func (f *fake) challenge(context.Context, entry) (*challenge, error) {
	f.challengeCalls.Add(1)
	if f.challengeErr != nil {
		return nil, f.challengeErr
	}
	return &challenge{recipient: f.recipient, round: f.round}, nil
}
func (f *fake) fund(ctx context.Context, _ common.Address) error {
	f.funded++
	return wait(ctx, f.fundDelay)
}
func (f *fake) sign(context.Context, *challenge) (string, string, error) {
	f.signed++
	return "p", "s", nil
}
func (f *fake) relay(ctx context.Context, _ *challenge, _, _ string) (int, string, error) {
	f.relayed++
	f.relayStarted.Add(1)
	if l, err := readList(f.path); err == nil && len(l) > 0 {
		f.paidRoundOnFileAtRelay = l[0].PaidRound
	}
	if f.blockRelay {
		<-ctx.Done()
		return 0, "", ctx.Err()
	}
	if f.relayErr != nil {
		return 500, "", f.relayErr
	}
	if err := wait(ctx, f.relayDelay); err != nil {
		return 0, "", err
	}
	f.relayAnswered++
	return 200, "ok", nil
}

func newBook(t *testing.T, entries ...entry) *book {
	t.Helper()
	path := filepath.Join(t.TempDir(), "nodes.txt")
	if err := writeList(path, entries); err != nil {
		t.Fatal(err)
	}
	b, err := openBook(path, 10)
	if err != nil {
		t.Fatal(err)
	}
	return b
}

// The round is on file before the paid request is sent, so a sender
// restarted after it does not send another in that round.
func TestARoundIsWrittenBeforeThePaidRequestAndSurvivesARestart(t *testing.T) {
	b := newBook(t, entry{nodeA, "http://a.example", 1, 4, 4})
	f := &fake{path: b.path, recipient: nodeA, round: 5}
	due := b.take(5, time.Now())
	if len(due) != 1 {
		t.Fatalf("%d nodes due in round 5, want 1", len(due))
	}
	if again := b.take(5, time.Now()); len(again) != 0 {
		t.Fatal("a node being paid was handed out again")
	}
	attempt(context.Background(), f, b, due[0], 5, time.Now(), 0, nil)
	if f.relayed != 1 || f.paidRoundOnFileAtRelay != 5 {
		t.Fatalf("relayed %d times with paidRound %d on file at the time, want once with 5", f.relayed, f.paidRoundOnFileAtRelay)
	}
	if len(b.take(5, time.Now().Add(time.Hour))) != 0 {
		t.Fatal("the node was due again in the round it was paid in")
	}
	restarted, err := openBook(b.path, 10)
	if err != nil {
		t.Fatal(err)
	}
	if len(restarted.take(5, time.Now())) != 0 {
		t.Fatal("after a restart the node was due again in round 5")
	}
	if len(restarted.take(6, time.Now())) != 1 {
		t.Fatal("after a restart the node was not due in round 6")
	}
}

// A paid request that fails, or never answers, is not sent again in the round.
func TestAFailedPaidRequestIsNotRepeatedInTheRound(t *testing.T) {
	for _, f := range []*fake{{relayErr: errors.New("HTTP 500")}, {blockRelay: true}} {
		b := newBook(t, entry{nodeA, "http://a.example", 1, 0, 0})
		f.path, f.recipient, f.round = b.path, nodeA, 3
		ctx, cancel := context.WithTimeout(context.Background(), 50*time.Millisecond)
		attempt(ctx, f, b, b.take(3, time.Now())[0], 3, time.Now(), 0, nil)
		cancel()
		if len(b.take(3, time.Now().Add(time.Hour))) != 0 {
			t.Fatal("the node was due again in the round its paid request failed in")
		}
		if len(b.take(4, time.Now())) != 1 {
			t.Fatal("the node was not due in the next round")
		}
	}
}

// A failure before the round is written leaves the node due, after the wait.
func TestAFailureBeforeThePaidRequestIsTriedAgain(t *testing.T) {
	b := newBook(t, entry{nodeA, "http://a.example", 1, 0, 0})
	f := &fake{path: b.path, challengeErr: errors.New("discovery: connection refused")}
	attempt(context.Background(), f, b, b.take(2, time.Now())[0], 2, time.Now(), time.Minute, nil)
	if len(b.take(2, time.Now())) != 0 {
		t.Fatal("tried again before the retry wait")
	}
	if len(b.take(2, time.Now().Add(2*time.Minute))) != 1 {
		t.Fatal("not tried again after the retry wait")
	}
	if l := b.list(); l[0].PaidRound != 0 {
		t.Fatalf("paidRound %d on a node never sent a paid request", l[0].PaidRound)
	}
}

// The challenge's recipient is checked before anything is funded or signed.
func TestARecipientMismatchIsNeitherFundedNorPaid(t *testing.T) {
	b := newBook(t, entry{nodeA, "http://a.example", 1, 0, 0})
	f := &fake{path: b.path, recipient: nodeB, round: 2}
	attempt(context.Background(), f, b, b.take(2, time.Now())[0], 2, time.Now(), 0, nil)
	if f.funded+f.signed+f.relayed != 0 {
		t.Fatalf("funded %d, signed %d, relayed %d for a challenge paying another node", f.funded, f.signed, f.relayed)
	}
	if b.list()[0].PaidRound != 0 {
		t.Fatal("the round was written for a node not paid")
	}
}

// A challenge of another round than the sender's is not paid; the node
// stays due.
func TestAChallengeOfAnotherRoundIsNotPaid(t *testing.T) {
	b := newBook(t, entry{nodeA, "http://a.example", 1, 0, 0})
	f := &fake{path: b.path, recipient: nodeA, round: 1}
	attempt(context.Background(), f, b, b.take(2, time.Now())[0], 2, time.Now(), 0, nil)
	if f.funded+f.relayed != 0 || len(b.take(2, time.Now())) != 1 {
		t.Fatal("a challenge of round 1 was paid in round 2, or the node is no longer due")
	}
}

// An attempt that starts only after the loop has seen a later round pays
// for the round it was taken in, with that round's timing: the loop hands
// it both as values. The attempt is queued, the round moves from 5 to 6,
// and then the attempt runs; the node's challenge is still of round 5.
func TestAnAttemptStartedAfterTheRoundMovesKeepsItsRound(t *testing.T) {
	b := newBook(t, entry{nodeA, "http://a.example", 1, 4, 4})
	f := &fake{path: b.path, recipient: nodeA, round: 5}
	var round atomic.Uint64
	round.Store(5)
	var mu sync.Mutex
	var queue []func()
	spawned, passed := make(chan struct{}, 10), make(chan struct{}, 10)
	kick := make(chan struct{}, 1)
	ctx, cancel := context.WithCancel(context.Background())
	l := payLoop{b: b, st: f, poll: time.Hour, attemptTimeout: time.Minute, retry: time.Hour,
		readRound: func(context.Context) (uint64, error) { return round.Load(), nil },
		after:     func(context.Context) { passed <- struct{}{} },
		spawn: func(job func()) {
			mu.Lock()
			queue = append(queue, job)
			mu.Unlock()
			spawned <- struct{}{}
		}}
	done := make(chan struct{})
	go func() { l.run(ctx, kick); close(done) }()
	<-spawned
	<-passed
	round.Store(6)
	kick <- struct{}{}
	<-passed
	mu.Lock()
	jobs := queue
	mu.Unlock()
	if len(jobs) != 1 {
		t.Fatalf("%d attempts started, want the one for round 5", len(jobs))
	}
	jobs[0]()
	cancel()
	<-done
	if f.relayed != 1 || b.list()[0].PaidRound != 5 {
		t.Fatalf("relayed %d, paidRound %d on file: the attempt taken in round 5 did not pay for round 5", f.relayed, b.list()[0].PaidRound)
	}
}

// --attempt-timeout is 0 by default, which keeps --node-timeout as the
// attempt's bound; a negative one is refused.
func TestTheAttemptBound(t *testing.T) {
	for _, c := range []struct{ node, attempt, want time.Duration }{
		{30 * time.Second, 0, 30 * time.Second}, {30 * time.Second, 75 * time.Second, 75 * time.Second},
		{30 * time.Second, 5 * time.Second, 5 * time.Second}} {
		if got, err := attemptBound(c.node, c.attempt); err != nil || got != c.want {
			t.Errorf("attemptBound(%s, %s) = %s, %v; want %s", c.node, c.attempt, got, err, c.want)
		}
	}
	if _, err := attemptBound(30*time.Second, -time.Second); err == nil {
		t.Error("a negative --attempt-timeout was accepted")
	}
}

// The attempt's bound covers the funding and signing before the paid
// request. A slow funding under --node-timeout alone leaves the paid
// request too little time, and it fails once sent; with a longer
// --attempt-timeout the same attempt is answered. Either way the paid
// request is sent exactly once in the round.
func TestALongerAttemptBoundLetsASlowlyPreparedRequestBeAnswered(t *testing.T) {
	const nodeTimeout = 300 * time.Millisecond
	for _, c := range []struct {
		attempt  time.Duration
		answered int
	}{{0, 0}, {5 * time.Second, 1}} {
		bound, err := attemptBound(nodeTimeout, c.attempt)
		if err != nil {
			t.Fatal(err)
		}
		b := newBook(t, entry{nodeA, "http://a.example", 1, 6, 6})
		f := &fake{path: b.path, recipient: nodeA, round: 7, fundDelay: 200 * time.Millisecond, relayDelay: 400 * time.Millisecond}
		l := payLoop{b: b, st: f, attemptTimeout: bound, retry: time.Hour}
		var wg sync.WaitGroup
		wg.Add(1)
		l.job(context.Background(), &wg, b.take(7, time.Now())[0], 7, time.Now())()
		if f.relayed != 1 || f.relayAnswered != c.answered {
			t.Fatalf("--attempt-timeout %s: relayed %d, answered %d; want sent once, answered %d", c.attempt, f.relayed, f.relayAnswered, c.answered)
		}
		if len(b.take(7, time.Now().Add(2*time.Hour))) != 0 || b.list()[0].PaidRound != 7 {
			t.Fatalf("--attempt-timeout %s: the node was due again in the round its paid request was sent in", c.attempt)
		}
		if len(b.take(8, time.Now().Add(2*time.Hour))) != 1 {
			t.Fatalf("--attempt-timeout %s: the node was not due in the next round", c.attempt)
		}
	}
}

// --- the challenge's payment parameters -----------------------------------------

func pbBytes(n uint64, b []byte) []byte {
	out := binary.AppendUvarint(nil, n<<3|2)
	out = binary.AppendUvarint(out, uint64(len(b)))
	return append(out, b...)
}
func pbVarint(n, v uint64) []byte {
	return binary.AppendUvarint(binary.AppendUvarint(nil, n<<3), v)
}

func params(recipient []byte, round uint64) string {
	expiration := append(pbVarint(1, round), pbBytes(2, make([]byte, 32))...)
	ticket := append(pbBytes(1, recipient), pbBytes(2, []byte{1})...)
	ticket = append(ticket, pbBytes(7, expiration)...)
	info := append(pbBytes(1, []byte("http://n.example")), pbBytes(2, ticket)...)
	info = append(info, pbBytes(4, recipient)...)
	return base64.StdEncoding.EncodeToString(info)
}

func TestReadParams(t *testing.T) {
	got, round, err := readParams(params(nodeA.Bytes(), 12))
	if err != nil || got != nodeA || round != 12 {
		t.Fatalf("got %s, %d, %v; want %s, 12", got, round, err, nodeA)
	}
	for _, p := range []string{params(nodeA.Bytes()[:19], 12), "not base64!", base64.StdEncoding.EncodeToString([]byte{0x12, 0x40})} {
		if _, _, err := readParams(p); err == nil {
			t.Errorf("readParams(%q) read a recipient", p)
		}
	}
}

// --- the join, through its HTTP answer ------------------------------------------

type joinFixture struct {
	j          *joiner
	key        *ecdsa.PrivateKey
	addr       common.Address
	now        time.Time
	registered map[common.Address]bool
	recipient  map[string]common.Address // by URL
	probed     int
}

func newJoinFixture(t *testing.T, max int) *joinFixture {
	key, _ := crypto.GenerateKey()
	fx := &joinFixture{key: key, addr: crypto.PubkeyToAddress(key.PublicKey), now: time.Unix(1795000000, 0),
		registered: map[common.Address]bool{}, recipient: map[string]common.Address{}}
	fx.registered[fx.addr] = true
	path := filepath.Join(t.TempDir(), "nodes.txt")
	b, err := openBook(path, max)
	if err != nil {
		t.Fatal(err)
	}
	fx.j = &joiner{chainID: big.NewInt(474747), registry: common.HexToAddress("0x5FbDB2315678afecb367f032d93F642f64180aa3"),
		allowPrivate: false, book: b, now: func() time.Time { return fx.now }, timeout: time.Second,
		resolve: func(context.Context, string) ([]netip.Addr, error) {
			return []netip.Addr{netip.MustParseAddr("93.184.216.34")}, nil
		},
		registered: func(_ context.Context, n common.Address) (bool, error) { return fx.registered[n], nil },
		probe: func(_ context.Context, e entry) (*challenge, error) {
			fx.probed++
			r, ok := fx.recipient[e.URL]
			if !ok {
				return nil, errors.New("discovery: connection refused")
			}
			return &challenge{recipient: r}, nil
		}}
	return fx
}

func (fx *joinFixture) body(t *testing.T, key *ecdsa.PrivateKey, node common.Address, u string, issued int64) string {
	sig := personalSign(t, key, joinMessage(fx.j.chainID, fx.j.registry, node, u, issued))
	b, _ := json.Marshal(map[string]any{"node": strings.ToLower(node.Hex()), "url": u, "issuedAt": issued, "signature": hexutil.Encode(sig)})
	return string(b)
}

func (fx *joinFixture) post(t *testing.T, body string) (int, string, http.Header) {
	t.Helper()
	w := httptest.NewRecorder()
	fx.j.ServeHTTP(w, httptest.NewRequest(http.MethodPost, "/join", strings.NewReader(body)))
	var got struct{ Code, Status string }
	json.Unmarshal(w.Body.Bytes(), &got)
	if got.Code != "" {
		return w.Code, got.Code, w.Header()
	}
	return w.Code, got.Status, w.Header()
}

func TestJoinAnswers(t *testing.T) {
	fx := newJoinFixture(t, 2)
	healthy, other := "https://n.example", "https://m.example"
	fx.recipient[healthy] = fx.addr
	now := fx.now.Unix()
	listFile := func() string { b, _ := os.ReadFile(fx.j.book.path); return string(b) }
	before := listFile()
	stranger, _ := crypto.GenerateKey()
	strangerAddr := crypto.PubkeyToAddress(stranger.PublicKey)
	unregistered, _ := crypto.GenerateKey()

	for _, c := range []struct {
		name, body string
		status     int
		code       string
	}{
		{"not JSON", "{", 400, codeBadSignature},
		{"signed by another key", fx.body(t, stranger, fx.addr, healthy, now), 400, codeBadSignature},
		{"signed for another URL", strings.Replace(fx.body(t, fx.key, fx.addr, healthy, now), healthy, other, 1), 400, codeBadSignature},
		{"too old", fx.body(t, fx.key, fx.addr, healthy, now-601), 400, codeStale},
		{"too far ahead", fx.body(t, fx.key, fx.addr, healthy, now+601), 400, codeStale},
		{"a private URL", fx.body(t, fx.key, fx.addr, "http://127.0.0.1:8935", now), 400, codeURLNotAllowed},
		{"not registered", fx.body(t, unregistered, crypto.PubkeyToAddress(unregistered.PublicKey), healthy, now), 403, codeNotRegistered},
		{"unreachable", fx.body(t, fx.key, fx.addr, other, now), 422, codeUnreachable},
	} {
		status, code, _ := fx.post(t, c.body)
		if status != c.status || code != c.code {
			t.Errorf("%s: HTTP %d %s, want %d %s", c.name, status, code, c.status, c.code)
		}
	}
	// Node X signs a join for node Y's healthy endpoint.
	fx.registered[strangerAddr] = true
	if status, code, _ := fx.post(t, fx.body(t, stranger, strangerAddr, healthy, now)); status != 403 || code != codeRecipientMismatch {
		t.Errorf("X for Y's endpoint: HTTP %d %s, want 403 %s", status, code, codeRecipientMismatch)
	}
	if listFile() != before {
		t.Fatalf("a refused join changed the list:\n%s", listFile())
	}

	// Accepted, then replayed, then an older one, then a newer one.
	first := fx.body(t, fx.key, fx.addr, healthy, now-5)
	if status, s, _ := fx.post(t, first); status != 200 || s != "listed" {
		t.Fatalf("the join: HTTP %d %s, want 200 listed", status, s)
	}
	fx.j.book.markPaid(fx.addr, 9)
	for name, body := range map[string]string{"replayed": first, "older": fx.body(t, fx.key, fx.addr, healthy, now-6)} {
		if status, code, _ := fx.post(t, body); status != 400 || code != codeStale {
			t.Errorf("%s: HTTP %d %s, want 400 %s", name, status, code, codeStale)
		}
	}
	fx.recipient[other] = fx.addr
	if status, s, _ := fx.post(t, fx.body(t, fx.key, fx.addr, other, now)); status != 200 || s != "updated" {
		t.Fatalf("the newer join: HTTP %d %s, want 200 updated", status, s)
	}
	l := fx.j.book.list()
	if len(l) != 1 || l[0].URL != other || l[0].IssuedAt != now || l[0].PaidRound != 9 {
		t.Fatalf("the list after an update: %v; want the new URL and issuedAt, and paidRound kept", l)
	}
	if onFile, _ := readList(fx.j.book.path); fmt.Sprint(onFile) != fmt.Sprint(l) {
		t.Fatalf("the file holds %v, the sender %v", onFile, l)
	}

	// The list holds two at most: a third node is refused, a listed one is not.
	k2, _ := crypto.GenerateKey()
	a2 := crypto.PubkeyToAddress(k2.PublicKey)
	fx.registered[a2] = true
	fx.recipient["https://two.example"] = a2
	if status, _, _ := fx.post(t, fx.body(t, k2, a2, "https://two.example", now)); status != 200 {
		t.Fatalf("the second node: HTTP %d", status)
	}
	k3, _ := crypto.GenerateKey()
	a3 := crypto.PubkeyToAddress(k3.PublicKey)
	fx.registered[a3] = true
	fx.recipient["https://three.example"] = a3
	probed := fx.probed
	status, code, h := fx.post(t, fx.body(t, k3, a3, "https://three.example", now))
	if status != 503 || code != codeFull || h.Get("Retry-After") == "" {
		t.Fatalf("a third node: HTTP %d %s Retry-After %q, want 503 %s with Retry-After", status, code, h.Get("Retry-After"), codeFull)
	}
	if fx.probed != probed {
		t.Fatal("a join refused as FULL reached the node")
	}
	if status, s, _ := fx.post(t, fx.body(t, fx.key, fx.addr, other, now+1)); status != 200 || s != "updated" {
		t.Fatalf("a listed node's update when full: HTTP %d %s", status, s)
	}
}

// --- making room for new nodes ----------------------------------------------------

// A full list makes room for a new node only by removing one that is gone:
// not seen answering for --evict-after-rounds rounds, and whose attempt in
// the current round, made by this sender, failed at its challenge. A node
// that answers, or that has not been tried since the sender started, keeps
// its place; one removed cannot come back with a join it sent before.
func TestAFullListMakesRoomOnlyForAGoneNode(t *testing.T) {
	fx := newJoinFixture(t, 1)
	b := fx.j.book
	b.evictAfter = 3
	k, _ := crypto.GenerateKey()
	gone := crypto.PubkeyToAddress(k.PublicKey)
	fx.registered[gone] = true
	fx.recipient["https://gone.example"] = gone
	now := fx.now.Unix()
	oldJoin := fx.body(t, k, gone, "https://gone.example", now-10)
	b.setRound(1)
	if status, s, _ := fx.post(t, oldJoin); status != 200 || s != "listed" {
		t.Fatalf("the first node: HTTP %d %s", status, s)
	}
	fx.recipient["https://n.example"] = fx.addr
	join := func(issued int64) (int, string) {
		status, code, _ := fx.post(t, fx.body(t, fx.key, fx.addr, "https://n.example", issued))
		return status, code
	}
	// Round 3: seen in round 1, two rounds ago, and failed now: not yet gone.
	b.setRound(3)
	b.answered(gone, 3, false)
	if status, code := join(now); status != 503 || code != codeFull {
		t.Fatalf("round 3: HTTP %d %s, want 503 %s", status, code, codeFull)
	}
	// Round 4: three rounds unseen, but not tried this round (as after a restart).
	b.setRound(4)
	if status, code := join(now + 1); status != 503 || code != codeFull {
		t.Fatalf("round 4, untried: HTTP %d %s, want 503 %s", status, code, codeFull)
	}
	// It answers this round: alive, it keeps its place.
	b.answered(gone, 4, true)
	if status, code := join(now + 2); status != 503 || code != codeFull {
		t.Fatalf("round 4, answered: HTTP %d %s, want 503 %s", status, code, codeFull)
	}
	if b.list()[0].SeenRound != 4 {
		t.Fatalf("seenRound %d after it answered in round 4", b.list()[0].SeenRound)
	}
	// Round 7: unseen since round 4 and failed now: removed for the new node.
	b.setRound(7)
	b.answered(gone, 7, false)
	if status, s := join(now + 3); status != 200 || s != "listed" {
		t.Fatalf("round 7: HTTP %d %s, want 200 listed", status, s)
	}
	l := b.list()
	if len(l) != 1 || l[0].Node != fx.addr || l[0].SeenRound != 7 {
		t.Fatalf("the list %v, want the new node alone, seen in round 7", l)
	}
	if onFile, _ := readList(b.path); fmt.Sprint(onFile) != fmt.Sprint(l) {
		t.Fatalf("the file holds %v, the sender %v", onFile, l)
	}
	// Its old join, replayed, is stale; and the list is full of a live node.
	if status, code, _ := fx.post(t, oldJoin); status != 400 || code != codeStale {
		t.Fatalf("the removed node's old join: HTTP %d %s, want 400 %s", status, code, codeStale)
	}
}

// With --evict-after-rounds 0, the default, a listed node keeps its place
// however long it is gone.
func TestByDefaultNoNodeIsRemoved(t *testing.T) {
	b := newBook(t, entry{nodeA, "http://a.example", 1, 0, 0})
	b.max = 1
	b.setRound(1000)
	b.answered(nodeA, 1000, false)
	if !b.full(nodeB) {
		t.Fatal("a gone node made room with --evict-after-rounds 0")
	}
}

// A list written before seenRound was kept reads each node as seen in its
// paidRound, and is written back with it.
func TestAListOfFourFieldsIsRead(t *testing.T) {
	got, err := parseList([]byte("0x00000000000000000000000000000000000000aa http://a.example 100 3\n"))
	if err != nil || len(got) != 1 || got[0].SeenRound != 3 {
		t.Fatalf("got %v, %v", got, err)
	}
	if !strings.Contains(string(formatList(got)), " 100 3 3\n") {
		t.Fatalf("written back as %q", formatList(got))
	}
}

// An attempt that fails at the challenge records the failure; one that
// gets a challenge paying the node records it seen, even when it is not
// paid this time.
func TestAnAttemptRecordsWhetherTheNodeAnswered(t *testing.T) {
	b := newBook(t, entry{nodeA, "http://a.example", 1, 0, 0})
	f := &fake{path: b.path, challengeErr: errors.New("discovery: connection refused")}
	attempt(context.Background(), f, b, b.take(2, time.Now())[0], 2, time.Now(), 0, nil)
	if b.failedIn[nodeA] != 2 || b.list()[0].SeenRound != 0 {
		t.Fatalf("failedIn %d, seenRound %d after a refused challenge", b.failedIn[nodeA], b.list()[0].SeenRound)
	}
	f = &fake{path: b.path, recipient: nodeA, round: 1}
	attempt(context.Background(), f, b, b.take(2, time.Now())[0], 2, time.Now(), 0, nil)
	if _, failed := b.failedIn[nodeA]; failed || b.list()[0].SeenRound != 2 || b.list()[0].PaidRound != 0 {
		t.Fatalf("after a challenge of another round: %v, failed %t", b.list()[0], failed)
	}
}

// --- the activity file ---------------------------------------------------------------

var payerA = common.HexToAddress("0x00000000000000000000000000000000000000cc")

// payment is a signed payment, base64, from payer to recipient, carrying
// `tickets` tickets.
func payment(recipient, payer common.Address, tickets int) string {
	p := wire.Payment{TicketParams: wire.TicketParams{Recipient: recipient.Bytes(), FaceValue: big.NewInt(1000000).Bytes(),
		WinProb: new(big.Int).Lsh(big.NewInt(1), 255).Bytes(), RecipientRandHash: bytes.Repeat([]byte{7}, 32)},
		PayerAddress: payer.Bytes(), Expiration: wire.ExpirationParams{CreationRound: 12, CreationRoundBlockHash: bytes.Repeat([]byte{9}, 32)}}
	for i := 0; i < tickets; i++ {
		p.PayerParams = append(p.PayerParams, wire.TicketPayerParams{TicketNonce: uint32(i + 1), Sig: bytes.Repeat([]byte{1}, 65)})
	}
	return base64.StdEncoding.EncodeToString(wire.EncodePayment(p))
}

type signing struct {
	fake
	payment string
}

func (s *signing) sign(context.Context, *challenge) (string, string, error) {
	s.signed++
	return s.payment, "s", nil
}

// With an activity file, each paid request is a line the explorer reads,
// naming the one ticket of the payer to the node the request carried, and
// nothing of the request or the answer. A payment that is not one ticket
// from the payer to the node is not sent.
func TestTheActivityFileNamesThePaidRequestsTicket(t *testing.T) {
	path := filepath.Join(t.TempDir(), "activity.jsonl")
	rec, err := openActivity(path, payerA, "light")
	if err != nil {
		t.Fatal(err)
	}
	rec.now = func() time.Time { return time.Unix(1795000000, 0) }
	for _, c := range []struct {
		name, payment string
		relayErr      error
	}{
		{"answered", payment(nodeA, payerA, 1), nil},
		{"failed", payment(nodeA, payerA, 1), errors.New("HTTP 500")},
		{"two tickets", payment(nodeA, payerA, 2), nil},
		{"another node's", payment(nodeB, payerA, 1), nil},
		{"another payer's", payment(nodeA, nodeB, 1), nil},
		{"not a payment", "p", nil},
	} {
		b := newBook(t, entry{nodeA, "http://a.example", 1, 0, 0})
		f := &signing{fake: fake{path: b.path, recipient: nodeA, round: 3, relayErr: c.relayErr}, payment: c.payment}
		attempt(context.Background(), f, b, b.take(3, time.Now())[0], 3, time.Now(), 0, rec)
		if sent := c.name == "answered" || c.name == "failed"; (f.relayed == 1) != sent || (b.list()[0].PaidRound == 3) != sent {
			t.Errorf("%s: relayed %d, paidRound %d", c.name, f.relayed, b.list()[0].PaidRound)
		}
	}
	data, _ := os.ReadFile(path)
	lines := strings.Split(strings.TrimSpace(string(data)), "\n")
	if len(lines) != 2 {
		t.Fatalf("%d lines, want one for each request sent:\n%s", len(lines), data)
	}
	want, _ := rec.ticket(payment(nodeA, payerA, 1), nodeA)
	for i, status := range []int{200, 500} {
		var got map[string]any
		if err := json.Unmarshal([]byte(lines[i]), &got); err != nil {
			t.Fatal(err)
		}
		id, _ := got["id"].(string)
		delete(got, "id")
		if len(id) != 32 || strings.Trim(id, "0123456789abcdef") != "" {
			t.Errorf("line %d: id %q is not 32 lowercase hex", i, id)
		}
		wantLine := map[string]any{"at": "2026-11-18T11:06:40Z", "kind": "relay", "node": strings.ToLower(nodeA.Hex()),
			"payer": strings.ToLower(payerA.Hex()), "ticket": want.Hex(), "latency_ms": got["latency_ms"],
			"status": float64(status), "source": "script"}
		if status == 200 {
			wantLine["worker"] = "light"
		}
		if fmt.Sprint(got) != fmt.Sprint(wantLine) {
			t.Errorf("line %d:\n got %v\nwant %v", i, got, wantLine)
		}
	}
	if want == (common.Hash{}) {
		t.Fatal("the ticket hashed to nothing")
	}
}

// The activity file must be a regular file: a link or a folder is refused
// when the sender starts.
func TestTheActivityFileIsARegularFile(t *testing.T) {
	dir := t.TempDir()
	target := filepath.Join(dir, "elsewhere")
	os.WriteFile(target, nil, 0o644)
	link := filepath.Join(dir, "activity.jsonl")
	os.Symlink(target, link)
	for _, p := range []string{link, dir} {
		if _, err := openActivity(p, payerA, "light"); err == nil {
			t.Errorf("%s was taken as the activity file", p)
		}
	}
}

// --- joins at once -----------------------------------------------------------------

// With --join-concurrency, a join beyond the limit is answered 503 with
// Retry-After and reaches neither the chain nor the node.
func TestJoinsBeyondTheLimitAreTurnedAway(t *testing.T) {
	fx := newJoinFixture(t, 2)
	fx.j.slots = make(chan struct{}, 1)
	fx.j.slots <- struct{}{} // a join being checked
	status, code, h := fx.post(t, fx.body(t, fx.key, fx.addr, "https://n.example", fx.now.Unix()))
	if status != 503 || code != codeUnavailable || h.Get("Retry-After") == "" || fx.probed != 0 {
		t.Fatalf("HTTP %d %s, Retry-After %q, probed %d", status, code, h.Get("Retry-After"), fx.probed)
	}
	<-fx.j.slots
	fx.recipient["https://n.example"] = fx.addr
	if status, s, _ := fx.post(t, fx.body(t, fx.key, fx.addr, "https://n.example", fx.now.Unix())); status != 200 || s != "listed" {
		t.Fatalf("with room: HTTP %d %s", status, s)
	}
}
