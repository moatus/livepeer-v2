package main

import (
	"bytes"
	"crypto/sha256"
	"embed"
	"fmt"
	"html/template"
	"io"
	"math"
	"math/big"
	"net/http"
	"net/url"
	"slices"
	"strings"
	"time"

	"github.com/ethereum/go-ethereum/common"
)

// refreshSeconds is how often the browser loads a page again.
const refreshSeconds = 15

// rpcHelp is where the banner sends an operator whose provider fails: the
// instructions for getting an RPC URL that works.
const rpcHelp = "“Getting an RPC URL” in the container's README (programs/container/README.md)"

// The pages, their stylesheet and their templates are in the binary: a
// page loads nothing from elsewhere, and the explorer reads no file to
// serve one.
//
//go:embed assets
var assets embed.FS

var stylesheet = func() []byte {
	b, err := assets.ReadFile("assets/style.css")
	if err != nil {
		panic(err)
	}
	return b
}()

func serveLivepeerMark(w http.ResponseWriter, r *http.Request) {
	http.ServeFileFS(w, r, assets, "assets/livepeer-mark.svg")
}

var stylesheetTag = fmt.Sprintf(`"%x"`, sha256.Sum256(stylesheet))

// What a figure not read shows: before the first snapshot, while the index
// catches up, or not read since; never 0.
const (
	unavailable = "unavailable"
	catchingUp  = "catching up"
	notRead     = "not read yet"
)

// units writes a whole number of base units as a decimal of the token,
// with no trailing zeros: 1500000 micro-USDC is "1.5".
func units(n *big.Int, decimals int) string {
	s := new(big.Int).Abs(n).String()
	if len(s) <= decimals {
		s = strings.Repeat("0", decimals-len(s)+1) + s
	}
	whole, frac := s[:len(s)-decimals], strings.TrimRight(s[len(s)-decimals:], "0")
	if n.Sign() < 0 {
		whole = "-" + whole
	}
	if frac == "" {
		return whole
	}
	return whole + "." + frac
}

// scorePercent writes a score, out of 10^6, as a percentage: 1000000 is 100%.
func scorePercent(n *Int) string {
	return units(new(big.Int).Mul(n.big(), big.NewInt(100)), 6) + "%"
}

// short is an address as its first and last four hex digits.
func short(a common.Address) string {
	h := a.Hex()
	return h[:6] + "…" + h[len(h)-4:]
}

var funcs = template.FuncMap{
	"refresh": func() int { return refreshSeconds },
	"short":   short,
	"tx": func(h common.Hash) string {
		x := h.Hex()
		return x[:10] + "…" + x[len(x)-8:]
	},
	"str": func(s *string) string {
		if s == nil {
			return ""
		}
		return *s
	},
	"low":          func(b *bool) bool { return b != nil && *b },
	"claimed":      func(r Round) bool { return r.Claimed != nil && *r.Claimed },
	"ring":         ring,
	"bars":         bars,
	"split":        split,
	"minted":       mintedChart,
	"mfs":          mfsGraph,
	"mfsTitle":     func() string { return mfsTitle },
	"rewardShare":  rewardShare,
	"balanceChart": balanceChart,
	"mfsRounds":    func() int { return mfsRounds },
	"nameOf":       func(n *Named) string { return name(*n) },
	"deref":        func(n *[]RoundNode) []RoundNode { return *n },
	"claimWindow":  func() int { return claimWindow + 1 },
	"gridRows":     func() int { return gridRows },
	"pathEscape":   url.PathEscape,
	"count": func(n *int) string {
		if n == nil {
			return ""
		}
		return fmt.Sprint(*n)
	},
}

// ring is the round clock: a circle whose arc is how far through the
// round the page's block is, drawn on the server.
func ring(size, stroke int, progress float64) template.HTML {
	progress = math.Max(0, math.Min(1, progress))
	r := float64(size-stroke) / 2
	c := 2 * math.Pi * r
	o := float64(size) / 2
	// Round ends add half the stroke at each end, so a short arc would draw
	// as a blob: square ends until the arc is long enough.
	cap := "butt"
	if c*progress > float64(2*stroke) {
		cap = "round"
	}
	return template.HTML(fmt.Sprintf(`<svg class="ring" width="%d" height="%d" viewBox="0 0 %d %d" aria-hidden="true">`+
		`<circle class="track" cx="%g" cy="%g" r="%.2f" fill="none" stroke-width="%d"/>`+
		`<circle class="arc" cx="%g" cy="%g" r="%.2f" fill="none" stroke-width="%d" stroke-linecap="%s" stroke-dasharray="%.2f" stroke-dashoffset="%.2f" transform="rotate(-90 %g %g)"/></svg>`,
		size, size, size, size, o, o, r, stroke, o, o, r, stroke, cap, c, c*(1-progress), o, o))
}

