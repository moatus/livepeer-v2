package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"math/big"
	"net/http"
	"net/url"
	"os"
	"slices"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/ethereum/go-ethereum/common"
	"github.com/ethereum/go-ethereum/common/hexutil"
	"github.com/ethereum/go-ethereum/crypto"
	"github.com/ethereum/go-ethereum/rpc"

	"lp2core/programs/chain"
	"lp2core/programs/index"
)

// cycleEvery is how often the loop reads: commits the pages since the
// last and then reads a snapshot.
const cycleEvery = 15 * time.Second

// config is what the explorer is given.
type config struct {
	controller, params, ledger, claims, usdc common.Address
	lpt                                      *common.Address
	node                                     *common.Address // the container's node, which / opens on
	operator                                 *common.Address // the node's operator key: operator mode (operator.go)
	first                                    uint64
	rpcURL                                   string // only to tell its failure by scheme and host (chain.Describe)
	labels                                   string
	activity                                 string             // the log of finished jobs the Activity page shows; empty: no such page
	activityHistory                          bool               // older jobs of that log stay nameable (--activity-history)
	senderPort                               int                // the port of the page that sends a job, for a link to it; 0: none
	runnerPort                               int                // the node's loopback port, for its discovery (runners.go); 0: none
	runners                                  []configuredRunner // the extra apps --runners configures
}

// The steps of a cycle, by which a failure is told until the step next
// succeeds.
const (
	stepNewest    = "the chain's newest block"
	stepContracts = "the contracts the Controller names"
	stepIndex     = "the index"
	stepSnapshot  = "the snapshot"
	stepRounds    = "the ended rounds' values and stakes"
	stepLabels    = "the labels file"
)

var steps = []string{stepNewest, stepContracts, stepIndex, stepRounds, stepSnapshot, stepLabels}

// explorer runs the loop that reads the chain, and serves what the loop
// last published: HTTP requests never wait on the chain and never read it.
type explorer struct {
	cfg   config
	src   *index.Source
	ix    *index.Index
	every time.Duration
	now   func() time.Time // for the age of a block a page shows
	// stop is called with a deployment the index refuses: the explorer
	// stops, rather than read another deployment into the folder.
	stop func(error)
	// framed, when set, completes the frame of each page: the app's, for
	// the chain of its live run (deploy.go).
	framed func(*frame)

	// The loop's own, untouched by requests.
	contracts *index.Contracts
	chainID   *uint64              // read with the contracts
	kept      map[string][]any     // views whose answer cannot change
	times     map[uint64]blockFact // block times and L1 numbers read
	labels    labels
	activity  *activityLog // nil without --activity
	runners   *runnerWatch // nil without --runner-port
	rollbacks int          // the index's rollbacks this loop has seen
	// lines are the lines of rounds.jsonl the snapshot reads, kept while
	// their rounds are recent; checks each ended round's check.
	lines  map[uint64]*index.RoundLine
	checks map[uint64]checkMemo
	// linesPerCycle, when set, is the request elements a cycle spends on
	// rounds.jsonl's lines; otherwise a cycle's worth at the provider's rate.
	linesPerCycle int

	mu       sync.Mutex
	rpc      RPCState
	progress Progress
	failed   map[string]string // each step failing, with its reason
	chain    *uint64           // the chain's id, once read
	snap     *snapshot
}

