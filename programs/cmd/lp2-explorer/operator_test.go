package main

import (
	"context"
	"log"
	"math/big"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/ethereum/go-ethereum/common"
	"github.com/ethereum/go-ethereum/core/types"
)

var operatorAt = common.HexToAddress("0xa4")

// readyFake is the fake deployment with node 0xa1 set up for operator key
// 0xa4: the key accepted, a service URI published, both keys funded.
func readyFake() *fakeChain {
	f := newFake()
	f.logs = deployment()
	f.operators = map[common.Address]common.Address{nodeAt: operatorAt}
	f.uris = map[common.Address]string{nodeAt: "https://node.example:8935"}
	return f
}

func operatorConfig() config {
	cfg := testConfig
	cfg.operator = &operatorAt
	return cfg
}

func statusOf(t *testing.T, f *fakeChain) *OperatorStatus {
	t.Helper()
	e := newTestExplorer(t, f, operatorConfig())
	e.cycle(context.Background())
	return e.operatorStatus(e.served())
}

func step(st *OperatorStatus, key string) SetupStep {
	for _, s := range st.Steps {
		if s.Key == key {
			return s
		}
	}
	return SetupStep{}
}

func TestAReadyNodeIsReady(t *testing.T) {
	st := statusOf(t, readyFake())
	if st.State != opReady || !strings.HasPrefix(st.Next, "Serving") || *st.Round != 12 || *st.BlocksLeft != 40 {
		t.Errorf("%+v", st)
	}
	if st.Gas[0].Address != nodeAt || st.Gas[1].Address != operatorAt || st.Gas[1].Wei.big().Int64() != 2_000_000_000_000_000 ||
		low(st.Gas[1].Low) {
		t.Errorf("gas: %+v", st.Gas)
	}
	// Low gas keeps it ready and names the key to top up.
	f := readyFake()
	f.balances = map[common.Address]*big.Int{operatorAt: big.NewInt(5)}
	if st := statusOf(t, f); st.State != opReady || !strings.Contains(st.Next, operatorAt.Hex()) || !low(st.Gas[1].Low) {
		t.Errorf("low operator gas: %+v", st)
	}
}

// Each step not done is the next step, with what it waits for; one not
// read is never ready.
func TestASetupStepNotDoneIsTheNextStep(t *testing.T) {
	cases := []struct {
		name, state, key, says string
		change                 func(*fakeChain)
	}{
		{"unfunded operator", opSetup, "gas", operatorAt.Hex(), func(f *fakeChain) {
			f.balances = map[common.Address]*big.Int{operatorAt: new(big.Int)}
		}},
		{"operator not accepted", opSetup, "operator", "proposes the operator key", func(f *fakeChain) { f.operators = nil }},
		{"another operator", opSetup, "operator", validatorAt.Hex(), func(f *fakeChain) {
			f.operators = map[common.Address]common.Address{nodeAt: validatorAt}
		}},
		{"bond next round", opSetup, "bond", "counts from round 13, in about 40 blocks", func(f *fakeChain) {
			f.stakes = map[common.Address]string{nodeAt: "0"}
			f.stakeNext = map[common.Address]string{nodeAt: "1000"}
		}},
		{"no bond", opSetup, "bond", "test LPT grant", func(f *fakeChain) { f.stakes = map[common.Address]string{nodeAt: "0"} }},
		{"not listed", opSetup, "listed", "LP2_PUBLISH_SERVICE_URI", func(f *fakeChain) { f.uris = map[common.Address]string{nodeAt: ""} }},
		{"listing unread", opUnknown, "listed", "not read", func(f *fakeChain) { f.uris = nil }},
	}
	for _, c := range cases {
		f := readyFake()
		c.change(f)
		st := statusOf(t, f)
		s := step(st, c.key)
		if st.State != c.state || !strings.Contains(st.Next, c.says) || s.Done != nil && *s.Done {
			t.Errorf("%s: %s %q, step %+v", c.name, st.State, st.Next, s)
		}
	}
}

func TestStatusBeforeTheChainIsReadIsUnknown(t *testing.T) {
	e := newTestExplorer(t, readyFake(), operatorConfig())
	h := handler(e)
	m := getJSON(t, h, "/status.json")
	if m["state"] != opUnknown || m["operator"] != operatorAt.Hex() || m["chain_id"] != nil {
		t.Errorf("%v", m)
	}
	e.cycle(context.Background())
	if m := getJSON(t, h, "/status.json"); m["state"] != opReady || m["chain_id"] != 1337.0 || m["service_uri"] != "https://node.example:8935" {
		t.Errorf("%v", m)
	}
	// Without --operator there is no status, on a page or at /status.json.
	plain := newTestExplorer(t, readyFake(), testConfig)
	plain.cycle(context.Background())
	if plain.frame(plain.served(), "", "", "").Operator != nil {
		t.Error("a status without --operator")
	}
	if w := serveOne(handler(plain), httptest.NewRequest("GET", "/status.json", nil)); w.Code != http.StatusNotFound {
		t.Errorf("/status.json without --operator: %d", w.Code)
	}
}

// scopeLines are a node's own jobs (settled, failed and settled, pending,
// no ticket) and two lines not its own: an app's line carrying the ticket
// of block 170, and another node's.
func scopeLines() []string {
	own := map[string]any{"source": "node", "via": "Orchestrator", "kind": "relay", "worker": "light"}
	with := func(more map[string]any) map[string]any {
		m := map[string]any{}
		for k, v := range own {
			m[k] = v
		}
		for k, v := range more {
			m[k] = v
		}
		return m
	}
	return []string{
		jobLine("settled", with(nil)),
		jobLine("failed", with(map[string]any{"ticket": ticketOf(160), "status": 502})),
		jobLine("pending", with(map[string]any{"ticket": ticketOf(165)})),
		jobLine("no-ticket", with(map[string]any{"ticket": "", "status": 0, "kind": "media", "worker": "media"})),
		jobLine("app", map[string]any{"ticket": ticketOf(170), "source": "api", "via": "Builder Core"}),
		jobLine("other-node", with(map[string]any{"node": validatorAt.Hex(), "ticket": ticketOf(180)})),
	}
}

