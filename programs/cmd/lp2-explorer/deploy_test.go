package main

import (
	"context"
	"encoding/json"
	"fmt"
	"html"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"slices"
	"strings"
	"testing"
	"time"

	"lp2core/programs/chain"
	"lp2core/programs/index"
)

// scriptedRun stands in for simulator/run in a live run given the app: it
// takes the next number n, names its folder scripted-<n> at once, with
// run.json saying the run has not ended, and then writes the network the
// test left in network-<n>.json into its status file. It ends RECONCILED
// when the file end-<n> appears; one SIGTERM ends it INCOMPLETE, "the run
// was stopped", half a second later, as simulator/run closes its chain.
// Every SIGTERM it gets is a line of the file terms-<n>. While the file
// hold is there, it names no folder. Asked for an estimate, it prints the
// file estimate, or fails when there is none.
const scriptedRun = `#!/bin/sh
here=$(dirname "$0")
if [ "$2" = "--estimate" ]; then cat "$here/estimate" 2>/dev/null; exit $?; fi
for arg; do [ "$prev" = "--status" ] && status=$arg; prev=$arg; done
n=$(($(cat "$here/count" 2>/dev/null || echo 0) + 1))
echo $n > "$here/count"
id=scripted-$n
runs="$here/../.cache/simulator/runs/$id"
echo "setting up $id"
stopped=
trap 'echo TERM >> "$here/terms-$n"; stopped=1' TERM
until [ ! -e "$here/hold" ] || [ -n "$stopped" ]; do sleep 0.02; done
mkdir -p "$runs"
outcome() { printf '{"name":"two-apps","way":"live","started_utc":"2026-12-01T00:00:0%sZ","outcome":{"code":"%s","round":null,"detail":"%s"}}' $n "$1" "$2" > "$runs/run.json"; }
outcome INCOMPLETE "the run has not ended"
printf '{"run":"%s","network":null}' $id > "$status.part" && mv "$status.part" "$status"
until [ -e "$here/network-$n.json" ] || [ -n "$stopped" ]; do sleep 0.02; done
[ -e "$here/network-$n.json" ] && printf '{"run":"%s","network":%s}' $id "$(cat "$here/network-$n.json")" > "$status.part" && mv "$status.part" "$status"
echo "the network is up"
until [ -e "$here/end-$n" ] || [ -n "$stopped" ]; do sleep 0.02; done
if [ -n "$stopped" ]; then
  echo "INCOMPLETE: the run was stopped"
  for i in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20 21 22 23 24 25; do sleep 0.02; done
  outcome INCOMPLETE "the run was stopped"
  exit 1
fi
outcome RECONCILED ""
`

// deployApp is an app on a scripted simulator, whose live runs' chains are
// the fake chains of chains, by RPC URL, read every 20 ms.
func deployApp(t *testing.T, chains map[string]*fakeChain) (*app, http.Handler, string) {
	t.Helper()
	dir := filepath.Join(t.TempDir(), "simulator")
	os.MkdirAll(dir, 0o755)
	os.WriteFile(filepath.Join(dir, "run"), []byte(scriptedRun), 0o755)
	os.WriteFile(filepath.Join(dir, "two-apps.toml"), nil, 0o644)
	os.WriteFile(filepath.Join(dir, "describe"), []byte("#!/bin/sh\necho '{\"file\":\"two-apps.toml\",\"name\":\"two-apps\"}'\n"), 0o755)
	was := dial
	dial = func(_ context.Context, rpcURL string, _ *chain.RetryAfter) (index.Caller, error) {
		if f, ok := chains[rpcURL]; ok {
			return f, nil
		}
		return nil, fmt.Errorf("no chain at %s", rpcURL)
	}
	t.Cleanup(func() { dial = was })
	a := newApp(dir)
	a.self, a.every = "http://127.0.0.1:1", 20*time.Millisecond
	t.Cleanup(a.close)
	return a, a.handler(), dir
}

