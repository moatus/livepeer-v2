package main

// The app: the explorer started with --simulator DIR, the simulator's
// folder, and no chain. It lists the scenarios in DIR, previews one as a
// run of the simulator with no chain, and keeps every run's page. It reads
// no scenario key and computes no figure: it runs DIR/describe, DIR/run,
// DIR/edit and DIR/compare and reads the folders they leave, and
// STUDIES/study check and run, STUDIES the studies/ folder beside DIR, and
// shows what they print (studies.go).
//
//	/                          Simulations: the scenarios, what is running, the newest runs
//	/scenarios/<name>          one scenario: what it says, its cast, Preview
//	/runs, /runs.json          every run kept, newest first
//	POST /runs                 start a run: scenario=<name>, way=fast (a preview) or live (deploy.go)
//	/runs/<id>                 a run's page: its outcome, then its report
//	/runs/<id>/report.html     the run's report file, byte for byte
//	POST /runs/<id>/stop       stop a run the app holds: one SIGTERM (deploy.go)
//	/compare?a=<id>&b=<id>     two runs, figure by figure, as simulator/compare prints them
//	/studies                   every study, by its question and standing (studies.go)
//	/studies/<name>            a study's standing, its page and its notes
//	POST /studies/<name>/run   Run again: study run on its folder
//
// The chain's pages (Network, Rounds, Orchestrators, Apps and the pages
// under them) each show one card while no network is running, and the
// pages of the live run's chain once the app reads it (deploy.go). A scenario
// is a file DIR/<name>.toml, or a person's, DATA/scenarios/<name>.toml,
// under a name no shipped file has; a run is a folder DATA/runs/<id>, the
// record of simulator/run; DATA is .cache/simulator beside DIR, where
// simulator/run keeps its runs. The app's own files (each run's status
// file and console lines, removed once the run has ended) are in
// DATA/explorer. Nothing a request sends
// names a program or a path: a scenario or a run is found among the
// entries of those folders, or the answer is 404.
//
// The app serves this machine only: it starts on a loopback address, a
// request is refused 403 when its Host is not a loopback address (so no
// page is read through a name re-pointed at this machine), a request that
// changes something (a POST) also when the browser marks it as sent from
// another site (net/http CrossOriginProtection), and every page forbids
// script by its content security policy. It holds no key and sends no transaction.

import (
	"bufio"
	"bytes"
	"encoding/json"
	"fmt"
	"html/template"
	"net"
	"net/http"
	"net/url"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"slices"
	"strings"
	"sync"
	"syscall"
	"time"
)

// chainFlags are the flags of an explorer given a chain, which the app
// start refuses: it reads no chain.
var chainFlags = []string{"rpc-url", "controller-address", "parameters-address", "stake-ledger-address", "claims-address",
	"usdc-address", "lpt-address", "first-block", "index-dir", "node", "operator", "labels", "activity", "activity-history", "sender-port", "runner-port", "runners", "check-labels",
	"log-page-blocks", "requests-per-second"}

// policy is the content security policy of every page of the app: no
// script at all, nothing loaded from elsewhere, forms sent only to the app.
// Style attributes are allowed, for the bars and swatches pages draw.
const policy = "default-src 'none'; script-src 'none'; style-src 'self' 'unsafe-inline'; img-src 'self'; " +
	"form-action 'self'; frame-ancestors 'none'; base-uri 'none'"

// noNetwork is what each chain page shows while no network is running.
const noNetwork = "No network is running. A Preview has no chain and shows only on its run page; these pages fill in when a scenario is deployed, from Deploy on its page."

// notEnded is the outcome detail simulator/run writes into run.json as a
// run starts and replaces when the run ends.
const notEnded = "the run has not ended"

// previewWait is how long a preview's answer waits for its run to end
// before it leads to the page of the run still going.
const previewWait = 10 * time.Second

// consoleLines is how many of a running run's last console lines its page
// shows.
const consoleLines = 40

