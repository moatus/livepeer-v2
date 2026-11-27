package main

import (
	"context"
	"math/big"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/ethereum/go-ethereum/common"
)

var (
	holderOne = common.HexToAddress("0xd1")
	holderTwo = common.HexToAddress("0xd2")
	holderBad = common.HexToAddress("0xd3")
)

// A node's page lists every holder the ledger's events pair with it, by
// name and simulated mark, with the bond the StakeLedger's bondAt gives for
// the page's round. Holder one bonds 100 LPT to node 0xa1 and in round 3
// moves all of it to 0xa3; holder two bonds 50 LPT and in round 3 unbonds
// all of it. The transfer is listed at 0xa3 from the round it starts; a
// holder whose bond falls to zero is still named. A holder whose bond is
// not read is listed with no amount and a reason, not with 0. The node's
// own bond is not listed again.
func TestANodeListsItsHolders(t *testing.T) {
	lpt := func(v int64) *big.Int { return new(big.Int).Mul(big.NewInt(v), big.NewInt(1_000_000_000_000_000_000)) }
	f := newFake()
	// The StakeLedger's answers: in round 3 the transfer and the unbond still
	// count at 0xa1; by round 5 the transfer has arrived and the unbond stopped.
	f.bonds = map[bondKey]*big.Int{{holderOne, nodeAt, 3}: lpt(100), {holderTwo, nodeAt, 3}: lpt(50),
		{holderBad, nodeAt, 3}: lpt(7), {holderOne, validatorAt, 5}: lpt(100)}
	f.bondFails = map[common.Address]bool{}
	f.logs = append(f.logs, registered(nodeAt, 110), registered(validatorAt, 111), started(1, 120),
		event(ledgerAt, "Bonded", 130, nodeAt, nodeAt, lpt(1000), u(2)),
		event(ledgerAt, "Bonded", 131, holderOne, nodeAt, lpt(100), u(2)),
		event(ledgerAt, "Bonded", 132, holderTwo, nodeAt, lpt(50), u(2)),
		event(ledgerAt, "Bonded", 133, holderBad, nodeAt, lpt(7), u(2)),
		started(2, 200), started(3, 300),
		event(ledgerAt, "TransferStarted", 310, holderOne, nodeAt, validatorAt, lpt(100), u(5)),
		event(ledgerAt, "Unbonded", 320, holderTwo, nodeAt, lpt(50), u(5)),
		started(4, 400), started(5, 500))
	labels := filepath.Join(t.TempDir(), "labels.json")
	os.WriteFile(labels, []byte(`{"accounts": {"`+holderOne.Hex()+`": {"name": "holder-one", "simulated": true}, "`+
		holderTwo.Hex()+`": {"name": "holder-two", "simulated": true}, "`+holderBad.Hex()+`": {"name": "holder-bad", "simulated": true}}}`), 0o644)
	cfg := testConfig
	cfg.labels = labels
	e := newTestExplorer(t, f, cfg)
	h := handler(e)

	// A row is a holder's name and its bond in whole LPT, -1 for unread.
	type row struct {
		name string
		lpt  int64
	}
	at := func(round, head uint64) {
		t.Helper()
		f.round, f.head = round, head
		e.cycle(context.Background())
	}
	listed := func(node common.Address, want ...row) {
		t.Helper()
		doc, _ := e.served().nodeDoc(node)
		var got []row
		for _, x := range *doc.Holders {
			if x.Label == nil || !x.Simulated {
				t.Errorf("round %d, %s: holder %s unnamed or unmarked", f.round, node.Hex(), x.Address.Hex())
				continue
			}
			r := row{*x.Label, -1}
			if x.Bond != nil {
				r.lpt = new(big.Int).Div(x.Bond.big(), lpt(1)).Int64()
			}
			got = append(got, r)
		}
		if len(got) != len(want) {
			t.Fatalf("round %d, %s: holders %v, want %v", f.round, node.Hex(), got, want)
		}
		for i := range want {
			if got[i] != want[i] {
				t.Errorf("round %d, %s: holders %v, want %v", f.round, node.Hex(), got, want)
			}
		}
	}

	at(3, 350) // the transfer and the unbond ran in round 3: both still count at 0xa1
	listed(nodeAt, row{"holder-one", 100}, row{"holder-two", 50}, row{"holder-bad", 7})
	listed(validatorAt, row{"holder-one", 0})
	page := get(t, h, "/orchestrators/"+nodeAt.Hex())
	if !strings.Contains(page, `<td>holder-two <span class="mono dim" title="`+holderTwo.Hex()+`">`) ||
		!strings.Contains(page, `<span class="badge sim">simulated</span></td><td class="n">50 LPT</td>`) {
		t.Errorf("the node's page does not name holder two with 50 LPT:\n%s", page)
	}

	f.bondFails[holderBad] = true
	at(5, 550) // the transfer has arrived, the unbond stopped counting; holder-bad's bond is not read
	listed(nodeAt, row{"holder-one", 0}, row{"holder-two", 0}, row{"holder-bad", -1})
	listed(validatorAt, row{"holder-one", 100})
	doc, _ := e.served().nodeDoc(nodeAt)
	reason := false
	for _, u := range doc.Unavailable {
		reason = reason || strings.Contains(u, "the bond this round of "+holderBad.Hex())
	}
	if !reason {
		t.Errorf("no reason for the unread bond: %v", doc.Unavailable)
	}
}
