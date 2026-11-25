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
	"regexp"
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

// Every list keyed by round is a window: /rounds.json's fees by round,
// buys and rows, a node's fees by round and claims, and a payer's fees by
// round are the newest 24 by default, any 240 with from and to, and a
// span over that is refused with 400. At 100 nodes and 100 payers the
// paid-later grid draws 8 nodes and counts the other 92, and the
// payer-by-node grid is 8 payers by 8 nodes, each with the others summed,
// its cells adding up to every fee paid. The nodes' and payers' fees and
// claims are folded into the index's totals directly, as it would hold
// them.
func TestRoundsListsAWindow(t *testing.T) {
	const now, many = 300, 100
	f := newFake()
	f.round, f.head = now, 4000
	nodes := []common.Address{nodeAt}
	f.logs = []types.Log{registered(nodeAt, 110)}
	for i := 1; i < many; i++ {
		nodes = append(nodes, common.BigToAddress(big.NewInt(int64(0x1000+i))))
		f.logs = append(f.logs, registered(nodes[i], 110))
	}
	for r := uint64(1); r <= now; r++ {
		f.logs = append(f.logs, settled(200+r*10, r, nodeAt, 1_000, 500, 500), bought(executorAt, r, 201+r*10, 7))
	}
	cfg := testConfig
	cfg.node = nil
	e := newTestExplorer(t, f, cfg)
	e.linesPerCycle = 1 // the rounds' lines are another test's
	e.cycle(context.Background())
	tt := e.ix.Totals()
	payers := []common.Address{payerAt}
	for i := 1; i < many; i++ {
		payers = append(payers, common.BigToAddress(big.NewInt(int64(0x2000+i))))
	}
	total := big.NewInt(int64(now * 1_000)) // payerAt's tickets to nodeAt
	for i, p := range payers[1:] {
		pt := &index.Payer{Funded: n(0), Released: n(0), Fees: &index.Flow{Gross: n(0), Node: n(0), Network: n(0)},
			ByNode: map[common.Address]*index.Flow{}, ByRound: map[uint64]*index.Flow{}, ByRoundNode: map[uint64]map[common.Address]*index.Flow{}}
		tt.PayerOf[p], tt.Payers = pt, append(tt.Payers, p)
		for j, a := range nodes {
			for _, r := range []uint64{now - 2, now - 1} {
				g := n(int64((i + 1) * (j + 1)))
				fl := &index.Flow{Gross: g, Node: n(0), Network: g}
				pt.Fees.Gross.Add(pt.Fees.Gross, g)
				for _, m := range []map[common.Address]*index.Flow{pt.ByNode, tt.NodeFees} {
					if m[a] == nil {
						m[a] = &index.Flow{Gross: n(0), Node: n(0), Network: n(0)}
					}
					m[a].Gross.Add(m[a].Gross, g)
				}
				if pt.ByRound[r] == nil {
					pt.ByRound[r] = &index.Flow{Gross: n(0), Node: n(0), Network: n(0)}
					pt.ByRoundNode[r] = map[common.Address]*index.Flow{}
				}
				pt.ByRound[r].Gross.Add(pt.ByRound[r].Gross, g)
				pt.ByRoundNode[r][a] = fl
				total.Add(total, g)
			}
		}
	}
	tt.Claims[nodeAt] = map[uint64]index.Claim{}
	for r := uint64(1); r <= now-7; r++ {
		tt.Claims[nodeAt][r] = index.Claim{Round: r, Score: n(1_000_000), Paid: n(1), Cut: n(0), Pot: n(1), Block: 200 + r*10 + 70, RanIn: r + 7}
	}
	tt.FeePots[nodeAt] = map[uint64]*big.Int{}
	for r := uint64(1); r <= now; r++ {
		tt.FeePots[nodeAt][r] = n(250)
	}
	e.cycle(context.Background())
	h := handler(e)
	// count is the length of each list a document holds by round, and the
	// first and last round of the first.
	count := func(path string, keys ...string) (int, uint64, uint64) {
		m := getJSON(t, h, path)
		var first []any
		for i, k := range keys {
			l, ok := m[k].([]any)
			if !ok {
				t.Fatalf("%s: no %s: %v", path, k, m["unavailable"])
			}
			if i == 0 {
				first = l
			} else if len(l) != len(first) {
				t.Errorf("%s: %d of %s, %d of %s", path, len(first), keys[0], len(l), k)
			}
		}
		return len(first), num(first[0], "round"), num(first[len(first)-1], "round")
	}
	app := "/apps/" + payerAt.Hex() + ".json"
	for _, c := range []struct {
		path string
		keys []string
		last uint64 // the newest round the list holds
	}{
		{"/rounds.json", []string{"fees_by_round", "buys", "rounds"}, now},
		{nodePath, []string{"fees_by_round"}, now},
		{nodePath, []string{"claims"}, now - 7},
		{app, []string{"fees_by_round"}, now},
	} {
		if k, a, b := count(c.path, c.keys...); k != 24 || a != now-23 || b != now {
			if c.last == now || k != 17 || b != c.last { // claims: the 17 claimed of the newest 24
				t.Errorf("%s %v, by default: %d rounds, %d to %d", c.path, c.keys, k, a, b)
			}
		}
		if k, a, b := count(c.path+"?from=1&to=240", c.keys...); k != 240 || a != 1 || b != 240 {
			t.Errorf("%s %v, 1 to 240: %d rounds, %d to %d", c.path, c.keys, k, a, b)
		}
		for _, q := range []string{"?from=1&to=241", "?from=9&to=8", "?from=0", "?to=x"} {
			w := httpGet(h, c.path+q)
			if w.Code != 400 || !strings.Contains(w.Body.String(), `"error"`) {
				t.Errorf("%s%s: %d %s", c.path, q, w.Code, w.Body.String())
			}
		}
	}
	// A node's fee pots, a list by round inside fee_share, are windowed
	// as its other lists are, on its JSON and on its page.
	pots := func(path string) (int, uint64, uint64) {
		l := getJSON(t, h, path)["fee_share"].(map[string]any)["pots"].([]any)
		if len(l) == 0 {
			return 0, 0, 0
		}
		return len(l), num(l[0], "round"), num(l[len(l)-1], "round")
	}
	if k, a, b := pots(nodePath); k != 24 || a != now-23 || b != now {
		t.Errorf("a node's fee pots, by default: %d rounds, %d to %d", k, a, b)
	}
	if k, a, b := pots(nodePath + "?from=1&to=240"); k != 240 || a != 1 || b != 240 {
		t.Errorf("a node's fee pots, 1 to 240: %d rounds, %d to %d", k, a, b)
	}
	page := get(t, h, "/orchestrators/"+nodeAt.Hex())
	held := page[strings.Index(page, "Holders' share of the fees"):strings.Index(page, "Fees by payer")]
	if k := len(regexp.MustCompile(`<tr><td>\d+</td><td class="n">`).FindAllString(held, -1)); k != 24 {
		t.Errorf("a node's page draws %d of its fee pots, not the newest 24", k)
	}

	// A payer's page keeps the fees table every page shares: its newest 30
	// rounds (its JSON's window is 24), with the chart's 48.
	page = get(t, h, "/apps/"+payerAt.Hex())
	paid := page[strings.Index(page, "Fees per round"):strings.Index(page, "Nodes paid")]
	if k := len(regexp.MustCompile(`<tr><td>\d+</td><td class="n">`).FindAllString(paid, -1)); k != 30 {
		t.Errorf("a payer's page draws %d rounds of fees, not its newest 30", k)
	}

	if w := httpGet(h, "/rounds?from=1&to=241"); w.Code != 400 {
		t.Errorf("the Rounds page of 241 rounds: %d", w.Code)
	}
	page = get(t, h, "/rounds?to=100")
	if !strings.Contains(page, `href="/rounds?to=76"`) || !strings.Contains(page, `href="/rounds?from=101"`) ||
		strings.Count(page, `<tr class="link"><td><a href="/rounds/`) != 24 {
		t.Errorf("the Rounds page of rounds 77 to 100 has not its 24 rows, older and newer links")
	}

	grid := getJSON(t, h, "/rounds.json")["grid"].(map[string]any)
	if g, o := len(grid["nodes"].([]any)), len(grid["others"].([]any)); g != 8 || o != many-8 {
		t.Errorf("the paid-later grid draws %d nodes and counts %d", g, o)
	}
	apps := getJSON(t, h, "/apps.json")
	g := apps["grid"].(map[string]any)
	rows := g["rows"].([]any)
	if len(g["payers"].([]any)) != 8 || len(g["nodes"].([]any)) != 8 || num(g, "other_payers") != many-8 ||
		num(g, "other_nodes") != many-8 || len(rows) != 9 || len(apps["apps"].([]any)) != many {
		t.Fatalf("the payer-by-node grid: %d payers, %d nodes, %v and %v others, %d rows; %d payers listed",
			len(g["payers"].([]any)), len(g["nodes"].([]any)), g["other_payers"], g["other_nodes"], len(rows), len(apps["apps"].([]any)))
	}
	sum := new(big.Int)
	for _, r := range rows {
		cells := r.(map[string]any)["cells"].([]any)
		if len(cells) != 9 {
			t.Errorf("a row of %d cells", len(cells))
		}
		for _, c := range cells {
			v, _ := new(big.Int).SetString(c.(map[string]any)["all_time_fees_usdc_micro"].(string), 10)
			sum.Add(sum, v)
		}
	}
	if sum.Cmp(total) != 0 {
		t.Errorf("the grid's cells add up to %s, every fee paid is %s", sum, total)
	}
	if page := get(t, h, "/apps"); strings.Count(page, `<td class="n pair`) != 81 || !strings.Contains(page, "92 other payers") {
		t.Errorf("the Apps page does not draw the grid 9 by 9")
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
