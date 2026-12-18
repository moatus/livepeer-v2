// lp2-gas grants test ETH, once, to each pair of keys a new node proves it
// holds, so that someone outside the team can start a node without first
// finding test ETH. It holds a key of its own, made for this alone and
// funded with a limited amount, never the deployer's or any other
// deployment key, and it runs only on Arbitrum Sepolia and local test
// chains. lp2-activate is its client.
//
// # Activating
//
// A node asks with POST /activate, a JSON body of at most 2048 bytes:
//
//	{"chainId": 421614, "controller": "0x…", "node": "0x…", "operator": "0x…",
//	 "issuedAt": 1795000000, "nodeSignature": "0x…", "operatorSignature": "0x…"}
//
// Both keys sign the same bytes, as package activation says:
//
//	lp2-activate:v1:<chainId>:<controller>:<node>:<operator>:<issuedAt>
//
// Before anything is asked of the chain, the service checks the chain and
// Controller are its own, the two keys differ, both signatures recover
// their keys and issuedAt is within 600 s of its clock (400 WRONG_NETWORK,
// SAME_KEY, BAD_SIGNATURE, STALE, BAD_REQUEST). Then, under one lock:
//
//   - The same pair asking again is told its activation's outcome, and an
//     unfinished one is driven on: asking again is always safe.
//   - A key that is part of any other activation, as node or operator, is
//     refused (409 ALREADY_USED): each address is granted once, ever.
//   - A client address with --per-client activations in the last 24 hours
//     is refused (429 RATE_LIMITED).
//   - Each key that holds less than --grant-wei is planned the difference;
//     one that holds it already is sent nothing. When neither needs any,
//     the answer is 200 "funded" and nothing is recorded.
//   - The planned total must fit in --budget-wei less what was planned in
//     the last 24 hours (503 BUDGET_SPENT), and the gas key must hold it,
//     the gas of two transfers and --reserve-wei (503 LOW_FUNDS).
//   - The activation is written to the state file, which claims both
//     addresses, and then each transfer is signed, written down, sent and
//     its receipt awaited, one at a time.
//
// The answer is 200 "granted" when both transfers are settled, or 202
// "pending" while one is still in flight or waits for funds; either way
// the body names each key's outcome, amount and transaction. Every
// refusal is {"code": "<code>", "detail": "<why>"}, with Retry-After on
// 429 and 503.
//
// # Restarts and failures
//
// The state file, --state-dir/activations.json, is replaced atomically on
// every change and holds each signed transaction's raw bytes before it is
// broadcast. On start, at every request and every --poll, unsettled
// transfers are driven on in order: while a transfer's nonce is unused,
// the same bytes are sent again, which can be mined at most once; once
// used, its receipt says whether it was sent, and with none (another
// transaction took the nonce) it is signed again. So a service stopped at
// any point sends each grant at most once, and finishes it when it runs
// again. The service must be the only sender from its key.
//
// When the gas key runs low it pauses new grants, logs "paused, low
// funds" once, and resumes by itself when the key is refilled. Recorded
// grants are sent then too. The 24-hour budget pauses and resumes the same
// way. There is no limit on the total over the service's lifetime.
//
// # Client addresses
//
// Without --trusted-proxy the client is the peer. With it, only those
// peers (addresses or CIDR prefixes) are served (403 NOT_ALLOWED for any
// other), and the client is the one address in the X-Real-IP header they
// send, which they must set from what they themselves saw, overwriting
// any the client sent. An IPv6 client counts by its /64.
//
// # Running it
//
//	lp2-gas --rpc-url <url> --chain-id 421614 --controller-address <Controller> \
//	  --deployment <deployment.json> --keystore-file <gas keystore> \
//	  --keystore-password-file <file> --state-dir <folder kept across restarts> \
//	  --listen <addr:port> --trusted-proxy <ingress address>
//
// On Arbitrum Sepolia --deployment is required: the service refuses to
// start when its key is the deployer or any account or key the manifest
// names, or when the manifest's chain or Controller differ. At start it
// checks the RPC's chain id and that the Controller names a
// BondingManager.
package main

import (
	"context"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"log"
	"math/big"
	"net"
	"net/http"
	"net/netip"
	"os"
	"os/signal"
	"path/filepath"
	"strings"
	"syscall"
	"time"

	"github.com/ethereum/go-ethereum/common"
	"github.com/ethereum/go-ethereum/crypto"

	"lp2core/programs/chain"
	"lp2core/programs/internal/activation"
)

type config struct {
	listen, rpcURL, keystore, password, stateDir, deployment string
	chainID                                                  uint64
	controller                                               common.Address
	grant, budget, reserve                                   *big.Int
	perClient, maxWaiting                                    int
	trusted                                                  []netip.Prefix
	receiptWait, poll, requestTimeout                        time.Duration
}

