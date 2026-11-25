package main

import (
	"context"
	"encoding/json"
	"fmt"
	"math"
	"math/big"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"path/filepath"
	"slices"
	"strconv"
	"strings"
	"testing"

	"github.com/ethereum/go-ethereum/common"
	"github.com/ethereum/go-ethereum/core/types"

	"lp2core/programs/index"
)

// sharedCase is the case id of the newest shared examples file, raw.
func sharedCase(t *testing.T, id string) json.RawMessage {
	t.Helper()
	files, _ := filepath.Glob("../../../vectors/october-main-text-v*.json")
	version := func(f string) int {
		v, _ := strconv.Atoi(strings.TrimSuffix(strings.TrimPrefix(filepath.Base(f), "october-main-text-v"), ".json"))
		return v
	}
	slices.SortFunc(files, func(a, b string) int { return version(a) - version(b) })
	if len(files) == 0 {
		t.Fatal("no shared examples found")
	}
	raw, err := os.ReadFile(files[len(files)-1])
	if err != nil {
		t.Fatal(err)
	}
	var doc struct {
		Cases []json.RawMessage `json:"cases"`
	}
	if err := json.Unmarshal(raw, &doc); err != nil {
		t.Fatal(err)
	}
	for _, c := range doc.Cases {
		var head struct{ ID string }
		json.Unmarshal(c, &head)
		if head.ID == id {
			return c
		}
	}
	t.Fatalf("no case %s in %s", id, files[len(files)-1])
	return nil
}