func newExplorer(cfg config, src *index.Source, ix *index.Index) *explorer {
	e := &explorer{cfg: cfg, src: src, ix: ix, every: cycleEvery, now: time.Now, stop: func(err error) { fail(err) },
		kept: map[string][]any{}, times: map[uint64]blockFact{}, labels: labels{path: cfg.labels}, failed: map[string]string{},
		lines: map[uint64]*index.RoundLine{}, checks: map[uint64]checkMemo{}}
	e.rpc.Provider = provider(cfg.rpcURL)
	e.progress = Progress{FirstBlock: ix.First(), ResumedFrom: ix.ResumedFrom(), PageBlocks: ix.PageBlocks}
	if through, _, ok := ix.Through(); ok {
		e.progress.Through = &through
	}
	if cfg.activity != "" {
		e.activity = &activityLog{path: cfg.activity, history: cfg.activityHistory && cfg.operator == nil}
		if cfg.operator != nil {
			e.activity.scope = cfg.node
		}
	}
	if cfg.runnerPort != 0 {
		e.runners = newRunnerWatch(cfg.runnerPort, cfg.runners)
	}
	src.Seen = e.seen
	e.readLabels()
	return e
}

// provider is the RPC URL's scheme and host, and nothing else it carries.
func provider(rpcURL string) string {
	u, err := url.Parse(rpcURL)
	if err != nil || u.Host == "" {
		return ""
	}
	return u.Scheme + "://" + u.Host
}

// seen publishes the provider's state after each batch: the failure's
// category from the first failed request until the next success.
func (e *explorer) seen(_ string, err error) {
	e.mu.Lock()
	defer e.mu.Unlock()
	answering := err == nil
	e.rpc.Answering = &answering
	if err != nil {
		why := chain.Describe(err, e.cfg.rpcURL)
		e.rpc.Failure = &why
	} else {
		e.rpc.Failure = nil
	}
}

// note publishes a step's failure, or with err nil its success.
func (e *explorer) note(step string, err error) {
	e.mu.Lock()
	defer e.mu.Unlock()
	if err == nil {
		delete(e.failed, step)
		return
	}
	e.failed[step] = step + ": " + chain.Describe(err, e.cfg.rpcURL)
}

// run starts a cycle every e.every, counted from the start of the last
// (one that takes longer is followed by the next at once), until ctx ends.
// So a provider that starts failing is asked again within one cycle, and
// the banner shows within a cycle and a request's timeout. The labels file
// is read every e.every on its own, so a change to it shows within a cycle
// whatever the provider does.
func (e *explorer) run(ctx context.Context) {
	done := make(chan struct{})
	go func() {
		defer close(done)
		for {
			select {
			case <-ctx.Done():
				return
			case <-time.After(e.every):
				e.readLabels()
			}
		}
	}()
	defer func() { <-done }()
	if e.runners != nil {
		go e.runners.loop(ctx, e.every)
	}
	for {
		start := time.Now()
		e.cycle(ctx)
		select {
		case <-ctx.Done():
			return
		case <-time.After(e.every - time.Since(start)):
		}
	}
}

// readLabels reads the labels file, takes it again if it changed, and publishes
// whether it could.
func (e *explorer) readLabels() {
	e.note(stepLabels, e.labels.reload())
}

// cycle reads the newest block, commits the index's pages up to it,
// publishing its progress after each, then reads the snapshot at the last
// checkpoint and publishes it once all of it is read.
func (e *explorer) cycle(ctx context.Context) {
	var newest struct {
		Number hexutil.Uint64 `json:"number"`
		Time   hexutil.Uint64 `json:"timestamp"`
	}
	req := []rpc.BatchElem{{Method: "eth_getBlockByNumber", Args: []any{"latest", false}, Result: &newest}}
	e.src.Send(ctx, stepNewest, req)
	e.note(stepNewest, req[0].Error)
	if req[0].Error != nil {
		return
	}
	head, headTime := uint64(newest.Number), uint64(newest.Time)
	e.mu.Lock()
	e.rpc.NewestBlock, e.rpc.NewestBlockTime, e.progress.Newest = &head, &headTime, &head
	e.mu.Unlock()

	if e.contracts == nil {
		err := e.resolve(ctx)
		e.note(stepContracts, err)
		if err != nil {
			if errors.Is(err, index.ErrDeployment) {
				e.stop(err)
			}
			return
		}
	}
	err := e.ix.CatchUp(ctx, e.src, *e.contracts, head, e.published)
	e.published()
	e.note(stepIndex, err)
	if err != nil {
		return
	}
	through, hash, ok := e.ix.Through()
	if !ok {
		return
	}
	if e.ix.Rollbacks() != e.rollbacks {
		// Everything derived from the chain goes with the branch it came from.
		e.rollbacks, e.kept, e.times = e.ix.Rollbacks(), map[string][]any{}, map[uint64]blockFact{}
		e.lines, e.checks = map[uint64]*index.RoundLine{}, map[uint64]checkMemo{}
	}
	// The ended rounds' lines first, so the snapshot takes what they hold
	// from them; a failure leaves the rest for the next cycle.
	e.note(stepRounds, e.readLines(ctx, hash))
	s, err := e.read(ctx, through, hash)
	e.note(stepSnapshot, err)
	if err != nil {
		return
	}
	e.mu.Lock()
	e.snap = s
	e.mu.Unlock()
}

