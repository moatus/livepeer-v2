package main

import (
	"bufio"
	"bytes"
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"os/exec"
	"path/filepath"
	"slices"
	"strings"
	"sync/atomic"
	"testing"
	"time"
)

// asMain, set in a test's own environment, runs the test binary as
// lp2-explorer itself, so a test can see how its start ends.
const asMain = "LP2_EXPLORER_TEST_AS_MAIN"

func TestMain(m *testing.M) {
	if os.Getenv(asMain) == "1" {
		main()
		os.Exit(0)
	}
	os.Exit(m.Run())
}

// simulatorCopy is a copy of what a fast run needs, the simulator, the
// calculator, the shared examples and the deployments, and the studies
// beside them, in a folder of its
// own, so its runs are kept in that folder's .cache and not the
// checkout's. It returns the copy of simulator/.
func simulatorCopy(t *testing.T) string {
	t.Helper()
	root, err := filepath.Abs("../../..")
	if err != nil {
		t.Fatal(err)
	}
	if _, err := exec.LookPath("python3"); err != nil {
		t.Fatal("python3 is needed to run the simulator (./dev doctor)")
	}
	into := t.TempDir()
	for _, part := range []string{"simulator", "calculator", "vectors", "deployments", "studies"} {
		if err := os.CopyFS(filepath.Join(into, part), os.DirFS(filepath.Join(root, part))); err != nil {
			t.Fatal(err)
		}
	}
	return filepath.Join(into, "simulator")
}

// counted counts the runs the explorer starts, while a test lasts.
func counted(t *testing.T) *atomic.Int64 {
	var n atomic.Int64
	was := command
	command = func(name string, args ...string) *exec.Cmd {
		if filepath.Base(name) == "run" && !slices.Contains(args, "--estimate") { // an estimate starts nothing
			n.Add(1)
		}
		return was(name, args...)
	}
	t.Cleanup(func() { command = was })
	return &n
}

// serveOne is h's answer to r. A request whose Host is httptest's
// example.com is sent to the app's own loopback address instead.
func serveOne(h http.Handler, r *http.Request) *httptest.ResponseRecorder {
	if r.Host == "example.com" {
		r.Host = "127.0.0.1:8080"
	}
	w := httptest.NewRecorder()
	h.ServeHTTP(w, r)
	return w
}

// preview is the form Preview sends for a scenario.
func preview(scenario string) *http.Request {
	r := httptest.NewRequest("POST", "/runs", strings.NewReader(url.Values{"scenario": {scenario}, "way": {"fast"}}.Encode()))
	r.Header.Set("Content-Type", "application/x-www-form-urlencoded")
	return r
}

// ownFiles is what the app keeps in DATA/explorer besides the index of a
// live run's chain: each run's status and console files.
func ownFiles(t *testing.T, a *app) []string {
	t.Helper()
	entries, err := os.ReadDir(filepath.Join(a.data, "explorer"))
	if err != nil && !os.IsNotExist(err) {
		t.Fatal(err)
	}
	var out []string
	for _, e := range entries {
		if e.Name() != "index" {
			out = append(out, e.Name())
		}
	}
	return out
}