// app is the explorer started with --simulator.
type app struct {
	dir     string        // the simulator's folder: run, describe and the scenarios that ship
	data    string        // .cache/simulator beside dir: runs/, scenarios/, explorer/, studies/
	studies string        // the studies/ folder beside dir: the study command and the studies that ship
	others  []string      // each --studies folder, in the order given
	wait    time.Duration // previewWait
	now     func() time.Time

	self      string        // the app's own address, which a live run reads its explorer figures from
	every     time.Duration // how often the reader of a live run's chain reads it
	deploying sync.Mutex    // held while a Deploy starts its run, so two cannot both start one

	mu       sync.Mutex
	children map[*child]bool // each run whose child the app holds
	seq      int
	live     *child                   // the newest live run, held or ended
	closing  bool                     // the app is stopping its runs: it starts no other
	net      *taken                   // the reader of the live run's chain; nil while none is read
	studying *studyRun                // the study run going, one at a time (studies.go)
	studied  map[string]*studyRunPart // what the last study run of each study's folder ended with, kept until the app stops
}

// child is a run the app started, until its process ends.
type child struct {
	scenario string        // the scenario's name, as its page is named
	id       string        // the run's folder, once its status file names it
	status   string        // the status file simulator/run writes
	console  string        // the file its console lines go to
	exited   chan struct{} // closed when its process has ended
	done     chan struct{} // closed when its process has ended and its two files are removed
	watched  chan struct{} // closed once its status file names its folder, or it ended with none
	proc     *os.Process   // its process, which Stop sends one SIGTERM
	stopped  bool          // it was sent its SIGTERM
	last     string        // its last console line, kept once its files are removed
}

// openApp is the app on folder dir, serving on listen and listing the
// studies of each folder in studies besides its own, or why it cannot
// start: given names the flags given.
func openApp(dir, listen string, studies []string, given map[string]bool) (*app, error) {
	for _, name := range chainFlags {
		if given[name] {
			return nil, fmt.Errorf("--simulator starts the app, which reads no chain; --%s is for an explorer given a chain", name)
		}
	}
	if !loopback(listen) {
		return nil, fmt.Errorf("--listen %s is not a loopback address: the app serves this machine only (127.0.0.1, [::1] or localhost)", listen)
	}
	abs, err := filepath.Abs(dir)
	if err != nil {
		return nil, err
	}
	if fi, err := os.Stat(filepath.Join(abs, "run")); err != nil || !fi.Mode().IsRegular() {
		return nil, fmt.Errorf("%s holds no simulator: --simulator names the simulator's folder, simulator/ in a checkout of livepeer-v2", dir)
	}
	a := newApp(abs)
	for _, d := range studies {
		at, err := filepath.Abs(d)
		if err != nil {
			return nil, err
		}
		if fi, err := os.Stat(at); err != nil || !fi.IsDir() {
			return nil, fmt.Errorf("--studies %s is not a folder: it names a folder of studies, each a folder holding study.toml", d)
		}
		if isStudy(at) {
			return nil, fmt.Errorf("--studies %s is a study, not a folder of studies: give the folder that holds it", d)
		}
		a.others = append(a.others, at)
	}
	return a, nil
}

func newApp(dir string) *app {
	return &app{dir: dir, data: filepath.Join(filepath.Dir(dir), ".cache", "simulator"), studies: filepath.Join(filepath.Dir(dir), "studies"),
		wait: previewWait, now: time.Now, every: cycleEvery, children: map[*child]bool{}, studied: map[string]*studyRunPart{}}
}

// command makes the command for one of the simulator's programs: the one
// way the explorer starts a process.
var command = exec.Command

// loopback says whether a listen address is on a loopback address.
func loopback(listen string) bool {
	host, _, err := net.SplitHostPort(listen)
	return err == nil && loopbackHost(host)
}

// loopbackHost says whether a host, with or without its port, is a
// loopback address or localhost.
func loopbackHost(host string) bool {
	if h, _, err := net.SplitHostPort(host); err == nil {
		host = h
	}
	host = strings.TrimSuffix(strings.TrimPrefix(host, "["), "]")
	if strings.EqualFold(host, "localhost") {
		return true
	}
	ip := net.ParseIP(host)
	return ip != nil && ip.IsLoopback()
}

