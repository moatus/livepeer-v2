// lp2-activate asks the team's gas service for a node's one grant of test
// ETH. It proves control of both of the node's keys, the node key and the
// operator key, by signing one request with each (package activation
// gives the exact bytes), and posts it to the service's /activate:
//
//	lp2-activate --url https://<join host>/activate --chain-id 421614 \
//	  --controller-address <Controller> --node-key <node keystore> \
//	  --operator-key <operator keystore> --password-file <file>
//
// Both keystores are opened with the one password file. Nothing is sent
// to the chain, and no key or signature is printed.
//
// Only Arbitrum Sepolia and the local test chains are accepted, and the
// URL must be https, except on a loopback address, which local tests use.
//
// One line is printed. Exit 0: the keys were granted test ETH now or
// before, or already hold enough. Exit 1: the service refused the keys
// (for example, one of them was activated before, paired with another
// key); asking again will not change that. Exit 2: nothing was decided
// yet, or the service could not be reached, or it is paused (out of
// funds, its daily budget spent, busy); asking again later may succeed.
// Exit 64: the command line is wrong. In every case the node can still
// be funded by sending test ETH to its keys directly.
package main

import (
	"bytes"
	"context"
	"crypto/ecdsa"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/url"
	"os"
	"strings"
	"time"

	"github.com/ethereum/go-ethereum/common"
	"github.com/ethereum/go-ethereum/common/hexutil"
	"github.com/ethereum/go-ethereum/crypto"

	"lp2core/programs/chain"
	"lp2core/programs/internal/activation"
)

const (
	exitDone    = 0
	exitRefused = 1
	exitLater   = 2
	exitUsage   = 64
)

func main() {
	os.Exit(run(os.Args[1:], os.Stdout, time.Now))
}

func run(args []string, out io.Writer, now func() time.Time) int {
	fs := flag.NewFlagSet("lp2-activate", flag.ContinueOnError)
	fs.SetOutput(out)
	rawURL := fs.String("url", "", "the gas service's activation URL, https://…/activate")
	chainID := fs.Uint64("chain-id", 0, "the chain the node runs on: 421614 or a local test chain")
	controller := fs.String("controller-address", "", "the deployment's Controller")
	nodeKey := fs.String("node-key", "", "the node's keystore file")
	operatorKey := fs.String("operator-key", "", "the operator's keystore file")
	passwordFile := fs.String("password-file", "", "the file holding both keystores' password")
	timeout := fs.Duration("timeout", 3*time.Minute, "the longest wait for the service's answer")
	if err := fs.Parse(args); err != nil {
		return exitUsage
	}
	say := func(code int, format string, a ...any) int {
		fmt.Fprintf(out, "lp2-activate: "+format+"\n", a...)
		return code
	}
	if fs.NArg() > 0 {
		return say(exitUsage, "unexpected argument %q", fs.Arg(0))
	}
	u, err := checkURL(*rawURL)
	if err != nil {
		return say(exitUsage, "--url: %v", err)
	}
	if _, ok := activation.Networks[*chainID]; !ok {
		return say(exitUsage, "--chain-id %d: test gas is granted only on Arbitrum Sepolia (421614) and local test chains", *chainID)
	}
	ctrl, ok := activation.Address(*controller)
	if !ok {
		return say(exitUsage, "--controller-address %q is not a 0x address", *controller)
	}
	if *nodeKey == "" || *operatorKey == "" || *passwordFile == "" {
		return say(exitUsage, "--node-key, --operator-key and --password-file are required")
	}
	nk, err := chain.LoadKey(*nodeKey, *passwordFile)
	if err != nil {
		return say(exitUsage, "the node key: %v", err)
	}
	opKey, err := chain.LoadKey(*operatorKey, *passwordFile)
	if err != nil {
		return say(exitUsage, "the operator key: %v", err)
	}
	body, node, operator, err := request(*chainID, ctrl, nk, opKey, now().Unix())
	if err != nil {
		return say(exitUsage, "%v", err)
	}
	ctx, cancel := context.WithTimeout(context.Background(), *timeout)
	defer cancel()
	status, answer, err := post(ctx, u, body)
	if err != nil {
		return say(exitLater, "the gas service could not be reached; fund node %s and operator %s directly, or try again later: %v",
			node.Hex(), operator.Hex(), err)
	}
	return report(status, answer, say)
}

