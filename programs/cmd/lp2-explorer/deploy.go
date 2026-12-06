package main

// Deploy: a live run of a scenario, whose chain this open app reads.
//
// POST /runs with way=live starts `run <file> --explorer <the app> --status
// <file>`, one at a time: while one is held a second is answered 409 and
// starts nothing. From then the app holds no reader, index or snapshot of
// an earlier run, and the chain pages show the no-network card until the
// new reader has read the run's chain, whatever its provider answers. Deploy
// answers with the scenario's page, which shows the run's lines and loads
// again until the run has a folder, then leads to the run's page.
//
// When the run's status file gives its network, the app points a new
// reader at that chain (the explorer's own loop and pages, at the request
// rate a run gives its own explorer) with an index of its own in
// DATA/explorer/index, emptied at each deploy. Once that reader has read
// the chain, /runs.json says "reading": the run, which is what the run
// waits for before it reads any figure from the app. Every page names the
// live run with a link to its page.
//
// Stop sends a run the app holds one SIGTERM, which simulator/run turns
// into "INCOMPLETE: the run was stopped" and the closing of its chain; the
// app never signals harder or twice. When the live run ends, its reader
// stops and the chain pages keep their last read, under one line saying
// the network stopped and the block the figures are of, with no failure
// banner, until the next deploy. Closing the app stops its runs the same
// way and waits for them; a run not started by then is not started.

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"log"
	"net"
	"net/http"
	"net/url"
	"os"
	"os/signal"
	"path/filepath"
	"strings"
	"syscall"
	"time"

	"github.com/ethereum/go-ethereum/common"

	"lp2core/programs/chain"
	"lp2core/programs/index"
)

// liveRequestsPerSecond is the request rate of the reader of a live run's
// chain: the rate a live run gives its own explorer.
const liveRequestsPerSecond = 500

// followEvery is how often the app reads a live run's status file and
// looks whether its reader has read the chain.
const followEvery = 50 * time.Millisecond

// errClosing is why no run starts once the app has begun to stop its runs.
var errClosing = errors.New("the app is closing")

// dial reaches a live run's chain: the one way the app does.
var dial = func(ctx context.Context, rpcURL string, waits *chain.RetryAfter) (index.Caller, error) {
	return chain.DialRPCWaits(ctx, rpcURL, waits)
}

// network is a live run's chain, as its status file gives it: the values
// the run would start an explorer of its own with (testdata/status.json is
// its example).
type network struct {
	RPCURL      string  `json:"rpc_url"`
	FirstBlock  *uint64 `json:"first_block"`
	Controller  string  `json:"controller"`
	Parameters  string  `json:"parameters"`
	StakeLedger string  `json:"stake_ledger"`
	Claims      string  `json:"claims"`
	USDC        string  `json:"usdc"`
	LPT         string  `json:"lpt"`
	Labels      string  `json:"labels"`
}

// config is the explorer's configuration for the chain, or why there is none.
func (n *network) config() (config, error) {
	addresses := map[string]string{"controller": n.Controller, "parameters": n.Parameters, "stake_ledger": n.StakeLedger,
		"claims": n.Claims, "usdc": n.USDC, "lpt": n.LPT}
	for key, v := range addresses {
		if !common.IsHexAddress(v) {
			return config{}, fmt.Errorf("the run's network: %s %q is not an address", key, v)
		}
	}
	if n.FirstBlock == nil || n.RPCURL == "" {
		return config{}, errors.New("the run's network gives no rpc_url or first_block")
	}
	lpt := common.HexToAddress(n.LPT)
	return config{controller: common.HexToAddress(n.Controller), params: common.HexToAddress(n.Parameters),
		ledger: common.HexToAddress(n.StakeLedger), claims: common.HexToAddress(n.Claims), usdc: common.HexToAddress(n.USDC),
		lpt: &lpt, first: *n.FirstBlock, rpcURL: n.RPCURL, labels: n.Labels}, nil
}

// liveRun is the live run while the app holds it: its folder, once its
// status file names it, and its scenario.
type liveRun struct{ ID, Scenario string }