// The examples of describe's output and of run --status's file, which
// simulator/check also reads, are what the app reads: every key is one it
// knows.
func TestTheExamplesAreWhatTheAppReads(t *testing.T) {
	strict := func(raw []byte, v any) error {
		d := json.NewDecoder(bytes.NewReader(raw))
		d.DisallowUnknownFields()
		return d.Decode(v)
	}
	raw, err := os.ReadFile("testdata/describe.jsonl")
	if err != nil {
		t.Fatal(err)
	}
	var lines []described
	s := bufio.NewScanner(bytes.NewReader(raw))
	for s.Scan() {
		var d described
		if err := strict(s.Bytes(), &d); err != nil {
			t.Fatalf("describe.jsonl: %s: %v", s.Text(), err)
		}
		lines = append(lines, d)
	}
	if len(lines) != 2 || str(lines[0].Name) != "two-apps" || lines[0].Apps == nil || *lines[0].Apps != 2 || lines[0].Refused != nil ||
		lines[1].Refused == nil || lines[1].Refused.Code != "UNKNOWN_NAME" || lines[1].Apps != nil {
		t.Errorf("describe.jsonl reads as %+v", lines)
	}
	raw, err = os.ReadFile("testdata/status.json")
	if err != nil {
		t.Fatal(err)
	}
	var st runStatus
	if err := strict(raw, &st); err != nil || st.Run == "" {
		t.Errorf("status.json reads as %+v, %v", st, err)
	}
	// The network a live run given an explorer writes, which the app reads
	// (deploy.go): the values it would start its own explorer with.
	if n := st.Network; n == nil || n.FirstBlock == nil || slices.Contains([]string{n.RPCURL, n.Controller, n.Parameters,
		n.StakeLedger, n.Claims, n.USDC, n.LPT, n.Labels}, "") {
		t.Errorf("status.json's network reads as %+v", n)
	} else if _, err := n.config(); err != nil {
		t.Errorf("status.json's network: %v", err)
	}
}

// Started with --simulator, / lists every scenario that ships, and each
// chain page answers 200 with the no-network card and no failure banner.
// Every page of the app passes the page test, under the app's policy.
func TestTheAppListsTheScenariosWithNoNetwork(t *testing.T) {
	dir := simulatorCopy(t)
	h := newApp(dir).handler()
	shipped, _ := filepath.Glob(filepath.Join(dir, "*.toml"))
	w := serveOne(h, httptest.NewRequest("GET", "/", nil))
	for _, f := range shipped {
		key := strings.TrimSuffix(filepath.Base(f), ".toml")
		if !strings.Contains(w.Body.String(), `<a href="/scenarios/`+key+`">`+key+`</a>`) {
			t.Errorf("/ does not list %s", key)
		}
	}
	if !strings.Contains(w.Body.String(), "Two apps pay one node for one capability at one price, for three rounds.") {
		t.Error("/ does not say what two-apps shows")
	}
	for _, path := range []string{"/", "/runs", "/scenarios/two-apps", "/network", "/rounds", "/rounds/1", "/orchestrators",
		"/orchestrators/" + nodeAt.Hex(), "/apps", "/apps/" + payerAt.Hex()} {
		w := serveOne(h, httptest.NewRequest("GET", path, nil))
		page := w.Body.String()
		if w.Code != http.StatusOK || w.Header().Get("Content-Security-Policy") != policy {
			t.Errorf("%s: %d, policy %q", path, w.Code, w.Header().Get("Content-Security-Policy"))
		}
		for _, fault := range pageFaults(page) {
			t.Errorf("%s %s", path, fault)
		}
		if strings.Contains(page, `class="banner"`) {
			t.Errorf("%s shows a failure banner", path)
		}
		chain := !slices.Contains([]string{"/", "/runs", "/scenarios/two-apps"}, path)
		if chain != strings.Contains(page, `<p class="empty">`+noNetwork+`</p>`) {
			t.Errorf("%s: the no-network card shown %v", path, !chain)
		}
	}
	if !strings.Contains(policy, "script-src 'none'") {
		t.Error("the app's policy allows script")
	}
}

