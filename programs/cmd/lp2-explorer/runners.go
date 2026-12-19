package main

// The node's runners, in operator mode with --runner-port PORT: which
// apps the node's own discovery advertises, with their capacity and free
// slots, beside the extra apps --runners FILE configures. It is read from
// GET http://127.0.0.1:PORT/discovery by a loop of its own, never by a
// page, so a node that does not answer delays nothing else. It only says
// what the node advertises on loopback, not that anyone outside reaches
// it, and it never changes the setup status (operator.go).

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"os"
	"strconv"
	"sync"
	"time"
)

// RunnerStatus is the node's runners as its discovery last listed them.
type RunnerStatus struct {
	Read    string      `json:"read"`              // ok, failed or pending
	Failure string      `json:"failure,omitempty"` // why the last read failed, in a fixed phrase
	At      *time.Time  `json:"read_at"`           // the last read, ok or failed; nil while pending
	Apps    []RunnerApp `json:"apps"`
}

// RunnerApp is one app: advertised by the node, configured, or both.
type RunnerApp struct {
	App                string `json:"app"`
	State              string `json:"state"`               // listed, full, not_advertised or unknown
	Configured         bool   `json:"configured"`          // named in --runners
	ConfiguredCapacity *int   `json:"configured_capacity"` // its capacity there; nil when not configured
	Capacity           *int   `json:"capacity"`            // advertised; nil unless listed or full
	Free               *int   `json:"free"`                // advertised free slots; nil unless listed or full
}

// The reads, and the states of an app.
const (
	runnersOK      = "ok"
	runnersFailed  = "failed"
	runnersPending = "pending"

	runnerListed        = "listed"
	runnerFull          = "full"
	runnerNotAdvertised = "not_advertised"
	runnerUnknown       = "unknown"
)

const (
	runnerTimeout = 3 * time.Second
	discoveryMax  = 1 << 20 // the node's own limit on a discovery answer
)

// configuredRunner is an app --runners names, with its capacity.
type configuredRunner struct {
	App      string
	Capacity int
}

// readRunnersFile reads the operator's runners file for its apps and
// capacities; every other field (ports, payers) is left unread.
func readRunnersFile(path string) ([]configuredRunner, error) {
	raw, err := os.ReadFile(path)
	if err != nil {
		return nil, err
	}
	var doc struct {
		Runners *[]struct {
			App      string `json:"app"`
			Capacity int    `json:"capacity"`
		} `json:"runners"`
	}
	if err := json.Unmarshal(raw, &doc); err != nil || doc.Runners == nil {
		return nil, errors.New(`not a runners file: {"runners":[{"app":…,"capacity":…},…]}`)
	}
	out, seen := []configuredRunner{}, map[string]bool{}
	for i, r := range *doc.Runners {
		switch {
		case !kindForm.MatchString(r.App):
			return nil, fmt.Errorf("runner %d has no usable app name", i+1)
		case seen[r.App]:
			return nil, fmt.Errorf("app %q is named twice", r.App)
		case r.Capacity < 1:
			return nil, fmt.Errorf("app %q has no capacity", r.App)
		}
		seen[r.App] = true
		out = append(out, configuredRunner{App: r.App, Capacity: r.Capacity})
	}
	return out, nil
}

// runnerWatch reads the node's discovery and keeps the last status.
type runnerWatch struct {
	url        string
	configured []configuredRunner
	client     *http.Client
	now        func() time.Time

	mu   sync.Mutex
	last RunnerStatus
}

func newRunnerWatch(port int, configured []configuredRunner) *runnerWatch {
	w := &runnerWatch{url: "http://127.0.0.1:" + strconv.Itoa(port) + "/discovery", configured: configured, now: time.Now,
		client: &http.Client{Timeout: runnerTimeout,
			Transport:     &http.Transport{Proxy: nil, DisableKeepAlives: true},
			CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}}
	w.last = w.compare(runnersPending, "", nil, nil)
	return w
}