// taken is the reader of a live run's chain: an explorer of its own,
// whose pages the chain pages show.
type taken struct {
	run    *child
	e      *explorer
	ix     *index.Index
	h      http.Handler
	cancel context.CancelFunc
	done   chan struct{} // closed when its loop has ended
	// Under the app's lock:
	read  bool // it has read the chain: the chain pages are its, and while the run goes, runs.json says reading
	over  bool // the run has ended: nothing is reading
	ended bool // the run has ended and the loop is stopped: its last read is kept under the stopped line
}

// halt stops the reader's loop and waits for it.
func (t *taken) halt() {
	t.cancel()
	<-t.done
}

// close stops the reader and closes its index.
func (t *taken) close() {
	t.halt()
	t.ix.Close()
}

// indexDir is the index of the live run's chain, emptied at each deploy.
func (a *app) indexDir() string { return filepath.Join(a.data, "explorer", "index") }

// deploy starts a live run of s, if none is held, and answers with the
// scenario's page, which leads to the run's once it has a folder.
func (a *app) deploy(w http.ResponseWriter, r *http.Request, s scenarioFile) {
	a.deploying.Lock()
	defer a.deploying.Unlock()
	// A file the live way refuses starts nothing, and leaves an earlier run's chain as it is.
	if _, refused := a.estimate(s.path); refused != "" {
		a.writeScenario(w, http.StatusUnprocessableEntity, s, refused)
		return
	}
	if l := a.liveRun(); l != nil {
		name := l.ID
		if name == "" {
			name = "a run of " + l.Scenario
		}
		a.writeScenario(w, http.StatusConflict, s, fmt.Sprintf("one live network at a time: %s is running; stop it first", name))
		return
	}
	// From here no page shows an earlier run's chain.
	a.mu.Lock()
	old := a.net
	a.net = nil
	a.mu.Unlock()
	if old != nil {
		old.close()
	}
	if err := os.RemoveAll(a.indexDir()); err != nil {
		a.writeScenario(w, http.StatusInternalServerError, s, "the run could not start: the index of the earlier run could not be emptied: "+err.Error())
		return
	}
	c, err := a.startRun(s, "--explorer", a.self)
	if err != nil {
		a.writeScenario(w, http.StatusInternalServerError, s, "the run could not start: "+err.Error())
		return
	}
	a.mu.Lock()
	a.live = c
	a.mu.Unlock()
	go a.follow(c)
	http.Redirect(w, r, "/scenarios/"+url.PathEscape(s.Key)+"?deployed", http.StatusSeeOther)
}

// follow follows the live run c until it ends: once its status file gives
// its network, it points a reader at that chain; once the reader has read
// it, the run is reading; when the run ends, the reader stops.
func (a *app) follow(c *child) {
	if a.folderOf(c) == "" {
		return
	}
	tried := false
	tick := time.NewTicker(followEvery)
	defer tick.Stop()
	for {
		select {
		case <-c.done:
			a.ended(c)
			return
		case <-tick.C:
		}
		a.mu.Lock()
		t := a.net
		a.mu.Unlock()
		switch {
		case t == nil && !tried:
			n := c.readStatus().Network
			if n == nil {
				continue
			}
			tried = true
			t, err := a.takeUp(c, n)
			if err != nil {
				log.Printf("the chain of %s cannot be read: %v", c.id, err)
				continue
			}
			a.mu.Lock()
			current := a.live == c && a.net == nil
			if current {
				a.net = t
			}
			a.mu.Unlock()
			if !current {
				t.close()
			}
		case t != nil && t.run == c && !t.read && t.e.served().snap != nil:
			a.mu.Lock()
			t.read = true
			a.mu.Unlock()
		}
	}
}

