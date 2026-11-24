package main

import (
	"context"
	"encoding/json"
	"math/big"
	"os"
	"path/filepath"
	"slices"
	"strconv"
	"strings"
	"testing"

	"github.com/ethereum/go-ethereum/common"
	"github.com/ethereum/go-ethereum/core/types"
)

// feeSplitCases are the shared examples' fee-split cases, from the newest
// examples file.
func feeSplitCases(t *testing.T) (params map[string]string, cases []feeSplit) {
	files, _ := filepath.Glob("../../../vectors/october-main-text-v*.json")
	version := func(f string) int {
		v, _ := strconv.Atoi(strings.TrimSuffix(strings.TrimPrefix(filepath.Base(f), "october-main-text-v"), ".json"))
		return v
	}
	slices.SortFunc(files, func(a, b string) int { return version(a) - version(b) })
	if len(files) == 0 {
		t.Fatal("no shared examples found")
	}
	var doc struct {
		Parameters map[string]string `json:"parameters"`
		Cases      []json.RawMessage `json:"cases"`
	}
	raw, err := os.ReadFile(files[len(files)-1])
	if err != nil {
		t.Fatal(err)
	}
	if err := json.Unmarshal(raw, &doc); err != nil {
		t.Fatal(err)
	}
	for _, raw := range doc.Cases {
		var kind struct{ Kind string }
		if err := json.Unmarshal(raw, &kind); err != nil {
			t.Fatal(err)
		}
		if kind.Kind != "fee-split" {
			continue
		}
		var c feeSplit
		if err := json.Unmarshal(raw, &c); err != nil {
			t.Fatal(err)
		}
		cases = append(cases, c)
	}
	if len(cases) == 0 {
		t.Fatal("no fee-split case in the newest shared examples")
	}
	return doc.Parameters, cases
}

type feeSplit struct {
	ID     string `json:"id"`
	Inputs struct {
		Gross string            `json:"gross_micro_usdc"`
		Kept  string            `json:"kept_millionths"`
		Bonds map[string]string `json:"bonds_wei"`
	} `json:"inputs"`
	Expected struct {
		Network  string            `json:"network_micro_usdc"`
		Node     string            `json:"node_micro_usdc"`
		Payout   string            `json:"payout_micro_usdc"`
		Pot      string            `json:"pot_micro_usdc"`
		Parts    map[string]string `json:"parts_micro_usdc"`
		Released string            `json:"released_micro_usdc"`
		Left     string            `json:"left_micro_usdc"`
	} `json:"expected"`
}

