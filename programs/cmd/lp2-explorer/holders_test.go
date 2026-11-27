package main

import (
	"context"
	"math/big"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/ethereum/go-ethereum/common"

	"lp2core/programs/index"
)

// bondAt is holder's bond with node in round r as the StakeLedger counts
// it, from the ledger's events among the fake's logs: a bond or a rebond
// counts from its fromRound; a transfer leaves the old node and reaches
// the new one in its arrival round; an unbond stops counting in the round
// after the one it ran in, the round of the last RoundStarted before it.
func (f *fakeChain) bondAt(holder, node common.Address, r uint64) *big.Int {
	sum, ranIn := new(big.Int), uint64(0)
	for _, l := range f.logs {
		if l.Topics[0] == index.ABI.Events["RoundStarted"].ID {
			ranIn = new(big.Int).SetBytes(l.Topics[1].Bytes()).Uint64()
			continue
		}
		if l.Address != ledgerAt || common.BytesToAddress(l.Topics[1].Bytes()) != holder {
			continue
		}
		ev, err := index.ABI.EventByID(l.Topics[0])
		if err != nil {
			panic(err)
		}
		data, err := ev.Inputs.NonIndexed().Unpack(l.Data)
		if err != nil {
			panic(err)
		}
		amount, round := data[0].(*big.Int), data[1].(*big.Int).Uint64()
		at := func(i int) bool { return common.BytesToAddress(l.Topics[i].Bytes()) == node }
		switch ev.Name {
		case "Bonded", "Rebonded":
			if at(2) && r >= round {
				sum.Add(sum, amount)
			}
		case "Unbonded":
			if at(2) && r > ranIn {
				sum.Sub(sum, amount)
			}
		case "TransferStarted":
			if at(2) && r >= round {
				sum.Sub(sum, amount)
			}
			if at(3) && r >= round {
				sum.Add(sum, amount)
			}
		}
	}
	return sum
}

var (
	holderOne = common.HexToAddress("0xd1")
	holderTwo = common.HexToAddress("0xd2")
	holderBad = common.HexToAddress("0xd3")
)

// A node's page lists every holder the ledger's events pair with it, by
// name and simulated mark, with its bond at the page's round. Holder one
// bonds 100 LPT to node 0xa1 and in round 3 moves all of it to 0xa3,
// arriving in round 5; holder two bonds 50 LPT and in round 3 unbonds all
// of it. The transfer counts at 0xa1 through round 4 and at 0xa3 from
// round 5, and is listed at 0xa3 (0 LPT) from the round it starts; the
// unbond counts at 0xa1 in round 3 and is 0 from round 4, holder two still
// named. A holder whose bond is not read is listed with no amount and a
// reason, not with 0. The node's own bond is not listed again.
func TestANodeListsItsHolders(t *testing.T) {
	lpt := func(v int64) *big.Int { return new(big.Int).Mul(big.NewInt(v), big.NewInt(1_000_000_000_000_000_000)) }
	f := newFake()
	f.ledger, f.bondFails = true, map[common.Address]bool{}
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

	at(4, 450) // the unbond has stopped counting; the transfer has not arrived
	listed(nodeAt, row{"holder-one", 100}, row{"holder-two", 0}, row{"holder-bad", 7})
	listed(validatorAt, row{"holder-one", 0})

	f.bondFails[holderBad] = true
	at(5, 550) // the transfer has arrived; holder-bad's bond is not read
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