// bars is a small chart of fees per round, oldest first, drawn on the
// server; each bar names its round and figure.
func bars(rows []RoundFlow) template.HTML {
	if len(rows) == 0 {
		return ""
	}
	top := new(big.Int)
	for _, r := range rows {
		if r.Fees != nil && r.Fees.big().Cmp(top) > 0 {
			top = r.Fees.big()
		}
	}
	var b strings.Builder
	fmt.Fprintf(&b, `<svg class="chart" viewBox="0 0 %d 100" preserveAspectRatio="none" role="img" aria-label="Fees per round">`, len(rows)*10)
	for i, r := range rows {
		h := 0.0
		if r.Fees != nil && top.Sign() > 0 {
			h, _ = new(big.Rat).SetFrac(new(big.Int).Mul(r.Fees.big(), big.NewInt(100)), top).Float64()
		}
		fmt.Fprintf(&b, `<rect x="%d" y="%.2f" width="8" height="%.2f"><title>Round %d: %s USDC</title></rect>`,
			i*10+1, 100-h, h, r.Round, units(r.Fees.big(), 6))
	}
	b.WriteString(`</svg>`)
	return template.HTML(b.String())
}

// share is n as a fraction of top, 0 when either is not read or top is 0:
// for drawing only, never shown as a figure.
func share(n, top *big.Int) float64 {
	if n == nil || top == nil || top.Sign() <= 0 || n.Sign() <= 0 {
		return 0
	}
	f, _ := new(big.Rat).SetFrac(n, top).Float64()
	return f
}

// flowSeg is one part of a stage of the fee flow: its colour class, what
// it is, its figure in all and in the last ended round (nil: not read, or
// for the last round, none has ended), and the token.
type flowSeg struct {
	Class, Label string
	All, Last    *Int
	LPT          bool
}

// flowRow is one stage of the fee flow: the whole it divides and its parts.
type flowRow struct {
	Title, Note string
	Segs        []flowSeg
}

// split draws a stage as one bar, each part as wide as its share of the
// parts' sum in all, its figure in its title. While a part is not read
// the bar is drawn empty: the others' widths would overstate them.
func split(segs []flowSeg) template.HTML {
	sum := new(big.Int)
	for _, g := range segs {
		if g.All == nil {
			sum = nil
			break
		}
		sum.Add(sum, g.All.big())
	}
	var b strings.Builder
	b.WriteString(`<svg class="split" viewBox="0 0 1000 14" preserveAspectRatio="none" role="img" aria-label="`)
	for i, g := range segs {
		if i > 0 {
			b.WriteString(", ")
		}
		b.WriteString(template.HTMLEscapeString(g.Label))
	}
	b.WriteString(`"><rect class="track" x="0" y="0" width="1000" height="14"/>`)
	x := 0.0
	for _, g := range segs {
		w := 1000 * share(nilBig(g.All), sum)
		if w <= 0 {
			continue
		}
		unit := " USDC"
		v := ""
		if g.All != nil {
			if g.LPT {
				v, _ = roundUnits(g.All.big(), 18, readPlaces)
				unit = " LPT"
			} else {
				v = units(g.All.big(), 6)
			}
		}
		fmt.Fprintf(&b, `<rect class="%s" x="%.2f" y="0" width="%.2f" height="14"><title>%s: %s%s</title></rect>`,
			g.Class, x, w, template.HTMLEscapeString(g.Label), v, unit)
		x += w
	}
	b.WriteString(`</svg>`)
	return template.HTML(b.String())
}

func nilBig(n *Int) *big.Int {
	if n == nil {
		return nil
	}
	return n.big()
}