// Preview of two-apps leads to the run's page, which shows its outcome and
// the body of its report.html, unchanged, inside one element, and passes
// the page test; the run is kept in /runs.
func TestAPreviewLandsOnItsRunsPage(t *testing.T) {
	dir := simulatorCopy(t)
	runs := counted(t)
	a := newApp(dir)
	h := a.handler()
	w := serveOne(h, preview("two-apps"))
	at := w.Header().Get("Location")
	if w.Code != http.StatusSeeOther || !strings.HasPrefix(at, "/runs/two-apps-") || runs.Load() != 1 {
		t.Fatalf("Preview: %d to %q, %d run(s) started: %s", w.Code, at, runs.Load(), w.Body.String())
	}
	id := strings.TrimPrefix(at, "/runs/")
	w = serveOne(h, httptest.NewRequest("GET", at, nil))
	page := w.Body.String()
	if w.Code != http.StatusOK || !strings.Contains(page, `<span class="badge ok">RECONCILED</span>`) ||
		!strings.Contains(page, "3.25 USDC in fees") {
		t.Errorf("the run's page: %d %s", w.Code, page)
	}
	for _, fault := range pageFaults(page) {
		t.Errorf("the run's page %s", fault)
	}
	raw, err := os.ReadFile(filepath.Join(a.data, "runs", id, "report.html"))
	if err != nil {
		t.Fatal(err)
	}
	body := string(raw[strings.Index(string(raw), "<body>")+len("<body>") : strings.Index(string(raw), `<script type="application/json" id="figures">`)])
	if !strings.Contains(page, `<div class="report">`+body+`</div>`) || strings.Count(page, `class="report"`) != 1 {
		t.Error("the run's page does not hold the report's body, unchanged, in one element")
	}
	if strings.Index(page, "RECONCILED") > strings.Index(page, `<div class="report">`) {
		t.Error("the run's page does not show its outcome first")
	}
	w = serveOne(h, httptest.NewRequest("GET", at+"/report.html", nil))
	if w.Code != http.StatusOK || !bytes.Equal(w.Body.Bytes(), raw) {
		t.Errorf("report.html: %d, %d bytes of %d", w.Code, w.Body.Len(), len(raw))
	}
	var doc runsDoc
	json.Unmarshal(serveOne(h, httptest.NewRequest("GET", "/runs.json", nil)).Body.Bytes(), &doc)
	if len(doc.Runs) != 1 || doc.Runs[0].ID != id || doc.Runs[0].State != stateEnded || doc.Runs[0].Outcome.Code != "RECONCILED" {
		t.Errorf("/runs.json: %+v", doc)
	}
}

// The words a run under the candidate is shown with, written out as the
// spec gives them: its name, then what its figures rest on.
const bondsShown = `<span class="candidate">Candidate buy-and-bond: one implementation: the calculator; no contract</span>`

// bondedScenario puts the shipped study's setting, with the candidate's
// line added, among the person's scenarios as "bonded".
func bondedScenario(t *testing.T, a *app) {
	t.Helper()
	raw, err := os.ReadFile("../../../studies/buy-and-bond/settings/two-earners.toml")
	if err != nil {
		t.Fatal(err)
	}
	text := strings.Replace(string(raw), "\nrounds = 4\n", "\nrounds = 4\ncandidate = \"buy-and-bond\"\n", 1)
	if text == string(raw) {
		t.Fatal("the setting holds no rounds = 4 line to add the candidate after")
	}
	yours := filepath.Join(a.data, "scenarios")
	os.MkdirAll(yours, 0o755)
	if err := os.WriteFile(filepath.Join(yours, "bonded.toml"), []byte(text), 0o644); err != nil {
		t.Fatal(err)
	}
}

// row is the table row of page that links to run id.
func row(page, id string) string {
	for _, tr := range strings.Split(page, "<tr") {
		if strings.Contains(tr, `href="/runs/`+id+`"`) {
			return tr
		}
	}
	return ""
}