// loop reads the node's discovery every period until ctx ends.
func (w *runnerWatch) loop(ctx context.Context, every time.Duration) {
	for {
		w.read(ctx)
		select {
		case <-ctx.Done():
			return
		case <-time.After(every):
		}
	}
}

// read reads the node's discovery once and publishes the result.
func (w *runnerWatch) read(ctx context.Context) {
	at := w.now().UTC()
	advertised, failure := w.discovery(ctx)
	read := runnersOK
	if failure != "" {
		read = runnersFailed
	}
	st := w.compare(read, failure, &at, advertised)
	w.mu.Lock()
	w.last = st
	w.mu.Unlock()
}

func (w *runnerWatch) status() *RunnerStatus {
	w.mu.Lock()
	defer w.mu.Unlock()
	st := w.last
	return &st
}

// advertisedApp is one app of the node's discovery, its runners summed.
type advertisedApp struct {
	app            string
	capacity, free int
}

// discovery is the node's advertised apps, in its order, or why they
// could not be read, in a fixed phrase: nothing of the answer is kept.
func (w *runnerWatch) discovery(ctx context.Context) ([]advertisedApp, string) {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, w.url, nil)
	if err != nil {
		return nil, "the node did not answer"
	}
	resp, err := w.client.Do(req)
	if err != nil {
		var ne net.Error
		if errors.As(err, &ne) && ne.Timeout() {
			return nil, "the node did not answer in time"
		}
		return nil, "the node did not answer"
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return nil, fmt.Sprintf("the node answered HTTP %d", resp.StatusCode)
	}
	raw, err := io.ReadAll(io.LimitReader(resp.Body, discoveryMax+1))
	if err != nil {
		return nil, "the node did not answer"
	}
	var entries []struct {
		Runners []struct {
			App       string `json:"app"`
			Capacity  int    `json:"capacity"`
			Available int    `json:"capacity_available"`
		} `json:"runners"`
	}
	if len(raw) > discoveryMax || json.Unmarshal(raw, &entries) != nil {
		return nil, "the answer was not a discovery list"
	}
	var out []advertisedApp
	at := map[string]int{}
	for _, e := range entries {
		for _, r := range e.Runners {
			if !kindForm.MatchString(r.App) || r.Capacity < 0 || r.Available < 0 {
				continue
			}
			i, ok := at[r.App]
			if !ok {
				i = len(out)
				at[r.App] = i
				out = append(out, advertisedApp{app: r.App})
			}
			out[i].capacity += r.Capacity
			out[i].free += r.Available
		}
	}
	return out, ""
}

// compare lays the advertised apps beside the configured ones: the
// advertised in discovery's order, then the configured it does not list.
func (w *runnerWatch) compare(read, failure string, at *time.Time, advertised []advertisedApp) RunnerStatus {
	st := RunnerStatus{Read: read, Failure: failure, At: at, Apps: []RunnerApp{}}
	configured := map[string]int{}
	for _, c := range w.configured {
		configured[c.App] = c.Capacity
	}
	listed := map[string]bool{}
	if read == runnersOK {
		for _, a := range advertised {
			r := RunnerApp{App: a.app, State: runnerListed, Capacity: intp(a.capacity), Free: intp(a.free)}
			if a.free == 0 {
				r.State = runnerFull
			}
			if c, ok := configured[a.app]; ok {
				r.Configured, r.ConfiguredCapacity = true, intp(c)
			}
			listed[a.app] = true
			st.Apps = append(st.Apps, r)
		}
	}
	for _, c := range w.configured {
		if listed[c.App] {
			continue
		}
		state := runnerNotAdvertised
		if read != runnersOK {
			state = runnerUnknown
		}
		st.Apps = append(st.Apps, RunnerApp{App: c.App, State: state, Configured: true, ConfiguredCapacity: intp(c.Capacity)})
	}
	return st
}

func intp(n int) *int { return &n }