// mintedChart is LPT minted and burned in each charted round, drawn on
// the server: minted above, stacked by who it went to, and burned below on
// a scale of its own; a slot for each of chartRounds, so a short history
// keeps the bars' width, and the captions under the slots it fills. Each
// bar's title gives its round and figures; a burn not read has no bar.
func mintedChart(rows []MintedRound) template.HTML {
	if len(rows) == 0 {
		return ""
	}
	topMint, topBurn := new(big.Int), new(big.Int)
	for _, r := range rows {
		m := new(big.Int).Add(r.Nodes.big(), r.Validators.big())
		m.Add(m, r.Treasury.big())
		if m.Cmp(topMint) > 0 {
			topMint = m
		}
		if r.Burned != nil && r.Burned.big().Cmp(topBurn) > 0 {
			topBurn = r.Burned.big()
		}
	}
	lpt := func(n *Int) string {
		if n == nil {
			return "not read"
		}
		v, _ := roundUnits(n.big(), 18, readPlaces)
		return v
	}
	var b strings.Builder
	fmt.Fprintf(&b, `<svg class="minted" viewBox="0 0 %d 150" preserveAspectRatio="none" role="img" aria-label="LPT minted and burned per round">`, chartRounds*10)
	b.WriteString(fmt.Sprintf(`<line class="base" x1="0" y1="100" x2="%d" y2="100"/>`, chartRounds*10))
	for i, r := range rows {
		x := float64(i*10 + 1)
		title := fmt.Sprintf("<title>Round %d: minted %s LPT to nodes, %s to validators, %s to the treasury; burned %s LPT</title>",
			r.Round, lpt(r.Nodes), lpt(r.Validators), lpt(r.Treasury), lpt(r.Burned))
		y := 100.0
		fmt.Fprintf(&b, `<g>%s`, title)
		for _, part := range []struct {
			class string
			n     *Int
		}{{"nodes", r.Nodes}, {"validators", r.Validators}, {"treasury", r.Treasury}} {
			h := 96 * share(part.n.big(), topMint)
			if h > 0 {
				y -= h
				fmt.Fprintf(&b, `<rect class="%s" x="%.0f" y="%.2f" width="8" height="%.2f"/>`, part.class, x, y, h)
			}
		}
		if h := 46 * share(nilBig(r.Burned), topBurn); h > 0 {
			fmt.Fprintf(&b, `<rect class="burned" x="%.0f" y="102" width="8" height="%.2f"/>`, x, h)
		}
		// A slot whose round has neither still carries its title.
		fmt.Fprintf(&b, `<rect class="slot" x="%.0f" y="0" width="10" height="150"/></g>`, x-1)
	}
	b.WriteString(`</svg>`)
	fmt.Fprintf(&b, `<div class="axis"><div style="width:%.4f%%"><span>Round %d</span><span>Round %d</span></div></div>`,
		100*float64(len(rows))/chartRounds, rows[0].Round, rows[len(rows)-1].Round)
	return template.HTML(b.String())
}

// The pages, each its content in the frame every page shares.
var pages = func() map[string]*template.Template {
	m := map[string]*template.Template{}
	for _, name := range []string{"network", "orchestrators", "node", "apps", "app", "round", "rounds", "missing",
		"simulations", "scenario", "runs", "run", "nonetwork", "compare", "studies", "study", "activity"} {
		m[name] = template.Must(template.New(name).Funcs(funcs).ParseFS(assets, "assets/frame.html", "assets/"+name+".html"))
	}
	return m
}()

// crumb is one step of the path the page's header shows.
type crumb struct{ Label, Href string }

