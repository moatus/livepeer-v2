package main

import (
	"context"
	"net"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"testing"
	"time"
)

// discoveryBody is a node's /discovery in the pinned node's format: light
// built in and listed, word-count listed, summarize full. Its URLs and
// metadata stand for what the explorer must not repeat.
const discoveryBody = `[{"address":"http://10.0.0.9:8935/private","runners":[
 {"observed_at":"2026-12-18T00:00:00Z","url":"http://10.0.0.9:8935/private/apps/a1/app","app":"light","metadata":"secret-meta","mode":"single-shot","capacity":4,"capacity_used":1,"capacity_available":3},
 {"observed_at":"2026-12-18T00:00:00Z","url":"http://10.0.0.9:8935/private/apps/a2/app","app":"word-count","mode":"single-shot","capacity":2,"capacity_used":0,"capacity_available":2},
 {"observed_at":"2026-12-18T00:00:00Z","url":"http://10.0.0.9:8935/private/apps/a3/app","app":"summarize","mode":"single-shot","capacity":1,"capacity_used":1,"capacity_available":0}]}]`

var previewRunners = []configuredRunner{{"word-count", 2}, {"summarize", 1}, {"translate", 3}}

// fakeDiscovery serves h on loopback and returns its port.
func fakeDiscovery(t *testing.T, h http.HandlerFunc) int {
	t.Helper()
	srv := httptest.NewServer(h)
	t.Cleanup(srv.Close)
	u, _ := url.Parse(srv.URL)
	port, _ := strconv.Atoi(u.Port())
	return port
}

func serveDiscovery(body string) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/discovery" {
			http.NotFound(w, r)
			return
		}
		w.Write([]byte(body))
	}
}

func runnerConfig(port int) config {
	cfg := operatorConfig()
	cfg.runnerPort, cfg.runners = port, previewRunners
	return cfg
}

func appsByName(st *RunnerStatus) map[string]RunnerApp {
	m := map[string]RunnerApp{}
	for _, a := range st.Apps {
		m[a.App] = a
	}
	return m
}

func TestRunnersCompareDiscoveryWithTheFile(t *testing.T) {
	e := newTestExplorer(t, readyFake(), runnerConfig(fakeDiscovery(t, serveDiscovery(discoveryBody))))
	e.cycle(context.Background())
	before := *e.operatorStatus(e.served())
	if before.Runners.Read != runnersPending || len(before.Runners.Apps) != 3 || before.Runners.Apps[0].State != runnerUnknown {
		t.Fatalf("before a read: %+v", before.Runners)
	}
	e.runners.read(context.Background())
	st := e.operatorStatus(e.served())
	if st.State != opReady || st.Next != before.Next {
		t.Errorf("runners changed the setup status: %s %q", st.State, st.Next)
	}
	r := st.Runners
	if r.Read != runnersOK || r.Failure != "" || r.At == nil {
		t.Fatalf("read: %+v", r)
	}
	var order []string
	for _, a := range r.Apps {
		order = append(order, a.App+":"+a.State)
	}
	if got := strings.Join(order, " "); got != "light:listed word-count:listed summarize:full translate:not_advertised" {
		t.Errorf("apps: %s", got)
	}
	apps := appsByName(r)
	if l := apps["light"]; l.Configured || l.ConfiguredCapacity != nil || *l.Capacity != 4 || *l.Free != 3 {
		t.Errorf("light: %+v", l)
	}
	if w := apps["word-count"]; !w.Configured || *w.ConfiguredCapacity != 2 || *w.Capacity != 2 || *w.Free != 2 {
		t.Errorf("word-count: %+v", w)
	}
	if s := apps["summarize"]; *s.Free != 0 || *s.Capacity != 1 {
		t.Errorf("summarize: %+v", s)
	}
	if x := apps["translate"]; x.Capacity != nil || x.Free != nil || *x.ConfiguredCapacity != 3 {
		t.Errorf("translate: %+v", x)
	}
	// The status keeps no URL, address or metadata of the answer.
	h := handler(e)
	body := get(t, h, "/status.json")
	for _, leak := range []string{"10.0.0.9", "private", "secret-meta", "observed_at"} {
		if strings.Contains(body, leak) {
			t.Errorf("/status.json repeats %q", leak)
		}
	}
	m := getJSON(t, h, "/status.json")
	if rs, _ := m["runners"].(map[string]any); rs["read"] != runnersOK || len(rs["apps"].([]any)) != 4 {
		t.Errorf("/status.json runners: %v", m["runners"])
	}
}

func TestNativeAppNameInDiscoveryAndTicket(t *testing.T) {
	const app = "studio/chat/Qwen2.5-0.5B"
	body := strings.ReplaceAll(discoveryBody, "word-count", app)
	w := newRunnerWatch(fakeDiscovery(t, serveDiscovery(body)), nil)
	w.read(context.Background())
	if a := appsByName(w.status())[app]; a.State != runnerListed || *a.Free != 2 || a.Configured {
		t.Errorf("native runner: %+v", a)
	}
	_, e, _ := withActivity(t, jobLine("native", map[string]any{"kind": "runner", "worker": app}))
	if got := activityOf(t, e, "id=native").Selected.Worker; got != app {
		t.Errorf("worker %q, want %q", got, app)
	}
	for _, bad := range []any{nil, 7, "", "/chat", "a//b", "a/../b", "a/./b", "a/", "a?key=value",
		"https://node.invalid/x", "app\n", strings.Repeat("a", 161)} {
		if appName(bad) != "" {
			t.Errorf("accepted %q as an app name", bad)
		}
	}
}

