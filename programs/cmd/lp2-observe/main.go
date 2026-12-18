// lp2-observe stands in front of a node's orchestrator, on the node's public
// port, and passes on, unchanged, the few requests a payer and the network
// send a node: its discovery and a paid single-shot job. For each paid job
// the node accepted, it appends one line of metadata to the activity file a
// local explorer reads (lp2-explorer --activity):
//
//	{"id":"<32 hex>","at":"<RFC 3339>","kind":"relay","node":"0x…","payer":"0x…",
//	 "ticket":"0x…","latency_ms":12,"status":200,"source":"node","via":"Orchestrator","worker":"light"}
//
// Usage:
//
//	lp2-observe --listen 0.0.0.0:8935 --upstream http://127.0.0.1:18935 \
//	    --node 0x… --activity /data/activity.jsonl
//
// What it passes on, and nothing else (any other request is answered 404
// without reaching the node):
//
//	GET or HEAD /discovery
//	POST /apps/light/app[/<path>]   kind relay, worker light
//	POST /apps/media/app[/<path>]   kind media, worker media
//
// The node's runner and session routes stay closed: behind this program
// every caller reaches the node from loopback, which the node trusts for
// its runners.
//
// A line is the observer's word and is no payment. It is written only
// when the request carries one ticket, signed by the payer it names, whose
// recipient is --node, and the node did not refuse that payment. The
// status is the one the caller was answered, so a paid job whose work
// failed is written with its failure. Whether and what the ticket paid is
// read by the explorer from the chain alone. No body, header, query or
// path the caller chose is written or logged.
package main

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"errors"
	"flag"
	"fmt"
	"log"
	"net"
	"net/http"
	"net/url"
	"os"
	"os/signal"
	"strings"
	"syscall"
	"time"

	"github.com/ethereum/go-ethereum/common"
)

// app is a runner app the observer passes paid jobs to.
type app struct{ kind, worker string }

var apps = map[string]app{
	"light": {kind: "relay", worker: "light"},
	"media": {kind: "media", worker: "media"},
}

const (
	maxHeader    = 64 << 10 // a request's headers; a payment is about 1 KiB
	maxBody      = 1 << 20  // a request's body
	maxAnswer    = 32 << 20 // an answer's body
	maxPath      = 256      // a request's path
	maxQuery     = 1024     // a request's query
	maxInFlight  = 256      // requests passed on at once
	jobTimeout   = 3 * time.Minute
	readTimeout  = time.Minute
	idleTimeout  = 2 * time.Minute
	dialTimeout  = 5 * time.Second
	headerTimout = 10 * time.Second
)

func main() {
	listen := flag.String("listen", "", "the address to serve on, such as 0.0.0.0:8935")
	upstream := flag.String("upstream", "", "the node's orchestrator on loopback, such as http://127.0.0.1:18935")
	node := flag.String("node", "", "the node's address, 0x and 40 hex digits: the recipient a recorded ticket must name")
	activity := flag.String("activity", "", "the file the lines are appended to")
	flag.Parse()
	o, err := setup(*listen, *upstream, *node, *activity)
	if err != nil {
		fmt.Fprintln(os.Stderr, "lp2-observe:", err)
		os.Exit(64)
	}
	srv := &http.Server{Addr: *listen, Handler: o, MaxHeaderBytes: maxHeader, ReadHeaderTimeout: headerTimout,
		ReadTimeout: readTimeout, IdleTimeout: idleTimeout, ErrorLog: log.New(discard{}, "", 0)}
	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGINT, syscall.SIGTERM)
	defer stop()
	go func() {
		<-ctx.Done()
		shut, cancel := context.WithTimeout(context.Background(), 10*time.Second)
		defer cancel()
		srv.Shutdown(shut)
	}()
	log.Printf("lp2-observe: serving on %s for node %s at %s; recording to %s", *listen, o.node.Hex(), o.upstream, *activity)
	if err := srv.ListenAndServe(); err != nil && !errors.Is(err, http.ErrServerClosed) {
		log.Fatalf("lp2-observe: %v", err)
	}
}

func setup(listen, upstream, node, activity string) (*observer, error) {
	if _, _, err := net.SplitHostPort(listen); err != nil {
		return nil, fmt.Errorf("--listen %q is not an address and port", listen)
	}
	u, err := loopback(upstream)
	if err != nil {
		return nil, err
	}
	if !common.IsHexAddress(node) || len(node) != 42 {
		return nil, fmt.Errorf("--node %q is not 0x and 40 hex digits", node)
	}
	if activity == "" {
		return nil, errors.New("--activity is required")
	}
	return newObserver(u, common.HexToAddress(node), &file{path: activity}), nil
}

// loopback is --upstream: http, a loopback IP and a port, and nothing else.
func loopback(raw string) (*url.URL, error) {
	u, err := url.Parse(raw)
	if err != nil || u.Scheme != "http" || u.User != nil || u.RawQuery != "" || u.Fragment != "" ||
		(u.Path != "" && u.Path != "/") || u.Port() == "" {
		return nil, fmt.Errorf("--upstream %q is not http://<loopback IP>:<port>", raw)
	}
	ip := net.ParseIP(u.Hostname())
	if ip == nil || !ip.IsLoopback() {
		return nil, fmt.Errorf("--upstream %q is not on a loopback IP address", raw)
	}
	return &url.URL{Scheme: "http", Host: u.Host}, nil
}

// newID is a line's id: 16 random bytes in lowercase hex.
func newID() string {
	b := make([]byte, 16)
	rand.Read(b)
	return hex.EncodeToString(b)
}

// lower is an address as a line writes it.
func lower(a common.Address) string { return strings.ToLower(a.Hex()) }

type discard struct{}

func (discard) Write(p []byte) (int, error) { return len(p), nil }