// frame is what every page shows around its content: the navigation, the
// provider's state, the index's progress, the round clock, the block every
// figure is read at, the scenario, and, while the provider fails, the
// banner. Its methods write figures, a figure not read as Missing.
type frame struct {
	Title     string
	Nav       string // the navigation entry the page is under
	Crumbs    []crumb
	JSON      string // the page's JSON
	Still     bool   // the browser does not load the page again
	Reload    int    // every how many seconds it does, when not every refreshSeconds
	App       bool   // a page of the app (app.go): the sidebar has Simulations and Runs
	NoNetwork bool   // no network is running: the sidebar's foot says so, and nothing says it was read
	Head      Head
	Net       *NetworkDoc     // the snapshot's, for the round clock; nil before the first
	Mine      *common.Address // the node / opens on
	Activity  bool            // the Activity page is served (--activity)
	// Operator is the node's setup status on every page in operator mode
	// (--operator); nil otherwise. Scope is "node" then, and "" otherwise.
	Operator *OperatorStatus
	Scope    string
	Missing  string
	Now      time.Time
	names    *labelSet // the labels the page is served with

	// The app's live run (deploy.go): named on every page while it goes,
	// and, once it has ended, the block its chain was last read at.
	Live    *liveRun
	Stopped *uint64
	// Side is, on a page of the app's own, the frame of the live run's
	// chain once the app has read it: the sidebar's foot is its.
	Side *frame
}

// Foot is the frame whose network the sidebar's foot shows.
func (f frame) Foot() frame {
	if f.Side != nil {
		return *f.Side
	}
	return f
}

func (f frame) figure(n *Int, decimals int, unit string) string {
	if n == nil {
		return f.Missing
	}
	return units(n.big(), decimals) + unit
}

// readPlaces is how many decimals an LPT or ETH figure is shown to.
const readPlaces = 4

// rounded is a figure of 18 decimals rounded to readPlaces for reading,
// with the exact figure as its title; exact when it has no more decimals.
// The JSON keeps every figure exact.
func (f frame) rounded(n *Int, unit string) template.HTML { return f.roundedTo(n, unit, readPlaces) }

// gasPlaces is how many decimals a key's ETH for gas is shown to: a
// faucet's grant can be a few hundredths of a milli-ETH.
const gasPlaces = 6

// GasBalance is a key's ETH for gas, to gasPlaces with the exact figure as
// its title when rounded: "0.00025 ETH".
func (f frame) GasBalance(n *Int) template.HTML { return f.roundedTo(n, " ETH", gasPlaces) }

// roundedTo is rounded, to places.
func (f frame) roundedTo(n *Int, unit string, places int) template.HTML {
	if n == nil {
		return template.HTML(template.HTMLEscapeString(f.Missing))
	}
	exact := units(n.big(), 18) + unit
	shown, ok := roundUnits(n.big(), 18, places)
	if ok {
		return template.HTML(template.HTMLEscapeString(exact))
	}
	return template.HTML(`<span title="` + template.HTMLEscapeString(exact) + `">` + template.HTMLEscapeString(shown+unit) + `</span>`)
}

// roundUnits writes n base units of a token of decimals to places, half
// away from zero, and says whether that is exact. A figure that is not 0
// but rounds to it is "< 0.0001".
func roundUnits(n *big.Int, decimals, places int) (string, bool) {
	step := new(big.Int).Exp(big.NewInt(10), big.NewInt(int64(decimals-places)), nil)
	q, r := new(big.Int).QuoRem(new(big.Int).Abs(n), step, new(big.Int))
	if r.Sign() == 0 {
		return units(n, decimals), true
	}
	if new(big.Int).Lsh(r, 1).Cmp(step) >= 0 {
		q.Add(q, big.NewInt(1))
	}
	if q.Sign() == 0 {
		return "< " + units(big.NewInt(1), places), false
	}
	if n.Sign() < 0 {
		q.Neg(q)
	}
	return units(q, places), false
}

func (f frame) USDC(n *Int) string { return f.figure(n, 6, " USDC") }

// Signed is an LPT figure that may fall below 0, with its sign: "+" when
// it rose.
func (f frame) Signed(n *Int) template.HTML {
	if n != nil && n.big().Sign() > 0 {
		return "+" + f.LPT(n)
	}
	return f.LPT(n)
}

// Seg is a part of the fee flow, in its token.
func (f frame) Seg(g flowSeg, n *Int) template.HTML {
	if g.LPT {
		return f.LPT(n)
	}
	return template.HTML(template.HTMLEscapeString(f.USDC(n)))
}

// PPM is a share in millionths as a percentage.
func (f frame) PPM(n *Int) string        { return f.figure(n, 4, "%") }
func (f frame) LPT(n *Int) template.HTML { return f.rounded(n, " LPT") }
func (f frame) ETH(n *Int) template.HTML { return f.rounded(n, " ETH") }

