package main

import (
	"bufio"
	"bytes"
	"context"
	"encoding/json"
	"html/template"
	"io/fs"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"slices"
	"strings"
	"sync/atomic"
	"testing"
	"testing/fstest"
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
// calculator, the shared examples and the deployments, in a folder of its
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
	for _, part := range []string{"simulator", "calculator", "vectors", "deployments"} {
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
		if filepath.Base(name) == "run" {
			n.Add(1)
		}
		return was(name, args...)
	}
	t.Cleanup(func() { command = was })
	return &n
}

func serveOne(h http.Handler, r *http.Request) *httptest.ResponseRecorder {
	w := httptest.NewRecorder()
	h.ServeHTTP(w, r)
	return w
}

// preview is the form Preview sends for a scenario.
func preview(scenario string) *http.Request {
	r := httptest.NewRequest("POST", "/runs", strings.NewReader(url.Values{"scenario": {scenario}, "way": {"fast"}}.Encode()))
	r.Header.Set("Content-Type", "application/x-www-form-urlencoded")
	r.Host = "127.0.0.1:8080"
	return r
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
	// The network a live run given an explorer writes: the values it would
	// start its own explorer with, by the flags' names.
	var network struct {
		RPCURL      string `json:"rpc_url"`
		FirstBlock  *int64 `json:"first_block"`
		Controller  string `json:"controller"`
		Parameters  string `json:"parameters"`
		StakeLedger string `json:"stake_ledger"`
		Claims      string `json:"claims"`
		USDC        string `json:"usdc"`
		LPT         string `json:"lpt"`
		Labels      string `json:"labels"`
	}
	if err := strict(st.Network, &network); err != nil || network.FirstBlock == nil || slices.Contains([]string{
		network.RPCURL, network.Controller, network.Parameters, network.StakeLedger, network.Claims, network.USDC,
		network.LPT, network.Labels}, "") {
		t.Errorf("status.json's network reads as %+v, %v", network, err)
	}
}