// published publishes the index's progress.
func (e *explorer) published() {
	e.mu.Lock()
	defer e.mu.Unlock()
	if through, _, ok := e.ix.Through(); ok {
		e.progress.Through = &through
	} else {
		e.progress.Through = nil
	}
	e.progress.ResumedFrom, e.progress.PageBlocks = e.ix.ResumedFrom(), e.ix.PageBlocks
	e.progress.CaughtUp = e.progress.Through != nil && e.progress.Newest != nil && *e.progress.Through >= *e.progress.Newest
}

// resolve reads the contracts the Controller names and the chain's id,
// and writes the index's first line or refuses a file of another
// deployment.
func (e *explorer) resolve(ctx context.Context) error {
	names := []string{"BondingManager", "RoundsManager", "TicketBroker"}
	var vs []*view
	for _, n := range names {
		vs = append(vs, &view{what: "the Controller's " + n, to: e.cfg.controller, method: "getContract", args: []any{crypto.Keccak256Hash([]byte(n))}})
	}
	e.call(ctx, "latest", vs...)
	var chainID hexutil.Uint64
	req := []rpc.BatchElem{{Method: "eth_chainId", Result: &chainID}}
	e.src.Send(ctx, "the chain's id", req)
	for _, v := range vs {
		if v.err == nil && v.out[0].(common.Address) == (common.Address{}) {
			v.err = errors.New("not named")
		}
		if v.err != nil {
			return errors.Join(errors.New(v.what), v.err)
		}
	}
	if req[0].Error != nil {
		return req[0].Error
	}
	if err := e.ix.Begin(index.Header{ChainID: uint64(chainID), Controller: e.cfg.controller, FirstBlock: e.cfg.first}); err != nil {
		return err
	}
	id := uint64(chainID)
	e.chainID = &id
	e.mu.Lock()
	e.chain = &id
	e.mu.Unlock()
	e.contracts = &index.Contracts{Registry: vs[0].out[0].(common.Address), Clock: vs[1].out[0].(common.Address),
		Broker: vs[2].out[0].(common.Address), Claims: e.cfg.claims, Parameters: e.cfg.params, Ledger: e.cfg.ledger}
	return nil
}

// served is what one response shows, taken at once: the Head every document
// starts with, the snapshot its figures come from (nil before the first),
// and the labels that name its accounts. A response takes one, so
// every figure on it is of the block its Head names.
type served struct {
	Head
	snap  *snapshot
	names *labelSet
}

// served is what was last published: the snapshot's block and
// reasons, with each step failing now, and the labels read last.
func (e *explorer) served() served {
	names := e.labels.now()
	e.mu.Lock()
	defer e.mu.Unlock()
	h := Head{RPC: e.rpc, Index: e.progress, Scenario: names.scenario, Unavailable: []string{}, ChainID: e.chain}
	for _, s := range steps {
		if why, ok := e.failed[s]; ok {
			h.Unavailable = append(h.Unavailable, why)
		}
	}
	s := e.snap
	if s == nil {
		if len(h.Unavailable) == 0 {
			why := "every figure: " + notRead
			if ix := h.Index; ix.Newest != nil && !ix.CaughtUp {
				why = "every figure: the index is catching up"
			}
			h.Unavailable = append(h.Unavailable, why)
		}
		return served{Head: h, names: names}
	}
	block, t := s.block, s.time
	h.Block, h.BlockTime = &block, &t
	h.Unavailable = append(h.Unavailable, s.unavailable...)
	return served{Head: h, snap: s, names: names}
}