// takeUp is a new reader of the chain n, reading it.
func (a *app) takeUp(c *child, n *network) (*taken, error) {
	cfg, err := n.config()
	if err != nil {
		return nil, err
	}
	dir := a.indexDir() // emptied when the Deploy was accepted
	ix, err := index.Open(dir, cfg.first, 5000)
	if err != nil {
		return nil, err
	}
	if err := ix.Check(cfg.controller, cfg.first); err != nil {
		ix.Close()
		return nil, err
	}
	waits := &chain.RetryAfter{}
	client, err := dial(context.Background(), cfg.rpcURL, waits)
	if err != nil {
		ix.Close()
		return nil, errors.New(failure(err, cfg.rpcURL))
	}
	src := index.NewSource(client, liveRequestsPerSecond)
	src.Retry = waits.Take
	e := newExplorer(cfg, src, ix)
	e.every = a.every
	ctx, cancel := context.WithCancel(context.Background())
	t := &taken{run: c, e: e, ix: ix, h: handler(e), cancel: cancel, done: make(chan struct{})}
	// A chain the index refuses stops this reader, not the app.
	e.stop = func(err error) {
		log.Printf("the chain of %s: %v", c.id, err)
		cancel()
	}
	e.framed = func(f *frame) { a.chainFrame(t, f) }
	go func() {
		defer close(t.done)
		e.run(ctx)
	}()
	return t, nil
}

// ended is the end of the live run c: nothing is reading, its reader
// stops, and then the chain pages keep its last read, under the stopped
// line, or show the no-network card when it read none.
func (a *app) ended(c *child) {
	a.mu.Lock()
	t := a.net
	mine := t != nil && t.run == c
	if mine {
		t.over = true
	}
	a.mu.Unlock()
	if !mine {
		return
	}
	t.halt()
	// What failed as the chain stopped with its run is no failure.
	t.e.mu.Lock()
	t.e.failed, t.e.rpc.Failure = map[string]string{}, nil
	t.e.mu.Unlock()
	read := t.e.served().snap != nil
	a.mu.Lock()
	drop := a.net == t && !read
	if drop {
		a.net = nil
	} else if a.net == t {
		t.ended, t.read = true, true
	}
	a.mu.Unlock()
	if drop {
		t.close()
	}
}

// chainFrame is the frame of a page of the live run's chain: the app's
// sidebar, the live run named, and once the run has ended, the line that
// says the network stopped, in place of the provider's state.
func (a *app) chainFrame(t *taken, f *frame) {
	f.App, f.Live = true, a.liveRun()
	a.mu.Lock()
	ended := t.ended
	a.mu.Unlock()
	if ended && f.Head.Block != nil {
		block := *f.Head.Block
		f.Stopped, f.NoNetwork, f.Still = &block, true, true
	}
}

// chainPage is a page of the chain: the live run's, once the app has read
// it, else the no-network card (for a document, 404 saying so), whatever
// its provider answers before that first read.
func (a *app) chainPage(w http.ResponseWriter, r *http.Request) {
	a.mu.Lock()
	t := a.net
	read := t != nil && t.read
	a.mu.Unlock()
	if read {
		t.h.ServeHTTP(w, r)
		return
	}
	if strings.HasSuffix(r.URL.Path, ".json") {
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(http.StatusNotFound)
		json.NewEncoder(w).Encode(map[string]string{"error": noNetwork})
		return
	}
	a.noNetworkPage(w, r)
}

// reading is the live run whose chain the app has read, while it goes.
func (a *app) reading() *string {
	a.mu.Lock()
	defer a.mu.Unlock()
	if t := a.net; t != nil && t.read && !t.over && t.run.id != "" {
		id := t.run.id
		return &id
	}
	return nil
}

// liveRun is the live run while the app holds it.
func (a *app) liveRun() *liveRun {
	a.mu.Lock()
	defer a.mu.Unlock()
	if c := a.live; c != nil && a.children[c] {
		return &liveRun{ID: c.id, Scenario: c.scenario}
	}
	return nil
}

// deployPart is what a scenario's page shows beside Deploy: the estimate's
// words, the live run going, and while it is this scenario's and has no
// folder, its lines.
type deployPart struct {
	Said     string // run --estimate's "said"; empty when the command failed
	Refused  string // run --estimate's refusal, which a live run of the file would give too
	Live     *liveRun
	Starting bool
	Lines    []string
}

func (a *app) deployPart(p *scenarioPage) {
	if p.Scenario.Refused != nil {
		return
	}
	p.Deploy.Said, p.Deploy.Refused = a.estimate(p.Scenario.path)
	p.Deploy.Live = a.liveRun()
	if l := p.Deploy.Live; l != nil && l.ID == "" && l.Scenario == p.Scenario.Key {
		a.mu.Lock()
		console := a.live.console
		a.mu.Unlock()
		p.Deploy.Starting, p.Deploy.Lines = true, tail(console, consoleLines)
		p.Still, p.Reload = false, 2
	}
}

