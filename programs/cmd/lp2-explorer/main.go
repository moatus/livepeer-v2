// lp2-explorer shows a deployment from the chain: every registered node,
// every payer and what moved between them, the round and the network's
// figures. It only reads: it holds no key, sends nothing and trusts no
// service but the RPC endpoint it is given.
//
//	lp2-explorer --rpc-url URL --controller-address ADDR \
//	  --parameters-address ADDR --stake-ledger-address ADDR \
//	  --claims-address ADDR --usdc-address ADDR --first-block N \
//	  --index-dir DIR [--node ADDR [--operator ADDR]] [--lpt-address ADDR] [--labels FILE] \
//	  [--activity FILE [--activity-history]] [--sender-port PORT] [--runner-port PORT [--runners FILE]] [--log-page-blocks 5000] [--requests-per-second 5] \
//	  [--listen 127.0.0.1:8080]
//	lp2-explorer --simulator DIR [--studies DIR]... [--listen 127.0.0.1:8080]
//
// Given a chain, it starts nothing: it only reads. Given --simulator, the
// simulator's folder and no chain, it is the app (app.go), which README.md,
// "Simulate", describes; each --studies folder's studies are listed beside
// those that ship (studies.go).
//
// It keeps an index of the deployment's events in DIR (programs/index),
// so a restart reads only the blocks after its last checkpoint. One loop,
// every 15 seconds, commits the index's pages up to the newest block and
// then reads a snapshot: every view at one block, the index's last
// checkpoint, named by its hash. Requests are served from what the loop
// last published and never read the chain, so the explorer answers from
// the moment it starts, and its reads do not grow with its visitors.
// Every request element it sends counts against --requests-per-second, and
// an HTTP 429 is waited out (programs/index Source).
//
// Its JSON, each amount a decimal string in the token's base unit
// (micro-USDC, wei), and each figure that was not read null, never 0, with
// the reason in "unavailable":
//
//	/network.json                   the round, total stake, the validator set, and the economy:
//	                                fees and LPT minted, burned and supply, where the fees went
//	                                (fee_flow), LPT minted and burned over the last 48 ended rounds,
//	                                and each account that traded at the buyback's pool (traders)
//	/rounds.json                    fees by round and every buy and burn, for the newest 24 rounds
//	                                or ?from=A&to=B, at most 240
//	/orchestrators.json             every registered node: stake and cut this round,
//	                                score now, fees this round and in all, claims and LPT paid
//	/orchestrators/<address>.json   one node: what its page shows, its fees by payer and by round, its claims
//	/apps.json                      every payer: deposit now and its pending release,
//	                                funded and released in all, fees, node and network amounts
//	/apps/<address>.json            one payer: fees by round and by node
//	/rounds/<R>.json                one round, 1 to the current: each node's fee and stake shares,
//	                                which binds, its eligible reward, score and payment; what was
//	                                minted and never minted for it; its buy and its claims
//
// Each starts with the block every figure on it is read at and that
// block's time, the RPC provider's state (by scheme and host only), the
// index's progress (index.resumed_from is the first block read after a
// restart from a checkpoint), the scenario the labels file names, and
// "unavailable". A failure of the provider is told by a fixed category
// naming its scheme and host only (chain.Describe), and nothing the URL
// carries as a key is shown (chain.Redact); nor at start.
//
// Each JSON but /rounds.json has its page at the same path without ".json" (/network,
// /orchestrators, /apps, one node's, one payer's, one round's): HTML with no
// JavaScript, which the browser loads again every 15 seconds, drawn on
// the server from what the loop last published, its stylesheet and
// templates embedded in the binary (assets/), loading nothing from
// elsewhere. Every page shows the provider by scheme and host, whether it
// answers, the newest block and its age, the index's progress ("block X
// of Y" while it catches up, each figure then shown as catching up), the
// round clock and the scenario; while the provider fails, a banner names
// the failure's category and where to read how to get an RPC URL. With
// --node, / is that node's page; without it, / is the Network page.
//
// With --activity FILE there is also /activity, its .json beside it: the
// jobs an app finished, as the app wrote them to FILE, each with the
// payment the index holds for its ticket (activity.go). FILE is only read.
// It links to the newest 1000 jobs; --activity-history, for an explorer
// that is not the operator's, keeps 20000 older ones nameable as well,
// without what they were sent and answered.
// --sender-port PORT is the loopback port of a page that sends a job, which
// /activity can link to; the explorer itself never asks it for anything.
//
// With --operator ADDR, the node's operator key, the explorer is the
// operator's (operator.go): every page shows where the node's setup stands
// and its one next step, both keys' test ETH and the round; /status.json is
// that status alone; and /activity keeps only the jobs the node itself
// observed, with the node's settled tickets no job carried listed apart.
// With --runner-port PORT as well, the status adds the apps the node's
// discovery at 127.0.0.1:PORT advertises, beside those --runners FILE
// configures (runners.go).
//
// The figures. Each payer and fee figure is a sum of events or one view at
// the snapshot's block, as its type in docs.go says; a node's fees in a
// round equal Broker feesOf. Nothing on chain lists the nodes (R-23): they
// are the NodeRegistered events. A claim's score, what it paid and its pot
// are its Claimed event (R-12 reads the score when the claim executes); a
// node's own part of the pot is Claims partOf. A round with no Claimed
// event that a claim could have executed in (its claim window opened) is
// read from Claims entitlementOf: if Claims says it is claimed, it shows as
// claimed with what it paid, and its claim score is unavailable, never 0.
// The score now, which a claim made now would read, is scoreOf of the score
// source in force for the round (R-11, R-20), read at every snapshot, since
// a validator's vote and a change of the validator set (R-13) both move it.
// Stake and cut are StakeLedger's for the round (R-15), read once a round.
// A buy counts only if its emitter is the executor Parameters names for the
// buy's round (R-25 group 10, R-16). The traders are the Swap and Mint
// events of the pool the deployment named for its first round (group 9),
// less the executors' own swaps.
//
// What a round fixes that only views give (R-25's groups 1, 2, 3, 4 and 8
// for the round, and each node's stake at its start) is read once per
// ended round, newest first, a cycle's worth of requests at a time, into
// the index's rounds.jsonl, and never read again. Three figures are
// computed from the rulebook rather than read: a round's ceiling (R-05,
// with EmissionBase, R-06, the one constant), each node's eligible reward
// (R-08) and what was never minted for the round (R-09). Every Claimed and
// RoundSharesMinted of a round is compared with them: a round where one
// differs shows none of them, a banner naming it on its page and on
// Network; a round where no payment constrains them yet shows them marked
// unchecked. /network.json counts the ended rounds by that check.
//
// The Controller names the Registry, the round clock and the Broker. It
// names no other contract, so Parameters, StakeLedger, Claims, the mock
// USDC and test LPT are given as flags; the score source and the executor
// are read from Parameters for the round. Names, and a mark on simulated
// accounts, come only from the labels file:
//
//	{"scenario": "name or null", "accounts": {"0x…": {"name": "…", "simulated": true}}}
//
// read again when it changes. lp2-explorer --check-labels FILE reads FILE
// as the explorer reads its labels file and does nothing else: it exits 0
// when the explorer would take it, and 1, saying why, when not. The
// container uses it to keep a labels file only once the explorer can read it.
package main