// The fee flow is the sum of the events that record each stage, never
// the rule applied to the fees: ledger-bought-split's buy of round 8 at a
// burn share of 60%, its hand-over to Claims, its nodes' claims and the
// closing burn, folded as events, give the example's burned, not burned,
// nodes paid and nodes burned. The example states what was bought, the
// nodes' and validators' amounts, what claims paid of the nodes' and the
// supply before and after; what the buy burned is what the supply lost
// less the closing burn.
func TestTheFeeFlowIsTheBoughtSplitExamplesEvents(t *testing.T) {
	var c struct {
		Inputs struct {
			Supply string `json:"lpt_supply_wei"`
			Steps  []struct {
				Action, Round, Node, Payer string
				USDC                       string `json:"usdc_micro_usdc"`
				LPT                        string `json:"lpt_wei"`
			} `json:"steps"`
		} `json:"inputs"`
		Expected struct {
			Shares map[string]struct {
				Validators string `json:"validators_wei"`
				Treasury   string `json:"treasury_wei"`
			} `json:"shares_wei"`
			Minted string `json:"lpt_minted_wei"`
			Bought map[string]struct {
				Nodes      string `json:"nodes_wei"`
				Validators string `json:"validators_wei"`
				Paid       string `json:"paid_wei"`
				Burned     bool   `json:"burned"`
			} `json:"bought_wei"`
			Supply  string                       `json:"lpt_supply_wei"`
			Fees    map[string]map[string]string `json:"fees_micro_usdc"`
			NodePay map[string]string            `json:"paid_micro_usdc"`
		} `json:"expected"`
	}
	if err := json.Unmarshal(sharedCase(t, "ledger-bought-split"), &c); err != nil {
		t.Fatal(err)
	}
	ex := c.Expected
	var usdcIn, lptBought *big.Int
	for _, s := range c.Inputs.Steps {
		if s.Action == "buy" {
			usdcIn, lptBought = wei(s.USDC), wei(s.LPT)
		}
	}
	b8, sh8 := ex.Bought["8"], ex.Shares["8"]
	if lptBought == nil || !b8.Burned {
		t.Fatal("the example has no buy, or no closing burn of round 8")
	}
	nodes, validators, paid := wei(b8.Nodes), wei(b8.Validators), wei(b8.Paid)
	unpaid := new(big.Int).Sub(nodes, paid)
	lost := new(big.Int).Add(wei(c.Inputs.Supply), wei(ex.Minted))
	lost.Sub(lost, wei(ex.Supply))
	burned := new(big.Int).Sub(lost, unpaid)
	notBurned := new(big.Int).Sub(lptBought, burned)
	treasury := new(big.Int).Sub(notBurned, nodes)
	treasury.Sub(treasury, validators)

	f := newFake()
	f.round, f.head, f.burn = 38, 700, 600_000
	addr := map[string]common.Address{"X": common.HexToAddress("0xd1"), "Y": common.HexToAddress("0xd2"),
		"Z": common.HexToAddress("0xd3"), "S": common.HexToAddress("0xd4")}
	f.logs = []types.Log{started(1, 101)}
	for _, name := range []string{"X", "Y", "Z", "S"} {
		f.logs = append(f.logs, registered(addr[name], 102))
	}
	f.logs = append(f.logs, started(8, 200))
	feesIn, network := new(big.Int), new(big.Int)
	for name, gross := range ex.Fees["8"] {
		g, node := wei(gross), wei(ex.NodePay[name])
		feesIn.Add(feesIn, g)
		network.Add(network, new(big.Int).Sub(g, node))
		f.logs = append(f.logs, event(brokerAt, "FeeSettled", 210, u(8), addr[name], payerAt, [32]byte{name[0]}, g, node,
			new(big.Int).Sub(g, node), payoutAt))
	}
	// The example gives what the nodes' claims paid in all: X, Y and Z
	// share it here, and S, with no stake, is paid none.
	third := new(big.Int).Div(paid, big.NewInt(3))
	f.logs = append(f.logs,
		event(executorAt, "Bought", 250, u(8), network, usdcIn, lptBought, burned, n(0), n(0)),
		event(claimsAt, "BoughtCredited", 250, u(8), notBurned, treasury, validators, nodes),
		started(9, 300),
		event(claimsAt, "RoundSharesMinted", 310, u(8), wei(sh8.Validators), wei(sh8.Treasury)),
		started(15, 400),
		event(claimsAt, "BoughtClaimed", 410, addr["X"], u(8), third, n(0)),
		event(claimsAt, "BoughtClaimed", 411, addr["Y"], u(8), third, n(0)),
		event(claimsAt, "BoughtClaimed", 412, addr["Z"], u(8), new(big.Int).Sub(paid, new(big.Int).Mul(third, big.NewInt(2))), n(0)),
		event(claimsAt, "BoughtClaimed", 413, addr["S"], u(8), n(0), n(0)),
		started(37, 500),
		event(claimsAt, "UnpaidBurned", 510, u(8), unpaid),
		started(38, 600))
	cfg := testConfig
	cfg.node = nil
	e := newTestExplorer(t, f, cfg)
	e.cycle(context.Background())
	net := e.served().networkDoc()
	if len(net.Unavailable) != 0 {
		t.Fatalf("unavailable: %v", net.Unavailable)
	}
	all := net.FeeFlow.AllTime
	str := func(n *Int) string {
		if n == nil {
			return "null"
		}
		return n.big().String()
	}
	got := map[string]string{"burned": str(all.Burned), "not burned": str(all.NotBurned), "nodes paid": str(all.NodesPaid),
		"nodes burned": str(all.NodesBurned), "bought": str(all.Bought), "spent": str(all.Spent), "fees": str(all.Fees),
		"to treasury": str(all.ToTreasury), "to validators": str(all.ToValidators), "to nodes": str(all.ToNodes),
		"burn": str(all.BurnPPM)}
	want := map[string]string{"burned": burned.String(), "not burned": notBurned.String(), "nodes paid": paid.String(),
		"nodes burned": unpaid.String(), "bought": lptBought.String(), "spent": usdcIn.String(), "fees": feesIn.String(),
		"to treasury": treasury.String(), "to validators": validators.String(), "to nodes": nodes.String(), "burn": "600000"}
	for k, w := range want {
		if got[k] != w {
			t.Errorf("fee_flow.all_time %s: %s, want %s", k, got[k], w)
		}
	}
	// Supply lost what the buy burned and the closing burn: the headline's
	// burned. Minted is the share mint, the one mint folded here.
	minted := new(big.Int).Add(wei(sh8.Validators), wei(sh8.Treasury))
	if h := net.Headline; str(h.Burned) != lost.String() || str(h.Minted) != minted.String() ||
		str(h.Net) != new(big.Int).Sub(minted, lost).String() {
		t.Errorf("headline: minted %s burned %s net %s; want %s, %s", str(h.Minted), str(h.Burned), str(h.Net), minted, lost)
	}
	// Round 37, the last ended, carries nothing of round 8's: each stage is
	// summed by the round its own event carries, the closing burn's being 8.
	if l := net.FeeFlow.LastRound; l == nil || l.Round != 37 || str(l.NodesBurned) != "0" || str(l.Burned) != "0" {
		t.Errorf("last round: %+v", l)
	}
	// Charted by the round each ran in: the buy's burn in 8, the share
	// mint in 9, the closing burn in 37.
	m := net.Minted
	if *m.From != 1 || *m.To != 37 || len(m.Minted) != 37 {
		t.Fatalf("chart: rounds %v to %v, %d entries", m.From, m.To, len(m.Minted))
	}
	for _, r := range m.Minted {
		wantBurned, wantV := "0", "0"
		switch r.Round {
		case 8:
			wantBurned = burned.String()
		case 9:
			wantV = sh8.Validators
		case 37:
			wantBurned = unpaid.String()
		}
		if str(r.Burned) != wantBurned || str(r.Validators) != wantV {
			t.Errorf("chart, round %d: burned %s validators %s", r.Round, str(r.Burned), str(r.Validators))
		}
	}
}