// Who is an address shown, with the name and the mark the page's labels
// give it; nil for an address not read.
func (f frame) Who(a *common.Address) *Named {
	if a == nil {
		return nil
	}
	n := f.names.named(*a)
	return &n
}

// Cut is a reward cut, in millionths, as a percentage.
func (f frame) Cut(n *Int) string { return f.figure(n, 4, "%") }

func (f frame) Score(n *Int) string {
	if n == nil {
		return f.Missing
	}
	return scorePercent(n)
}

func (f frame) Num(n *uint64) string {
	if n == nil {
		return f.Missing
	}
	return fmt.Sprint(*n)
}

func (f frame) Yes(b *bool) string {
	switch {
	case b == nil:
		return f.Missing
	case *b:
		return "yes"
	}
	return "no"
}

func (f frame) When(t *uint64) string {
	if t == nil {
		return f.Missing
	}
	return time.Unix(int64(*t), 0).UTC().Format("2006-01-02 15:04:05 UTC")
}

// Ago is how long before the page a block's time is.
func (f frame) Ago(t *uint64) string {
	if t == nil {
		return f.Missing
	}
	d := f.Now.Sub(time.Unix(int64(*t), 0)).Round(time.Second)
	switch {
	case d < 0:
		return "just now"
	case d < time.Minute:
		return fmt.Sprintf("%d s ago", int(d.Seconds()))
	case d < time.Hour:
		return fmt.Sprintf("%d min ago", int(d.Minutes()))
	case d < 48*time.Hour:
		return fmt.Sprintf("%.1f h ago", d.Hours())
	}
	return fmt.Sprintf("%d days ago", int(d.Hours()/24))
}

// Failure is the provider's failure, by its category; empty while it
// answers.
func (f frame) Failure() string {
	if f.Head.RPC.Failure == nil {
		return ""
	}
	return *f.Head.RPC.Failure
}

func (f frame) Help() string { return rpcHelp }

// Answering is the provider's state: "ok", "bad" or "" before its first
// answer.
func (f frame) Answering() string {
	switch a := f.Head.RPC.Answering; {
	case a == nil:
		return ""
	case *a:
		return "ok"
	}
	return "bad"
}

// Progress is the index's progress: "block X of Y" while it catches up.
func (f frame) Progress() string {
	ix := f.Head.Index
	x := ix.FirstBlock
	if ix.Through != nil {
		x = *ix.Through
	}
	switch {
	case ix.Newest == nil:
		return fmt.Sprintf("from block %d, not started", ix.FirstBlock)
	case ix.CaughtUp:
		return fmt.Sprintf("caught up at block %d", x)
	}
	return fmt.Sprintf("block %d of %d", x, *ix.Newest)
}

// clock is how far through its round the page's block is, in the blocks
// the round clock counts (NetworkDoc.ClockBlock): L1 blocks on Arbitrum.
type clock struct {
	Round, Into, Length uint64
	Progress            float64
}

func (f frame) Clock() *clock {
	n := f.Net
	if n == nil || n.Round == nil || n.RoundClockStart == nil || n.RoundLength == nil || *n.RoundLength == 0 ||
		n.ClockBlock == nil || *n.ClockBlock < *n.RoundClockStart {
		return nil
	}
	into := *n.ClockBlock - *n.RoundClockStart
	return &clock{Round: *n.Round, Into: into, Length: *n.RoundLength, Progress: float64(into) / float64(*n.RoundLength)}
}

// State is where a round's reward stands.
func (f frame) State(r Round) string {
	if r.State == nil {
		return f.Missing
	}
	switch *r.State {
	case stateWaiting:
		return fmt.Sprintf("claimable from round %d", *r.ClaimableFrom)
	case stateClaimable:
		return fmt.Sprintf("claimable now, until round %d", *r.ClaimableUntil)
	case stateExpired:
		return fmt.Sprintf("expired after round %d, never minted", *r.ClaimableUntil)
	}
	return "claimed"
}

// RoundScore is a claimed round's applied score, or for a round still to
// be claimed, the score a claim made now would read, marked as such.
func (f frame) RoundScore(r Round, now *Int) string {
	switch {
	case r.Claimed == nil || r.State == nil:
		return f.Missing
	case *r.Claimed:
		if r.ClaimScore == nil {
			return f.Missing
		}
		return scorePercent(r.ClaimScore)
	case *r.State == stateExpired:
		return ""
	case now == nil:
		return f.Missing + " (now)"
	}
	return scorePercent(now) + " (now)"
}