func parseFlags(args []string) (*config, error) {
	fs := flag.NewFlagSet("lp2-gas", flag.ContinueOnError)
	c := &config{}
	fs.StringVar(&c.listen, "listen", "127.0.0.1:18801", "the address to serve POST /activate on")
	fs.StringVar(&c.rpcURL, "rpc-url", "", "the chain's JSON-RPC URL")
	fs.Uint64Var(&c.chainID, "chain-id", 0, "the chain: 421614 (Arbitrum Sepolia) or a local test chain")
	controller := fs.String("controller-address", "", "the deployment's Controller")
	fs.StringVar(&c.deployment, "deployment", "", "the deployment manifest; required on Arbitrum Sepolia")
	fs.StringVar(&c.keystore, "keystore-file", "", "the gas key's keystore: made for this service alone")
	fs.StringVar(&c.password, "keystore-password-file", "", "the file holding the keystore's password")
	fs.StringVar(&c.stateDir, "state-dir", "", "the folder of the state file, kept across restarts; one deployment's")
	grant := fs.String("grant-wei", "250000000000000", "what each key is brought up to, in wei (0.00025 ETH)")
	budget := fs.String("budget-wei", "2000000000000000", "the most granted in any 24 hours, in wei (0.002 ETH)")
	reserve := fs.String("reserve-wei", "0", "what the gas key keeps back beyond each grant and its gas, in wei")
	fs.IntVar(&c.perClient, "per-client", 2, "the most activations from one client address in 24 hours")
	fs.IntVar(&c.maxWaiting, "max-waiting", 8, "the most requests waiting for the lock; more are refused BUSY")
	trusted := fs.String("trusted-proxy", "", "comma-separated addresses or prefixes of the ingress whose X-Real-IP is trusted; when set, only they are served")
	fs.DurationVar(&c.receiptWait, "receipt-timeout", 20*time.Second, "the longest wait for one receipt")
	fs.DurationVar(&c.poll, "poll", 30*time.Second, "how often unsettled grants are driven on")
	fs.DurationVar(&c.requestTimeout, "request-timeout", 60*time.Second, "the longest one request is worked on; keep it below the ingress proxy's timeout")
	if err := fs.Parse(args); err != nil {
		return nil, err
	}
	if fs.NArg() > 0 {
		return nil, fmt.Errorf("unexpected argument %q", fs.Arg(0))
	}
	if _, ok := activation.Networks[c.chainID]; !ok {
		return nil, fmt.Errorf("--chain-id %d: test gas is granted only on Arbitrum Sepolia (421614) and local test chains", c.chainID)
	}
	var ok bool
	if c.controller, ok = activation.Address(*controller); !ok {
		return nil, fmt.Errorf("--controller-address %q is not a 0x address", *controller)
	}
	if c.rpcURL == "" || c.keystore == "" || c.password == "" || c.stateDir == "" {
		return nil, errors.New("--rpc-url, --keystore-file, --keystore-password-file and --state-dir are required")
	}
	if activation.Public(c.chainID) && c.deployment == "" {
		return nil, errors.New("--deployment is required on Arbitrum Sepolia")
	}
	for _, v := range []struct {
		name string
		s    string
		to   **big.Int
		pos  bool
	}{{"--grant-wei", *grant, &c.grant, true}, {"--budget-wei", *budget, &c.budget, true}, {"--reserve-wei", *reserve, &c.reserve, false}} {
		n, ok := new(big.Int).SetString(v.s, 10)
		if !ok || n.Sign() < 0 || (v.pos && n.Sign() == 0) {
			return nil, fmt.Errorf("%s %q is not a whole number of wei above 0", v.name, v.s)
		}
		*v.to = n
	}
	if c.perClient < 1 || c.maxWaiting < 1 {
		return nil, errors.New("--per-client and --max-waiting are at least 1")
	}
	for _, t := range strings.Split(*trusted, ",") {
		if t = strings.TrimSpace(t); t == "" {
			continue
		}
		p, err := netip.ParsePrefix(t)
		if err != nil {
			a, err2 := netip.ParseAddr(t)
			if err2 != nil {
				return nil, fmt.Errorf("--trusted-proxy %q is not an address or prefix", t)
			}
			p = netip.PrefixFrom(a.Unmap(), a.Unmap().BitLen())
		}
		c.trusted = append(c.trusted, p.Masked())
	}
	return c, nil
}