// chainOf is the network of a fake chain at rpcURL, whose labels file
// names its node and payer.
func chainOf(t *testing.T, dir string, n int, rpcURL, node, payer string) {
	t.Helper()
	labels := filepath.Join(dir, fmt.Sprintf("labels-%d.json", n))
	os.WriteFile(labels, []byte(`{"scenario": "two-apps", "accounts": {"`+nodeAt.Hex()+`": {"name": "`+node+`"}, "`+
		payerAt.Hex()+`": {"name": "`+payer+`", "simulated": true}}}`), 0o644)
	raw, _ := json.Marshal(map[string]any{"rpc_url": rpcURL, "first_block": testConfig.first, "controller": controllerAt.Hex(),
		"parameters": paramsAt.Hex(), "stake_ledger": ledgerAt.Hex(), "claims": claimsAt.Hex(), "usdc": usdcAt.Hex(),
		"lpt": lptAt.Hex(), "labels": labels})
	os.WriteFile(filepath.Join(dir, fmt.Sprintf("network-%d.json", n)), raw, 0o644)
}

// deploy is the form Deploy sends for a scenario.
func deploy(scenario string) *http.Request {
	r := httptest.NewRequest("POST", "/runs", strings.NewReader(url.Values{"scenario": {scenario}, "way": {"live"}}.Encode()))
	r.Header.Set("Content-Type", "application/x-www-form-urlencoded")
	return r
}

func setDown(f *fakeChain, down bool) {
	f.mu.Lock()
	f.down = down
	f.mu.Unlock()
}

func waitFor(t *testing.T, what string, ok func() bool) {
	t.Helper()
	for deadline := time.Now().Add(10 * time.Second); !ok(); time.Sleep(10 * time.Millisecond) {
		if time.Now().After(deadline) {
			t.Fatalf("%s: not within 10 s", what)
		}
	}
}

func readingOf(t *testing.T, h http.Handler) *string {
	var doc runsDoc
	if err := json.Unmarshal(serveOne(h, httptest.NewRequest("GET", "/runs.json", nil)).Body.Bytes(), &doc); err != nil {
		t.Fatal(err)
	}
	return doc.Reading
}

// The scenario's page shows, beside Deploy, what run --estimate says,
// unchanged, and "no estimate" when the command fails; Deploy works
// either way. Before Deploy is pressed, it also says that a checkout's
// first live run fetches and builds the node, which the estimate leaves out.
func TestTheScenarioPageSaysTheEstimate(t *testing.T) {
	dir := simulatorCopy(t)
	out, err := exec.Command(filepath.Join(dir, "run"), filepath.Join(dir, "two-apps.toml"), "--estimate").Output()
	var said struct {
		Said string `json:"said"`
	}
	if err != nil || json.Unmarshal(out, &said) != nil || said.Said == "" {
		t.Fatalf("run --estimate: %v %s", err, out)
	}
	page := serveOne(newApp(dir).handler(), httptest.NewRequest("GET", "/scenarios/two-apps", nil)).Body.String()
	if !strings.Contains(page, `<span class="estimate"`) || !strings.Contains(page, ">"+said.Said+"</span>") ||
		!strings.Contains(page, `<input type="hidden" name="way" value="live"><button type="submit">Deploy</button>`) {
		t.Errorf("the scenario's page does not say %q beside Deploy: %s", said.Said, page)
	}
	firstRun := `">` + said.Said + `</span>` + "\n" + `<span class="first-run">The first live run in a checkout also fetches and builds the node, a few minutes more.</span>`
	if !strings.Contains(page, firstRun) || strings.Contains(page, `<div class="starting">`) {
		t.Errorf("before Deploy, the scenario's page does not say beside the estimate that a first run also fetches and builds: %s", page)
	}
	for _, fault := range pageFaults(page) {
		t.Errorf("the scenario's page %s", fault)
	}

	// A run whose --estimate fails (the scripted one, with no estimate file).
	_, h, _ := deployApp(t, nil)
	page = serveOne(h, httptest.NewRequest("GET", "/scenarios/two-apps", nil)).Body.String()
	if !strings.Contains(page, ">no estimate</span>") || !strings.Contains(page, ">Deploy</button>") {
		t.Errorf("a failed estimate: %s", page)
	}
	if w := serveOne(h, deploy("two-apps")); w.Code != http.StatusSeeOther {
		t.Errorf("Deploy with no estimate: %d", w.Code)
	}
}