func TestRunnersReadFailuresAreToldPlainly(t *testing.T) {
	closed, _ := net.Listen("tcp", "127.0.0.1:0")
	closedPort := closed.Addr().(*net.TCPAddr).Port
	closed.Close()
	cases := map[string]struct {
		port int
		want string
	}{
		"down": {closedPort, "the node did not answer"},
		"503": {fakeDiscovery(t, func(w http.ResponseWriter, r *http.Request) {
			http.Error(w, "secret-body", http.StatusServiceUnavailable)
		}), "the node answered HTTP 503"},
		"redirect": {fakeDiscovery(t, func(w http.ResponseWriter, r *http.Request) {
			http.Redirect(w, r, "http://example.com/discovery", http.StatusFound)
		}), "the node answered HTTP 302"},
		"not json": {fakeDiscovery(t, serveDiscovery("secret-body")), "the answer was not a discovery list"},
		"too big":  {fakeDiscovery(t, serveDiscovery(`[{"runners":[]}]`+strings.Repeat(" ", discoveryMax))), "the answer was not a discovery list"},
	}
	for name, c := range cases {
		w := newRunnerWatch(c.port, previewRunners)
		w.read(context.Background())
		st := w.status()
		if st.Read != runnersFailed || st.Failure != c.want || st.At == nil {
			t.Errorf("%s: %+v", name, st)
		}
		if len(st.Apps) != 3 || st.Apps[0].State != runnerUnknown || st.Apps[0].Capacity != nil {
			t.Errorf("%s: apps %+v", name, st.Apps)
		}
	}
}

// A node that never answers holds up neither the read's caller for long
// nor any page.
func TestRunnersSlowNodeDelaysNothing(t *testing.T) {
	release := make(chan struct{})
	port := fakeDiscovery(t, func(w http.ResponseWriter, r *http.Request) {
		select {
		case <-release:
		case <-r.Context().Done():
		}
	})
	defer close(release)
	e := newTestExplorer(t, readyFake(), runnerConfig(port))
	e.cycle(context.Background())
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	go e.runners.loop(ctx, time.Hour)
	start := time.Now()
	if m := getJSON(t, handler(e), "/status.json"); m["state"] != opReady {
		t.Errorf("status while discovery hangs: %v", m["state"])
	}
	if time.Since(start) > time.Second {
		t.Errorf("a page waited %s on discovery", time.Since(start))
	}
	w := newRunnerWatch(port, nil)
	start = time.Now()
	w.read(context.Background())
	if took := time.Since(start); took > runnerTimeout+time.Second || w.status().Failure != "the node did not answer in time" {
		t.Errorf("a hanging read took %s: %+v", took, w.status())
	}
}

func TestReadRunnersFile(t *testing.T) {
	dir := t.TempDir()
	write := func(s string) string {
		p := filepath.Join(dir, "runners.json")
		os.WriteFile(p, []byte(s), 0o600)
		return p
	}
	got, err := readRunnersFile(write(`{"runners":[{"app":"word-count","port":19120,"capacity":1,"payers":["0x00000000000000000000000000000000000000a1"]}]}`))
	if err != nil || len(got) != 1 || got[0] != (configuredRunner{"word-count", 1}) {
		t.Errorf("sample: %v %v", got, err)
	}
	if got, err := readRunnersFile(write(`{"runners":[]}`)); err != nil || len(got) != 0 {
		t.Errorf("empty: %v %v", got, err)
	}
	for _, bad := range []string{`{}`, `[]`, `{"runners":[{"app":"Bad","capacity":1}]}`,
		`{"runners":[{"app":"a","capacity":0}]}`, `{"runners":[{"app":"a","capacity":1},{"app":"a","capacity":2}]}`} {
		if _, err := readRunnersFile(write(bad)); err == nil {
			t.Errorf("%s was taken", bad)
		}
	}
}

func TestActivityHasRunners(t *testing.T) {
	cfg := operatorConfig()
	cfg.activity = filepath.Join(t.TempDir(), "activity.jsonl")
	appendTo(t, cfg.activity, strings.Join(scopeLines(), ""))
	e := newTestExplorer(t, readyFake(), cfg)
	e.cycle(context.Background())
	h := handler(e)
	if m := getJSON(t, h, "/activity.json"); m["has_runners"] != false {
		t.Errorf("without runner jobs: %v", m["has_runners"])
	}
	appendTo(t, cfg.activity, runnerJobLine())
	// Filtered to another kind, the filter still knows runner jobs exist.
	if m := getJSON(t, h, "/activity.json?kind=relay"); m["has_runners"] != true {
		t.Errorf("with a runner job: %v", m["has_runners"])
	}
}

// runnerJobLine is a word-count job on a ticket of its own, which the
// preview settles at block 171.
func runnerJobLine() string {
	return jobLine("runner-job", map[string]any{"source": "node", "via": "Orchestrator", "kind": "runner", "worker": "word-count",
		"input": "", "output": "", "ticket": ticketOf(171)})
}
