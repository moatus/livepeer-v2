package main

import (
	"bytes"
	"context"
	"crypto/ecdsa"
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"math/big"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/ethereum/go-ethereum/accounts"
	"github.com/ethereum/go-ethereum/accounts/abi"
	"github.com/ethereum/go-ethereum/common"
	"github.com/ethereum/go-ethereum/core/types"
	"github.com/ethereum/go-ethereum/crypto"
)

// needSQLite skips a test that reads a database when the sqlite3 program,
// which this program needs at run time, is not installed.
func needSQLite(t *testing.T) {
	t.Helper()
	if _, err := exec.LookPath("sqlite3"); err != nil {
		t.Skip("not_run: the sqlite3 program is not installed")
	}
}

// nodeMigrations is the pinned node module's own migration folder.
func nodeMigrations(t *testing.T) string {
	t.Helper()
	out, err := exec.Command("go", "list", "-m", "-f", "{{.Dir}}", "github.com/livepeer/node").Output()
	if err != nil {
		t.Fatalf("go list: %v", err)
	}
	return filepath.Join(strings.TrimSpace(string(out)), "orchestrator", "migrations")
}

func TestThePinsAreThePinnedNodesMigrations(t *testing.T) {
	dir := nodeMigrations(t)
	files, _ := filepath.Glob(filepath.Join(dir, "*.sql"))
	if len(files) != len(pinnedMigrations) {
		t.Fatalf("the node has %d migrations, the pins %d", len(files), len(pinnedMigrations))
	}
	for i, m := range pinnedMigrations {
		blob, err := os.ReadFile(filepath.Join(dir, m.Filename))
		if err != nil {
			t.Fatal(err)
		}
		if sum := sha256.Sum256(blob); hex.EncodeToString(sum[:]) != m.SHA256 || m.Version != i+1 {
			t.Errorf("pin %d does not match the node's %s", m.Version, m.Filename)
		}
	}
}

// --- the fixture: the node's own schema, and tickets signed as a payer signs

var (
	node      = common.HexToAddress("0x00000000000000000000000000000000000a11ce")
	broker    = common.HexToAddress("0x0000000000000000000000000000000000b40c3e")
	rounds    = common.HexToAddress("0x000000000000000000000000000000000000c10c")
	ctrl      = common.HexToAddress("0x00000000000000000000000000000000000c0de0")
	roundHash = common.HexToHash("0x1111111111111111111111111111111111111111111111111111111111111111")
	maxProb   = new(big.Int).Sub(new(big.Int).Lsh(big.NewInt(1), 256), big.NewInt(1))
)

type row struct {
	seq       int64
	payer     *ecdsa.PrivateKey
	signer    *ecdsa.PrivateKey // nil: the payer
	recipient common.Address
	face      *big.Int
	prob      *big.Int
	nonce     uint32
	rand      []byte
	randHash  common.Hash // zero: the rand's
	round     int64
	rHash     common.Hash
	expiry    int64
	phase     string // "" none
	withTx    bool
}

// good is a winning ticket from payer at seq that passes every check.
func good(payer *ecdsa.PrivateKey, seq int64) row {
	r := make([]byte, 32)
	r[31] = byte(seq)
	r[0] = 7
	return row{seq: seq, payer: payer, recipient: node, face: big.NewInt(1_000_000), prob: maxProb,
		nonce: uint32(seq), rand: r, round: 10, rHash: roundHash, expiry: 100}
}

// fields is the row's stored values, and its ticket hash, computed here
// as the Broker computes it.
func (r row) fields() (hash common.Hash, sig []byte, randHash common.Hash) {
	randHash = r.randHash
	if randHash == (common.Hash{}) {
		randHash = crypto.Keccak256Hash(common.LeftPadBytes(r.rand, 32))
	}
	aux := append(common.LeftPadBytes(big.NewInt(r.round).Bytes(), 32), r.rHash.Bytes()...)
	hash = crypto.Keccak256Hash(r.recipient.Bytes(), crypto.PubkeyToAddress(r.payer.PublicKey).Bytes(),
		common.LeftPadBytes(r.face.Bytes(), 32), common.LeftPadBytes(r.prob.Bytes(), 32),
		common.LeftPadBytes(big.NewInt(int64(r.nonce)).Bytes(), 32), randHash.Bytes(), aux)
	signer := r.signer
	if signer == nil {
		signer = r.payer
	}
	sig, err := crypto.Sign(accounts.TextHash(hash.Bytes()), signer)
	if err != nil {
		panic(err)
	}
	sig[64] += 27
	return hash, sig, randHash
}