// Recent is the last n rounds of rows, oldest first, for a chart.
func (f frame) Recent(rows []RoundFlow, n int) []RoundFlow {
	return rows[max(0, len(rows)-n):]
}

// Newest is the last n rounds of rows, newest first, for a table.
func (f frame) Newest(rows []RoundFlow, n int) []RoundFlow {
	out := slices.Clone(f.Recent(rows, n))
	slices.Reverse(out)
	return out
}

// total sums figures: nil once one was not read, 0 for none.
type total struct {
	s      big.Int
	unread bool
}

func (t *total) add(n *Int) {
	if n == nil {
		t.unread = true
		return
	}
	t.s.Add(&t.s, n.big())
}

func (t *total) sum() *Int {
	if t.unread {
		return nil
	}
	return newInt(new(big.Int).Set(&t.s))
}

// feesTable is the fees-per-round card: a chart of the last rounds and a
// table of them, newest first.
type feesTable struct {
	frame
	Rows []RoundFlow
	Read bool
}

// FeesTable is the fees-per-round card of rows.
func (f frame) FeesTable(rows []RoundFlow, read bool) feesTable {
	return feesTable{frame: f, Rows: rows, Read: read}
}

// The pages' own figures, besides the frame.
type networkPage struct {
	frame
	Doc        NetworkDoc
	Flow       []flowRow
	Validators []Named
	Read       bool // the snapshot's lists are there
	// MFS is the nodes Network's MFS graph draws, MFSRows its table.
	MFS     []RoundNode
	MFSRows []mfsRow
}

// feeFlow is where each dollar of fees went, stage by stage, as rulebook
// v8 has it (R-16, R-28): the fees split into the node and network
// amounts; the network amount spent on buys or held; the LPT bought,
// burned or not; what was not burned, to the treasury, the validators and
// the nodes; and the nodes' amount, paid through claims or burned once
// their window closed. Every figure is a sum of events (FeeFlow).
func feeFlow(d FeeFlows) []flowRow {
	all := FeeFlow{}
	var held *Int
	if d.AllTime != nil {
		all, held = d.AllTime.FeeFlow, d.AllTime.Held
	}
	last := FeeFlow{}
	if d.LastRound != nil {
		last = d.LastRound.FeeFlow
	}
	waiting := func(f FeeFlow) *Int {
		if f.ToNodes == nil || f.NodesPaid == nil || f.NodesBurned == nil {
			return nil
		}
		w := new(big.Int).Sub(f.ToNodes.big(), f.NodesPaid.big())
		return newInt(w.Sub(w, f.NodesBurned.big()))
	}
	return []flowRow{
		{Title: "Fees paid by apps", Note: "Each settled ticket's gross, split into the node's amount and the network's (FeeSettled).",
			Segs: []flowSeg{{"node", "To the node, in USDC", all.Node, last.Node, false},
				{"network", "To the network", all.Network, last.Network, false}}},
		{Title: "The network's amount", Note: "What the buys spent of it (Bought), and what the Broker holds for the next buy (networkHeld, now).",
			Segs: []flowSeg{{"network", "Spent on LPT at the pool", all.Spent, last.Spent, false},
				{"held", "Held for a later buy", held, nil, false}}},
		{Title: "LPT bought", Note: "Burned by the buy, at the burn share of R-25's group 8 for its round, or handed on (Bought).",
			Segs: []flowSeg{{"burned", "Burned", all.Burned, last.Burned, true},
				{"kept", "Bought and not burned", all.NotBurned, last.NotBurned, true}}},
		{Title: "Bought and not burned", Note: "Handed to Claims and split (BoughtCredited, R-28): the treasury's amount at once, the validators' at the round's share mint, the nodes' through their claims.",
			Segs: []flowSeg{{"treasury", "To the treasury", all.ToTreasury, last.ToTreasury, true},
				{"validators", "To the validators", all.ToValidators, last.ToValidators, true},
				{"node", "To the nodes", all.ToNodes, last.ToNodes, true}}},
		{Title: "The nodes' amount", Note: "Paid through each claim (BoughtClaimed), burned once the round's claim window closed (UnpaidBurned), or still to be claimed or burned.",
			Segs: []flowSeg{{"node", "Paid to nodes and their holders", all.NodesPaid, last.NodesPaid, true},
				{"burned", "Burned, not earned", all.NodesBurned, last.NodesBurned, true},
				{"kept", "Not claimed or burned yet", waiting(all), waiting(last), true}}},
	}
}