// handler is the app's pages and actions: its route table, in one place.
func (a *app) handler() http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /style.css", serveStylesheet)
	mux.HandleFunc("GET /livepeer-mark.svg", serveLivepeerMark)
	mux.HandleFunc("GET /{$}", a.simulationsPage)
	mux.HandleFunc("GET /scenarios/{name}", a.scenarioPage)
	mux.HandleFunc("POST /scenarios/{name}", a.changeScenario)
	mux.HandleFunc("GET /runs", a.runsPage)
	mux.HandleFunc("GET /runs.json", a.runsJSON)
	mux.HandleFunc("POST /runs", a.start)
	mux.HandleFunc("GET /runs/{id}", a.runPage)
	mux.HandleFunc("GET /runs/{id}/report.html", a.reportFile)
	mux.HandleFunc("POST /runs/{id}/stop", a.stop)
	mux.HandleFunc("GET /compare", a.comparePage)
	mux.HandleFunc("GET /studies", a.studiesPage)
	mux.HandleFunc("GET /studies/{name}", a.studyPage)
	mux.HandleFunc("POST /studies/{name}/run", a.runStudy)
	for _, path := range chainPages {
		mux.HandleFunc("GET "+path, a.chainPage)
	}
	return guarded(mux)
}

// chainPages are the pages of a chain, which show the no-network card
// while no network is read.
var chainPages = []string{"/network", "/rounds", "/rounds/{file}", "/orchestrators", "/orchestrators/{file}", "/apps", "/apps/{file}",
	"/network.json", "/rounds.json", "/orchestrators.json", "/apps.json"}

// guarded is h with the app's policy on every answer, every request
// refused 403 unless it is to a loopback Host, and a request that changes
// something also when the browser marks it as sent from another site. A
// request with no such mark, as a program on the machine sends, is let
// through.
func guarded(h http.Handler) http.Handler {
	inner := http.NewCrossOriginProtection().Handler(h)
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Security-Policy", policy)
		if !loopbackHost(r.Host) {
			http.Error(w, "refused: the app answers only a request to a loopback address", http.StatusForbidden)
			return
		}
		inner.ServeHTTP(w, r)
	})
}

// --- the scenarios ------------------------------------------------------------------

// described is one line of simulator/describe: a scenario file as the
// simulator's reader reads it (testdata/describe.jsonl is its example).
type described struct {
	File          string   `json:"file"`
	Name          *string  `json:"name"`
	Says          *string  `json:"says"`
	Apps          *int     `json:"apps"`
	Orchestrators *int     `json:"orchestrators"`
	Delegators    *int     `json:"delegators"`
	Rounds        *int     `json:"rounds"`
	Refused       *refusal `json:"refused"`

	Form []formEntry `json:"form"` // the file's values as written, for the scenario form
}

// refusal is why the reader refuses a file.
type refusal struct {
	Code   string `json:"code"`
	Name   string `json:"name"`
	Detail string `json:"detail"`
}

// scenarioFile is a scenario the app can run: its page's name (its file's
// name less .toml), its file, and whether it is a person's.
type scenarioFile struct {
	Key   string
	path  string
	Yours bool
}

// scenarioInfo is a scenario and what describe says of it.
type scenarioInfo struct {
	scenarioFile
	described
}

// scenarioFiles is every scenario the app can run: those that ship, then
// the person's, each by its file's name; a person's file under a shipped
// name is not one.
func (a *app) scenarioFiles() []scenarioFile {
	var out []scenarioFile
	shipped := map[string]bool{}
	for _, yours := range []bool{false, true} {
		dir := a.dir
		if yours {
			dir = filepath.Join(a.data, "scenarios")
		}
		entries, _ := os.ReadDir(dir)
		for _, e := range entries {
			key, ok := strings.CutSuffix(e.Name(), ".toml")
			if !ok || key == "" || !e.Type().IsRegular() || (yours && shipped[key]) {
				continue
			}
			shipped[key] = shipped[key] || !yours
			out = append(out, scenarioFile{Key: key, path: filepath.Join(dir, e.Name()), Yours: yours})
		}
	}
	return out
}

// scenario is the scenario a page or a request names, if there is one.
func (a *app) scenario(key string) (scenarioFile, bool) {
	for _, s := range a.scenarioFiles() {
		if s.Key == key {
			return s, true
		}
	}
	return scenarioFile{}, false
}