// A Preview of a scenario that names a candidate gives a run whose page,
// each list of runs and /runs.json name the candidate beside its outcome,
// with what its figures rest on; a run under the rulebook is shown as before.
func TestARunUnderACandidateIsNamedBesideItsOutcome(t *testing.T) {
	dir := simulatorCopy(t)
	a := newApp(dir)
	h := a.handler()
	bondedScenario(t, a)
	ids := map[string]string{}
	for _, name := range []string{"bonded", "two-apps"} {
		w := serveOne(h, preview(name))
		at := w.Header().Get("Location")
		if w.Code != http.StatusSeeOther || !strings.HasPrefix(at, "/runs/") {
			t.Fatalf("Preview of %s: %d to %q: %s", name, w.Code, at, w.Body.String())
		}
		ids[name] = strings.TrimPrefix(at, "/runs/")
	}
	page := serveOne(h, httptest.NewRequest("GET", "/runs/"+ids["bonded"], nil)).Body.String()
	outcome, _, _ := strings.Cut(page[strings.Index(page, `class="card pad outcome-line"`)+1:], "</section>")
	if !strings.Contains(outcome, `<span class="badge ok">RECONCILED</span> `+bondsShown) {
		t.Errorf("the candidate run's page does not name it beside its outcome: %s", outcome)
	}
	if page := serveOne(h, httptest.NewRequest("GET", "/runs/"+ids["two-apps"], nil)).Body.String(); strings.Contains(page, `class="candidate"`) {
		t.Errorf("a run under the rulebook is marked: %s", page)
	}
	for _, list := range []string{"/runs", "/"} {
		page := serveOne(h, httptest.NewRequest("GET", list, nil)).Body.String()
		if got := row(page, ids["bonded"]); !strings.Contains(got, `<span class="badge ok">RECONCILED</span> `+bondsShown+`</td>`) {
			t.Errorf("%s: the candidate run's row: %q", list, got)
		}
	}
	compare := serveOne(h, httptest.NewRequest("GET", "/compare?a="+ids["two-apps"]+"&b="+ids["bonded"], nil)).Body.String()
	if got := row(compare, ids["bonded"]); !strings.Contains(got, `<span class="badge ok">RECONCILED</span> `+bondsShown+`</td>`) {
		t.Errorf("/compare: the candidate run's outcome row: %q", got)
	}
	var doc struct {
		Runs []map[string]any `json:"runs"`
	}
	json.Unmarshal(serveOne(h, httptest.NewRequest("GET", "/runs.json", nil)).Body.Bytes(), &doc)
	got := map[string][2]any{}
	for _, r := range doc.Runs {
		_, has := r["candidate_says"]
		if !has {
			t.Errorf("/runs.json: %s has no candidate_says", r["id"])
		}
		got[r["id"].(string)] = [2]any{r["candidate"], r["candidate_says"]}
	}
	want := map[string][2]any{ids["bonded"]: {"buy-and-bond", "one implementation: the calculator; no contract"},
		ids["two-apps"]: {nil, nil}}
	if len(got) != 2 || got[ids["bonded"]] != want[ids["bonded"]] || got[ids["two-apps"]] != want[ids["two-apps"]] {
		t.Errorf("/runs.json's candidate and candidate_says: %v, expected %v", got, want)
	}
}

