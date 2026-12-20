package main

// Native runners: apps that register with the node themselves, through its
// own heartbeat or a runners.toml the operator gives it, rather than through
// the runners file. They are served only when --native-payers is given.
// Which apps there are is read from the node's own discovery, so an app's
// route ID ("r-a_2") and its name ("media/ffmpeg-info") are both the node's.
// --native-price accepts one fixed USD price or per-app. In per-app mode,
// runners set fixed prices in whole micro-USDC. The payer sets its budget.
//
//	POST|GET /apps/<id>/app[/<path>]                   a single-shot app's job
//	POST|GET /run/<id>[/<path>]                        the same, for an app the node
//	                                                   lists there (its Proxy option)
//	POST     /apps/<id>/session                        a persistent app's reservation
//	POST|GET /apps/<id>/session/<sid>/app[/<path>]     that session's requests
//	POST|GET /run/<proxy>[/<path>]                     the same, where the paid
//	                                                   reservation's app_url names it
//	POST     /apps/<id>/session/<sid>/stop             its stop
//
// The node's Proxy option moves an app's URL to /run/: a single-shot app is
// listed there, and a persistent one's reservation answers with a proxy of
// its own there. Such a proxy is served only once a reservation paid here
// named it. A proxy a runner makes later through its callback, and the
// node's trickle channels (/ai/trickle/), are not served.
//
// A job and a reservation are paid: each goes on only when its one ticket is
// signed by a --native-payers payer and names --node as its recipient, and
// is refused here otherwise. Their unpaid request for the node's 402 goes on
// with no body and only the payer header; an answer other than a 402 or the
// node's own refusal is not passed on, so no work is done for free. A 402 to
// a listed payer carries X-Livepeer-Native: 1. A session's requests and its
// stop carry no ticket: the node passes them only to a session it reserved,
// which a paid reservation made.

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"math/big"
	"net/http"
	"net/url"
	"regexp"
	"strings"
	"sync"
	"time"

	"github.com/ethereum/go-ethereum/common"
)

const (
	nativeTimeout  = 10 * time.Minute // a native job, or one request of a session
	nativeRefresh  = 2 * time.Second  // the node's discovery is read at most this often
	nativeMaxApps  = 512              // the node's own limit on apps
	maxNativePayer = 8
)