// scopeLogs add FeeSettled to the node for blocks 160 and 170, and to
// another node for 180.
func scopeLogs() []types.Log {
	return append(deployment(), settled(160, 3, nodeAt, 2_000_000, 1_000_000, 1_000_000),
		settled(170, 3, nodeAt, 3_000_000, 1_500_000, 1_500_000), settled(180, 3, validatorAt, 4_000_000, 2_000_000, 2_000_000))
}

func scoped(t *testing.T, cfg config) (*explorer, http.Handler) {
	t.Helper()
	f := readyFake()
	f.logs = scopeLogs()
	cfg.activity = filepath.Join(t.TempDir(), "activity.jsonl")
	appendTo(t, cfg.activity, strings.Join(scopeLines(), ""))
	e := newTestExplorer(t, f, cfg)
	e.cycle(context.Background())
	return e, handler(e)
}

// In operator mode only the node's own observed jobs count; a settled
// ticket no such job carried is listed apart, whatever another line says.
func TestOperatorActivityIsTheNodesOwn(t *testing.T) {
	e, h := scoped(t, operatorConfig())
	doc := activityOf(t, e, "")
	if doc.Scope != "node" || *doc.Node != nodeAt || doc.Total != 4 || doc.OtherJobs != 2 || doc.Settled != 2 || doc.Pending != 1 ||
		doc.NoTicket != 1 || doc.Failed != 2 || doc.Fees.big().Int64() != 3_000_000 || doc.NodeFees.big().Int64() != 1_500_000 {
		t.Errorf("figures: %+v", doc)
	}
	for _, r := range doc.Rows {
		if r.Source != "node" || r.Via != "Orchestrator" || r.Settled != (r.ID == "settled" || r.ID == "failed") {
			t.Errorf("%+v", r)
		}
	}
	u := doc.Unmatched
	if u == nil || u.Count != 1 || u.Gross.big().Int64() != 3_000_000 || u.NodeAmount.big().Int64() != 1_500_000 ||
		u.Rows[0].Ticket != ticketOf(170) || u.Rows[0].Block != 170 || u.Rows[0].Round != 3 {
		t.Errorf("unmatched: %+v", u)
	}
	if w := serveOne(h, httptest.NewRequest("GET", "/activity.json?id=app", nil)); w.Code != http.StatusNotFound {
		t.Errorf("a line out of scope is found: %d", w.Code)
	}
	if page := get(t, h, "/activity"); !strings.Contains(page, "settled") {
		t.Error("the page does not render")
	}
}

// Without --operator the page is as it was: every line, nothing apart.
func TestActivityWithoutOperatorKeepsEveryLine(t *testing.T) {
	e, _ := scoped(t, testConfig)
	doc := activityOf(t, e, "")
	if doc.Scope != "all" || doc.Node != nil || doc.Unmatched != nil || doc.Total != 6 || doc.OtherJobs != 0 {
		t.Errorf("%+v", doc)
	}
}

func TestTxLinksFollowTheChain(t *testing.T) {
	sepolia, local := uint64(421614), uint64(1337)
	f := frame{Head: Head{ChainID: &sepolia}}
	if got := f.TxURL(ticketOf(1)); got != "https://sepolia.arbiscan.io/tx/"+ticketOf(1) {
		t.Error(got)
	}
	if got := f.AddressURL(nodeAt); got != "https://sepolia.arbiscan.io/address/"+nodeAt.Hex() {
		t.Error(got)
	}
	for _, g := range []frame{{Head: Head{ChainID: &local}}, {}} {
		if g.TxURL(ticketOf(1)) != "" || g.AddressURL(nodeAt) != "" {
			t.Error("a link on a chain with no block explorer")
		}
	}
}

// TestPreviewOperator serves the operator pages from fixtures, for working
// on the templates: LP2_EXPLORER_PREVIEW=127.0.0.1:PORT, and
// LP2_EXPLORER_PREVIEW_STATE=setup for a node mid-setup. Skipped without.
func TestPreviewOperator(t *testing.T) {
	listen := os.Getenv("LP2_EXPLORER_PREVIEW")
	if listen == "" {
		t.Skip("LP2_EXPLORER_PREVIEW is not set")
	}
	if !loopback(listen) {
		t.Fatalf("LP2_EXPLORER_PREVIEW %s is not a loopback address", listen)
	}
	f := readyFake()
	f.chainID = 421614
	f.logs = scopeLogs()
	if os.Getenv("LP2_EXPLORER_PREVIEW_STATE") == "setup" {
		f.operators = nil
		f.uris = map[common.Address]string{nodeAt: ""}
		f.stakes = map[common.Address]string{nodeAt: "0"}
		f.stakeNext = map[common.Address]string{nodeAt: "1000000000000000000000"}
		f.balances = map[common.Address]*big.Int{operatorAt: new(big.Int)}
	}
	cfg := operatorConfig()
	cfg.activity = filepath.Join(t.TempDir(), "activity.jsonl")
	appendTo(t, cfg.activity, strings.Join(scopeLines(), ""))
	e := newTestExplorer(t, f, cfg)
	e.cycle(context.Background())
	log.Printf("preview: http://%s/ , /activity , /status.json (Ctrl-C stops)", listen)
	t.Fatal(serve(listen, handler(e)))
}