// The app, not the request that started a run, learns the run's folder: a
// browser that leaves a Preview before the run has a folder does not lose
// it, and the run shows as running until its child ends.
func TestARunOutlivesThePreviewThatStartedIt(t *testing.T) {
	dir := t.TempDir()
	// A run that names its folder once told to, and ends once told to, as
	// simulator/run would: run.json still saying the run has not ended.
	script := `#!/bin/sh
here=$(dirname "$0")
until [ -e "$here/announce" ]; do sleep 0.02; done
mkdir -p "$here/../.cache/simulator/runs/scripted-1"
printf '{"name":"scripted","way":"fast","started_utc":"2026-12-01T00:00:00Z","outcome":{"code":"INCOMPLETE","round":null,"detail":"the run has not ended"}}' > "$here/../.cache/simulator/runs/scripted-1/run.json"
printf '{"run":"scripted-1","network":null}' > "$4"
echo "playing round 1"
until [ -e "$here/end" ]; do sleep 0.02; done
`
	os.WriteFile(filepath.Join(dir, "run"), []byte(script), 0o755)
	os.WriteFile(filepath.Join(dir, "two-apps.toml"), nil, 0o644)
	a := newApp(dir)
	h := a.handler()
	ctx, leave := context.WithCancel(context.Background())
	answered := make(chan int)
	go func() { answered <- serveOne(h, preview("two-apps").WithContext(ctx)).Code }()
	waitFor(t, "the run starts", func() bool { return len(a.running()) == 1 })
	leave()
	<-answered
	os.WriteFile(filepath.Join(dir, "announce"), nil, 0o644)
	waitFor(t, "the run shows as running", func() bool { return a.runRow("scripted-1").State == stateRunning })
	waitFor(t, "the running run's page shows its console", func() bool {
		return strings.Contains(serveOne(h, httptest.NewRequest("GET", "/runs/scripted-1", nil)).Body.String(), "playing round 1")
	})
	os.WriteFile(filepath.Join(dir, "end"), nil, 0o644)
	waitFor(t, "the run ends", func() bool { return len(a.running()) == 0 })
	if got := a.runRow("scripted-1").State; got != stateUnended {
		t.Errorf("the ended run shows as %q", got)
	}
	// Its status and console files went with it; its page and the list are as before.
	if files := ownFiles(t, a); len(files) != 0 {
		t.Errorf("the ended run left %v in the app's own folder", files)
	}
	if w := serveOne(h, httptest.NewRequest("GET", "/runs", nil)); w.Code != http.StatusOK || !strings.Contains(w.Body.String(), "scripted-1") {
		t.Errorf("the runs list after the run ended: %d %s", w.Code, w.Body.String())
	}
}

// A file the simulator refuses leaves no run, and its page shows the
// run's own last line.
func TestARefusedScenarioLeavesNoRun(t *testing.T) {
	dir := simulatorCopy(t)
	a := newApp(dir)
	yours := filepath.Join(a.data, "scenarios")
	os.MkdirAll(yours, 0o755)
	wrong, err := os.ReadFile(filepath.Join(dir, "formats", "wrong", "UNKNOWN_NAME.toml"))
	if err != nil {
		t.Fatal(err)
	}
	os.WriteFile(filepath.Join(yours, "mine.toml"), wrong, 0o644)
	w := serveOne(a.handler(), preview("mine"))
	if w.Code != http.StatusUnprocessableEntity || !strings.Contains(w.Body.String(), "The run did not start:</strong> refused: UNKNOWN_NAME") {
		t.Errorf("a refused file's preview: %d %s", w.Code, w.Body.String())
	}
	if ids := a.runIDs(); len(ids) != 0 {
		t.Errorf("a refused file left runs %v", ids)
	}
}

// What a request names is a scenario or a run among the folders' entries,
// or nothing: no path, no program.
func TestARequestNamesNoPath(t *testing.T) {
	dir := simulatorCopy(t)
	runs := counted(t)
	h := newApp(dir).handler()
	for _, name := range []string{"../simulator/two-apps", "two-apps.toml", "/etc/passwd", "", "check"} {
		if w := serveOne(h, preview(name)); w.Code != http.StatusNotFound {
			t.Errorf("Preview of %q: %d", name, w.Code)
		}
	}
	for _, path := range []string{"/scenarios/..%2Ftwo-apps", "/runs/..%2F..%2Fsimulator", "/runs/..%2F..%2Fsimulator/report.html"} {
		if w := serveOne(h, httptest.NewRequest("GET", path, nil)); w.Code != http.StatusNotFound {
			t.Errorf("%s: %d", path, w.Code)
		}
	}
	if runs.Load() != 0 {
		t.Errorf("%d run(s) started", runs.Load())
	}
}