type orchestratorsPage struct {
	frame
	Rows                            []NodeRow
	Read, ShowClaims                bool
	FeesThisRound, FeesAll, LPTPaid *Int
}

type nodePage struct {
	frame
	Doc                             NodeDoc
	Validators                      []Named
	Read                            bool
	ByPayer                         []NamedFlow
	Fees                            []RoundFlow
	Claims                          []ClaimRow
	ClaimCount                      int
	Columns                         []GridColumn // the paid-later grid's
	FeesThisRound, FeesAll, LPTPaid *Int
}

type appsPage struct {
	frame
	Grid                            *AppsGrid
	Rows                            []AppRow
	Read                            bool
	Deposits, Funded, Fees, Network *Int
}

type appPage struct {
	frame
	Doc  AppDoc
	Read bool
}

type missingPage struct {
	frame
	What string
}

// writePage writes a page.
func writePage(w http.ResponseWriter, status int, name string, data any) {
	var b bytes.Buffer
	if err := render(&b, name, data); err != nil {
		http.Error(w, err.Error(), http.StatusInternalServerError)
		return
	}
	w.Header().Set("Content-Type", "text/html; charset=utf-8")
	w.WriteHeader(status)
	w.Write(b.Bytes())
}

func render(w io.Writer, name string, data any) error {
	return pages[name].ExecuteTemplate(w, "frame", data)
}

// frame is the frame of a page of v.
func (e *explorer) frame(v served, title, nav, json string, crumbs ...crumb) frame {
	f := frame{Title: title, Nav: nav, JSON: json, Crumbs: crumbs, Head: v.Head, Mine: e.cfg.node, Activity: e.activity != nil, Now: e.now(), Missing: unavailable, names: v.names}
	switch {
	case v.snap != nil:
		n := v.snap.network
		f.Net = &n
	case v.Index.Newest != nil && !v.Index.CaughtUp:
		f.Missing = catchingUp
	default:
		f.Missing = notRead
	}
	if f.Operator = e.operatorStatus(v); f.Operator != nil {
		f.Scope = "node"
	}
	if e.framed != nil {
		e.framed(&f)
	}
	return f
}

// name is how a page names an account: its label, or its short address.
func name(n Named) string {
	if n.Label != nil {
		return *n.Label
	}
	return short(n.Address)
}

func (e *explorer) networkPage(w http.ResponseWriter) {
	v := e.served()
	doc := v.networkDoc()
	p := networkPage{frame: e.frame(v, "Network", "network", "/network.json", crumb{Label: "Network"}), Doc: doc, Read: v.snap != nil,
		Flow: feeFlow(doc.FeeFlow)}
	if d := doc.Validators; d != nil {
		p.Validators = *d
	}
	if m := doc.MFS; m != nil {
		for _, n := range m.Nodes {
			p.MFS = append(p.MFS, n.node())
		}
		p.MFSRows = mfsTable(m.Nodes)
	}
	writePage(w, http.StatusOK, "network", p)
}

func (e *explorer) orchestratorsPage(w http.ResponseWriter, showClaims bool) {
	v := e.served()
	p := orchestratorsPage{frame: e.frame(v, "Orchestrators", "orchestrators", "/orchestrators.json", crumb{Label: "Orchestrators"})}
	p.ShowClaims = showClaims
	if rows := v.orchestratorsDoc().Orchestrators; rows != nil {
		p.Rows, p.Read = *rows, true
		var this, all, paid total
		for _, r := range p.Rows {
			this.add(r.FeesThisRound)
			all.add(r.Fees)
			paid.add(r.LPTPaid)
		}
		p.FeesThisRound, p.FeesAll, p.LPTPaid = this.sum(), all.sum(), paid.sum()
	}
	writePage(w, http.StatusOK, "orchestrators", p)
}