func fixture(t *testing.T, rows ...row) string {
	t.Helper()
	needSQLite(t)
	dir := t.TempDir()
	var sql strings.Builder
	for _, m := range pinnedMigrations {
		blob, err := os.ReadFile(filepath.Join(nodeMigrations(t), m.Filename))
		if err != nil {
			t.Fatal(err)
		}
		up, _, _ := strings.Cut(strings.SplitN(string(blob), "-- UP", 2)[1], "-- DOWN")
		sql.WriteString(up)
	}
	sql.WriteString("CREATE TABLE migrations (version INTEGER PRIMARY KEY, filename TEXT NOT NULL UNIQUE, sha256 TEXT NOT NULL, applied_at_ms INTEGER NOT NULL) STRICT;\n")
	for _, m := range pinnedMigrations {
		fmt.Fprintf(&sql, "INSERT INTO migrations VALUES(%d,'%s','%s',1);\n", m.Version, m.Filename, m.SHA256)
	}
	for _, r := range rows {
		_, sig, randHash := r.fields()
		txHash := "NULL"
		if r.withTx {
			txHash = fmt.Sprintf("'0x%064x'", r.seq)
		}
		fmt.Fprintf(&sql, "INSERT INTO winning_tickets(seq,payer_address,recipient,face_value,win_prob,ticket_nonce,recipient_rand,recipient_rand_hash,sig,creation_round,creation_round_block_hash,params_expiration_block,enqueued_at,tx_hash) VALUES(%d,'%s','%s',X'%x',X'%x',%d,X'%x','%s',X'%x',%d,'%s','%d','2026-12-18T00:00:00Z',%s);\n",
			r.seq, crypto.PubkeyToAddress(r.payer.PublicKey).Hex(), r.recipient.Hex(), r.face.Bytes(), r.prob.Bytes(), r.nonce,
			r.rand, randHash.Hex(), sig, r.round, r.rHash.Hex(), r.expiry, txHash)
		if r.phase != "" {
			fmt.Fprintf(&sql, "INSERT INTO redemption_attempts(sig,attempted_at,phase) VALUES(X'%x','2026-12-18T00:00:00Z','%s');\n", sig, r.phase)
		}
		if r.withTx {
			fmt.Fprintf(&sql, "INSERT INTO redemption_transactions(hash,sig,root_hash,raw_transaction,redeemer_address,nonce,phase,prepared_at) VALUES(%s,X'%x',%s,X'00','%s','1','mined','2026-12-18T00:00:00Z');\n",
				txHash, sig, txHash, node.Hex())
		}
	}
	path := filepath.Join(dir, "payments.sqlite")
	cmd := exec.Command("sqlite3", path)
	cmd.Stdin = strings.NewReader("PRAGMA journal_mode=WAL;\n" + sql.String())
	if out, err := cmd.CombinedOutput(); err != nil {
		t.Fatalf("fixture: %v: %s", err, out)
	}
	if err := os.Chmod(path, 0o600); err != nil {
		t.Fatal(err)
	}
	return path
}

// --- a chain that answers as the Broker would, for the tests only

type fakeChain struct {
	latest, final head
	round         *big.Int
	usedLatest    map[common.Hash]bool
	usedFinal     map[common.Hash]bool
	nonce, pend   uint64
	balance       *big.Int
	base, tip     *big.Int
	gas           uint64
	refuse        string
	revert, noLog bool
	sent          []*types.Transaction
	receipts      map[common.Hash]*types.Receipt
	brokerNamed   common.Address
	usedReads     int // usedTickets reads at the newest block
}