// estimate is what `run <file> --estimate` says of a live run's length,
// unchanged, or its refusal line, which a live run of the file gives too
// (a candidate rule set's CANDIDATE_NOT_LIVE); both empty when it fails
// otherwise.
func (a *app) estimate(file string) (said, refused string) {
	out, err := command(filepath.Join(a.dir, "run"), file, "--estimate").Output()
	if last := lastLine(string(out)); strings.HasPrefix(last, "refused: ") {
		return "", last
	}
	if err != nil {
		return "", ""
	}
	var e struct {
		Said string `json:"said"`
	}
	if json.Unmarshal([]byte(lastLine(string(out))), &e) != nil {
		return "", ""
	}
	return e.Said, ""
}

// deployed answers the scenario's page Deploy leads to, ?deployed: the
// run's page once the live run of s has a folder, or the page with the
// run's last line when it ended with none. It says whether it answered.
func (a *app) deployed(w http.ResponseWriter, r *http.Request, s scenarioFile) bool {
	if !r.URL.Query().Has("deployed") {
		return false
	}
	a.mu.Lock()
	c := a.live
	held := c != nil && a.children[c]
	a.mu.Unlock()
	if c == nil || c.scenario != s.Key {
		return false
	}
	if !held {
		<-c.watched
	}
	a.mu.Lock()
	id := c.id
	a.mu.Unlock()
	switch {
	case id != "":
		http.Redirect(w, r, "/runs/"+url.PathEscape(id), http.StatusSeeOther)
		return true
	case !held:
		<-c.done
		a.writeScenario(w, http.StatusOK, s, c.last)
		return true
	}
	return false
}

// stop sends the run a request names one SIGTERM, if the app holds it and
// has not sent it one, and leads back to its page.
func (a *app) stop(w http.ResponseWriter, r *http.Request) {
	id := r.PathValue("id")
	var c *child
	a.mu.Lock()
	for k := range a.children {
		if k.id == id {
			c = k
		}
	}
	send := c != nil && !c.stopped
	if send {
		c.stopped = true
	}
	a.mu.Unlock()
	if c == nil {
		if _, ok := a.run(id); ok {
			http.Error(w, fmt.Sprintf("run %s is not running", id), http.StatusConflict)
			return
		}
		a.missing(w, "runs", fmt.Sprintf("No run is kept as %q.", id))
		return
	}
	if send {
		c.proc.Signal(syscall.SIGTERM)
	}
	http.Redirect(w, r, "/runs/"+url.PathEscape(id), http.StatusSeeOther)
}

// close stops every run the app holds and the study run going, one
// SIGTERM each and never harder, waits for them to end, and stops the
// reader of the live run's chain.
func (a *app) close() {
	var ends []chan struct{}
	a.mu.Lock()
	a.closing = true
	for c := range a.children {
		if !c.stopped {
			c.stopped = true
			c.proc.Signal(syscall.SIGTERM)
		}
		ends = append(ends, c.done)
	}
	if done := a.stopStudy(); done != nil {
		ends = append(ends, done)
	}
	a.mu.Unlock()
	for _, end := range ends {
		<-end
	}
	a.mu.Lock()
	t := a.net
	a.net = nil
	a.mu.Unlock()
	if t != nil {
		t.close()
	}
}

// serve serves the app on listen, which its live runs read their figures
// from, until it is told to stop (Ctrl-C, SIGTERM): then it stops its runs.
func (a *app) serve(listen string) error {
	ln, err := net.Listen("tcp", listen)
	if err != nil {
		return err
	}
	a.self = "http://" + ln.Addr().String()
	stop := make(chan os.Signal, 1)
	signal.Notify(stop, os.Interrupt, syscall.SIGTERM)
	go func() {
		<-stop
		log.Printf("stopping: one SIGTERM to each run, then waiting for them to end")
		a.close()
		os.Exit(0)
	}()
	return serveOn(ln, a.handler())
}