// nodePage writes a node's page; mine is the page at /. Its totals are of
// every round; its lists by round are of the newest window.
func (e *explorer) nodePage(w http.ResponseWriter, n common.Address, mine bool) {
	v := e.served()
	doc, known := v.nodeDoc(n)
	shown := doc
	if v.snap != nil && known {
		from, to, _ := window(url.Values{}, v.newest())
		shown = windowed(doc, from, to)
	}
	title := name(Named{Address: n, Label: doc.Label})
	crumbs := []crumb{{Label: "Orchestrators", Href: "/orchestrators"}, {Label: title}}
	nav := "orchestrators"
	if mine {
		crumbs, nav = []crumb{{Label: "Your node"}}, "node"
	}
	f := e.frame(v, title, nav, "/orchestrators/"+n.Hex()+".json", crumbs...)
	if !known {
		e.missing(w, f, "No node is registered at "+n.Hex()+".")
		return
	}
	p := nodePage{frame: f, Doc: *shown, Read: v.snap != nil}
	if v.snap != nil && v.snap.grid != nil {
		p.Columns = v.snap.grid.Columns
	}
	if vs := doc.Testnet.Validators; vs != nil {
		for _, a := range *vs {
			p.Validators = append(p.Validators, v.names.named(a))
		}
	}
	if d := doc.FeesByPayer; d != nil {
		p.ByPayer = *d
	}
	if d := shown.FeesByRound; d != nil {
		p.Fees = *d
	}
	if d := doc.FeesByRound; d != nil {
		var all total
		for _, r := range *d {
			all.add(r.Fees)
		}
		p.FeesAll = all.sum()
	}
	if d := shown.Claims; d != nil {
		p.Claims = slices.Clone(*d)
		slices.Reverse(p.Claims)
	}
	if d := doc.Claims; d != nil {
		p.ClaimCount = len(*d)
		var paid total
		for _, c := range *d {
			paid.add(c.Paid)
		}
		p.LPTPaid = paid.sum()
	}
	if r := doc.Testnet.Round; r != nil {
		for _, row := range doc.Node.Rounds {
			if row.Round == *r {
				p.FeesThisRound = row.Fees
			}
		}
	}
	writePage(w, http.StatusOK, "node", p)
}

func (e *explorer) appsPage(w http.ResponseWriter) {
	v := e.served()
	p := appsPage{frame: e.frame(v, "Apps", "apps", "/apps.json", crumb{Label: "Apps"})}
	doc := v.appsDoc()
	p.Grid = doc.Grid
	if rows := doc.Apps; rows != nil {
		p.Rows, p.Read = *rows, true
		var deposits, funded, fees, network total
		for _, r := range p.Rows {
			deposits.add(r.Deposit)
			funded.add(r.Funded)
			fees.add(r.Fees)
			network.add(r.Network)
		}
		p.Deposits, p.Funded, p.Fees, p.Network = deposits.sum(), funded.sum(), fees.sum(), network.sum()
	}
	writePage(w, http.StatusOK, "apps", p)
}

func (e *explorer) appPage(w http.ResponseWriter, a common.Address) {
	v := e.served()
	title := name(v.names.named(a))
	f := e.frame(v, title, "apps", "/apps/"+a.Hex()+".json", crumb{Label: "Apps", Href: "/apps"}, crumb{Label: title})
	doc, known := v.appDoc(a)
	if !known {
		e.missing(w, f, "No payer has funded or paid from "+a.Hex()+".")
		return
	}
	writePage(w, http.StatusOK, "app", appPage{frame: f, Doc: *doc, Read: v.snap != nil})
}

func (e *explorer) missing(w http.ResponseWriter, f frame, what string) {
	f.Title = "Not found"
	writePage(w, http.StatusNotFound, "missing", missingPage{frame: f, What: what})
}

// serveStylesheet serves the stylesheet from the binary, unchanged while
// the binary is.
func serveStylesheet(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Content-Type", "text/css; charset=utf-8")
	w.Header().Set("ETag", stylesheetTag)
	w.Header().Set("Cache-Control", "no-cache")
	http.ServeContent(w, r, "style.css", time.Time{}, bytes.NewReader(stylesheet))
}