func newChain() *fakeChain {
	return &fakeChain{
		latest:     head{Number: big.NewInt(5000), Hash: common.HexToHash("0xaa"), L1: big.NewInt(150), HasL1: true},
		final:      head{Number: big.NewInt(4000), Hash: common.HexToHash("0xbb"), L1: big.NewInt(120)},
		round:      big.NewInt(11),
		usedLatest: map[common.Hash]bool{}, usedFinal: map[common.Hash]bool{},
		balance: big.NewInt(1e15), base: big.NewInt(1e8), tip: big.NewInt(0), gas: 200_000,
		receipts: map[common.Hash]*types.Receipt{}, brokerNamed: broker,
	}
}

func (c *fakeChain) ChainID(context.Context) (*big.Int, error) { return big.NewInt(421614), nil }

func (c *fakeChain) Head(_ context.Context, tag string) (head, error) {
	if tag == "finalized" {
		return c.final, nil
	}
	return c.latest, nil
}

func (c *fakeChain) Call(_ context.Context, at common.Hash, to common.Address, method string, args ...any) ([]any, error) {
	switch method {
	case "getContract":
		switch args[0].(common.Hash) {
		case crypto.Keccak256Hash([]byte("TicketBroker")):
			return []any{c.brokerNamed}, nil
		case crypto.Keccak256Hash([]byte("RoundsManager")):
			return []any{rounds}, nil
		}
		return []any{common.Address{}}, nil
	case "currentRound":
		return []any{c.round}, nil
	case "blockHashForRound":
		if args[0].(*big.Int).Int64() == 10 {
			return []any{[32]byte(roundHash)}, nil
		}
		return []any{[32]byte{}}, nil
	case "usedTickets":
		if to != broker {
			return nil, fmt.Errorf("usedTickets asked of %s", to)
		}
		h := args[0].(common.Hash)
		if at == c.final.Hash {
			return []any{c.usedFinal[h]}, nil
		}
		c.usedReads++
		return []any{c.usedLatest[h]}, nil
	}
	return nil, fmt.Errorf("unexpected %s", method)
}

// brokerHash unpacks a redemption and hashes its ticket as the Broker does.
func brokerHash(data []byte) common.Hash {
	m := parsedABI.Methods["redeemWinningTicket"]
	out, err := m.Inputs.Unpack(data[4:])
	if err != nil {
		panic(err)
	}
	var tk brokerTicket
	tk = *abi.ConvertType(out[0], new(brokerTicket)).(*brokerTicket)
	return crypto.Keccak256Hash(tk.Recipient.Bytes(), tk.Sender.Bytes(), common.LeftPadBytes(tk.FaceValue.Bytes(), 32),
		common.LeftPadBytes(tk.WinProb.Bytes(), 32), common.LeftPadBytes(tk.SenderNonce.Bytes(), 32), tk.RecipientRandHash[:], tk.AuxData)
}

func (c *fakeChain) Simulate(_ context.Context, _, _ common.Address, data []byte) (string, error) {
	if c.usedLatest[brokerHash(data)] {
		return "TICKET_USED", nil
	}
	return c.refuse, nil
}
func (c *fakeChain) Estimate(context.Context, common.Address, common.Address, []byte) (uint64, error) {
	return c.gas, nil
}
func (c *fakeChain) Nonces(context.Context, common.Address) (uint64, uint64, error) {
	return c.nonce, c.pend, nil
}
func (c *fakeChain) Balance(context.Context, common.Address) (*big.Int, error) { return c.balance, nil }
func (c *fakeChain) Fees(context.Context) (*big.Int, *big.Int, error)          { return c.base, c.tip, nil }

func (c *fakeChain) SendTransaction(_ context.Context, tx *types.Transaction) error {
	c.sent = append(c.sent, tx)
	r := &types.Receipt{Status: types.ReceiptStatusSuccessful, TxHash: tx.Hash(), BlockNumber: big.NewInt(5001)}
	if c.revert {
		r.Status = types.ReceiptStatusFailed
	} else {
		h := brokerHash(tx.Data())
		c.usedLatest[h] = true
		c.nonce++
		c.pend++
		m := parsedABI.Methods["redeemWinningTicket"]
		out, _ := m.Inputs.Unpack(tx.Data()[4:])
		tk := *abi.ConvertType(out[0], new(brokerTicket)).(*brokerTicket)
		ev := parsedABI.Events["FeeSettled"]
		data, _ := ev.Inputs.NonIndexed().Pack(h, tk.FaceValue, big.NewInt(900_000), big.NewInt(100_000), common.HexToAddress("0xfee"))
		if !c.noLog {
			r.Logs = []*types.Log{{Address: broker, Data: data, Topics: []common.Hash{ev.ID, common.BigToHash(c.round),
				common.BytesToHash(tk.Recipient.Bytes()), common.BytesToHash(tk.Sender.Bytes())}}}
		}
	}
	c.receipts[tx.Hash()] = r
	return nil
}

