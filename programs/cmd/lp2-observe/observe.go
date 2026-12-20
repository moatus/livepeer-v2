package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"net"
	"net/http"
	"net/http/httputil"
	"net/url"
	"os"
	"strings"
	"sync"
	"time"

	"github.com/ethereum/go-ethereum/common"

	"lp2core/programs/internal/ticket"
)

// line is one line of the activity file (lp2-explorer's activityLine).
type line struct {
	ID      string `json:"id"`
	At      string `json:"at"`
	Kind    string `json:"kind"`
	Node    string `json:"node"`
	Payer   string `json:"payer"`
	Ticket  string `json:"ticket"`
	Latency int64  `json:"latency_ms"`
	Status  int    `json:"status"`
	Source  string `json:"source"`
	Via     string `json:"via"`
	Worker  string `json:"worker"`
	AppID   string `json:"app_id,omitempty"` // a native app's route ID
}

// sink is where lines go.
type sink interface{ add(line) error }

type observer struct {
	upstream *url.URL
	node     common.Address
	lines    sink
	apps     map[string]app // fixed for the process's lifetime
	native   *natives       // nil unless native apps are served
	proxy    *httputil.ReverseProxy
	slots    chan struct{}

	mu   sync.Mutex
	seen map[common.Hash]bool // tickets written, so none is written twice
	kept []common.Hash        // the same, oldest first, to forget the oldest
}

// seenKeep is how many written tickets are remembered. The node refuses a
// ticket it has taken, and the explorer credits a ticket to its first line
// only; this keeps a second line from being written at all.
const seenKeep = 4096

// call is one request passed on, as the proxy's hooks see it.
type call struct {
	status    int    // the node's answer, 0 until it came
	refused   bool   // the node refused the payment before taking it
	negotiate string // a listed app's unpaid request for its 402, by app
	mark      bool   // a native app's 402 to a listed payer is marked
	reserve   string // a native app whose paid reservation this is
}

// errUnpaidAnswer ends an unpaid request whose answer is not a payment
// request or the node's own refusal: the app is not priced, and its answer
// is not passed on.
var errUnpaidAnswer = errors.New("the app answered without payment")

type callKey struct{}

func newObserver(upstream *url.URL, node common.Address, lines sink, extra []runner) *observer {
	o := &observer{upstream: upstream, node: node, lines: lines, slots: make(chan struct{}, maxInFlight),
		seen: map[common.Hash]bool{}, apps: map[string]app{}}
	for id, a := range builtin {
		o.apps[id] = a
	}
	for _, r := range extra {
		a := app{kind: "runner", worker: r.app, payers: map[common.Address]bool{}}
		for _, p := range r.payers {
			a.payers[p] = true
		}
		o.apps[r.app] = a
	}
	transport := &http.Transport{
		DialContext:           (&net.Dialer{Timeout: dialTimeout}).DialContext,
		ResponseHeaderTimeout: nativeTimeout,
		// The node can keep a connection open after a reservation's
		// read deadline cancels its context. Give each request its own
		// loopback connection so later quotes can still read the chain.
		DisableKeepAlives: true,
	}
	o.proxy = &httputil.ReverseProxy{
		Transport:     transport,
		FlushInterval: -1,
		ErrorLog:      log.New(discard{}, "", 0),
		Rewrite: func(pr *httputil.ProxyRequest) {
			// The path and query as they came, at the node.
			pr.Out.URL.Scheme, pr.Out.URL.Host, pr.Out.Host = upstream.Scheme, upstream.Host, ""
		},
		ModifyResponse: func(resp *http.Response) error {
			c, _ := resp.Request.Context().Value(callKey{}).(*call)
			if c == nil {
				return nil
			}
			if c.negotiate != "" {
				if _, own := ownError(resp); resp.StatusCode != http.StatusPaymentRequired && !own {
					log.Printf("lp2-observe: app %s answered an unpaid request with HTTP %d; it must be priced", c.negotiate, resp.StatusCode)
					resp.Body.Close()
					return errUnpaidAnswer
				}
			}
			c.status = resp.StatusCode
			c.refused = refusedPayment(resp)
			if c.reserve != "" && resp.StatusCode == http.StatusOK {
				o.native.learnProxy(c.reserve, resp)
			}
			if c.mark && resp.StatusCode == http.StatusPaymentRequired {
				resp.Header.Set("X-Livepeer-Native", "1")
			}
			resp.Body = &capped{ReadCloser: resp.Body, left: maxAnswer}
			return nil
		},
		ErrorHandler: func(w http.ResponseWriter, r *http.Request, err error) {
			var tooLarge *http.MaxBytesError
			if errors.As(err, &tooLarge) {
				fail(w, http.StatusRequestEntityTooLarge, "request body too large")
				return
			}
			if errors.Is(err, errUnpaidAnswer) {
				fail(w, http.StatusBadGateway, "the app is not priced")
				return
			}
			fail(w, http.StatusBadGateway, "node unavailable")
		},
	}
	return o
}