// An explorer given a chain, and the container's (given a node), has no
// action and starts nothing: a POST to every action path of the app answers
// 405 where the path has a page and 404 where it has none, and the runs and
// the studies are not there.
func TestAChainStartHasNoAction(t *testing.T) {
	var started atomic.Int64
	was := command
	command = func(name string, args ...string) *exec.Cmd {
		started.Add(1)
		return was(name, args...)
	}
	t.Cleanup(func() { command = was })
	for _, mine := range []bool{false, true} {
		cfg := testConfig
		if !mine {
			cfg.node = nil
		}
		f := newFake()
		f.logs = deployment()
		e := newTestExplorer(t, f, cfg)
		e.cycle(context.Background())
		h := handler(e)
		for _, c := range []struct {
			method, path string
			want         int
		}{
			{"POST", "/runs", http.StatusNotFound},
			{"POST", "/runs/two-apps-1/stop", http.StatusNotFound},
			{"POST", "/scenarios/two-apps", http.StatusNotFound},
			{"POST", "/studies/node-cut/run", http.StatusNotFound},
			{"POST", "/network", http.StatusMethodNotAllowed},
			{"GET", "/runs", http.StatusNotFound},
			{"GET", "/studies", http.StatusNotFound},
			{"GET", "/studies/node-cut", http.StatusNotFound},
		} {
			r := httptest.NewRequest(c.method, c.path, strings.NewReader("scenario=two-apps&way=live"))
			r.Header.Set("Content-Type", "application/x-www-form-urlencoded")
			if w := serveOne(h, r); w.Code != c.want {
				t.Errorf("given a node %v: %s %s: %d, expected %d", mine, c.method, c.path, w.Code, c.want)
			}
		}
	}
	if started.Load() != 0 {
		t.Errorf("an explorer given a chain started %d program(s)", started.Load())
	}
}

// The app refuses a POST the browser marks as from another site, or sent
// to a Host that is not a loopback address, with 403, and starts nothing;
// one with no such mark, as a program on the machine sends, starts a run.
func TestTheAppRefusesAPostFromAnotherSite(t *testing.T) {
	dir := simulatorCopy(t)
	runs := counted(t)
	studied := studyRuns(t)
	h := newApp(dir).handler()
	for what, set := range map[string]func(*http.Request){
		"marked cross-site":       func(r *http.Request) { r.Header.Set("Sec-Fetch-Site", "cross-site") },
		"to another host":         func(r *http.Request) { r.Host = "example.com:8080" },
		"to a host on the LAN":    func(r *http.Request) { r.Host = "192.168.1.2:8080" },
		"to a name for localhost": func(r *http.Request) { r.Host = "localhost.example.com" },
	} {
		for _, r := range []*http.Request{preview("two-apps"), runStudyForm("node-cut")} {
			set(r)
			if w := serveOne(h, r); w.Code != http.StatusForbidden {
				t.Errorf("a POST to %s %s: %d", r.URL.Path, what, w.Code)
			}
		}
	}
	if runs.Load() != 0 || studied.Load() != 0 {
		t.Fatalf("refused POSTs started %d run(s) and %d study run(s)", runs.Load(), studied.Load())
	}
	r := preview("two-apps")
	r.Header.Set("Sec-Fetch-Site", "same-origin")
	if w := serveOne(h, r); w.Code != http.StatusSeeOther || runs.Load() != 1 {
		t.Errorf("a POST from the app's own page: %d, %d run(s)", w.Code, runs.Load())
	}
}

// The app answers a page only to a loopback Host, so no page is read
// through a name re-pointed at this machine; 127.0.0.1, ::1 and localhost
// keep working, with a port, as through a tunnel.
func TestTheAppAnswersOnlyALoopbackHost(t *testing.T) {
	h := newApp(simulatorCopy(t)).handler()
	for host, want := range map[string]int{"evil.example": http.StatusForbidden, "evil.example:8080": http.StatusForbidden,
		"127.0.0.1:8080": http.StatusOK, "[::1]:8080": http.StatusOK, "localhost:8080": http.StatusOK} {
		r := httptest.NewRequest("GET", "/runs.json", nil)
		r.Host = host
		if w := serveOne(h, r); w.Code != want || (want == http.StatusForbidden && strings.Contains(w.Body.String(), "runs")) {
			t.Errorf("GET /runs.json to Host %s: %d %s", host, w.Code, w.Body.String())
		}
	}
}