// The documents of what is served, each account named by its labels. A document
// copies what it names: the snapshot is shared and never changed.

func (v served) networkDoc() NetworkDoc {
	var doc NetworkDoc
	if v.snap != nil {
		doc = v.snap.network
		if d := doc.Validators; d != nil {
			named := all(v.names, *d, func(n *Named) *Named { return n })
			doc.Validators = &named
		}
		if m := doc.MFS; m != nil {
			c := *m
			c.Nodes = all(v.names, m.Nodes, func(n *MFSNode) *Named { return &n.Named })
			doc.MFS = &c
		}
		doc.Traders = all(v.names, doc.Traders, func(x *PoolTrader) *Named { return &x.Named })
	}
	doc.Head = v.Head
	return doc
}

// The window of a list keyed by round: listRounds by default, the newest,
// and at most maxRounds.
const (
	listRounds = 24
	maxRounds  = 240
)

// window is the rounds a request asks for, from and to: ?from=A&to=B,
// either alone giving listRounds from or to it (from round 1 at the
// least, to the largest round at the most), neither the newest
// listRounds to newest. A span over maxRounds, from after to, or a round
// that is not a whole number above 0 is refused with its reason.
func window(q url.Values, newest uint64) (from, to uint64, err error) {
	parse := func(name string) (uint64, bool, error) {
		v := q.Get(name)
		if v == "" {
			return 0, false, nil
		}
		n, err := strconv.ParseUint(v, 10, 64)
		if err != nil || n == 0 {
			return 0, false, fmt.Errorf("%s=%q is not a round", name, v)
		}
		return n, true, nil
	}
	from, hasFrom, err := parse("from")
	if err != nil {
		return 0, 0, err
	}
	to, hasTo, err := parse("to")
	if err != nil {
		return 0, 0, err
	}
	switch {
	case !hasFrom && !hasTo:
		to = max(newest, 1)
		from = firstOf(to, listRounds)
	case !hasTo:
		// The end stops at the largest round rather than wrap past it.
		to = from + (listRounds - 1)
		if to < from {
			to = math.MaxUint64
		}
	case !hasFrom:
		from = firstOf(to, listRounds)
	}
	if from > to {
		return 0, 0, fmt.Errorf("from %d is after to %d", from, to)
	}
	if to-from+1 > maxRounds {
		return 0, 0, fmt.Errorf("rounds %d to %d are %d rounds; at most %d are listed at once", from, to, to-from+1, maxRounds)
	}
	return from, to, nil
}

// firstOf is the first of the count rounds that end at round to, or 1
// when fewer than count precede it.
func firstOf(to, count uint64) uint64 {
	if to < count {
		return 1
	}
	return to - count + 1
}

// roundsDoc is /rounds.json for the rounds q asks for, or the reason it
// refuses them.
func (v served) roundsDoc(q url.Values) (RoundsDoc, error) {
	doc := RoundsDoc{Head: v.Head}
	var newest uint64
	if v.snap != nil && v.snap.network.Round != nil {
		newest = *v.snap.network.Round
	}
	from, to, err := window(q, newest)
	if err != nil {
		return doc, err
	}
	if v.snap == nil {
		return doc, nil
	}
	doc.From, doc.To = &from, &to
	fees := []RoundFlow{}
	for _, f := range v.snap.fees {
		if f.Round >= from && f.Round <= to {
			fees = append(fees, f)
		}
	}
	doc.FeesByRound = &fees
	for k := range v.snap.unread {
		if k >= from && k <= to {
			return doc, nil // a buy of the window may be missing: no list
		}
	}
	buys := []Buy{}
	for _, b := range v.snap.buys {
		if b.Round >= from && b.Round <= to {
			buys = append(buys, b)
		}
	}
	doc.Buys = &buys
	return doc, nil
}