// keepBuiltin keeps the built-in apps the node is given, named and
// separated by commas; "" keeps none. A built-in app the node is not given
// has no route of its own here: a native app the node lists with its ID is
// served as any native app, to the native payers only.
func (o *observer) keepBuiltin(list string) error {
	keep := map[string]bool{}
	if list != "" {
		for _, id := range strings.Split(list, ",") {
			if _, ok := builtin[id]; !ok || keep[id] {
				return fmt.Errorf("--builtin %q is not light, media or both, separated by a comma", list)
			}
			keep[id] = true
		}
	}
	for id := range builtin {
		if !keep[id] {
			delete(o.apps, id)
		}
	}
	return nil
}

func fail(w http.ResponseWriter, status int, message string) {
	b, _ := json.Marshal(map[string]string{"error": message})
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	w.Write(b)
}

// route is the app a request is a job for, "" for discovery, or ok false
// when the request is not one passed on.
func (o *observer) route(r *http.Request) (appID string, ok bool) {
	p := r.URL.EscapedPath()
	if len(p) > maxPath || len(r.URL.RawQuery) > maxQuery {
		return "", false
	}
	if p == "/discovery" {
		return "", r.Method == http.MethodGet || r.Method == http.MethodHead
	}
	if r.Method != http.MethodPost {
		return "", false
	}
	rest, found := strings.CutPrefix(p, "/apps/")
	if !found {
		return "", false
	}
	appID, rest, _ = strings.Cut(rest, "/")
	a, known := o.apps[appID]
	if !known {
		return "", false
	}
	if rest == "app" || rest == "app/" {
		// A listed app takes its root alone, with no query.
		return appID, a.payers == nil || (r.URL.RawQuery == "" && !r.URL.ForceQuery)
	}
	if a.payers != nil {
		return "", false
	}
	sub, found := strings.CutPrefix(rest, "app/")
	if !found {
		return "", false
	}
	sub = strings.TrimSuffix(sub, "/")
	for _, seg := range strings.Split(sub, "/") {
		if seg == "" || seg == "." || seg == ".." || strings.ContainsFunc(seg, func(r rune) bool {
			return !(r >= 'a' && r <= 'z' || r >= 'A' && r <= 'Z' || r >= '0' && r <= '9' || strings.ContainsRune("-._~", r))
		}) {
			return "", false
		}
	}
	return appID, true
}

func (o *observer) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	appID, ok := o.route(r)
	var nid, part string
	var na nativeApp
	if !ok {
		if nid, na, part, ok = o.nativeRoute(r); !ok {
			fail(w, http.StatusNotFound, "route not found")
			return
		}
	}
	select {
	case o.slots <- struct{}{}:
		defer func() { <-o.slots }()
	default:
		fail(w, http.StatusServiceUnavailable, "server busy")
		return
	}
	if r.ContentLength > maxBody {
		fail(w, http.StatusRequestEntityTooLarge, "request body too large")
		return
	}
	r.Body = http.MaxBytesReader(w, r.Body, maxBody)
	timeout := jobTimeout
	if nid != "" {
		timeout = nativeTimeout
	}
	ctx, cancel := context.WithTimeout(r.Context(), timeout)
	defer cancel()
	start := time.Now()
	c := &call{}
	if nid != "" {
		if part == "session" || part == "stop" {
			// The node passes these only to a session a paid reservation made.
			o.proxy.ServeHTTP(w, r.WithContext(context.WithValue(ctx, callKey{}, c)))
			return
		}
		paid := o.paid(nid, r)
		if r.Header.Get("Livepeer-Payment") == "" || r.Header.Get("Livepeer-Segment") == "" {
			c.negotiate = nid
			c.mark = hexAddr.MatchString(r.Header.Get("Livepeer-Payer-Address")) &&
				o.native.payers[common.HexToAddress(r.Header.Get("Livepeer-Payer-Address"))]
			r = negotiation(r)
		} else if paid == nil || !o.native.payers[paid.Payer] {
			fail(w, http.StatusForbidden, "payment not accepted for this app")
			return
		} else {
			if part == "reserve" {
				c.reserve = nid
			}
			defer func() { o.record("runner", title(nid, na), nid, paid, c, start) }()
		}
		o.proxy.ServeHTTP(w, r.WithContext(context.WithValue(ctx, callKey{}, c)))
		return
	}
	paid := o.paid(appID, r)
	if a := o.apps[appID]; a.payers != nil {
		if r.Header.Get("Livepeer-Payment") == "" || r.Header.Get("Livepeer-Segment") == "" {
			// The unpaid request a payer sends for the node's 402: passed
			// on with no body and none of the caller's other headers, so
			// the app sees nothing of it.
			c.negotiate = appID
			r = negotiation(r)
		} else if paid == nil || !a.payers[paid.Payer] {
			fail(w, http.StatusForbidden, "payment not accepted for this app")
			return
		}
	}
	if paid != nil {
		// Written even when copying the answer is cut off, which the proxy
		// ends with a panic.
		a := o.apps[appID]
		defer func() { o.record(a.kind, a.worker, "", paid, c, start) }()
	}
	o.proxy.ServeHTTP(w, r.WithContext(context.WithValue(ctx, callKey{}, c)))
}