// checkDeployment holds the gas key apart from every key the manifest
// names, and the manifest to the chain and Controller given.
func checkDeployment(path string, chainID uint64, controller, gas common.Address) error {
	data, err := os.ReadFile(path)
	if err != nil {
		return err
	}
	var m struct {
		Deployment map[string]any `json:"deployment"`
		Keys       any            `json:"keys"`
		Contracts  []struct {
			Contract string `json:"contract"`
			Address  string `json:"address"`
		} `json:"contracts"`
	}
	if err := json.Unmarshal(data, &m); err != nil {
		return fmt.Errorf("%s: %w", path, err)
	}
	if id, ok := m.Deployment["chain_id"].(float64); !ok || uint64(id) != chainID {
		return fmt.Errorf("%s is not a deployment on chain %d", path, chainID)
	}
	found := false
	for _, c := range m.Contracts {
		if c.Contract == "Controller" {
			a, ok := activation.Address(c.Address)
			found = ok && a == controller
		}
	}
	if !found {
		return fmt.Errorf("%s does not name Controller %s", path, controller)
	}
	named := []any{m.Keys}
	for k, v := range m.Deployment {
		if k != "services" {
			named = append(named, v)
		}
	}
	var hit bool
	var walk func(v any)
	walk = func(v any) {
		switch v := v.(type) {
		case string:
			if a, ok := activation.Address(v); ok && a == gas {
				hit = true
			}
		case map[string]any:
			for _, x := range v {
				walk(x)
			}
		case []any:
			for _, x := range v {
				walk(x)
			}
		}
	}
	for _, v := range named {
		walk(v)
	}
	if hit {
		return fmt.Errorf("the gas key %s is a deployment key %s names; give this service a key of its own", gas.Hex(), path)
	}
	return nil
}

func main() {
	log.SetFlags(log.LstdFlags | log.LUTC)
	log.SetPrefix("lp2-gas: ")
	c, err := parseFlags(os.Args[1:])
	if errors.Is(err, flag.ErrHelp) {
		os.Exit(0)
	}
	if err != nil {
		log.Print(err)
		os.Exit(64)
	}
	if err := run(c); err != nil {
		log.Print(err)
		os.Exit(1)
	}
}

// redacted logs a line with any part of the RPC URL that may hold a
// credential hidden, whatever error text it quotes.
func redacted(rpcURL string) func(string, ...any) {
	return func(format string, a ...any) { log.Print(chain.Redact(fmt.Sprintf(format, a...), rpcURL)) }
}

func run(c *config) error {
	key, err := chain.LoadKey(c.keystore, c.password)
	if err != nil {
		return err
	}
	self := crypto.PubkeyToAddress(key.PublicKey)
	if c.deployment != "" {
		if err := checkDeployment(c.deployment, c.chainID, c.controller, self); err != nil {
			return err
		}
	}
	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGINT, syscall.SIGTERM)
	defer stop()
	start, cancel := context.WithTimeout(ctx, time.Minute)
	defer cancel()
	sess, err := chain.Dial(start, c.rpcURL)
	if err != nil {
		return errors.New(chain.Describe(err, c.rpcURL))
	}
	id, err := sess.Client.ChainID(start)
	if err != nil {
		return errors.New(chain.Describe(err, c.rpcURL))
	}
	if id.Uint64() != c.chainID {
		return fmt.Errorf("the RPC serves chain %s, not --chain-id %d", id, c.chainID)
	}
	if _, err := sess.Resolve(start, c.controller, "BondingManager"); err != nil {
		return fmt.Errorf("--controller-address %s is not this deployment's Controller: %w", c.controller.Hex(), err)
	}
	if err := os.MkdirAll(c.stateDir, 0o700); err != nil {
		return err
	}
	path := filepath.Join(c.stateDir, "activations.json")
	st, err := readState(path, c.chainID, c.controller, self)
	if err != nil {
		return err
	}
	s := &service{
		l: newRPCLedger(sess.Client, key, c.chainID), chainID: c.chainID, controller: c.controller, self: self,
		grant: c.grant, budget: c.budget, reserve: c.reserve, perClient: c.perClient, trusted: c.trusted,
		path: path, receiptWait: c.receiptWait, every: time.Second, requestTimeout: c.requestTimeout,
		now: time.Now, logf: redacted(c.rpcURL), lock: make(chan struct{}, 1), waiting: make(chan struct{}, c.maxWaiting), st: st,
	}
	ln, err := net.Listen("tcp", c.listen)
	if err != nil {
		return err
	}
	log.Printf("serving POST /activate on %s: chain %d (%s), Controller %s, gas key %s, grant %s wei a key, budget %s wei a day, %d activations a client a day, %d recorded",
		ln.Addr(), c.chainID, activation.Networks[c.chainID], c.controller.Hex(), self.Hex(), c.grant, c.budget, c.perClient, len(st.Activations))
	srv := &http.Server{Handler: s, ReadHeaderTimeout: 5 * time.Second, ReadTimeout: 10 * time.Second,
		WriteTimeout: c.requestTimeout + 10*time.Second, IdleTimeout: 30 * time.Second, MaxHeaderBytes: 8 << 10}
	go s.background(ctx, c.poll)
	go func() {
		<-ctx.Done()
		shut, cancel := context.WithTimeout(context.Background(), 5*time.Second)
		defer cancel()
		srv.Shutdown(shut)
	}()
	if err := srv.Serve(ln); err != nil && !errors.Is(err, http.ErrServerClosed) {
		return err
	}
	return nil
}