import (
	"context"
	"errors"
	"flag"
	"fmt"
	"log"
	"net"
	"net/http"
	"os"
	"strconv"
	"strings"
	"time"

	"github.com/ethereum/go-ethereum/common"

	"lp2core/programs/chain"
	"lp2core/programs/index"
)

func main() {
	rpcURL := flag.String("rpc-url", "", "the chain's JSON-RPC URL")
	controller := flag.String("controller-address", "", "the Controller the node is given")
	params := flag.String("parameters-address", "", "Parameters")
	ledger := flag.String("stake-ledger-address", "", "StakeLedger")
	claims := flag.String("claims-address", "", "Claims")
	usdc := flag.String("usdc-address", "", "the mock USDC token")
	lpt := flag.String("lpt-address", "", "test LPT, for its supply (optional)")
	first := flag.String("first-block", "", "the deployment's first block, where the index starts")
	indexDir := flag.String("index-dir", "", "the folder the index of events is kept in")
	node := flag.String("node", "", "the node / opens on (optional: without it, / is the Network page)")
	operator := flag.String("operator", "", "the node's operator key: every page shows the node's setup, and Activity only its jobs (optional; needs --node)")
	labelsFile := flag.String("labels", "", "a labels file naming accounts and the scenario (optional)")
	activity := flag.String("activity", "", "a JSON-lines log of finished jobs, for the Activity page (optional)")
	activityHistory := flag.Bool("activity-history", false, "keep older jobs of --activity nameable by their link, without their input, output or image (optional; not with --operator)")
	runnerPort := flag.String("runner-port", "", "the node's loopback port, whose /discovery says which apps it advertises (optional; needs --operator)")
	runnersFile := flag.String("runners", "", "the operator's runners file, to compare its apps with what the node advertises (optional; needs --runner-port)")
	sender := flag.String("sender-port", "", "the loopback port of the page that sends a job, for the Activity page to link to (optional)")
	checkLabels := flag.String("check-labels", "", "only check that FILE is a labels file the explorer takes, and exit")
	pageBlocks := flag.Uint64("log-page-blocks", 5000, "the most blocks one eth_getLogs asks for")
	perSecond := flag.Int("requests-per-second", 5, "the most request elements sent to the provider in one second")
	listen := flag.String("listen", "127.0.0.1:8080", "the address to serve on")
	simulator := flag.String("simulator", "", "the simulator's folder: start the app, with no chain")
	var studies folders
	flag.Var(&studies, "studies", "a folder of studies the app lists beside those that ship (with --simulator; may be given more than once)")
	flag.Parse()
	if *simulator == "" && len(studies) > 0 {
		fail(errors.New("--studies is for the app, started with --simulator: an explorer given a chain lists no studies"))
	}
	if *simulator != "" {
		given := map[string]bool{}
		flag.Visit(func(f *flag.Flag) { given[f.Name] = true })
		a, err := openApp(*simulator, *listen, studies, given)
		if err != nil {
			fail(err)
		}
		fail(a.serve(*listen))
	}
	if *checkLabels != "" {
		raw, err := os.ReadFile(*checkLabels)
		if err == nil {
			_, err = decodeLabels(raw)
		}
		if err != nil {
			fail(fmt.Errorf("%s is not a labels file: %w", *checkLabels, err))
		}
		return
	}

	if *activityHistory && (*activity == "" || *operator != "") {
		fail(errors.New("--activity-history needs --activity, and is not for an operator's explorer (--operator)"))
	}

	addresses := map[string]string{"--controller-address": *controller, "--parameters-address": *params,
		"--stake-ledger-address": *ledger, "--claims-address": *claims, "--usdc-address": *usdc}
	if *node != "" {
		addresses["--node"] = *node
	}
	if *lpt != "" {
		addresses["--lpt-address"] = *lpt
	}
	if *operator != "" {
		if *node == "" {
			fail(errors.New("--operator needs --node: it is the operator key of that node"))
		}
		addresses["--operator"] = *operator
	}
	for name, v := range addresses {
		if !common.IsHexAddress(v) {
			fail(fmt.Errorf("%s %q is not an address", name, v))
		}
	}
	if *rpcURL == "" {
		fail(errors.New("--rpc-url is required"))
	}
	if *indexDir == "" {
		fail(errors.New("--index-dir is required"))
	}
	if *perSecond < 1 || *pageBlocks < 1 {
		fail(errors.New("--requests-per-second and --log-page-blocks are at least 1"))
	}
	senderPort, err := tcpPort(*sender)
	if err != nil {
		fail(fmt.Errorf("--sender-port %w", err))
	}
	nodePort, err := tcpPort(*runnerPort)
	if err != nil {
		fail(fmt.Errorf("--runner-port %w", err))
	}
	if nodePort != 0 && *operator == "" {
		fail(errors.New("--runner-port is for an operator's explorer: it needs --operator"))
	}
	if *runnersFile != "" && nodePort == 0 {
		fail(errors.New("--runners needs --runner-port: it is compared with what the node advertises"))
	}
	var configured []configuredRunner
	if *runnersFile != "" {
		if configured, err = readRunnersFile(*runnersFile); err != nil {
			fail(fmt.Errorf("--runners: %w", err))
		}
	}
	firstBlock, err := strconv.ParseUint(*first, 10, 64)
	if err != nil {
		fail(fmt.Errorf("--first-block %q is not a block number", *first))
	}
	cfg := config{controller: common.HexToAddress(*controller), params: common.HexToAddress(*params),
		ledger: common.HexToAddress(*ledger), claims: common.HexToAddress(*claims),
		usdc: common.HexToAddress(*usdc), first: firstBlock, rpcURL: *rpcURL, labels: *labelsFile, activity: *activity,
		activityHistory: *activityHistory, senderPort: senderPort, runnerPort: nodePort, runners: configured}
	if *node != "" {
		n := common.HexToAddress(*node)
		cfg.node = &n
	}
	if *operator != "" {
		h := common.HexToAddress(*operator)
		cfg.operator = &h
	}
	if *lpt != "" {
		a := common.HexToAddress(*lpt)
		cfg.lpt = &a
	}
	ix, err := index.Open(*indexDir, firstBlock, *pageBlocks)
	if err != nil {
		fail(err)
	}
	if err := ix.Check(cfg.controller, firstBlock); err != nil {
		fail(err)
	}
	waits := &chain.RetryAfter{}
	client, err := chain.DialRPCWaits(context.Background(), *rpcURL, waits)
	if err != nil {
		fail(errors.New(failure(err, *rpcURL)))
	}
	src := index.NewSource(client, *perSecond)
	src.Retry = waits.Take
	e := newExplorer(cfg, src, ix)
	if from := ix.ResumedFrom(); from != nil {
		log.Printf("index in %s: resumed from block %d", *indexDir, *from)
	} else {
		log.Printf("index in %s: reading from block %d", *indexDir, firstBlock)
	}
	go e.run(context.Background())
	fail(serve(*listen, handler(e)))
}