// roundsList is /rounds.json with the Rounds page's own: the paid-later
// grid, its accounts named, and a row for each round of the window that
// has started.
func (v served) roundsList(q url.Values) (RoundsDoc, error) {
	doc, err := v.roundsDoc(q)
	if err != nil || v.snap == nil || doc.From == nil {
		return doc, err
	}
	s := v.snap
	if g := s.grid; g != nil {
		named := *g
		named.Nodes = all(v.names, g.Nodes, func(r *GridRow) *Named { return &r.Named })
		named.Others = all(v.names, g.Others, func(r *GridCounts) *Named { return &r.Named })
		doc.Grid = &named
	}
	now := *s.network.Round
	rows := []RoundRow{}
	for k := *doc.From; k <= min(*doc.To, now); k++ {
		rows = append(rows, s.roundRow(k, now))
	}
	doc.Rows = &rows
	return doc, nil
}

// roundRow is round k's row of the Rounds table in round now.
func (s *snapshot) roundRow(k, now uint64) RoundRow {
	f := s.rounds[k]
	if f == nil {
		f = &roundFacts{}
	}
	fees, minted := new(big.Int), new(big.Int)
	for _, v := range f.fees {
		fees.Add(fees, v)
	}
	for _, c := range f.claims {
		minted.Add(minted, c.Paid)
	}
	if f.shares != nil {
		minted.Add(minted, f.shares.Validators).Add(minted, f.shares.Treasury)
	}
	row := RoundRow{Round: k, Fees: newInt(fees), Minted: newInt(minted)}
	if !f.unread {
		burned := new(big.Int)
		if b := s.burnedIn[k]; b != nil {
			burned = b
		}
		row.Burned = newInt(burned)
		if len(f.buys) > 0 {
			b := RoundBuy{Buys: len(f.buys)}
			var in, lpt, burned total
			for _, x := range f.buys {
				in.add(x.USDCIn)
				lpt.add(x.LPTBought)
				burned.add(x.Burned)
			}
			b.USDCIn, b.LPTBought, b.Burned = in.sum(), lpt.sum(), burned.sum()
			row.Buy = &b
		}
	}
	if k < now {
		m, ok := s.checks[k]
		switch {
		case !ok:
			row.Computed = &RowComputed{Check: catchingUp, Null: catchingUp}
		default:
			row.Computed = &RowComputed{NeverMinted: newInt(m.never), Check: m.state, Null: m.null}
		}
	}
	return row
}

// windowed is a node's document with its lists by round cut to the
// rounds from and to.
func windowed(doc *NodeDoc, from, to uint64) *NodeDoc {
	c := *doc
	c.From, c.To = &from, &to
	if d := doc.FeesByRound; d != nil {
		rows := inWindow(*d, from, to, func(r RoundFlow) uint64 { return r.Round })
		c.FeesByRound = &rows
	}
	if d := doc.Claims; d != nil {
		rows := inWindow(*d, from, to, func(r ClaimRow) uint64 { return r.Round })
		c.Claims = &rows
	}
	if d := doc.Fees; d != nil {
		f := *d
		f.Pots = inWindow(d.Pots, from, to, func(p FeePot) uint64 { return p.Round })
		c.Fees = &f
	}
	return &c
}

// inWindow is the rows whose round is from to to.
func inWindow[T any](rows []T, from, to uint64, round func(T) uint64) []T {
	out := []T{}
	for _, r := range rows {
		if k := round(r); k >= from && k <= to {
			out = append(out, r)
		}
	}
	return out
}