func (c *fakeChain) Receipt(_ context.Context, h common.Hash) (*types.Receipt, error) {
	return c.receipts[h], nil
}

// --- the tests

type world struct {
	payer, other *ecdsa.PrivateKey
	operator     *ecdsa.PrivateKey
}

func newWorld() world {
	k := func() *ecdsa.PrivateKey { k, _ := crypto.GenerateKey(); return k }
	return world{payer: k(), other: k(), operator: k()}
}

func (w world) pass(t *testing.T, c *fakeChain, db string, send bool) (*pass, *bytes.Buffer) {
	var out bytes.Buffer
	cfg := config{chainID: big.NewInt(421614), controller: ctrl, broker: broker, node: node,
		operat: crypto.PubkeyToAddress(w.operator.PublicKey), payers: []common.Address{crypto.PubkeyToAddress(w.payer.PublicKey)},
		database: db, send: send, maxCost: big.NewInt(1e14), keep: big.NewInt(5e13), receiptTimeout: time.Second, poll: time.Millisecond}
	return newPass(cfg, c, w.operator, &out), &out
}

// mined marks a row's ticket used at the newest block and not finalized.
func (c *fakeChain) mined(r row) { h, _, _ := r.fields(); c.usedLatest[h] = true }

func TestADryRunNamesTheTicketHeldBehindAMinedOneAndSendsNothing(t *testing.T) {
	w := newWorld()
	first, second, third, fourth := good(w.payer, 1), good(w.payer, 2), good(w.payer, 3), good(w.payer, 4)
	first.phase, first.withTx = "mined", true
	db := fixture(t, first, second, third, fourth)
	c := newChain()
	c.mined(first)
	c.mined(second) // already redeemed by someone: skipped, not a stop
	p, out := w.pass(t, c, db, false)
	if code := p.run(context.Background()); code != exitOK {
		t.Fatalf("exit %d: %s", code, out)
	}
	h3, _, _ := third.fields()
	if !strings.Contains(out.String(), "row 3 ticket "+h3.Hex()+": would-send (behind row 1") {
		t.Fatalf("row 3 not named:\n%s", out)
	}
	if !strings.Contains(out.String(), "row 2 ticket") || !strings.Contains(out.String(), "already used on chain") {
		t.Fatalf("row 2 not skipped as used:\n%s", out)
	}
	if len(c.sent) != 0 {
		t.Fatal("a dry run sent a transaction")
	}
}

func TestAnAwaitingFinalityTicketBlocksToo(t *testing.T) {
	w := newWorld()
	first, second := good(w.payer, 1), good(w.payer, 2)
	first.phase = "awaiting_finality" // the node found it used, with no transaction of its own
	first.face = big.NewInt(1_250_000)
	second.face = big.NewInt(6_500_000)
	db := fixture(t, first, second)
	c := newChain()
	c.mined(first)
	p, out := w.pass(t, c, db, false)
	p.run(context.Background())
	if !strings.Contains(out.String(), "row 2 ticket") || !strings.Contains(out.String(), "would-send") {
		t.Fatalf("row 2 not named:\n%s", out)
	}
}