// Network stays small however many nodes and rounds there are: at 100
// nodes, each paid and claiming every round, and round 700, /network.json
// is under 64 KB and charts the last 48 ended rounds; at round 30, the 29
// that have ended. The rounds' starts, buys and share mints come through
// the index; each node's fees and claims, 140,000 events at round 700, are
// folded into its totals directly, as the index would hold them.
func TestTheNetworkDocumentIsBounded(t *testing.T) {
	cfg := testConfig
	cfg.node = nil
	for _, c := range []struct{ round, charted uint64 }{{700, 48}, {30, 29}} {
		f := newFake()
		f.round = c.round
		var nodes []common.Address
		for i := range 100 {
			nodes = append(nodes, common.BigToAddress(big.NewInt(int64(0x1000+i))))
		}
		f.members = nodes
		for i, a := range nodes {
			f.logs = append(f.logs, registered(a, 101+uint64(i)/50))
		}
		for r := uint64(1); r <= c.round; r++ {
			b := 200 + r*10
			f.logs = append(f.logs, started(r, b), bought(executorAt, r, b+3, 100_000_000),
				event(claimsAt, "RoundSharesMinted", b+4, u(r), n(10), n(50)))
		}
		f.head = 200 + c.round*10 + 9
		e := newTestExplorer(t, f, cfg)
		e.linesPerCycle = 1 // the rounds' lines are another test's
		e.cycle(context.Background())
		tt := e.ix.Totals()
		for r := uint64(1); r <= c.round; r++ {
			tt.Fees[r] = map[common.Address]*index.Flow{}
			for _, a := range nodes {
				tt.Fees[r][a] = &index.Flow{Gross: n(1_000_000), Node: n(500_000), Network: n(500_000)}
				if r > 7 {
					if tt.Claims[a] == nil {
						tt.Claims[a] = map[uint64]index.Claim{}
					}
					tt.Claims[a][r-7] = index.Claim{Round: r - 7, Score: n(1_000_000), Paid: wei("9000000000000000000"),
						Cut: n(0), Pot: wei("9000000000000000000"), Block: 200 + r*10 + 2, RanIn: r}
				}
			}
		}
		e.cycle(context.Background())
		body := get(t, handler(e), "/network.json")
		doc := e.served().networkDoc()
		if len(doc.Unavailable) != 0 {
			t.Fatalf("round %d: unavailable %v", c.round, doc.Unavailable)
		}
		if len(body) >= 64<<10 || uint64(len(doc.Minted.Minted)) != c.charted || *doc.Minted.To != c.round-1 {
			t.Errorf("round %d: %d bytes, %d rounds charted to %v", c.round, len(body), len(doc.Minted.Minted), doc.Minted.To)
		}
		if strings.Contains(body, `"fees_by_round"`) || strings.Contains(body, `"buys"`) {
			t.Errorf("round %d: /network.json still carries a list by round", c.round)
		}
		if l := doc.FeeFlow.LastRound; l == nil || l.Fees.big().Int64() != 100_000_000 {
			t.Errorf("round %d: the last round's fees are not every node's: %+v", c.round, l)
		}
		// The captions sit under the slots the rounds fill, the last under
		// the last round's: at round 30, 29 of 48.
		caption := fmt.Sprintf(`width:%.4f%%"><span>Round %d</span><span>Round %d</span>`,
			100*float64(c.charted)/48, *doc.Minted.From, *doc.Minted.To)
		if !strings.Contains(get(t, handler(e), "/network"), caption) {
			t.Errorf("round %d: the chart's captions are not under its %d rounds", c.round, c.charted)
		}
		if c.round == 700 {
			t.Logf("/network.json at 100 nodes and round 700: %d bytes", len(body))
		}
	}
}