// describe is what simulator/describe says of each file, in their order.
func (a *app) describe(files []scenarioFile) ([]scenarioInfo, error) {
	if len(files) == 0 {
		return nil, nil
	}
	args := make([]string, len(files))
	for i, f := range files {
		args[i] = f.path
	}
	var stderr bytes.Buffer
	cmd := command(filepath.Join(a.dir, "describe"), args...)
	cmd.Stderr = &stderr
	out, err := cmd.Output()
	if err != nil {
		return nil, fmt.Errorf("simulator/describe did not answer: %v %s", err, lastLine(stderr.String()))
	}
	lines := strings.Split(strings.TrimRight(string(out), "\n"), "\n")
	if len(lines) != len(files) {
		return nil, fmt.Errorf("simulator/describe gave %d lines for %d files", len(lines), len(files))
	}
	infos := make([]scenarioInfo, len(files))
	for i, line := range lines {
		infos[i].scenarioFile = files[i]
		if err := json.Unmarshal([]byte(line), &infos[i].described); err != nil {
			return nil, fmt.Errorf("simulator/describe's line for %s: %w", files[i].Key, err)
		}
	}
	return infos, nil
}

// --- the runs -----------------------------------------------------------------------

// The states of a run.
const (
	stateRunning  = "running"                  // the app holds its child
	stateEnded    = "ended"                    // run.json has its outcome
	stateUnended  = "ended without an outcome" // run.json says the run has not ended, and no child holds it
	stateNoRecord = "no record"                // a folder whose run.json cannot be read
)

// runRow is a run kept: its folder's name, what its run.json says of it,
// and its state. Its JSON is a line of /runs.json. A run under a candidate
// rule set names it, and every place that shows its outcome says so with
// candidateSays beside it.
type runRow struct {
	ID            string   `json:"id"`
	Scenario      *string  `json:"scenario"`
	Way           *string  `json:"way"`
	Started       *string  `json:"started"`
	Outcome       *outcome `json:"outcome"`
	State         string   `json:"state"`
	Candidate     *string  `json:"candidate"`      // run.json's candidate: null for the rulebook's
	CandidateSays *string  `json:"candidate_says"` // candidateSays when Candidate is not null
}

// candidateSays is what the simulator says beside every outcome of a run
// under a candidate, after its name (simulator/scenario.py, CANDIDATE_SAYS).
const candidateSays = "one implementation: the calculator; no contract"

// outcome is a run's outcome, as run.json says it.
type outcome struct {
	Code   string `json:"code"`
	Round  *int   `json:"round"`
	Detail string `json:"detail"`
}

// runsDoc is /runs.json.
type runsDoc struct {
	Runs    []runRow `json:"runs"`
	Reading *string  `json:"reading"` // the live run whose chain the chain pages show, once they do
}

// runIDs is the name of every run folder kept.
func (a *app) runIDs() []string {
	entries, _ := os.ReadDir(filepath.Join(a.data, "runs"))
	var out []string
	for _, e := range entries {
		if e.IsDir() {
			out = append(out, e.Name())
		}
	}
	return out
}

// runs is every run kept, newest first.
func (a *app) runs() []runRow {
	var rows []runRow
	for _, id := range a.runIDs() {
		rows = append(rows, a.runRow(id))
	}
	slices.SortStableFunc(rows, func(x, y runRow) int {
		if c := strings.Compare(str(y.Started), str(x.Started)); c != 0 {
			return c
		}
		return strings.Compare(y.ID, x.ID)
	})
	return rows
}

func str(s *string) string {
	if s == nil {
		return ""
	}
	return *s
}

// run is the kept run a request names, if there is one.
func (a *app) run(id string) (runRow, bool) {
	if !slices.Contains(a.runIDs(), id) {
		return runRow{}, false
	}
	return a.runRow(id), true
}

// runRow is what the folder of run id says of it, and its state.
func (a *app) runRow(id string) runRow {
	row := runRow{ID: id}
	var doc struct {
		Name      *string  `json:"name"`
		Way       *string  `json:"way"`
		Started   *string  `json:"started_utc"`
		Outcome   *outcome `json:"outcome"`
		Candidate *string  `json:"candidate"`
	}
	raw, err := os.ReadFile(filepath.Join(a.data, "runs", id, "run.json"))
	if err == nil {
		err = json.Unmarshal(raw, &doc)
	}
	if err == nil {
		row.Scenario, row.Way, row.Started, row.Outcome, row.Candidate = doc.Name, doc.Way, doc.Started, doc.Outcome, doc.Candidate
		if row.Candidate != nil {
			says := candidateSays
			row.CandidateSays = &says
		}
	}
	switch {
	case a.holds(id):
		row.State = stateRunning
	case err != nil || doc.Outcome == nil:
		row.State = stateNoRecord
	case doc.Outcome.Detail == notEnded:
		row.State = stateUnended
	default:
		row.State = stateEnded
	}
	return row
}

