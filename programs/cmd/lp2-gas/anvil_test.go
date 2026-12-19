package main

import (
	"bytes"
	"context"
	"crypto/ecdsa"
	"fmt"
	"math/big"
	"net"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/ethereum/go-ethereum/accounts/keystore"
	"github.com/ethereum/go-ethereum/common"
	"github.com/ethereum/go-ethereum/common/hexutil"
	"github.com/ethereum/go-ethereum/crypto"
	"github.com/ethereum/go-ethereum/ethclient"
	"github.com/ethereum/go-ethereum/rpc"
)

// Pick a free loopback port immediately before starting each child. Fixed
// ports can belong to another rehearsal or to an outbound connection.
func testPort(t *testing.T) int {
	t.Helper()
	l, err := net.Listen("tcp4", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	port := l.Addr().(*net.TCPAddr).Port
	if err := l.Close(); err != nil {
		t.Fatal(err)
	}
	return port
}

// syncBuffer is a log the service writes while the test reads it.
type syncBuffer struct {
	mu sync.Mutex
	b  bytes.Buffer
}

func (s *syncBuffer) Write(p []byte) (int, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.b.Write(p)
}

func (s *syncBuffer) String() string {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.b.String()
}

func waitPort(t *testing.T, port int) {
	t.Helper()
	for i := 0; i < 200; i++ {
		if c, err := net.Dial("tcp", fmt.Sprintf("127.0.0.1:%d", port)); err == nil {
			c.Close()
			return
		}
		time.Sleep(50 * time.Millisecond)
	}
	t.Fatalf("nothing listens on port %d", port)
}

func writeKey(t *testing.T, dir, name string) (string, *ecdsa.PrivateKey) {
	k, err := crypto.GenerateKey()
	if err != nil {
		t.Fatal(err)
	}
	blob, err := keystore.EncryptKey(&keystore.Key{Address: crypto.PubkeyToAddress(k.PublicKey), PrivateKey: k},
		"throwaway", 1<<4, 1) // a throwaway key: the cheapest scrypt
	if err != nil {
		t.Fatal(err)
	}
	p := filepath.Join(dir, name)
	if err := os.WriteFile(p, blob, 0o600); err != nil {
		t.Fatal(err)
	}
	return p, k
}

// TestAnvilDryRun runs the two programs, built, against a local Anvil
// chain with throwaway keys: a grant, the same pair again, a swapped pair,
// a restart while a transfer is in flight and its broadcast lost, and a
// pause for low funds and its resumption. It needs anvil on PATH.
func TestAnvilDryRun(t *testing.T) {
	anvil, err := exec.LookPath("anvil")
	if err != nil {
		t.Skip("anvil is not on PATH")
	}
	if testing.Short() {
		t.Skip("-short")
	}
	dir := t.TempDir()
	bin := filepath.Join(dir, "bin")
	for _, p := range []string{"lp2-gas", "lp2-activate"} {
		out, err := exec.Command("go", "build", "-o", filepath.Join(bin, p), "lp2core/programs/cmd/"+p).CombinedOutput()
		if err != nil {
			t.Fatalf("build %s: %v\n%s", p, err, out)
		}
	}
	anvilPort := testPort(t)
	chainCmd := exec.Command(anvil, "--host", "127.0.0.1", "--port", fmt.Sprint(anvilPort), "--chain-id", "31337", "--silent")
	chainCmd.Stderr = os.Stderr
	if err := chainCmd.Start(); err != nil {
		t.Fatal(err)
	}
	defer func() { chainCmd.Process.Kill(); chainCmd.Wait() }()
	waitPort(t, anvilPort)
	rpcURL := fmt.Sprintf("http://127.0.0.1:%d", anvilPort)
	ctx := context.Background()
	rc, err := rpc.Dial(rpcURL)
	if err != nil {
		t.Fatal(err)
	}
	ec := ethclient.NewClient(rc)
	call := func(method string, args ...any) {
		t.Helper()
		if err := rc.CallContext(ctx, nil, method, args...); err != nil {
			t.Fatalf("%s: %v", method, err)
		}
	}
	// A stand-in Controller: code that answers every call with the
	// address 0x…01, so getContract("BondingManager") names a contract.
	ctrl := common.HexToAddress("0x00000000000000000000000000000000000c0c0c")
	call("anvil_setCode", ctrl, "0x600160005260206000f3")

	keys := filepath.Join(dir, "keys")
	os.MkdirAll(keys, 0o700)
	password := filepath.Join(keys, "password")
	os.WriteFile(password, []byte("throwaway\n"), 0o600)
	gasFile, gasKey := writeKey(t, keys, "gas.json")
	gasAddr := crypto.PubkeyToAddress(gasKey.PublicKey)
	setBalance := func(a common.Address, wei *big.Int) { call("anvil_setBalance", a, hexutil.EncodeBig(wei)) }
	setBalance(gasAddr, big.NewInt(10_000_000_000_000_000)) // 0.01 ETH
	deployer := common.HexToAddress("0x00000000000000000000000000000000000d0d0d")
	manifest := filepath.Join(dir, "deployment.json")
	os.WriteFile(manifest, []byte(fmt.Sprintf(`{"contracts":[{"contract":"Controller","address":"%s"}],"deployment":{"chain_id":31337,"deployer":"%s"}}`,
		ctrl.Hex(), deployer.Hex())), 0o600)
	state := filepath.Join(dir, "state")

	var svc *exec.Cmd
	var gasPort int
	logs := &syncBuffer{}
	start := func() {
		t.Helper()
		gasPort = testPort(t)
		svc = exec.Command(filepath.Join(bin, "lp2-gas"), "--listen", fmt.Sprintf("127.0.0.1:%d", gasPort), "--rpc-url", rpcURL,
			"--chain-id", "31337", "--controller-address", ctrl.Hex(), "--deployment", manifest,
			"--keystore-file", gasFile, "--keystore-password-file", password, "--state-dir", state,
			"--receipt-timeout", "1s", "--request-timeout", "8s", "--poll", "500ms", "--per-client", "10")
		svc.Stdout, svc.Stderr = logs, logs
		if err := svc.Start(); err != nil {
			t.Fatal(err)
		}
		waitPort(t, gasPort)
	}
	kill := func() {
		svc.Process.Kill()
		svc.Wait()
	}
	defer func() {
		if svc.ProcessState == nil {
			kill()
		}
		if t.Failed() {
			t.Logf("lp2-gas log:\n%s", logs.String())
		}
	}()
	type keyPair struct {
		node, operator string
		n, o           common.Address
	}
	newPair := func(name string) keyPair {
		nf, nk := writeKey(t, keys, name+"-node.json")
		of, ok := writeKey(t, keys, name+"-operator.json")
		return keyPair{nf, of, crypto.PubkeyToAddress(nk.PublicKey), crypto.PubkeyToAddress(ok.PublicKey)}
	}
	activate := func(node, operator string) (int, string) {
		cmd := exec.Command(filepath.Join(bin, "lp2-activate"), "--url", fmt.Sprintf("http://127.0.0.1:%d/activate", gasPort),
			"--chain-id", "31337", "--controller-address", ctrl.Hex(), "--node-key", node, "--operator-key", operator,
			"--password-file", password, "--timeout", "20s")
		out, _ := cmd.CombinedOutput()
		return cmd.ProcessState.ExitCode(), strings.TrimSpace(string(out))
	}
	grant := big.NewInt(250_000_000_000_000)
	holds := func(a common.Address, want *big.Int) {
		t.Helper()
		got, err := ec.BalanceAt(ctx, a, nil)
		if err != nil {
			t.Fatal(err)
		}
		if got.Cmp(want) != 0 {
			t.Errorf("%s holds %s wei, want %s", a, got, want)
		}
	}
	sentCount := func(want uint64) {
		t.Helper()
		n, err := ec.NonceAt(ctx, gasAddr, nil)
		if err != nil {
			t.Fatal(err)
		}
		if n != want {
			t.Errorf("the gas key has sent %d transactions, want %d", n, want)
		}
	}

	// The deployer's key is refused at start.
	deployerManifest := filepath.Join(dir, "deployer.json")
	os.WriteFile(deployerManifest, []byte(fmt.Sprintf(`{"contracts":[{"contract":"Controller","address":"%s"}],"deployment":{"chain_id":31337,"deployer":"%s"}}`,
		ctrl.Hex(), gasAddr.Hex())), 0o600)
	out, err := exec.Command(filepath.Join(bin, "lp2-gas"), "--rpc-url", rpcURL, "--chain-id", "31337", "--controller-address", ctrl.Hex(),
		"--deployment", deployerManifest, "--keystore-file", gasFile, "--keystore-password-file", password, "--state-dir", state).CombinedOutput()
	if err == nil || !strings.Contains(string(out), "deployment key") {
		t.Errorf("started with the deployer's key: %v %s", err, out)
	}

	start()
	a := newPair("a")
	if code, out := activate(a.node, a.operator); code != 0 || !strings.Contains(out, "granted") {
		t.Fatalf("first activation: exit %d: %s", code, out)
	}
	holds(a.n, grant)
	holds(a.o, grant)
	sentCount(2)
	if code, out := activate(a.node, a.operator); code != 0 {
		t.Errorf("same pair again: exit %d: %s", code, out)
	}
	if code, out := activate(a.operator, a.node); code != 1 || !strings.Contains(out, "ALREADY_USED") {
		t.Errorf("swapped pair: exit %d: %s", code, out)
	}
	sentCount(2)

	// A transfer in flight when the service stops, and its broadcast lost.
	call("evm_setAutomine", false)
	b := newPair("b")
	if code, out := activate(b.node, b.operator); code != 2 || !strings.Contains(out, "pending") {
		t.Errorf("unmined: exit %d: %s", code, out)
	}
	kill()
	call("anvil_dropAllTransactions")
	call("evm_setAutomine", true)
	start()
	if code, out := activate(b.node, b.operator); code != 0 || !strings.Contains(out, "granted") {
		t.Errorf("after restart: exit %d: %s", code, out)
	}
	holds(b.n, grant)
	holds(b.o, grant)
	sentCount(4)
	if !strings.Contains(logs.String(), "sent again") {
		t.Error("the restarted service did not send the lost transfer again")
	}

	// Refusals hold across a restart.
	kill()
	start()
	if code, out := activate(b.operator, a.node); code != 1 || !strings.Contains(out, "ALREADY_USED") {
		t.Errorf("after restart, a used key: exit %d: %s", code, out)
	}

	// Low funds pause, a refill resumes; a funded key is sent nothing.
	low, err := ec.BalanceAt(ctx, gasAddr, nil)
	if err != nil {
		t.Fatal(err)
	}
	setBalance(gasAddr, big.NewInt(100_000_000_000_000))
	c := newPair("c")
	setBalance(c.n, grant)
	if code, out := activate(c.node, c.operator); code != 2 || !strings.Contains(out, "LOW_FUNDS") {
		t.Errorf("low funds: exit %d: %s", code, out)
	}
	setBalance(gasAddr, low)
	if code, out := activate(c.node, c.operator); code != 0 || !strings.Contains(out, "granted") {
		t.Errorf("refilled: exit %d: %s", code, out)
	}
	holds(c.n, grant)
	holds(c.o, grant)
	sentCount(5)
	if !strings.Contains(logs.String(), "paused, low funds") || !strings.Contains(logs.String(), "resumed") {
		t.Error("the log shows no pause and resumption")
	}
	if !t.Failed() {
		t.Logf("lp2-gas log:\n%s", logs.String())
	}
}