// checkURL holds the URL to https, or http on a loopback address.
func checkURL(raw string) (*url.URL, error) {
	u, err := url.Parse(raw)
	if err != nil || u.Host == "" || u.User != nil || u.Fragment != "" {
		return nil, fmt.Errorf("%q is not an http(s) URL with a host", raw)
	}
	switch u.Scheme {
	case "https":
		return u, nil
	case "http":
		if loopback(u.Hostname()) {
			return u, nil
		}
		return nil, fmt.Errorf("%q is plain http; only https is accepted, except on a loopback address", raw)
	}
	return nil, fmt.Errorf("%q is not an http(s) URL", raw)
}

func loopback(host string) bool {
	if host == "localhost" {
		return true
	}
	ip := net.ParseIP(host)
	return ip != nil && ip.IsLoopback()
}

// request is the signed body, and the two addresses it names.
func request(chainID uint64, controller common.Address, nodeKey, operatorKey *ecdsa.PrivateKey, issuedAt int64) ([]byte, common.Address, common.Address, error) {
	node, operator := crypto.PubkeyToAddress(nodeKey.PublicKey), crypto.PubkeyToAddress(operatorKey.PublicKey)
	if node == operator {
		return nil, node, operator, errors.New("the node key and the operator key are the same key")
	}
	msg := activation.Message(chainID, controller, node, operator, issuedAt)
	ns, err := activation.Sign(nodeKey, msg)
	if err != nil {
		return nil, node, operator, err
	}
	opSig, err := activation.Sign(operatorKey, msg)
	if err != nil {
		return nil, node, operator, err
	}
	body, err := json.Marshal(activation.Request{
		ChainID: chainID, Controller: strings.ToLower(controller.Hex()),
		Node: strings.ToLower(node.Hex()), Operator: strings.ToLower(operator.Hex()), IssuedAt: issuedAt,
		NodeSignature: hexutil.Encode(ns), OperatorSignature: hexutil.Encode(opSig),
	})
	return body, node, operator, err
}

// post sends the body and reads at most 16 KiB of the answer, following
// no redirect.
func post(ctx context.Context, u *url.URL, body []byte) (int, map[string]any, error) {
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, u.String(), bytes.NewReader(body))
	if err != nil {
		return 0, nil, err
	}
	req.Header.Set("Content-Type", "application/json")
	client := &http.Client{CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
	resp, err := client.Do(req)
	if err != nil {
		return 0, nil, err
	}
	defer resp.Body.Close()
	var answer map[string]any
	if err := json.NewDecoder(io.LimitReader(resp.Body, 16<<10)).Decode(&answer); err != nil {
		return resp.StatusCode, nil, fmt.Errorf("the answer (HTTP %d) is not JSON: %w", resp.StatusCode, err)
	}
	return resp.StatusCode, answer, nil
}

// report prints the service's answer and gives the exit code.
func report(status int, answer map[string]any, say func(int, string, ...any) int) int {
	str := func(k string) string { s, _ := answer[k].(string); return clean(s) }
	switch {
	case status == http.StatusOK:
		return say(exitDone, "%s: %s", str("status"), str("detail"))
	case status == http.StatusAccepted:
		return say(exitLater, "%s: %s", str("status"), str("detail"))
	case status >= 400 && status < 500 && status != http.StatusTooManyRequests && status != http.StatusRequestTimeout:
		return say(exitRefused, "refused %s: %s", str("code"), str("detail"))
	default:
		return say(exitLater, "not now (HTTP %d) %s: %s", status, str("code"), str("detail"))
	}
}

// clean keeps the service's text to one printable line of at most 300
// bytes.
func clean(s string) string {
	s = strings.Map(func(r rune) rune {
		if r < ' ' || r == 0x7f {
			return ' '
		}
		return r
	}, s)
	if len(s) > 300 {
		s = s[:300]
	}
	return s
}