// The explorer's figures for a recorded fee-share log equal the shared
// examples': for each fee-split case, the Broker's events of its ticket in
// round 11, with the share set from round 11, each holder's withdrawal of
// its part and the release of a stakeless pot, each carrying the case's
// figures, and a decoy from another contract. The node's page shows the case's share, pot, parts and release,
// its fees and node and network amounts; the node's payout from the ticket
// (its amount less the pot) and what is left in the pot (the pot less the
// parts and the release) are the case's. A later share shows as counting
// from its round.
func TestFeeShareFiguresAreTheSharedExamples(t *testing.T) {
	params, cases := feeSplitCases(t)
	num := func(s string) *big.Int { v, _ := new(big.Int).SetString(s, 10); return v }
	for _, c := range cases {
		holders := slices.Sorted(func(yield func(string) bool) {
			for h := range c.Inputs.Bonds {
				if !yield(h) {
					return
				}
			}
		})
		at := map[string]common.Address{}
		for i, h := range holders {
			at[h] = common.BigToAddress(big.NewInt(int64(0xd1 + i)))
		}
		ticket := [32]byte{0x7e}
		kept, def := num(c.Inputs.Kept), num(params["default_fee_share_millionths"])
		logs := []types.Log{registered(nodeAt, 110), started(11, 900)}
		if kept.Cmp(def) != 0 {
			logs = append(logs, event(brokerAt, "FeeShareSet", 890, nodeAt, kept, u(11)))
		}
		logs = append(logs, event(brokerAt, "FeeSettled", 910, u(11), nodeAt, payerAt, ticket, num(c.Inputs.Gross),
			num(c.Expected.Node), num(c.Expected.Network), payoutAt))
		if kept.Cmp(def) != 0 {
			logs = append(logs, event(brokerAt, "FeeShared", 910, u(11), nodeAt, ticket, kept, num(c.Expected.Pot)))
		}
		// The same event from another contract the index reads is not the
		// Broker's, and adds nothing.
		logs = append(logs, event(claimsAt, "FeeShared", 911, u(11), nodeAt, ticket, kept, num(c.Inputs.Gross)), started(12, 990))
		for _, h := range holders {
			logs = append(logs, event(brokerAt, "FeesWithdrawn", 991, at[h], nodeAt, []*big.Int{u(11)}, num(c.Expected.Parts[h])))
		}
		if len(holders) == 0 && num(c.Expected.Pot).Sign() > 0 {
			logs = append(logs, event(brokerAt, "FeePotsReleased", 992, nodeAt, []*big.Int{u(11)}, num(c.Expected.Released), payoutAt))
		}
		logs = append(logs, event(brokerAt, "FeeShareSet", 993, nodeAt, def, u(13)))
		f := newFake()
		f.logs = logs
		e := newTestExplorer(t, f, testConfig)
		e.cycle(context.Background())
		s, _ := e.served().nodeDoc(nodeAt)
		if len(s.Unavailable) != 0 || s.Fees == nil {
			t.Fatalf("%s: unavailable %v, fee share %v", c.ID, s.Unavailable, s.Fees)
		}
		fees := s.Fees
		pot := new(big.Int)
		if len(fees.Pots) == 1 && fees.Pots[0].Round == 11 {
			pot = fees.Pots[0].Pot.big()
		} else if len(fees.Pots) != 0 {
			t.Errorf("%s: pots %+v, want round 11's alone", c.ID, fees.Pots)
		}
		left := new(big.Int).Set(pot)
		parts := map[string]string{}
		for _, w := range fees.Holders {
			for h, a := range at {
				if a == w.Address {
					parts[h] = w.Amount.big().String()
				}
			}
			left.Sub(left, w.Amount.big())
		}
		released := new(big.Int)
		for _, r := range fees.Released {
			if r.Address != payoutAt {
				t.Errorf("%s: released to %s, not the payout address", c.ID, r.Address)
			}
			released.Add(released, r.Amount.big())
		}
		left.Sub(left, released)
		round := (*s.FeesByRound)[0]
		got := map[string]string{
			"kept": fees.Kept.big().String(), "pot": pot.String(), "released": released.String(), "left": left.String(),
			"gross": round.Fees.big().String(), "node": round.Node.big().String(), "network": round.Network.big().String(),
			"payout": new(big.Int).Sub(round.Node.big(), pot).String(),
		}
		want := map[string]string{
			"kept": c.Inputs.Kept, "pot": c.Expected.Pot, "released": c.Expected.Released, "left": c.Expected.Left,
			"gross": c.Inputs.Gross, "node": c.Expected.Node, "network": c.Expected.Network, "payout": c.Expected.Payout,
		}
		for k := range want {
			if got[k] != want[k] {
				t.Errorf("%s: %s is %s on the explorer, %s in the example", c.ID, k, got[k], want[k])
			}
		}
		for h, p := range c.Expected.Parts {
			if parts[h] != p {
				t.Errorf("%s: holder %s withdrew %s on the explorer, %s in the example", c.ID, h, parts[h], p)
			}
		}
		if fees.Next == nil || fees.Next.big().Cmp(def) != 0 || *fees.NextFrom != 13 {
			t.Errorf("%s: the share set in round 12 shows as %v from %v", c.ID, fees.Next, fees.NextFrom)
		}
		rows := e.served().orchestratorsDoc()
		if r := (*rows.Orchestrators)[0]; r.FeeShareKept.big().String() != c.Inputs.Kept {
			t.Errorf("%s: the node's row keeps %s", c.ID, r.FeeShareKept.big())
		}
		if page := get(t, handler(e), "/orchestrators/"+nodeAt.Hex()); !strings.Contains(page, "Holders' share of the fees") {
			t.Errorf("%s: the node's page does not show the holders' share", c.ID)
		}
	}
}