// /rounds.json lists fees by round and the buys of the rounds asked for:
// the newest 24 by default, any 240 with from and to, and refuses more.
func TestRoundsListsAWindow(t *testing.T) {
	f := newFake()
	f.round, f.head = 300, 4000
	f.logs = []types.Log{registered(nodeAt, 110)}
	for r := uint64(1); r <= 300; r++ {
		f.logs = append(f.logs, settled(200+r*10, r, nodeAt, 1_000, 500, 500), bought(executorAt, r, 201+r*10, 7))
	}
	cfg := testConfig
	cfg.node = nil
	e := newTestExplorer(t, f, cfg)
	e.cycle(context.Background())
	h := handler(e)
	rounds := func(path string) (int, uint64, uint64) {
		m := getJSON(t, h, path)
		fees, buys := m["fees_by_round"].([]any), m["buys"].([]any)
		if len(fees) != len(buys) {
			t.Errorf("%s: %d rounds of fees, %d buys", path, len(fees), len(buys))
		}
		first := uint64(fees[0].(map[string]any)["round"].(float64))
		last := uint64(fees[len(fees)-1].(map[string]any)["round"].(float64))
		return len(fees), first, last
	}
	if n, a, b := rounds("/rounds.json"); n != 24 || a != 277 || b != 300 {
		t.Errorf("default: %d rounds, %d to %d", n, a, b)
	}
	if n, a, b := rounds("/rounds.json?from=1&to=240"); n != 240 || a != 1 || b != 240 {
		t.Errorf("1 to 240: %d rounds, %d to %d", n, a, b)
	}
	for _, q := range []string{"?from=1&to=241", "?from=9&to=8", "?from=0", "?to=x"} {
		w := httpGet(h, "/rounds.json"+q)
		if w.Code != 400 || !strings.Contains(w.Body.String(), `"error"`) {
			t.Errorf("%s: %d %s", q, w.Code, w.Body.String())
		}
	}
}

func httpGet(h http.Handler, path string) *httptest.ResponseRecorder {
	w := httptest.NewRecorder()
	h.ServeHTTP(w, httptest.NewRequest("GET", path, nil))
	return w
}