// A scenario that names a candidate says the live way's refusal beside
// Deploy, and a Deploy of it shows CANDIDATE_NOT_LIVE and starts nothing.
func TestADeployOfACandidateStartsNothing(t *testing.T) {
	dir := simulatorCopy(t)
	runs := counted(t)
	a := newApp(dir)
	h := a.handler()
	bondedScenario(t, a)
	refusal := "refused: CANDIDATE_NOT_LIVE: buy-and-bond: a candidate rule set (one implementation: the calculator; no contract) runs the fast way only (--fast)"
	page := serveOne(h, httptest.NewRequest("GET", "/scenarios/bonded", nil)).Body.String()
	if !strings.Contains(page, `>`+refusal+`</span>`) || !strings.Contains(page, ">Deploy</button>") || strings.Contains(page, `class="first-run"`) {
		t.Errorf("the scenario's page does not say the refusal beside Deploy: %s", page)
	}
	w := serveOne(h, deploy("bonded"))
	if w.Code != http.StatusUnprocessableEntity || !strings.Contains(w.Body.String(), "<strong>The run did not start:</strong> "+refusal) {
		t.Errorf("Deploy of a candidate: %d %s", w.Code, w.Body.String())
	}
	if n, ids, live := runs.Load(), a.runIDs(), a.liveRun(); n != 0 || len(ids) != 0 || live != nil {
		t.Errorf("Deploy of a candidate started %d run(s), left runs %v, holds %v", n, ids, live)
	}
}