// negotiation is r with no body and only the headers the node's 402 reads.
func negotiation(r *http.Request) *http.Request {
	n := r.Clone(r.Context())
	n.Header = http.Header{}
	for _, k := range []string{"Livepeer-Payer-Address", "Content-Type", "Accept", "User-Agent"} {
		if v := r.Header.Values(k); len(v) > 0 {
			n.Header[k] = v
		}
	}
	n.Body, n.ContentLength, n.TransferEncoding = http.NoBody, 0, nil
	return n
}

// paid is the ticket of a paid job for this node, or nil.
func (o *observer) paid(appID string, r *http.Request) *ticket.Ticket {
	header := r.Header.Get("Livepeer-Payment")
	if appID == "" || header == "" || r.Header.Get("Livepeer-Segment") == "" {
		return nil
	}
	t, err := ticket.Read(header)
	// The payer is the one the ticket's signature names. The node takes a
	// paid request whatever payer its Livepeer-Payer-Address header names,
	// so that header is not read.
	if err != nil || t.Recipient != o.node {
		return nil
	}
	return t
}

func (o *observer) record(kind, worker, appID string, t *ticket.Ticket, c *call, start time.Time) {
	if c.status == 0 || c.refused {
		return // no answer came from the node, or it refused the payment
	}
	o.mu.Lock()
	if o.seen[t.Hash] {
		o.mu.Unlock()
		return
	}
	o.seen[t.Hash] = true
	o.kept = append(o.kept, t.Hash)
	if len(o.kept) > seenKeep {
		delete(o.seen, o.kept[0])
		o.kept = o.kept[1:]
	}
	o.mu.Unlock()
	err := o.lines.add(line{ID: newID(), At: start.UTC().Format(time.RFC3339), Kind: kind, Node: lower(o.node),
		Payer: lower(t.Payer), Ticket: strings.ToLower(t.Hash.Hex()), Latency: time.Since(start).Milliseconds(),
		Status: c.status, Source: "node", Via: "Orchestrator", Worker: worker, AppID: appID})
	if err != nil {
		log.Printf("lp2-observe: could not append to the activity file: %v", err)
	}
}

// refusedPayment says whether an answer is the node's own refusal of a
// payment before it took it: a status the node refuses with, and exactly
// the body and headers the node's own error answer has ({"error":"…"},
// written by Go, with no header the node does not set). A runner's answer
// comes through the node with the runner's headers and body, so a failed
// job is not read as a refusal unless its runner answers exactly as the
// node does. A refusal after the node took the payment (its balance was
// short, or the session ended) is a job that failed, not a refusal.
func refusedPayment(resp *http.Response) bool {
	switch resp.StatusCode {
	case 400, 402, 403, 404, 409, 503:
	default:
		return false
	}
	msg, own := ownError(resp)
	return own && msg != "insufficient payment balance" && msg != "session ended during payment"
}

// ownError is the message of an answer that is exactly the node's own
// error answer, and whether it is one. The body is kept for the caller.
func ownError(resp *http.Response) (string, bool) {
	for k := range resp.Header {
		if k != "Content-Type" && k != "Content-Length" && k != "Date" {
			return "", false
		}
	}
	if resp.Header.Get("Content-Type") != "application/json" || resp.ContentLength < 0 || resp.ContentLength > 2048 {
		return "", false
	}
	body, err := io.ReadAll(io.LimitReader(resp.Body, resp.ContentLength))
	resp.Body = struct {
		io.Reader
		io.Closer
	}{io.MultiReader(bytes.NewReader(body), resp.Body), resp.Body}
	if err != nil || int64(len(body)) != resp.ContentLength {
		return "", false
	}
	var e map[string]string
	if json.Unmarshal(body, &e) != nil || len(e) != 1 {
		return "", false
	}
	msg, ok := e["error"]
	if again, _ := json.Marshal(map[string]string{"error": msg}); !ok || !bytes.Equal(again, body) {
		return "", false
	}
	return msg, true
}

// capped ends an answer longer than maxAnswer.
type capped struct {
	io.ReadCloser
	left int64
}

func (c *capped) Read(p []byte) (int, error) {
	if c.left <= 0 {
		return 0, errors.New("the answer is too large")
	}
	if int64(len(p)) > c.left {
		p = p[:c.left]
	}
	n, err := c.ReadCloser.Read(p)
	c.left -= int64(n)
	return n, err
}

// file appends each line to the activity file in one write.
type file struct {
	path string
	mu   sync.Mutex
	f    *os.File
}

func (f *file) add(l line) error {
	b, err := json.Marshal(l)
	if err != nil {
		return err
	}
	f.mu.Lock()
	defer f.mu.Unlock()
	if f.f == nil {
		if f.f, err = os.OpenFile(f.path, os.O_WRONLY|os.O_APPEND|os.O_CREATE, 0o644); err != nil {
			f.f = nil
			return err
		}
	}
	if _, err := f.f.Write(append(b, '\n')); err != nil {
		f.f.Close()
		f.f = nil
		return err
	}
	return nil
}