// holds says whether the app holds the child of run id.
func (a *app) holds(id string) bool {
	a.mu.Lock()
	defer a.mu.Unlock()
	for c := range a.children {
		if c.id == id {
			return true
		}
	}
	return false
}

// running is the runs whose child the app holds, by their scenario and,
// once known, their folder.
func (a *app) running() []child {
	a.mu.Lock()
	defer a.mu.Unlock()
	var out []child
	for c := range a.children {
		out = append(out, child{scenario: c.scenario, id: c.id})
	}
	slices.SortFunc(out, func(x, y child) int { return strings.Compare(x.id, y.id) })
	return out
}

// ID and Scenario are a running run's folder and scenario, as the
// Simulations page names it.
func (c child) ID() string       { return c.id }
func (c child) Scenario() string { return c.scenario }

// startRun starts `run <file> <way...> --status <file>` for s, its
// console lines into a file of the app's own. The child is held until it
// ends; then its last console line is kept and both files are removed.
func (a *app) startRun(s scenarioFile, way ...string) (*child, error) {
	own := filepath.Join(a.data, "explorer")
	if err := os.MkdirAll(own, 0o755); err != nil {
		return nil, err
	}
	a.mu.Lock()
	a.seq++
	base := fmt.Sprintf("%s-%d", a.now().UTC().Format("20060102T150405.000000000Z"), a.seq)
	a.mu.Unlock()
	c := &child{scenario: s.Key, status: filepath.Join(own, base+".status.json"), console: filepath.Join(own, base+".console"),
		exited: make(chan struct{}), done: make(chan struct{}), watched: make(chan struct{})}
	console, err := os.Create(c.console)
	if err != nil {
		return nil, err
	}
	defer console.Close()
	started := false
	defer func() {
		if !started {
			os.Remove(c.console)
		}
	}()
	cmd := command(filepath.Join(a.dir, "run"), append(append([]string{s.path}, way...), "--status", c.status)...)
	cmd.Stdout, cmd.Stderr = console, console
	// Its own process group: a Ctrl-C at the explorer's terminal reaches
	// the explorer, which stops its runs with one SIGTERM each (deploy.go).
	cmd.SysProcAttr = &syscall.SysProcAttr{Setpgid: true}
	// Started and held under the lock that closing the app takes: every
	// child started is one close finds, or none starts once it has begun.
	a.mu.Lock()
	if a.closing {
		a.mu.Unlock()
		return nil, errClosing
	}
	if err := cmd.Start(); err != nil {
		a.mu.Unlock()
		return nil, err
	}
	c.proc, started = cmd.Process, true
	a.children[c] = true
	a.mu.Unlock()
	go func() {
		cmd.Wait()
		close(c.exited)
		<-c.watched // the status file is read for the last time
		last := ""
		if lines := tail(c.console, 1); len(lines) > 0 {
			last = strings.TrimSpace(lines[0])
		}
		// Under the lock a run's page reads the console of a child held.
		a.mu.Lock()
		c.last = last
		os.Remove(c.status)
		os.Remove(c.console)
		delete(a.children, c)
		a.mu.Unlock()
		close(c.done)
	}()
	go a.watch(c)
	return c, nil
}

// watch reads c's status file until it names the run's folder, and holds
// the child under that folder: the app does, not the request that started
// it, so a run started from a page the browser leaves is still shown as
// running. It ends when the folder is named, or when the child ends with
// none.
func (a *app) watch(c *child) {
	defer close(c.watched)
	for {
		ended := false
		select {
		case <-c.exited:
			ended = true
		case <-time.After(20 * time.Millisecond):
		}
		if id := c.readStatus().Run; id != "" {
			a.mu.Lock()
			c.id = id
			a.mu.Unlock()
			return
		}
		if ended {
			return
		}
	}
}

// folderOf is the folder c's status file names, once watch has read it;
// empty when the child ended with none.
func (a *app) folderOf(c *child) string {
	<-c.watched
	a.mu.Lock()
	defer a.mu.Unlock()
	return c.id
}

// runStatus is the file simulator/run writes once a run's folder exists
// (testdata/status.json is its example).
type runStatus struct {
	Run     string   `json:"run"`
	Network *network `json:"network"` // a live run's chain, once it is up (deploy.go)
}