// Started with --simulator, / lists every scenario that ships, and each
// chain page answers 200 with the no-network card and no failure banner.
// Every page of the app passes the page test, under the app's policy.
func TestTheAppListsTheScenariosWithNoNetwork(t *testing.T) {
	dir := simulatorCopy(t)
	h := newApp(dir).handler()
	shipped, _ := filepath.Glob(filepath.Join(dir, "*.toml"))
	if len(shipped) != 8 {
		t.Errorf("%d scenarios ship, not eight: %v", len(shipped), shipped)
	}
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
		if chain != strings.Contains(page, `<p class="empty">No network is running. These pages fill in when a scenario is deployed.</p>`) {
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
	// One app is named with markup, which the page shows as text. Its fees
	// are the same under any name.
	file := filepath.Join(dir, "two-apps.toml")
	text, err := os.ReadFile(file)
	if err != nil || !bytes.Contains(text, []byte(`name = "studio"`)) {
		t.Fatalf("two-apps.toml names no studio: %v", err)
	}
	os.WriteFile(file, bytes.Replace(text, []byte(`name = "studio"`), []byte(`name = "<b>x"`), 1), 0o644)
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
	if !strings.Contains(page, "&lt;b&gt;x") || strings.Contains(page, "<b>x") {
		t.Error("the run's page does not show the app named <b>x as text")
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
until [ -e "$here/end" ]; do sleep 0.02; done
`
	os.WriteFile(filepath.Join(dir, "run"), []byte(script), 0o755)
	os.WriteFile(filepath.Join(dir, "two-apps.toml"), nil, 0o644)
	a := newApp(dir)
	h := a.handler()
	ctx, leave := context.WithCancel(context.Background())
	answered := make(chan int)
	go func() { answered <- serveOne(h, preview("two-apps").WithContext(ctx)).Code }()
	waitFor := func(what string, ok func() bool) {
		t.Helper()
		for deadline := time.Now().Add(10 * time.Second); !ok(); time.Sleep(10 * time.Millisecond) {
			if time.Now().After(deadline) {
				t.Fatalf("%s: not within 10 s", what)
			}
		}
	}
	waitFor("the run starts", func() bool { return len(a.running()) == 1 })
	leave()
	<-answered
	os.WriteFile(filepath.Join(dir, "announce"), nil, 0o644)
	waitFor("the run shows as running", func() bool { return a.runRow("scripted-1").State == stateRunning })
	os.WriteFile(filepath.Join(dir, "end"), nil, 0o644)
	waitFor("the run ends", func() bool { return len(a.running()) == 0 })
	if got := a.runRow("scripted-1").State; got != stateUnended {
		t.Errorf("the ended run shows as %q", got)
	}
}

// A run made on the command line is in the list of runs.
func TestARunFromTheCommandLineIsKept(t *testing.T) {
	dir := simulatorCopy(t)
	out, err := exec.Command(filepath.Join(dir, "run"), filepath.Join(dir, "two-apps.toml"), "--fast").CombinedOutput()
	m := regexp.MustCompile(`the record: (\S+)`).FindSubmatch(out)
	if err != nil || m == nil {
		t.Fatalf("run --fast: %v %s", err, out)
	}
	id := filepath.Base(string(m[1]))
	h := newApp(dir).handler()
	page := serveOne(h, httptest.NewRequest("GET", "/runs", nil)).Body.String()
	if !strings.Contains(page, `<a href="/runs/`+id+`">`+id+`</a>`) || !strings.Contains(page, `<span class="badge ok">RECONCILED</span>`) {
		t.Errorf("/runs does not list %s: %s", id, page)
	}
	if w := serveOne(h, httptest.NewRequest("GET", "/runs/"+id, nil)); w.Code != http.StatusOK {
		t.Errorf("/runs/%s: %d", id, w.Code)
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

// actionPaths are the app's paths that change something: every POST of
// its route table, now and to come.
var actionPaths = []string{"/runs", "/scenarios/two-apps", "/runs/two-apps-20261201T031525Z/stop"}

// An explorer given a chain, the container's or not, has no action: a POST
// answers 405 where the path has a page and 404 where it has none, /runs
// is not there, and nothing starts.
func TestAChainStartHasNoAction(t *testing.T) {
	runs := counted(t)
	for _, mine := range []bool{true, false} {
		cfg := testConfig
		if !mine {
			cfg.node = nil
		}
		f := newFake()
		f.logs = deployment()
		e := newTestExplorer(t, f, cfg)
		e.cycle(context.Background())
		h := handler(e)
		for _, path := range actionPaths {
			r := httptest.NewRequest("POST", path, strings.NewReader("scenario=two-apps&way=fast"))
			r.Header.Set("Content-Type", "application/x-www-form-urlencoded")
			if w := serveOne(h, r); w.Code != http.StatusNotFound {
				t.Errorf("node %v: POST %s: %d", mine, path, w.Code)
			}
		}
		for _, path := range []string{"/", "/network", "/orchestrators", "/apps", "/rounds/1"} {
			if w := serveOne(h, httptest.NewRequest("POST", path, nil)); w.Code != http.StatusMethodNotAllowed {
				t.Errorf("node %v: POST %s: %d", mine, path, w.Code)
			}
		}
		for _, path := range []string{"/runs", "/runs.json", "/scenarios/two-apps"} {
			if w := serveOne(h, httptest.NewRequest("GET", path, nil)); w.Code != http.StatusNotFound {
				t.Errorf("node %v: GET %s: %d", mine, path, w.Code)
			}
		}
	}
	if runs.Load() != 0 {
		t.Errorf("an explorer given a chain started %d run(s)", runs.Load())
	}
}

// The app refuses a POST the browser marks as from another site, or sent
// to a Host that is not a loopback address, with 403, and starts nothing;
// one with no such mark, as a program on the machine sends, starts a run.
func TestTheAppRefusesAPostFromAnotherSite(t *testing.T) {
	dir := simulatorCopy(t)
	runs := counted(t)
	h := newApp(dir).handler()
	for what, set := range map[string]func(*http.Request){
		"marked cross-site":       func(r *http.Request) { r.Header.Set("Sec-Fetch-Site", "cross-site") },
		"marked same-site":        func(r *http.Request) { r.Header.Set("Sec-Fetch-Site", "same-site") },
		"from another origin":     func(r *http.Request) { r.Header.Set("Origin", "http://example.com") },
		"to another host":         func(r *http.Request) { r.Host = "example.com:8080" },
		"to a host on the LAN":    func(r *http.Request) { r.Host = "192.168.1.2:8080" },
		"to a name for localhost": func(r *http.Request) { r.Host = "localhost.example.com" },
	} {
		for _, path := range actionPaths {
			r := preview("two-apps")
			r.URL.Path = path
			set(r)
			if w := serveOne(h, r); w.Code != http.StatusForbidden {
				t.Errorf("a POST %s %s: %d", path, what, w.Code)
			}
		}
	}
	if runs.Load() != 0 {
		t.Fatalf("refused POSTs started %d run(s)", runs.Load())
	}
	r := preview("two-apps")
	r.Header.Set("Sec-Fetch-Site", "same-origin")
	if w := serveOne(h, r); w.Code != http.StatusSeeOther || runs.Load() != 1 {
		t.Errorf("a POST from the app's own page: %d, %d run(s)", w.Code, runs.Load())
	}
}

// The app start refuses, with a sentence and exit 1, a chain's flags, a
// --listen that is not loopback, and a folder that holds no simulator.
func TestTheAppStartRefuses(t *testing.T) {
	dir := filepath.Join("..", "..", "..", "simulator")
	addr := nodeAt.Hex()
	for _, c := range []struct {
		args []string
		says string
	}{
		{[]string{"--simulator", dir, "--rpc-url", "http://127.0.0.1:8545"}, "--rpc-url is for an explorer given a chain"},
		{[]string{"--simulator", dir, "--node", addr}, "--node is for an explorer given a chain"},
		{[]string{"--simulator", dir, "--controller-address", addr}, "--controller-address is for an explorer given a chain"},
		{[]string{"--simulator", dir, "--index-dir", t.TempDir()}, "--index-dir is for an explorer given a chain"},
		{[]string{"--simulator", dir, "--listen", "0.0.0.0:0"}, "--listen 0.0.0.0:0 is not a loopback address"},
		{[]string{"--simulator", dir, "--listen", ":0"}, "--listen :0 is not a loopback address"},
		{[]string{"--simulator", dir, "--listen", "192.168.1.2:8080"}, "is not a loopback address"},
		{[]string{"--simulator", t.TempDir()}, "holds no simulator"},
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

// A page's part, a file assets/<page>-<part>.html, fills the place its page
// keeps for it, and a place no part fills renders nothing.
func TestAPartFillsItsPlace(t *testing.T) {
	parts, err := fs.Glob(assets, "assets/*-*.html")
	if err != nil {
		t.Fatal(err)
	}
	for _, part := range parts {
		if name, _, _ := strings.Cut(strings.TrimPrefix(part, "assets/"), "-"); pages[name] == nil && name != "frame" {
			t.Errorf("%s is named for no page, so no page reads it", part)
		}
	}
	// Each page's own file keeps its places: the page read with the frame
	// and none of the parts that fill them.
	bare := func(page string) *template.Template {
		fsys := fstest.MapFS{}
		for _, f := range []string{"assets/frame.html", "assets/" + page + ".html"} {
			raw, err := assets.ReadFile(f)
			if err != nil {
				t.Fatal(err)
			}
			fsys[f] = &fstest.MapFile{Data: raw}
		}
		return readPage(fsys, page)
	}
	page := bare("scenario")
	for _, place := range []string{"deploy", "form"} {
		if page.Lookup(place) == nil {
			t.Errorf("the scenario page keeps no place %q", place)
		}
	}
	for _, place := range []string{"picked", "pick-head", "pick"} {
		if bare("runs").Lookup(place) == nil {
			t.Errorf("the runs page keeps no place %q", place)
		}
	}
	if bare("run").Lookup("stop") == nil {
		t.Error("the run page keeps no place \"stop\"")
	}
	for name := range pages {
		if bare(name).Lookup("running") == nil {
			t.Errorf("the frame of the %s page keeps no place \"running\"", name)
		}
	}
	// With parts beside them, each fills its place, once; without, the
	// place renders nothing.
	read := func(fsys fs.FS, page string, data any) string {
		var b bytes.Buffer
		if err := readPage(fsys, page).ExecuteTemplate(&b, "frame", data); err != nil {
			t.Fatal(err)
		}
		return b.String()
	}
	with := fstest.MapFS{"assets/frame-running.html": {Data: []byte(`{{define "running"}}<p>a frame part</p>{{end}}`)},
		"assets/scenario-deploy.html": {Data: []byte(`{{define "deploy"}}<p>a page part</p>{{end}}`)}}
	without := fstest.MapFS{}
	for _, f := range []string{"assets/frame.html", "assets/scenario.html", "assets/missing.html"} {
		raw, err := assets.ReadFile(f)
		if err != nil {
			t.Fatal(err)
		}
		with[f], without[f] = &fstest.MapFile{Data: raw}, &fstest.MapFile{Data: raw}
	}
	scenario := scenarioPage{frame: frame{App: true, NoNetwork: true}, Scenario: scenarioInfo{scenarioFile: scenarioFile{Key: "two-apps"}}}
	missing := missingPage{frame: frame{App: true, NoNetwork: true}, What: "nothing"}
	if page := read(with, "scenario", scenario); strings.Count(page, "<p>a page part</p>") != 1 || strings.Count(page, "<p>a frame part</p>") != 1 {
		t.Errorf("the scenario page with parts: %s", page)
	}
	if page := read(with, "missing", missing); strings.Count(page, "<p>a frame part</p>") != 1 {
		t.Errorf("another page with a frame part: %s", page)
	}
	if page := read(without, "scenario", scenario) + read(without, "missing", missing); strings.Contains(page, " part</p>") {
		t.Errorf("an empty place renders: %s", page)
	}
}