// Deploy, against a scripted run and a fake chain: the run is taken up,
// its chain read and named, a second Deploy refused, Stop sends one
// SIGTERM, the stopped network keeps its last read, and the next Deploy
// drops it before anything else.
func TestADeployIsTakenUpAndStopped(t *testing.T) {
	one, two := newFake(), newFake()
	one.logs, two.logs = deployment(), deployment()
	setDown(one, true)
	setDown(two, true)
	runs := counted(t)
	a, h, dir := deployApp(t, map[string]*fakeChain{"http://chain.one": one, "http://chain.two": two})
	get := func(path string) string { return serveOne(h, httptest.NewRequest("GET", path, nil)).Body.String() }
	chainOf(t, dir, 1, "http://chain.one", "atlas", "studio")
	// The sidebar's foot of an app page and of a chain page (each kind
	// shares one frame): no network, or the provider of the chain read.
	every := []string{"/runs", "/network"}
	const noFoot = `<span class="dot"></span>No network is running</div>`
	foot := func(state, want string, not ...string) {
		t.Helper()
		for _, path := range every {
			_, side, _ := strings.Cut(get(path), `<aside class="sidebar">`)
			side, _, _ = strings.Cut(side, `</aside>`)
			if !strings.Contains(side, want) {
				t.Errorf("%s %s: its sidebar does not say %q: %s", path, state, want, side)
			}
			for _, n := range not {
				if strings.Contains(side, n) {
					t.Errorf("%s %s: its sidebar says %q", path, state, n)
				}
			}
		}
	}

	// Deploy leads to the scenario's page, which leads to the run's once it
	// has a folder.
	w := serveOne(h, deploy("two-apps"))
	if w.Code != http.StatusSeeOther || w.Header().Get("Location") != "/scenarios/two-apps?deployed" || runs.Load() != 1 {
		t.Fatalf("Deploy: %d to %q, %d run(s)", w.Code, w.Header().Get("Location"), runs.Load())
	}
	waitFor(t, "the scenario's page leads to the run's", func() bool {
		w := serveOne(h, httptest.NewRequest("GET", "/scenarios/two-apps?deployed", nil))
		return w.Code == http.StatusSeeOther && w.Header().Get("Location") == "/runs/scripted-1"
	})

	// The reader is pointed at the chain, which does not answer yet: the
	// run is not reading, and no page names its accounts.
	waitFor(t, "the reader is pointed at the run's chain", func() bool {
		a.mu.Lock()
		defer a.mu.Unlock()
		return a.net != nil
	})
	time.Sleep(15 * a.every)
	if r := readingOf(t, h); r != nil {
		t.Errorf("runs.json says reading %q before the chain is read", *r)
	}
	// Until then the chain pages are the no-network card, with no failure
	// banner, whatever the new provider answers.
	for _, path := range []string{"/network", "/rounds", "/rounds/1", "/orchestrators", "/apps"} {
		if page := get(path); strings.Contains(page, "atlas") || strings.Contains(page, `class="banner"`) ||
			!strings.Contains(page, `<p class="empty">`+noNetwork+`</p>`) {
			t.Errorf("%s before the chain is read: %s", path, page)
		}
	}
	if w := serveOne(h, httptest.NewRequest("GET", "/network.json", nil)); w.Code != http.StatusNotFound {
		t.Errorf("/network.json before the chain is read: %d %s", w.Code, w.Body.String())
	}
	foot("before the chain is read", noFoot, "http://chain.one")

	// A second Deploy is refused, and starts nothing.
	if w := serveOne(h, deploy("two-apps")); w.Code != http.StatusConflict || runs.Load() != 1 ||
		!strings.Contains(w.Body.String(), "one live network at a time: scripted-1 is running") {
		t.Errorf("a second Deploy: %d, %d run(s): %s", w.Code, runs.Load(), w.Body.String())
	}

	// The chain answers: the run is reading, and the chain pages name its
	// accounts from its labels.
	setDown(one, false)
	waitFor(t, "runs.json says reading", func() bool { r := readingOf(t, h); return r != nil && *r == "scripted-1" })
	if page := get("/orchestrators"); !strings.Contains(page, "atlas") || !strings.Contains(page, "Scenario: two-apps") {
		t.Errorf("Orchestrators does not name atlas: %s", page)
	}
	if page := get("/apps"); !strings.Contains(page, "studio") {
		t.Errorf("Apps does not name studio: %s", page)
	}
	if doc := getJSON(t, h, "/orchestrators.json"); !strings.Contains(fmt.Sprint(doc["orchestrators"]), "atlas") {
		t.Errorf("/orchestrators.json: %v", doc)
	}
	// Every page names the running run, with a link to its page.
	for _, path := range []string{"/", "/runs", "/scenarios/two-apps", "/network", "/rounds", "/orchestrators", "/apps", "/runs/scripted-1"} {
		page := get(path)
		if !strings.Contains(page, `<a class="badge sim" href="/runs/scripted-1">Running: scripted-1</a>`) {
			t.Errorf("%s does not name the running run: %s", path, page)
		}
		for _, fault := range pageFaults(page) {
			t.Errorf("%s %s", path, fault)
		}
	}
	if page := get("/runs/scripted-1"); !strings.Contains(page, `action="/runs/scripted-1/stop"`) {
		t.Errorf("the running run's page has no Stop: %s", page)
	}
	// Every page's sidebar shows the chain read: its provider answering,
	// the index and the round clock.
	foot("while the chain is read", `<span class="dot ok"></span>http://chain.one</div>`, noFoot, "Round "+notRead)

	// The chain stops answering as the run closes it: while the run goes,
	// that is a failure, and the pages say so.
	setDown(one, true)
	waitFor(t, "the failure shows", func() bool { return strings.Contains(get("/network"), `class="banner"`) })
	// An app page's sidebar says so too; its body, which shows no figure
	// of the chain, has no banner.
	if page := get("/runs"); !strings.Contains(page, `<span class="dot bad"></span>http://chain.one</div>`) ||
		strings.Contains(page, `class="banner"`) || strings.Contains(page, `class="notread"`) {
		t.Errorf("/runs while the chain fails: %s", page)
	}

	// Stop, pressed three times, sends one SIGTERM; the run's page then
	// shows its outcome.
	// Signals of one kind that arrive together are one: each press after
	// the first comes once the run has taken the first.
	terms := filepath.Join(dir, "terms-1")
	for i := range 3 {
		if w := serveOne(h, httptest.NewRequest("POST", "/runs/scripted-1/stop", nil)); w.Code != http.StatusSeeOther || w.Header().Get("Location") != "/runs/scripted-1" {
			t.Errorf("Stop: %d to %q", w.Code, w.Header().Get("Location"))
		}
		if i == 0 {
			waitFor(t, "the run takes its SIGTERM", func() bool { _, err := os.Stat(terms); return err == nil })
		}
		time.Sleep(50 * time.Millisecond)
	}
	waitFor(t, "the run ends", func() bool {
		return a.liveRun() == nil && strings.Contains(get("/network"), "This network stopped when the run ended")
	})
	if terms, _ := os.ReadFile(terms); string(terms) != "TERM\n" {
		t.Errorf("the run got %q, not one SIGTERM", terms)
	}
	if page := get("/runs/scripted-1"); !strings.Contains(page, `<span class="badge bad">INCOMPLETE</span>`) ||
		!strings.Contains(page, "<p>the run was stopped</p>") || strings.Contains(page, `action="/runs/scripted-1/stop"`) {
		t.Errorf("the stopped run's page: %s", page)
	}

	// The chain pages keep their last read, under the stopped line, with no
	// failure banner; nothing is reading.
	for _, path := range []string{"/network", "/rounds", "/orchestrators", "/apps"} {
		page := get(path)
		if !strings.Contains(page, "This network stopped when the run ended; figures as of block 1000") ||
			strings.Contains(page, `class="banner"`) || strings.Contains(page, "Running:") {
			t.Errorf("%s after the run ended: %s", path, page)
		}
	}
	if page := get("/orchestrators"); !strings.Contains(page, "atlas") {
		t.Error("Orchestrators lost its last read")
	}
	foot("after the run ended", noFoot, "http://chain.one")
	if r := readingOf(t, h); r != nil {
		t.Errorf("runs.json says reading %q after the run ended", *r)
	}

	// The next Deploy: once it is accepted, no page shows the earlier
	// chain, and the new one is named only once it is read.
	chainOf(t, dir, 2, "http://chain.two", "zenith", "loom")
	if w := serveOne(h, deploy("two-apps")); w.Code != http.StatusSeeOther || runs.Load() != 2 {
		t.Fatalf("the next Deploy: %d, %d run(s)", w.Code, runs.Load())
	}
	for _, path := range []string{"/network", "/rounds", "/orchestrators", "/apps"} {
		page := get(path)
		if strings.Contains(page, "atlas") || strings.Contains(page, "stopped when the run ended") ||
			!strings.Contains(page, `<p class="empty">`+noNetwork+`</p>`) {
			t.Errorf("%s once the next Deploy is accepted: %s", path, page)
		}
	}
	if w := serveOne(h, httptest.NewRequest("GET", "/orchestrators.json", nil)); w.Code != http.StatusNotFound || strings.Contains(w.Body.String(), "atlas") {
		t.Errorf("/orchestrators.json once the next Deploy is accepted: %d %s", w.Code, w.Body.String())
	}
	if r := readingOf(t, h); r != nil {
		t.Errorf("runs.json says reading %q once the next Deploy is accepted", *r)
	}
	setDown(two, false)
	waitFor(t, "runs.json says reading the second run", func() bool { r := readingOf(t, h); return r != nil && *r == "scripted-2" })
	if page := get("/orchestrators"); !strings.Contains(page, "zenith") || strings.Contains(page, "atlas") {
		t.Errorf("Orchestrators of the second chain: %s", page)
	}

	// Closing the app stops its run the same way: one SIGTERM, and waits.
	a.close()
	if terms, _ := os.ReadFile(filepath.Join(dir, "terms-2")); string(terms) != "TERM\n" {
		t.Errorf("closing the app sent %q, not one SIGTERM", terms)
	}
	if row := a.runRow("scripted-2"); row.State != stateEnded || row.Outcome.Detail != "the run was stopped" {
		t.Errorf("the run the app was closed on: %+v", row)
	}
}