func TestEachFailedCheckRefusesTheTicket(t *testing.T) {
	w := newWorld()
	cases := map[string]struct {
		change func(*row)
		want   string
	}{
		"another recipient":         {func(r *row) { r.recipient = common.HexToAddress("0xbad") }, "recipient is not this node"},
		"above sponsor limit":       {func(r *row) { r.face = big.NewInt(10_000_001) }, "face value outside"},
		"below sponsor minimum":     {func(r *row) { r.face = big.NewInt(1) }, "face value outside"},
		"signed by someone else":    {func(r *row) { r.signer = w.other }, "signature is not the payer's"},
		"a random that is not hers": {func(r *row) { r.randHash = common.HexToHash("0x99") }, "random does not match"},
		"a losing ticket":           {func(r *row) { r.prob = big.NewInt(1) }, "does not win"},
		"parameters still live":     {func(r *row) { r.expiry = 151 }, "parameters expire at L1 block 151, now 150"},
		"an expired round":          {func(r *row) { r.round = 8 }, "creation round 8 has expired"},
		"a round hash not the chain's": {func(r *row) {
			r.rHash = common.HexToHash("0x22")
		}, "hash is not the chain's"},
	}
	for name, tc := range cases {
		t.Run(name, func(t *testing.T) {
			first, second := good(w.payer, 1), good(w.payer, 2)
			first.phase = "mined"
			tc.change(&second)
			db := fixture(t, first, second)
			c := newChain()
			c.mined(first)
			p, out := w.pass(t, c, db, true)
			if code := p.run(context.Background()); code != exitOK || len(c.sent) != 0 {
				t.Fatalf("exit %d, sent %d:\n%s", code, len(c.sent), out)
			}
			if !strings.Contains(out.String(), tc.want) {
				t.Fatalf("want %q:\n%s", tc.want, out)
			}
		})
	}
}

func TestNothingIsHeldBackUnlessTheBlockerIsUsedAndNotFinal(t *testing.T) {
	w := newWorld()
	for name, set := range map[string]func(c *fakeChain, h common.Hash){
		"blocker final":          func(c *fakeChain, h common.Hash) { c.usedLatest[h], c.usedFinal[h] = true, true },
		"blocker not on chain":   func(c *fakeChain, h common.Hash) {},
		"another payer's ticket": nil,
	} {
		t.Run(name, func(t *testing.T) {
			first, second := good(w.payer, 1), good(w.payer, 2)
			first.phase = "mined"
			c := newChain()
			if set == nil {
				// The blocked ticket's payer is not on the list.
				first.payer, second.payer = w.other, w.other
				c.mined(first)
			} else {
				h, _, _ := first.fields()
				set(c, h)
			}
			db := fixture(t, first, second)
			p, out := w.pass(t, c, db, true)
			if code := p.run(context.Background()); code != exitOK || len(c.sent) != 0 || strings.Contains(out.String(), "would-send") {
				t.Fatalf("exit %d, sent %d:\n%s", code, len(c.sent), out)
			}
		})
	}
}

func TestWhileTheNodeIsSendingNothingIsSent(t *testing.T) {
	w := newWorld()
	first, second, third := good(w.payer, 1), good(w.payer, 2), good(w.payer, 3)
	first.phase, second.phase = "mined", "submitted"
	db := fixture(t, first, second, third)
	c := newChain()
	c.mined(first)
	p, out := w.pass(t, c, db, true)
	p.run(context.Background())
	if len(c.sent) != 0 || !strings.Contains(out.String(), "the node is sending row 2") {
		t.Fatalf("sent %d:\n%s", len(c.sent), out)
	}
}

// Another redeemer may have used a later ticket before an earlier one.
func TestCatchupFindsAGapBetweenRedeemedTickets(t *testing.T) {
	w := newWorld()
	c := newChain()
	var rows []row
	for seq := int64(1); seq <= 5; seq++ {
		r := good(w.payer, seq)
		if seq == 1 {
			r.phase = "mined"
		}
		if seq != 4 {
			c.mined(r)
		}
		rows = append(rows, r)
	}
	p, out := w.pass(t, c, fixture(t, rows...), true)
	want, _, _ := rows[3].fields()
	if p.run(context.Background()) != exitOK || len(c.sent) != 1 || brokerHash(c.sent[0].Data()) != want {
		t.Fatalf("row 4 was skipped between used tickets: %s", out)
	}
}