// newest is the snapshot's round, the newest a window ends at; 0 before
// the first.
func (v served) newest() uint64 {
	if v.snap != nil && v.snap.network.Round != nil {
		return *v.snap.network.Round
	}
	return 0
}

func (v served) orchestratorsDoc() OrchestratorsDoc {
	doc := OrchestratorsDoc{Head: v.Head}
	if v.snap != nil {
		rows := all(v.names, v.snap.orchestrators, func(r *NodeRow) *Named { return &r.Named })
		doc.Orchestrators = &rows
	}
	return doc
}

// nodeWindow is the node's document with its lists by round of the
// rounds q asks for, or the reason it refuses them.
func (v served) nodeWindow(n common.Address, q url.Values) (doc *NodeDoc, known bool, err error) {
	from, to, err := window(q, v.newest())
	if err != nil {
		return nil, true, err
	}
	doc, known = v.nodeDoc(n)
	if v.snap != nil && known {
		doc = windowed(doc, from, to)
	}
	return doc, known, nil
}

// nodeDoc is the node's document, with every figure null before the first
// snapshot or for a node it does not hold; known is false for a node the
// snapshot does not hold.
func (v served) nodeDoc(n common.Address) (doc *NodeDoc, known bool) {
	doc = &NodeDoc{Node: Node{Address: n, LowGasWei: newInt(lowGasFor(v.ChainID))}}
	if v.snap != nil {
		d, ok := v.snap.nodes[n]
		if ok {
			c := *d
			doc = &c
			if p := doc.FeesByPayer; p != nil {
				named := all(v.names, *p, func(f *NamedFlow) *Named { return &f.Named })
				doc.FeesByPayer = &named
			}
			if f := doc.Fees; f != nil {
				named := *f
				named.Holders = all(v.names, f.Holders, func(h *NamedAmount) *Named { return &h.Named })
				named.Released = all(v.names, f.Released, func(h *NamedAmount) *Named { return &h.Named })
				doc.Fees = &named
			}
			if h := doc.Holders; h != nil {
				named := all(v.names, *h, func(h *Holder) *Named { return &h.Named })
				doc.Holders = &named
			}
		}
		known = ok
	} else {
		known = true
	}
	named := v.names.named(n)
	doc.Head, doc.Label, doc.Simulated = v.Head, named.Label, named.Simulated
	return doc, known
}

func (v served) appsDoc() AppsDoc {
	doc := AppsDoc{Head: v.Head}
	if v.snap != nil {
		rows := all(v.names, v.snap.apps, func(r *AppRow) *Named { return &r.Named })
		doc.Apps = &rows
		if g := v.snap.appsGrid; g != nil {
			named := *g
			named.Payers = all(v.names, g.Payers, func(n *Named) *Named { return n })
			named.Nodes = all(v.names, g.Nodes, func(n *Named) *Named { return n })
			doc.Grid = &named
		}
	}
	return doc
}

// appDoc is the payer's document, with every figure null before the first
// snapshot; known is false for a payer the snapshot does not hold.
func (v served) appDoc(p common.Address) (doc *AppDoc, known bool) {
	doc = &AppDoc{}
	if v.snap != nil {
		d, ok := v.snap.payers[p]
		if !ok {
			return nil, false
		}
		c := *d
		doc = &c
		doc.ByNode = all(v.names, doc.ByNode, func(f *NamedFlow) *Named { return &f.Named })
	}
	doc.Head, doc.Named = v.Head, v.names.named(p)
	return doc, true
}

// appWindow is the payer's document with its fees by round of the rounds
// q asks for, or the reason it refuses them.
func (v served) appWindow(p common.Address, q url.Values) (doc *AppDoc, known bool, err error) {
	from, to, err := window(q, v.newest())
	if err != nil {
		return nil, true, err
	}
	doc, known = v.appDoc(p)
	if v.snap != nil && known {
		doc.From, doc.To = &from, &to
		doc.FeesByRound = inWindow(doc.FeesByRound, from, to, func(r RoundFlow) uint64 { return r.Round })
	}
	return doc, known, nil
}