var (
	routeID = regexp.MustCompile(`^[A-Za-z0-9_-]{1,128}$`)
	// appTitle is a name the job log writes as the worker: path segments of
	// a letter or digit then letters, digits, '.', '_' or '-', separated by
	// single slashes, at most 160 bytes. Any other name is written as its ID.
	appTitle = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9._-]*(/[A-Za-z0-9][A-Za-z0-9._-]*)*$`)
)

type nativeApp struct {
	name, mode string // mode "single-shot" or "persistent"
	run        bool   // a single-shot app the node lists at /run/<id>
}

// natives is the native apps the node lists, read from its discovery.
type natives struct {
	payers map[common.Address]bool
	price  *big.Rat        // nil accepts each app’s own fixed price
	taken  map[string]bool // IDs that are the built-in and listed apps
	disc   string          // the node's discovery URL
	client *http.Client

	mu      sync.Mutex
	read    time.Time
	listed  map[string]nativeApp // listed at the last read
	ids     map[string]bool      // every app ID the node listed at the last read
	known   map[string]nativeApp // listed at any read, for a session's later requests
	ordered []string             // known, oldest first
	proxies map[string]string    // a paid session's proxy ID, to its app's ID
	pending []string             // proxies, oldest first
}

// parsePayers reads --native-payers: 1 to 8 addresses separated by commas.
func parsePayers(s string) (map[common.Address]bool, error) {
	out := map[common.Address]bool{}
	parts := strings.Split(s, ",")
	if len(parts) > maxNativePayer {
		return nil, fmt.Errorf("--native-payers names %d addresses; at most %d", len(parts), maxNativePayer)
	}
	for i, p := range parts {
		if !hexAddr.MatchString(p) {
			return nil, fmt.Errorf("--native-payers entry %d is not 0x and 40 hex digits", i+1)
		}
		a := common.HexToAddress(p)
		if a == (common.Address{}) || out[a] {
			return nil, fmt.Errorf("--native-payers entry %d is the zero address or named twice", i+1)
		}
		out[a] = true
	}
	return out, nil
}

// enableNative serves native apps for payers at price, in USD per job.
func (o *observer) enableNative(payers, price string) error {
	ps, err := parsePayers(payers)
	if err != nil {
		return err
	}
	var p *big.Rat
	if price != "per-app" {
		var ok bool
		p, ok = new(big.Rat).SetString(price)
		if !ok || p.Sign() <= 0 || strings.ContainsAny(price, "/eE") {
			return fmt.Errorf("--native-price %q must be a positive decimal in USD or per-app", price)
		}
	}
	taken := map[string]bool{}
	for id := range o.apps {
		taken[id] = true
	}
	o.native = &natives{payers: ps, price: p, taken: taken, disc: o.upstream.String() + "/discovery",
		client: &http.Client{Timeout: 5 * time.Second}, listed: map[string]nativeApp{}, known: map[string]nativeApp{},
		proxies: map[string]string{}}
	return nil
}

// lookup is the native app with this ID: one the node lists now, or for a
// session's later requests (listed false) one it has listed since start.
func (n *natives) lookup(id string, listed bool) (nativeApp, bool) {
	n.mu.Lock()
	defer n.mu.Unlock()
	if time.Since(n.read) >= nativeRefresh {
		n.read = time.Now()
		if apps, ids, err := n.fetch(); err == nil {
			n.listed, n.ids = apps, ids
			for id, a := range apps {
				if _, ok := n.known[id]; !ok {
					log.Printf("lp2-observe: native app %s (%s, %s) is served", id, a.name, a.mode)
					n.ordered = append(n.ordered, id)
				}
				n.known[id] = a
			}
			for len(n.ordered) > 4*nativeMaxApps {
				delete(n.known, n.ordered[0])
				n.ordered = n.ordered[1:]
			}
		} else {
			log.Printf("lp2-observe: the node's discovery could not be read: %v", err)
		}
	}
	if listed {
		a, ok := n.listed[id]
		return a, ok
	}
	a, ok := n.known[id]
	return a, ok
}

// discoveryEntry is the part of the node's discovery read here.
type discoveryEntry struct {
	Runners []struct {
		URL       string `json:"url"`
		App       string `json:"app"`
		Mode      string `json:"mode"`
		PriceInfo struct {
			PriceUSD json.Number `json:"price_usd"`
			Unit     string      `json:"unit"`
		} `json:"price_info"`
	} `json:"runners"`
}

func (n *natives) servesPrice(usd string) bool {
	if len(usd) > 48 || strings.ContainsAny(usd, "/eE") {
		return false
	}
	price, ok := new(big.Rat).SetString(usd)
	if !ok {
		return false
	}
	if n.price != nil {
		return price.Cmp(n.price) == 0
	}
	micros := price.Mul(price, big.NewRat(1_000_000, 1))
	return micros.IsInt() && micros.Num().IsInt64() && micros.Num().Int64() >= 2
}

// fetch reads the native apps from the node's discovery: each runner whose
// URL is /apps/<id>/app or /run/<id> (single-shot) or /apps/<id>/session
// (persistent), whose ID is not a built-in or listed app's, at the fixed
// price. ids are the IDs of every app listed, served or not.
func (n *natives) fetch() (map[string]nativeApp, map[string]bool, error) {
	resp, err := n.client.Get(n.disc)
	if err != nil {
		return nil, nil, errors.New("no answer")
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return nil, nil, fmt.Errorf("HTTP %d", resp.StatusCode)
	}
	var entries []discoveryEntry
	dec := json.NewDecoder(io.LimitReader(resp.Body, 4<<20))
	dec.UseNumber()
	if err := dec.Decode(&entries); err != nil {
		return nil, nil, errors.New("not the discovery's JSON")
	}
	apps, ids := map[string]nativeApp{}, map[string]bool{}
	for _, e := range entries {
		for _, r := range e.Runners {
			u, err := url.Parse(r.URL)
			if err != nil {
				continue
			}
			var id, want string
			run := false
			if rest, ok := strings.CutPrefix(u.EscapedPath(), "/apps/"); ok {
				var tail string
				id, tail, _ = strings.Cut(rest, "/")
				want = map[string]string{"app": "single-shot", "session": "persistent"}[tail]
			} else if rest, ok := strings.CutPrefix(u.EscapedPath(), "/run/"); ok && !strings.Contains(rest, "/") {
				// A single-shot app with the node's Proxy option is listed
				// at its generated proxy URL, which is its ID.
				id, want, run = rest, "single-shot", true
			}
			if routeID.MatchString(id) && len(ids) < 4*nativeMaxApps {
				ids[id] = true
			}
			if want == "" || r.Mode != want || !routeID.MatchString(id) || n.taken[id] || r.App == "" {
				continue
			}
			if r.PriceInfo.Unit != "fixed" || !n.servesPrice(r.PriceInfo.PriceUSD.String()) {
				continue
			}
			if len(apps) < nativeMaxApps {
				apps[id] = nativeApp{name: r.App, mode: want, run: run}
			}
		}
	}
	return apps, ids, nil
}

// learnProxy keeps the proxy a paid reservation of app id answers with:
// its app_url, when the node's Proxy option made it /run/<proxy>. The
// answer is kept whole for the caller.
func (n *natives) learnProxy(id string, resp *http.Response) {
	body, err := io.ReadAll(io.LimitReader(resp.Body, 64<<10))
	resp.Body = struct {
		io.Reader
		io.Closer
	}{io.MultiReader(bytes.NewReader(body), resp.Body), resp.Body}
	var answer struct {
		AppURL string `json:"app_url"`
	}
	if err != nil || json.Unmarshal(body, &answer) != nil {
		return
	}
	u, err := url.Parse(answer.AppURL)
	if err != nil {
		return
	}
	pid, ok := strings.CutPrefix(u.EscapedPath(), "/run/")
	if !ok || !routeID.MatchString(pid) || n.taken[pid] {
		return
	}
	n.mu.Lock()
	defer n.mu.Unlock()
	if _, ok := n.proxies[pid]; !ok {
		n.pending = append(n.pending, pid)
	}
	n.proxies[pid] = id
	for len(n.pending) > 4*nativeMaxApps {
		delete(n.proxies, n.pending[0])
		n.pending = n.pending[1:]
	}
}

// proxy is the app whose paid session made proxy pid, when it is not also
// an app's ID the node lists now.
func (n *natives) proxy(pid string) (string, bool) {
	n.mu.Lock()
	defer n.mu.Unlock()
	id, ok := n.proxies[pid]
	return id, ok && !n.ids[pid]
}

// nativeRoute is what a request to a native app is: its ID and app, and
// part "job", "reserve", "session" or "stop"; ok false when it is not one.
func (o *observer) nativeRoute(r *http.Request) (id string, a nativeApp, part string, ok bool) {
	if o.native == nil {
		return "", a, "", false
	}
	p := r.URL.EscapedPath()
	if len(p) > maxPath || len(r.URL.RawQuery) > maxQuery {
		return "", a, "", false
	}
	get, post := r.Method == http.MethodGet, r.Method == http.MethodPost
	if rest, found := strings.CutPrefix(p, "/run/"); found {
		return o.runRoute(rest, get || post)
	}
	rest, found := strings.CutPrefix(p, "/apps/")
	if !found {
		return "", a, "", false
	}
	id, rest, _ = strings.Cut(rest, "/")
	if !routeID.MatchString(id) || o.native.taken[id] {
		return "", a, "", false
	}
	var mode string
	switch {
	case rest == "app" || strings.HasPrefix(rest, "app/"):
		part, mode, ok = "job", "single-shot", (get || post) && safeSubpath(strings.TrimPrefix(rest, "app"))
	case rest == "session":
		part, mode, ok = "reserve", "persistent", post && r.URL.RawQuery == "" && !r.URL.ForceQuery
	default:
		sid, tail, _ := strings.Cut(strings.TrimPrefix(rest, "session/"), "/")
		if !strings.HasPrefix(rest, "session/") || !routeID.MatchString(sid) {
			return "", a, "", false
		}
		switch {
		case tail == "stop":
			part, mode, ok = "stop", "persistent", post && r.URL.RawQuery == ""
		case tail == "app" || strings.HasPrefix(tail, "app/"):
			part, mode, ok = "session", "persistent", (get || post) && safeSubpath(strings.TrimPrefix(tail, "app"))
		}
	}
	if !ok {
		return "", a, "", false
	}
	// A job or a reservation is for an app the node lists now; a session's
	// later requests may outlive its listing.
	a, found = o.native.lookup(id, part == "job" || part == "reserve")
	if !found || a.mode != mode {
		return "", a, "", false
	}
	return id, a, part, true
}

// runRoute is a request to /run/<rest>: a job for a single-shot app the
// node lists there, or a request of a session whose paid reservation named
// that proxy.
func (o *observer) runRoute(rest string, method bool) (string, nativeApp, string, bool) {
	pid, sub, slash := strings.Cut(rest, "/")
	if slash {
		sub = "/" + sub
	}
	if !method || !routeID.MatchString(pid) || o.native.taken[pid] || !safeSubpath(sub) {
		return "", nativeApp{}, "", false
	}
	if a, ok := o.native.lookup(pid, true); ok {
		return pid, a, "job", a.mode == "single-shot" && a.run
	}
	id, ok := o.native.proxy(pid)
	if !ok {
		return "", nativeApp{}, "", false
	}
	a, ok := o.native.lookup(id, false)
	return id, a, "session", ok && a.mode == "persistent"
}

// safeSubpath is "", "/" or "/<segment>[/<segment>…][/]" of unreserved
// characters, with no "." or ".." segment.
func safeSubpath(s string) bool {
	if s == "" || s == "/" {
		return true
	}
	s, ok := strings.CutPrefix(s, "/")
	if !ok {
		return false
	}
	for _, seg := range strings.Split(strings.TrimSuffix(s, "/"), "/") {
		if seg == "" || seg == "." || seg == ".." || strings.ContainsFunc(seg, func(r rune) bool {
			return !(r >= 'a' && r <= 'z' || r >= 'A' && r <= 'Z' || r >= '0' && r <= '9' || strings.ContainsRune("-._~", r))
		}) {
			return false
		}
	}
	return true
}

// title is what the job log writes as a native app's worker: its name, or
// its ID when the name is not one that may be written.
func title(id string, a nativeApp) string {
	if len(a.name) <= 160 && appTitle.MatchString(a.name) {
		return a.name
	}
	return id
}