// A buy whose round's executor in force was not read may or may not
// count: every figure it would be in is null, its reason listed, and every
// other figure stays read. Buys in rounds 3, 7 and 11 (the last ended),
// each burning 2: with round 7's read failing, the headline's burned and
// net, the all-time flow's buy stages, round 7's charted burn, a
// /rounds.json window holding round 7 and the node page's latest buys are
// null, never a sum without it; with round 11's failing, the last round's
// buy stages too. With every read answered, every figure is there.
func TestAnUnreadExecutorLeavesItsBuysFiguresNull(t *testing.T) {
	str := func(n *Int) string {
		if n == nil {
			return "null"
		}
		return n.big().String()
	}
	for _, c := range []struct {
		fails                                      uint64
		burned, net, allBurned, lastBurned, chart7 string
		latest                                     bool
	}{
		{7, "null", "null", "null", "2", "null", false},
		{11, "null", "null", "null", "null", "2", false},
		{0, "6", "54", "6", "2", "2", true},
	} {
		f := newFake()
		f.executorFails = map[uint64]bool{c.fails: true}
		f.logs = []types.Log{started(1, 101), registered(nodeAt, 110), settled(150, 7, nodeAt, 1_000, 500, 500),
			bought(executorAt, 3, 300, 1), bought(executorAt, 7, 700, 1), bought(executorAt, 11, 900, 1),
			event(claimsAt, "RoundSharesMinted", 910, u(7), n(10), n(50)), started(12, 950)}
		e := newTestExplorer(t, f, testConfig)
		h := handler(e)
		e.cycle(context.Background())
		doc := e.served().networkDoc()
		hd, all, last := doc.Headline, doc.FeeFlow.AllTime, doc.FeeFlow.LastRound
		ok := len(doc.Unavailable) == 0
		if c.fails != 0 {
			ok = len(doc.Unavailable) == 1 &&
				strings.HasPrefix(doc.Unavailable[0], fmt.Sprintf("round %d's buyback executor: ", c.fails))
		}
		if !ok {
			t.Errorf("round %d failing: unavailable %v", c.fails, doc.Unavailable)
		}
		var chart7 string
		for _, r := range doc.Minted.Minted {
			if r.Round == 7 {
				chart7 = str(r.Burned)
			}
		}
		got := []string{str(hd.Burned), str(hd.Net), str(all.Burned), str(last.Burned), chart7}
		want := []string{c.burned, c.net, c.allBurned, c.lastBurned, c.chart7}
		if !slices.Equal(got, want) {
			t.Errorf("round %d failing: burned, net, all-time burned, last round burned, round 7 charted: %v, want %v",
				c.fails, got, want)
		}
		if c.fails != 0 && (all.Spent != nil || all.Bought != nil) {
			t.Errorf("round %d failing: all-time spent %s, bought %s", c.fails, str(all.Spent), str(all.Bought))
		}
		// Figures no buy is in stay read.
		if str(hd.Minted) != "60" || str(hd.Fees) != "1000" || hd.Supply == nil || str(all.Fees) != "1000" ||
			str(all.NotBurned) != "0" || last.Fees == nil {
			t.Errorf("round %d failing: a figure no buy is in is gone: %+v, %+v", c.fails, hd, all.FeeFlow)
		}
		window, early := getJSON(t, h, "/rounds.json"), getJSON(t, h, "/rounds.json?from=1&to=5")
		if (window["buys"] != nil) != c.latest || window["fees_by_round"] == nil {
			t.Errorf("round %d failing: /rounds.json buys %v, fees %v", c.fails, window["buys"], window["fees_by_round"])
		}
		if b, _ := early["buys"].([]any); len(b) != 1 {
			t.Errorf("round %d failing: rounds 1 to 5, without the unread round, list %v", c.fails, early["buys"])
		}
		if latest := getJSON(t, h, nodePath)["testnet"].(map[string]any)["buys"]; (latest != nil) != c.latest {
			t.Errorf("round %d failing: the node page's latest buys %v", c.fails, latest)
		}
		if page := get(t, h, "/network"); !strings.Contains(page, "LPT burned, all-time") {
			t.Errorf("round %d failing: the Network page did not draw", c.fails)
		}
	}
}

// A single-ended window counts listRounds from or to its one end in
// unsigned rounds, from round 1 at the least and the largest round at the
// most, across the signed boundary too; never wrapping.
func TestASingleEndedWindowNeverWraps(t *testing.T) {
	const top = math.MaxUint64
	for _, c := range []struct {
		q        string
		from, to uint64
	}{
		{"to=9223372036854775831", 9223372036854775808, 9223372036854775831},
		{"to=9223372036854775807", 9223372036854775784, 9223372036854775807},
		{"to=18446744073709551615", top - 23, top},
		{"to=23", 1, 23},
		{"to=24", 1, 24},
		{"to=25", 2, 25},
		{"from=9223372036854775800", 9223372036854775800, 9223372036854775823},
		{"from=18446744073709551615", top, top},
		{"from=18446744073709551600", 18446744073709551600, top},
		{"from=18446744073709551592", 18446744073709551592, top},
	} {
		q, _ := url.ParseQuery(c.q)
		from, to, err := window(q, 300)
		if err != nil || from != c.from || to != c.to {
			t.Errorf("%s: %d to %d, %v; want %d to %d", c.q, from, to, err, c.from, c.to)
		}
	}
	if from, to, err := window(url.Values{}, 9223372036854775900); err != nil || to-from+1 != 24 {
		t.Errorf("default past the signed boundary: %d to %d, %v", from, to, err)
	}
}