// handler serves the documents. The page at / is the node's when the
// explorer was given one.
func handler(e *explorer) http.Handler {
	mux := http.NewServeMux()
	writeJSON := func(w http.ResponseWriter, status int, v any) {
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(status)
		enc := json.NewEncoder(w)
		enc.SetIndent("", " ")
		enc.Encode(v)
	}
	// address is the address a path names, and whether it asks for JSON.
	address := func(r *http.Request) (common.Address, bool, bool) {
		name, json := strings.CutSuffix(r.PathValue("file"), ".json")
		if !common.IsHexAddress(name) {
			return common.Address{}, json, false
		}
		return common.HexToAddress(name), json, true
	}
	notFound := func(w http.ResponseWriter, what string) {
		writeJSON(w, http.StatusNotFound, map[string]string{"error": what})
	}
	mux.HandleFunc("GET /style.css", serveStylesheet)
	mux.HandleFunc("GET /livepeer-mark.svg", serveLivepeerMark)
	mux.HandleFunc("GET /{$}", func(w http.ResponseWriter, r *http.Request) {
		if e.cfg.node != nil {
			e.nodePage(w, *e.cfg.node, true)
			return
		}
		e.networkPage(w)
	})
	if e.activity != nil {
		e.handleActivity(mux, writeJSON)
	}
	if e.cfg.operator != nil {
		e.handleStatus(mux, writeJSON)
	}
	mux.HandleFunc("GET /network", func(w http.ResponseWriter, r *http.Request) { e.networkPage(w) })
	mux.HandleFunc("GET /orchestrators", func(w http.ResponseWriter, r *http.Request) {
		e.orchestratorsPage(w, r.URL.Query().Get("view") == "claims")
	})
	mux.HandleFunc("GET /apps", func(w http.ResponseWriter, r *http.Request) { e.appsPage(w) })
	mux.HandleFunc("GET /network.json", func(w http.ResponseWriter, r *http.Request) {
		writeJSON(w, http.StatusOK, e.served().networkDoc())
	})
	mux.HandleFunc("GET /rounds", func(w http.ResponseWriter, r *http.Request) { e.roundsPage(w, r.URL.Query()) })
	mux.HandleFunc("GET /rounds.json", func(w http.ResponseWriter, r *http.Request) {
		doc, err := e.served().roundsList(r.URL.Query())
		if err != nil {
			writeJSON(w, http.StatusBadRequest, map[string]string{"error": err.Error()})
			return
		}
		writeJSON(w, http.StatusOK, doc)
	})
	mux.HandleFunc("GET /rounds/{file}", func(w http.ResponseWriter, r *http.Request) {
		file, json := strings.CutSuffix(r.PathValue("file"), ".json")
		round, err := strconv.ParseUint(file, 10, 64)
		if err != nil || round == 0 {
			why := fmt.Sprintf("%q is not a round: a round is a whole number above 0", file)
			if json {
				notFound(w, why)
			} else {
				e.missing(w, e.frame(e.served(), "Not found", "network", "/network.json"), why+".")
			}
			return
		}
		if !json {
			e.roundPage(w, round)
			return
		}
		doc, found, reason := e.roundOf(e.served(), round)
		if !found {
			notFound(w, reason)
			return
		}
		writeJSON(w, http.StatusOK, doc)
	})
	mux.HandleFunc("GET /orchestrators.json", func(w http.ResponseWriter, r *http.Request) {
		writeJSON(w, http.StatusOK, e.served().orchestratorsDoc())
	})
	mux.HandleFunc("GET /orchestrators/{file}", func(w http.ResponseWriter, r *http.Request) {
		n, json, ok := address(r)
		if !json {
			if !ok {
				e.missing(w, e.frame(e.served(), "Not found", "orchestrators", "/orchestrators.json"), "Not a node's address.")
				return
			}
			e.nodePage(w, n, false)
			return
		}
		if !ok {
			notFound(w, "not a node's address")
			return
		}
		doc, known, err := e.served().nodeWindow(n, r.URL.Query())
		if err != nil {
			writeJSON(w, http.StatusBadRequest, map[string]string{"error": err.Error()})
			return
		}
		if !known {
			notFound(w, "no node registered at "+n.Hex())
			return
		}
		writeJSON(w, http.StatusOK, doc)
	})
	mux.HandleFunc("GET /apps.json", func(w http.ResponseWriter, r *http.Request) {
		writeJSON(w, http.StatusOK, e.served().appsDoc())
	})
	mux.HandleFunc("GET /apps/{file}", func(w http.ResponseWriter, r *http.Request) {
		p, json, ok := address(r)
		if !json {
			if !ok {
				e.missing(w, e.frame(e.served(), "Not found", "apps", "/apps.json"), "Not a payer's address.")
				return
			}
			e.appPage(w, p)
			return
		}
		if !ok {
			notFound(w, "not a payer's address")
			return
		}
		doc, known, err := e.served().appWindow(p, r.URL.Query())
		if err != nil {
			writeJSON(w, http.StatusBadRequest, map[string]string{"error": err.Error()})
			return
		}
		if !known {
			notFound(w, "no payer at "+p.Hex())
			return
		}
		writeJSON(w, http.StatusOK, doc)
	})
	return mux
}

