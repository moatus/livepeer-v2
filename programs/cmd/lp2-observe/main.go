// lp2-observe stands in front of a node's orchestrator, on the node's public
// port, and passes on, unchanged, the few requests a payer and the network
// send a node for discovery, jobs and optional sessions. For each paid job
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
// The --builtin flag selects which of the light and media routes are on.
// Without native runners the available routes are:
//
//	GET or HEAD /discovery
//	POST /apps/light/app[/<path>]   kind relay, worker light
//	POST /apps/media/app[/<path>]   kind media, worker media
//	POST /apps/<app>/app[/]         kind runner, worker <app>, for each app
//	                                the --runners file lists
//
// A listed app is paid for by its own payers only. Its paid request goes
// on only when the one ticket is signed by a payer the file lists for it,
// and is refused here otherwise. Its unpaid request, which asks the node
// for a payment challenge (402), goes on with no body and only the payer
// header; should the node answer it with anything but a 402 or its own
// refusal, the app is unpriced and the answer is not passed on. The file
// is read once, at start: a change takes a restart, and any fault in it
// stops the program. --check-runners FILE checks a file and exits.
//
// With --native-payers, native.go also serves the node's advertised
// fixed-price apps and sessions. A /run/ route must be advertised for a
// single-shot app or returned by a paid reservation. Runner registration
// and callbacks stay private. The node trusts this proxy's loopback address.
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
	"sort"
	"strconv"
	"strings"
	"syscall"
	"time"

	"github.com/ethereum/go-ethereum/common"
)

// app is a runner app the observer passes paid jobs to. payers, set for an
// app the runners file lists, are the only signers whose tickets it takes;
// nil for a built-in app, which takes any.
type app struct {
	kind, worker string
	payers       map[common.Address]bool
}

var builtin = map[string]app{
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
	runners := flag.String("runners", "", "optional: the operator's runners file, read once at start")
	check := flag.String("check-runners", "", "check this runners file, print the result and exit")
	nativePayers := flag.String("native-payers", "", "optional: serve the node's native apps to these payers, 1 to 8 addresses separated by commas")
	nativePrice := flag.String("native-price", "", "with --native-payers: the fixed USD price to serve, or per-app for runner prices in whole micro-USDC")
	builtins := flag.String("builtin", "light,media", "the built-in apps the node is given, separated by a comma: light, media, both, or none (empty)")
	flag.Parse()
	if flag.NArg() > 0 {
		fmt.Fprintln(os.Stderr, "lp2-observe: unexpected argument", flag.Arg(0))
		os.Exit(64)
	}
	if *check != "" {
		os.Exit(checkRunners(*check, *listen, *upstream))
	}
	o, err := setup(*listen, *upstream, *node, *activity, *runners)
	if err == nil {
		err = o.keepBuiltin(*builtins)
	}
	if err == nil && (*nativePayers != "" || *nativePrice != "") {
		err = o.enableNative(*nativePayers, *nativePrice)
	}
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
	log.Printf("lp2-observe: serving on %s for node %s at %s; recording to %s; apps %s", *listen, o.node.Hex(), o.upstream, *activity, appList(o.apps))
	if o.native != nil {
		log.Printf("lp2-observe: native apps at fixed USD prices (%s) are served to %d payers", *nativePrice, len(o.native.payers))
	}
	if err := srv.ListenAndServe(); err != nil && !errors.Is(err, http.ErrServerClosed) {
		log.Fatalf("lp2-observe: %v", err)
	}
}

func setup(listen, upstream, node, activity, runners string) (*observer, error) {
	lport, err := listenPort(listen)
	if err != nil {
		return nil, err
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
	var extra []runner
	if runners != "" {
		uport, _ := strconv.Atoi(u.Port())
		if extra, err = readRunners(runners, lport, uport); err != nil {
			return nil, err
		}
	}
	return newObserver(u, common.HexToAddress(node), &file{path: activity}, extra), nil
}

// checkRunners is --check-runners: 0 the file is valid, 1 it is not, 64
// --listen or --upstream, when given, is not one.
func checkRunners(path, listen, upstream string) int {
	var taken []int
	if listen != "" {
		p, err := listenPort(listen)
		if err != nil {
			fmt.Fprintln(os.Stderr, "lp2-observe:", err)
			return 64
		}
		taken = append(taken, p)
	}
	if upstream != "" {
		u, err := loopback(upstream)
		if err != nil {
			fmt.Fprintln(os.Stderr, "lp2-observe:", err)
			return 64
		}
		p, _ := strconv.Atoi(u.Port())
		taken = append(taken, p)
	}
	rs, err := readRunners(path, taken...)
	if err != nil {
		fmt.Fprintln(os.Stderr, "lp2-observe:", err)
		return 1
	}
	names := make([]string, len(rs))
	for i, r := range rs {
		names[i] = r.app
	}
	fmt.Printf("runners: %d valid: %s\n", len(rs), strings.Join(names, ", "))
	return 0
}

func listenPort(listen string) (int, error) {
	_, p, err := net.SplitHostPort(listen)
	n, perr := strconv.Atoi(p)
	if err != nil || perr != nil || n < 0 || n > 65535 {
		return 0, fmt.Errorf("--listen %q is not an address and port", listen)
	}
	return n, nil
}

// appList is the apps served, by name, for the start-up log.
func appList(apps map[string]app) string {
	names := make([]string, 0, len(apps))
	for id := range apps {
		names = append(names, id)
	}
	sort.Strings(names)
	return strings.Join(names, ", ")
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