// tcpPort reads a flag's port: 0 when it is not given.
func tcpPort(s string) (int, error) {
	if s == "" {
		return 0, nil
	}
	p, err := strconv.ParseUint(s, 10, 16)
	if err != nil || p == 0 {
		return 0, fmt.Errorf("%q is not a TCP port", s)
	}
	return int(p), nil
}

// folders is a flag given once for each folder.
type folders []string

func (f *folders) String() string     { return strings.Join(*f, ",") }
func (f *folders) Set(v string) error { *f = append(*f, v); return nil }

// serve serves h on listen, saying first the address it serves on: the
// port the system chose when listen names port 0.
func serve(listen string, h http.Handler) error {
	ln, err := net.Listen("tcp", listen)
	if err != nil {
		return err
	}
	return serveOn(ln, h)
}

// serveOn serves h on ln, saying first the address it serves on.
func serveOn(ln net.Listener, h http.Handler) error {
	log.Printf("serving on http://%s/", ln.Addr())
	srv := &http.Server{Handler: h, ReadHeaderTimeout: 10 * time.Second}
	return srv.Serve(ln)
}

// failure is how a failure to reach the chain at start is told: the step,
// and the provider's failure by its fixed category (chain.Describe).
func failure(err error, rpcURL string) string {
	return "connect to the chain: " + chain.Describe(err, rpcURL)
}

func fail(err error) {
	fmt.Fprintln(os.Stderr, "lp2-explorer:", err)
	os.Exit(1)
}
