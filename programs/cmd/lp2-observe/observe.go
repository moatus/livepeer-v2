package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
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
}

// sink is where lines go.
type sink interface{ add(line) error }

type observer struct {
	upstream *url.URL
	node     common.Address
	lines    sink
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
	status  int  // the node's answer, 0 until it came
	refused bool // the node refused the payment before taking it
}

type callKey struct{}

func newObserver(upstream *url.URL, node common.Address, lines sink) *observer {
	o := &observer{upstream: upstream, node: node, lines: lines, slots: make(chan struct{}, maxInFlight),
		seen: map[common.Hash]bool{}}
	transport := &http.Transport{
		DialContext:           (&net.Dialer{Timeout: dialTimeout}).DialContext,
		ResponseHeaderTimeout: jobTimeout,
		MaxIdleConnsPerHost:   64,
		IdleConnTimeout:       idleTimeout,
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
			c.status = resp.StatusCode
			c.refused = refusedPayment(resp)
			resp.Body = &capped{ReadCloser: resp.Body, left: maxAnswer}
			return nil
		},
		ErrorHandler: func(w http.ResponseWriter, r *http.Request, err error) {
			var tooLarge *http.MaxBytesError
			if errors.As(err, &tooLarge) {
				fail(w, http.StatusRequestEntityTooLarge, "request body too large")
				return
			}
			fail(w, http.StatusBadGateway, "node unavailable")
		},
	}
	return o
}

func fail(w http.ResponseWriter, status int, message string) {
	b, _ := json.Marshal(map[string]string{"error": message})
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	w.Write(b)
}

// route is the app a request is a job for, "" for discovery, or ok false
// when the request is not one passed on.
func route(r *http.Request) (appID string, ok bool) {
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
	if _, known := apps[appID]; !known {
		return "", false
	}
	if rest == "app" || rest == "app/" {
		return appID, true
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
	appID, ok := route(r)
	if !ok {
		fail(w, http.StatusNotFound, "route not found")
		return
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
	ctx, cancel := context.WithTimeout(r.Context(), jobTimeout)
	defer cancel()
	start := time.Now()
	paid := o.paid(appID, r)
	c := &call{}
	if paid != nil {
		// Written even when copying the answer is cut off, which the proxy
		// ends with a panic.
		defer func() { o.record(appID, paid, c, start) }()
	}
	o.proxy.ServeHTTP(w, r.WithContext(context.WithValue(ctx, callKey{}, c)))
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

func (o *observer) record(appID string, t *ticket.Ticket, c *call, start time.Time) {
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
	a := apps[appID]
	err := o.lines.add(line{ID: newID(), At: start.UTC().Format(time.RFC3339), Kind: a.kind, Node: lower(o.node),
		Payer: lower(t.Payer), Ticket: strings.ToLower(t.Hash.Hex()), Latency: time.Since(start).Milliseconds(),
		Status: c.status, Source: "node", Via: "Orchestrator", Worker: a.worker})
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
	for k := range resp.Header {
		if k != "Content-Type" && k != "Content-Length" && k != "Date" {
			return false
		}
	}
	if resp.Header.Get("Content-Type") != "application/json" || resp.ContentLength < 0 || resp.ContentLength > 2048 {
		return false
	}
	body, err := io.ReadAll(io.LimitReader(resp.Body, resp.ContentLength))
	resp.Body = struct {
		io.Reader
		io.Closer
	}{io.MultiReader(bytes.NewReader(body), resp.Body), resp.Body}
	if err != nil || int64(len(body)) != resp.ContentLength {
		return false
	}
	var e map[string]string
	if json.Unmarshal(body, &e) != nil || len(e) != 1 {
		return false
	}
	msg, ok := e["error"]
	if again, _ := json.Marshal(map[string]string{"error": msg}); !ok || !bytes.Equal(again, body) {
		return false
	}
	return msg != "insufficient payment balance" && msg != "session ended during payment"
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