// labels is the labels file: a scenario's name and, by address, a name
// and whether the account is simulated. It is read every cycle and taken
// again when its contents changed; a file that cannot be read keeps the
// labels it had. What it last read is published whole, as one labelSet, and
// never changed after.
type labels struct {
	path string
	raw  []byte // the contents last taken

	mu  sync.Mutex
	set *labelSet
}

// labelSet is one reading of the labels file.
type labelSet struct {
	scenario *string
	accounts map[common.Address]label
}

type label struct {
	Name      string `json:"name"`
	Simulated bool   `json:"simulated"`
}

func (l *labels) reload() error {
	if l.path == "" {
		return nil
	}
	raw, err := os.ReadFile(l.path)
	if err != nil {
		return err
	}
	if l.raw != nil && bytes.Equal(raw, l.raw) {
		return nil
	}
	set, err := decodeLabels(raw)
	if err != nil {
		return err
	}
	l.raw = raw
	l.mu.Lock()
	l.set = set
	l.mu.Unlock()
	return nil
}

// decodeLabels reads the contents of a labels file, or says why they are
// not one. It is the only reading of the format: --check-labels uses it too.
func decodeLabels(raw []byte) (*labelSet, error) {
	var f struct {
		Scenario *string          `json:"scenario"`
		Accounts map[string]label `json:"accounts"`
	}
	if err := json.Unmarshal(raw, &f); err != nil {
		return nil, err
	}
	accounts := map[common.Address]label{}
	for a, v := range f.Accounts {
		if !common.IsHexAddress(a) {
			return nil, errors.New(a + " is not an address")
		}
		accounts[common.HexToAddress(a)] = v
	}
	return &labelSet{scenario: f.Scenario, accounts: accounts}, nil
}

// now is the labels last read; none before the file is.
func (l *labels) now() *labelSet {
	l.mu.Lock()
	defer l.mu.Unlock()
	if l.set == nil {
		return &labelSet{}
	}
	return l.set
}

func (s *labelSet) named(a common.Address) Named {
	out := Named{Address: a}
	if s == nil {
		return out
	}
	if v, ok := s.accounts[a]; ok {
		name := v.Name
		out.Label, out.Simulated = &name, v.Simulated
	}
	return out
}

// all is a copy of rows with the account each names named.
func all[T any](s *labelSet, rows []T, account func(*T) *Named) []T {
	out := slices.Clone(rows)
	for i := range out {
		n := account(&out[i])
		*n = s.named(n.Address)
	}
	return out
}