// readStatus is c's status file; empty until it can be read whole.
func (c *child) readStatus() (s runStatus) {
	raw, err := os.ReadFile(c.status)
	if err != nil || json.Unmarshal(raw, &s) != nil {
		return runStatus{}
	}
	return s
}

// lastLine is the last line of text that is not blank.
func lastLine(text string) string {
	lines := strings.Split(strings.TrimRight(text, "\n "), "\n")
	return strings.TrimSpace(lines[len(lines)-1])
}

// tail is the last n lines of a file.
func tail(path string, n int) []string {
	f, err := os.Open(path)
	if err != nil {
		return nil
	}
	defer f.Close()
	var lines []string
	s := bufio.NewScanner(f)
	s.Buffer(nil, 1<<20)
	for s.Scan() {
		lines = append(lines, s.Text())
		if len(lines) > n {
			lines = lines[1:]
		}
	}
	return lines
}

// --- the pages and actions ----------------------------------------------------------

// frame is the frame of an app page: the sidebar with Simulations, Runs
// and Studies, and no network of its own. Once the app has read the live run's
// chain, the sidebar's foot is that chain's, as on its pages.
func (a *app) frame(title, nav string, crumbs ...crumb) frame {
	f := frame{Title: title, Nav: nav, Crumbs: crumbs, Still: true, App: true, NoNetwork: true, Now: a.now(), Missing: notRead,
		Live: a.liveRun()}
	a.mu.Lock()
	t := a.net
	read := t != nil && t.read
	a.mu.Unlock()
	if read {
		side := t.e.frame(t.e.served(), "", "", "")
		f.Side = &side
	}
	return f
}

type simulationsPage struct {
	frame
	Folder    string
	Scenarios []scenarioInfo
	Failed    string
	Running   []child
	Newest    []runRow
}

// newest is how many runs Simulations shows.
const newest = 5

func (a *app) simulationsPage(w http.ResponseWriter, r *http.Request) {
	p := simulationsPage{frame: a.frame("Simulations", "simulations", crumb{Label: "Simulations"}), Folder: a.dir,
		Running: a.running()}
	infos, err := a.describe(a.scenarioFiles())
	if err != nil {
		p.Failed = err.Error()
	}
	p.Scenarios = infos
	runs := a.runs()
	p.Newest = runs[:min(len(runs), newest)]
	writePage(w, http.StatusOK, "simulations", p)
}

type scenarioPage struct {
	frame
	Scenario scenarioInfo
	Failed   string // why describe did not answer
	Line     string // the last line of a run that ended before it had a folder
	Edit     edited // a change of the scenario form that was not written
	Deploy   deployPart
}

func (a *app) scenarioPage(w http.ResponseWriter, r *http.Request) {
	s, ok := a.scenario(r.PathValue("name"))
	if !ok {
		a.missing(w, "simulations", fmt.Sprintf("No scenario is named %q.", r.PathValue("name")))
		return
	}
	if a.deployed(w, r, s) {
		return
	}
	a.writeScenario(w, http.StatusOK, s, "")
}

func (a *app) writeScenario(w http.ResponseWriter, status int, s scenarioFile, line string) {
	p := scenarioPage{frame: a.frame(s.Key, "simulations", crumb{Label: "Simulations", Href: "/"}, crumb{Label: s.Key}),
		Scenario: scenarioInfo{scenarioFile: s, described: described{File: filepath.Base(s.path)}}, Line: line}
	if infos, err := a.describe([]scenarioFile{s}); err != nil {
		p.Failed = err.Error()
	} else {
		p.Scenario = infos[0]
	}
	a.deployPart(&p)
	writePage(w, status, "scenario", p)
}

type runsPage struct {
	frame
	Folder string
	Runs   []runRow
}

func (a *app) runsPage(w http.ResponseWriter, r *http.Request) {
	writePage(w, http.StatusOK, "runs", runsPage{frame: a.frame("Runs", "runs", crumb{Label: "Runs"}),
		Folder: filepath.Join(a.data, "runs"), Runs: a.runs()})
}

func (a *app) runsJSON(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Content-Type", "application/json")
	enc := json.NewEncoder(w)
	enc.SetIndent("", " ")
	enc.Encode(runsDoc{Runs: append([]runRow{}, a.runs()...), Reading: a.reading()})
}