// The tickets this program redeems stay unmarked in the node's store,
// ahead of the rest. A pass still finds the first unused one behind any
// number of them, within its bound of Broker reads, and each pass sends
// the next.
func TestEachPassGoesOnPastTicketsAlreadyRedeemed(t *testing.T) {
	w := newWorld()
	first := good(w.payer, 1)
	first.phase = "mined"
	rows := []row{first}
	c := newChain()
	c.mined(first)
	for seq := int64(2); seq <= 241; seq++ {
		r := good(w.payer, seq)
		rows = append(rows, r)
		if seq <= 201 {
			c.mined(r) // redeemed by an earlier pass
		}
	}
	db := fixture(t, rows...)
	for seq := int64(202); seq <= 241; seq++ {
		c.usedReads = 0
		p, out := w.pass(t, c, db, true)
		if code := p.run(context.Background()); code != exitOK || len(c.sent) != int(seq-201) {
			t.Fatalf("pass for row %d: exit %d, sent %d:\n%s", seq, code, len(c.sent), out)
		}
		want, _, _ := rows[seq-1].fields()
		if got := brokerHash(c.sent[len(c.sent)-1].Data()); got != want {
			t.Fatalf("pass for row %d sent another ticket:\n%s", seq, out)
		}
		// Two passes over the list (the pick and its recheck), each within
		// the bound, plus the blocker's read.
		if c.usedReads > 2*maxScan+2 {
			t.Fatalf("pass for row %d read the Broker %d times", seq, c.usedReads)
		}
	}
	p, out := w.pass(t, c, db, true)
	if code := p.run(context.Background()); code != exitOK || len(c.sent) != 40 || !strings.Contains(out.String(), "nothing to do") {
		t.Fatalf("after the last: exit %d, sent %d:\n%s", code, len(c.sent), out)
	}
}

// Rows refused on what the pass already read cost no Broker read, however
// many there are.
func TestRowsRefusedWithoutTheChainDoNotSpendTheBound(t *testing.T) {
	w := newWorld()
	first := good(w.payer, 1)
	first.phase = "mined"
	rows := []row{first}
	for seq := int64(2); seq <= 100; seq++ {
		r := good(w.payer, seq)
		r.round = 8 // expired
		rows = append(rows, r)
	}
	rows = append(rows, good(w.payer, 101))
	c := newChain()
	c.mined(first)
	p, out := w.pass(t, c, fixture(t, rows...), false)
	if code := p.run(context.Background()); code != exitOK || !strings.Contains(out.String(), "row 101 ticket") ||
		!strings.Contains(out.String(), "would-send") {
		t.Fatalf("exit %d:\n%s", code, out)
	}
	if c.usedReads != 2 {
		t.Fatalf("%d Broker reads, want the blocker's and row 101's", c.usedReads)
	}
}

func TestSendRedeemsOneTicketAndNeverTheSameTwice(t *testing.T) {
	w := newWorld()
	first, second, third := good(w.payer, 1), good(w.payer, 2), good(w.payer, 3)
	first.phase, first.withTx = "mined", true
	db := fixture(t, first, second, third)
	before, _ := os.ReadFile(db)
	c := newChain()
	c.mined(first)
	p, out := w.pass(t, c, db, true)
	if code := p.run(context.Background()); code != exitOK || len(c.sent) != 1 {
		t.Fatalf("exit %d, sent %d:\n%s", code, len(c.sent), out)
	}
	h2, sig2, _ := second.fields()
	if brokerHash(c.sent[0].Data()) != h2 || *c.sent[0].To() != broker || c.sent[0].Value().Sign() != 0 {
		t.Fatal("the transaction is not row 2's redemption at the Broker")
	}
	if !strings.Contains(out.String(), "FeeSettled gross 1000000") {
		t.Fatalf("no FeeSettled:\n%s", out)
	}
	// What the node holds secret never reaches the output.
	for _, secret := range []string{hex.EncodeToString(sig2), hex.EncodeToString(second.rand),
		hex.EncodeToString(crypto.FromECDSA(w.operator))} {
		if strings.Contains(strings.ToLower(out.String()), secret) {
			t.Fatal("the output holds a secret")
		}
	}
	// A restart: row 2 is used, so the next pass takes row 3, and the one after none.
	p, out = w.pass(t, c, db, true)
	p.run(context.Background())
	if len(c.sent) != 2 || brokerHash(c.sent[1].Data()) == h2 {
		t.Fatalf("second pass sent %d:\n%s", len(c.sent), out)
	}
	p, out = w.pass(t, c, db, true)
	p.run(context.Background())
	if len(c.sent) != 2 || !strings.Contains(out.String(), "nothing to do") {
		t.Fatalf("third pass sent %d:\n%s", len(c.sent), out)
	}
	after, _ := os.ReadFile(db)
	if !bytes.Equal(before, after) {
		t.Fatal("the database changed")
	}
}