// The app start refuses, with a sentence and exit 1, a chain's flags, a
// --listen that is not loopback, a folder that holds no simulator, and a
// --studies that is not a folder; --studies is refused without --simulator.
func TestTheAppStartRefuses(t *testing.T) {
	dir := filepath.Join("..", "..", "..", "simulator")
	addr := nodeAt.Hex()
	studies := filepath.Join("..", "..", "..", "studies")
	file := filepath.Join(t.TempDir(), "a-file")
	os.WriteFile(file, nil, 0o644)
	for _, c := range []struct {
		args []string
		says string
	}{
		{[]string{"--simulator", dir, "--rpc-url", "http://127.0.0.1:8545"}, "--rpc-url is for an explorer given a chain"},
		{[]string{"--simulator", dir, "--node", addr}, "--node is for an explorer given a chain"},
		{[]string{"--simulator", dir, "--controller-address", addr}, "--controller-address is for an explorer given a chain"},
		{[]string{"--simulator", dir, "--sender-port", "28716"}, "--sender-port is for an explorer given a chain"},
		{[]string{"--simulator", dir, "--activity-history"}, "--activity-history is for an explorer given a chain"},
		{[]string{"--activity-history", "--rpc-url", "http://127.0.0.1:1"}, "--activity-history needs --activity"},
		{[]string{"--activity", file, "--activity-history", "--node", addr, "--operator", addr}, "not for an operator's explorer"},
		{[]string{"--simulator", dir, "--index-dir", t.TempDir()}, "--index-dir is for an explorer given a chain"},
		{[]string{"--simulator", dir, "--listen", "0.0.0.0:0"}, "--listen 0.0.0.0:0 is not a loopback address"},
		{[]string{"--simulator", dir, "--listen", ":0"}, "--listen :0 is not a loopback address"},
		{[]string{"--simulator", t.TempDir()}, "holds no simulator"},
		{[]string{"--studies", studies}, "--studies is for the app, started with --simulator"},
		{[]string{"--studies", studies, "--node", addr, "--rpc-url", "http://127.0.0.1:8545"}, "--studies is for the app, started with --simulator"},
		{[]string{"--simulator", dir, "--studies", file}, "--studies " + file + " is not a folder"},
		{[]string{"--simulator", dir, "--studies", filepath.Join(studies, "node-cut")}, "node-cut is a study, not a folder of studies"},
		{[]string{"--simulator", dir, "--studies", studies, "--studies", filepath.Join(t.TempDir(), "absent")}, "absent is not a folder"},
	} {
		// A start that is not refused would serve: on a port of its own,
		// and stopped when the test has waited long enough.
		ctx, stop := context.WithTimeout(context.Background(), 20*time.Second)
		defer stop()
		args := c.args
		if !slices.Contains(args, "--listen") {
			args = append(args, "--listen", "127.0.0.1:0")
		}
		cmd := exec.CommandContext(ctx, os.Args[0], args...)
		cmd.Env = append(os.Environ(), asMain+"=1")
		out, err := cmd.CombinedOutput()
		code := 0
		if e, ok := err.(*exec.ExitError); ok {
			code = e.ExitCode()
		} else if err != nil {
			t.Fatal(err)
		}
		if code != 1 || !strings.Contains(string(out), "lp2-explorer: ") || !strings.Contains(string(out), c.says) {
			t.Errorf("%v: exit %d, %s", c.args, code, out)
		}
	}
}