// start starts a run of the scenario a request names, the fast way (a
// preview), and leads to its page: at once when it has ended, else after
// a.wait. A run that ends before it has a folder leaves no run, and the
// scenario's page shows its last line. A live run is deploy's.
func (a *app) start(w http.ResponseWriter, r *http.Request) {
	s, ok := a.scenario(r.PostFormValue("scenario"))
	if !ok {
		a.missing(w, "simulations", fmt.Sprintf("No scenario is named %q.", r.PostFormValue("scenario")))
		return
	}
	if r.PostFormValue("way") == "live" {
		a.deploy(w, r, s)
		return
	}
	if way := r.PostFormValue("way"); way != "fast" {
		http.Error(w, fmt.Sprintf("way %q: a run is started the fast way, a preview, or live", way), http.StatusBadRequest)
		return
	}
	began := a.now()
	c, err := a.startRun(s, "--fast")
	if err != nil {
		a.writeScenario(w, http.StatusInternalServerError, s, "the run could not start: "+err.Error())
		return
	}
	select {
	case <-c.watched:
	case <-r.Context().Done():
		return
	}
	id := a.folderOf(c)
	if id == "" {
		<-c.done
		a.writeScenario(w, http.StatusUnprocessableEntity, s, c.last)
		return
	}
	select {
	case <-c.done:
	case <-time.After(a.wait - a.now().Sub(began)):
	case <-r.Context().Done():
		return
	}
	http.Redirect(w, r, "/runs/"+url.PathEscape(id), http.StatusSeeOther)
}

type runPage struct {
	frame
	Run     runRow
	Report  template.HTML // the report's body, up to its data block
	Console []string      // a running run's last console lines
}

// reportBody is what a run's page shows of its report.html: its body up to
// the data block that ends it, a <script> element.
var (
	bodyStart = regexp.MustCompile(`(?i)<body[^>]*>`)
	bodyEnd   = regexp.MustCompile(`(?i)<script|</body>`)
)

func reportBody(raw []byte) (template.HTML, bool) {
	at := bodyStart.FindIndex(raw)
	if at == nil {
		return "", false
	}
	body := raw[at[1]:]
	if end := bodyEnd.FindIndex(body); end != nil {
		body = body[:end[0]]
	}
	return template.HTML(body), true
}

func (a *app) runPage(w http.ResponseWriter, r *http.Request) {
	id := r.PathValue("id")
	row, ok := a.run(id)
	if !ok {
		a.missing(w, "runs", fmt.Sprintf("No run is kept as %q.", id))
		return
	}
	p := runPage{frame: a.frame(id, "runs", crumb{Label: "Runs", Href: "/runs"}, crumb{Label: id}), Run: row}
	if row.State == stateRunning {
		p.Still, p.Reload = false, 2
		a.mu.Lock()
		for c := range a.children {
			if c.id == id {
				p.Console = tail(c.console, consoleLines)
			}
		}
		a.mu.Unlock()
	} else if raw, err := os.ReadFile(filepath.Join(a.data, "runs", id, "report.html")); err == nil {
		p.Report, _ = reportBody(raw)
	}
	writePage(w, http.StatusOK, "run", p)
}

func (a *app) reportFile(w http.ResponseWriter, r *http.Request) {
	id := r.PathValue("id")
	if _, ok := a.run(id); ok {
		if raw, err := os.ReadFile(filepath.Join(a.data, "runs", id, "report.html")); err == nil {
			w.Header().Set("Content-Type", "text/html; charset=utf-8")
			w.Write(raw)
			return
		}
	}
	a.missing(w, "runs", fmt.Sprintf("No run is kept as %q with a report.", id))
}

type noNetworkPage struct {
	frame
	What string
}

// chainTitles is the title of each chain page, by the first part of its path.
var chainTitles = map[string]string{"network": "Network", "rounds": "Rounds", "orchestrators": "Orchestrators", "apps": "Apps"}

func (a *app) noNetworkPage(w http.ResponseWriter, r *http.Request) {
	nav, _, _ := strings.Cut(strings.TrimPrefix(r.URL.Path, "/"), "/")
	title := chainTitles[nav]
	writePage(w, http.StatusOK, "nonetwork", noNetworkPage{frame: a.frame(title, nav, crumb{Label: title}), What: noNetwork})
}

func (a *app) missing(w http.ResponseWriter, nav, what string) {
	writePage(w, http.StatusNotFound, "missing", missingPage{frame: a.frame("Not found", nav), What: what})
}