func TestSendRefusesForNow(t *testing.T) {
	w := newWorld()
	cases := map[string]struct {
		set  func(c *fakeChain)
		want string
		code int
	}{
		"a pending operator transaction": {func(c *fakeChain) { c.pend = 1 }, "pending transaction", exitRetry},
		"a low balance":                  {func(c *fakeChain) { c.balance = big.NewInt(9e13) }, "needs", exitRetry},
		"a gas cost above the cap":       {func(c *fakeChain) { c.base = big.NewInt(1e9) }, "above the cap", exitRetry},
		"a refused simulation":           {func(c *fakeChain) { c.refuse = "NOTHING_TO_PAY" }, "would refuse it: NOTHING_TO_PAY", exitFailed},
		"an Arbitrum block with no L1 number": {func(c *fakeChain) {
			c.latest.HasL1, c.latest.L1 = false, c.latest.Number
		}, "reports no l1BlockNumber", exitRetry},
		"another Broker": {func(c *fakeChain) { c.brokerNamed = common.HexToAddress("0x01") }, "could not check", exitRetry},
	}
	for name, tc := range cases {
		t.Run(name, func(t *testing.T) {
			first, second := good(w.payer, 1), good(w.payer, 2)
			first.phase = "mined"
			db := fixture(t, first, second)
			c := newChain()
			c.mined(first)
			tc.set(c)
			p, out := w.pass(t, c, db, true)
			if code := p.run(context.Background()); code != tc.code || len(c.sent) != 0 || !strings.Contains(out.String(), tc.want) {
				t.Fatalf("exit %d, sent %d, want %q:\n%s", code, len(c.sent), tc.want, out)
			}
		})
	}
}

func TestASendThatDoesNotSettleIsAFailure(t *testing.T) {
	w := newWorld()
	for name, set := range map[string]func(c *fakeChain){
		"reverted":      func(c *fakeChain) { c.revert = true },
		"no FeeSettled": func(c *fakeChain) { c.noLog = true },
	} {
		t.Run(name, func(t *testing.T) {
			first, second := good(w.payer, 1), good(w.payer, 2)
			first.phase = "mined"
			db := fixture(t, first, second)
			c := newChain()
			c.mined(first)
			set(c)
			p, out := w.pass(t, c, db, true)
			if code := p.run(context.Background()); code != exitFailed {
				t.Fatalf("exit %d:\n%s", code, out)
			}
		})
	}
}

func TestAnotherSchemaIsRefused(t *testing.T) {
	w := newWorld()
	db := fixture(t, good(w.payer, 1))
	cmd := exec.Command("sqlite3", db, "UPDATE migrations SET sha256='"+strings.Repeat("0", 64)+"' WHERE version=3;")
	if out, err := cmd.CombinedOutput(); err != nil {
		t.Fatalf("%v: %s", err, out)
	}
	if _, err := readStore(context.Background(), db, []common.Address{crypto.PubkeyToAddress(w.payer.PublicKey)}); err == nil ||
		!strings.Contains(err.Error(), "not the pinned one") {
		t.Fatalf("got %v", err)
	}
}

func TestFlags(t *testing.T) {
	base := []string{"--rpc-url", "http://127.0.0.1:1", "--chain-id", "421614", "--controller-address", ctrl.Hex(),
		"--broker-address", broker.Hex(), "--node", node.Hex(), "--keystore-file", "k", "--keystore-password-file", "p",
		"--database", "d", "--payers", "0x00000000000000000000000000000000000000p1"}
	for name, args := range map[string][]string{
		"operator is the node": append(append([]string{}, base...), "--operator", node.Hex()),
		"a bad payer":          append(append([]string{}, base...), "--operator", ctrl.Hex()),
		"no payers":            {"--rpc-url", "x", "--chain-id", "1", "--keystore-file", "k", "--keystore-password-file", "p", "--database", "d"},
	} {
		if _, _, _, err := parse(args, &bytes.Buffer{}); err == nil {
			t.Errorf("%s: accepted", name)
		}
	}
}