// A run that ends RECONCILED leaves the stopped line too, and a run that
// ends before its chain was read leaves the no-network card.
func TestARunThatEndsLeavesItsLastRead(t *testing.T) {
	one := newFake()
	one.logs = deployment()
	a, h, dir := deployApp(t, map[string]*fakeChain{"http://chain.one": one})
	chainOf(t, dir, 1, "http://chain.one", "atlas", "studio")
	serveOne(h, deploy("two-apps"))
	waitFor(t, "runs.json says reading", func() bool { r := readingOf(t, h); return r != nil && *r == "scripted-1" })
	os.WriteFile(filepath.Join(dir, "end-1"), nil, 0o644)
	var page string
	waitFor(t, "the stopped line", func() bool {
		page = serveOne(h, httptest.NewRequest("GET", "/orchestrators", nil)).Body.String()
		return strings.Contains(page, "This network stopped when the run ended; figures as of block 1000")
	})
	if !strings.Contains(page, "atlas") || a.runRow("scripted-1").Outcome.Code != "RECONCILED" {
		t.Errorf("after a run that ended: %s", page)
	}

	// The second run's chain never answers; it ends with nothing read.
	setDown(one, true)
	chainOf(t, dir, 2, "http://chain.one", "zenith", "loom")
	serveOne(h, deploy("two-apps"))
	waitFor(t, "the reader is pointed at the run's chain", func() bool {
		a.mu.Lock()
		defer a.mu.Unlock()
		return a.net != nil
	})
	os.WriteFile(filepath.Join(dir, "end-2"), nil, 0o644)
	waitFor(t, "the no-network card after a run whose chain was never read", func() bool {
		page = serveOne(h, httptest.NewRequest("GET", "/orchestrators", nil)).Body.String()
		return strings.Contains(page, `<p class="empty">`+noNetwork+`</p>`)
	})
	if strings.Contains(page, `class="banner"`) {
		t.Errorf("after a run whose chain was never read: %s", page)
	}
}

// The Running link every page carries, followed while the run has no
// folder yet, shows its setup and then leads to the run's page once the
// folder appears, as Deploy's own answer does.
func TestTheRunningLinkLeadsToTheRunOnceItHasAFolder(t *testing.T) {
	_, h, dir := deployApp(t, nil)
	os.WriteFile(filepath.Join(dir, "hold"), nil, 0o644)
	if w := serveOne(h, deploy("two-apps")); w.Code != http.StatusSeeOther {
		t.Fatalf("Deploy: %d", w.Code)
	}
	var link string
	waitFor(t, "the run says its first line", func() bool {
		page := serveOne(h, httptest.NewRequest("GET", "/network", nil)).Body.String()
		m := regexp.MustCompile(`<a class="badge sim" href="([^"]+)">Running: two-apps, starting</a>`).FindStringSubmatch(page)
		if m == nil {
			t.Fatalf("/network names no starting run: %s", page)
		}
		link = html.UnescapeString(m[1])
		w := serveOne(h, httptest.NewRequest("GET", link, nil))
		return w.Code == http.StatusOK && strings.Contains(w.Body.String(), "setting up scripted-1")
	})
	page := serveOne(h, httptest.NewRequest("GET", link, nil)).Body.String()
	if !strings.Contains(page, `<meta http-equiv="refresh" content="2">`) {
		t.Errorf("the page the link leads to does not load again: %s", page)
	}
	os.Remove(filepath.Join(dir, "hold"))
	waitFor(t, "the link leads to the run's page", func() bool {
		w := serveOne(h, httptest.NewRequest("GET", link, nil))
		return w.Code == http.StatusSeeOther && w.Header().Get("Location") == "/runs/scripted-1"
	})
}

// Closing the app while a Deploy is starting its run leaves no child it
// does not signal: the run is started and sent one SIGTERM, or it is not
// started at all.
func TestClosingDuringALaunchLeavesNoChildUnsignalled(t *testing.T) {
	a, h, dir := deployApp(t, nil)
	entered, release := make(chan bool), make(chan bool)
	was := command
	command = func(name string, args ...string) *exec.Cmd {
		if filepath.Base(name) == "run" && !slices.Contains(args, "--estimate") {
			entered <- true
			<-release
		}
		return was(name, args...)
	}
	answered := make(chan int)
	go func() { answered <- serveOne(h, deploy("two-apps")).Code }()
	<-entered
	closed := make(chan bool)
	go func() { a.close(); closed <- true }()
	select {
	case <-closed:
	case <-time.After(10 * time.Second):
		t.Fatal("closing the app did not end")
	}
	close(release)
	code := <-answered
	command = was
	time.Sleep(300 * time.Millisecond)
	_, err := os.Stat(filepath.Join(dir, "count"))
	started := err == nil
	terms, _ := os.ReadFile(filepath.Join(dir, "terms-1"))
	if started && string(terms) != "TERM\n" {
		t.Errorf("a run started as the app closed got %q, not one SIGTERM (answer %d)", terms, code)
	}
	if !started && (code == http.StatusSeeOther || len(a.running()) != 0) {
		t.Errorf("no run started, yet the answer is %d with %d held", code, len(a.running()))
	}
}

// A Deploy whose earlier index cannot be emptied starts nothing and says why.
func TestADeployWhoseIndexCannotBeEmptied(t *testing.T) {
	if os.Geteuid() == 0 {
		t.Skip("root removes any file")
	}
	runs := counted(t)
	a, h, _ := deployApp(t, nil)
	index := a.indexDir()
	os.MkdirAll(filepath.Join(index, "pages"), 0o755)
	os.Chmod(index, 0o555)
	t.Cleanup(func() { os.Chmod(index, 0o755) })
	w := serveOne(h, deploy("two-apps"))
	if w.Code != http.StatusInternalServerError || !strings.Contains(w.Body.String(), "could not be emptied") || runs.Load() != 0 {
		t.Errorf("Deploy with an index that cannot be emptied: %d, %d run(s): %s", w.Code, runs.Load(), w.Body.String())
	}
}
