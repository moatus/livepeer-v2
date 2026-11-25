package main

import (
	"encoding/json"
	"math/big"
	"os"
	"path/filepath"
	"slices"
	"strconv"
	"strings"
	"testing"

	"github.com/ethereum/go-ethereum/common"

	"lp2core/programs/index"
)

// sharedExamples is the newest shared examples file: its parameters and
// its cases, raw.
func sharedExamples(t *testing.T) (params map[string]string, cases []json.RawMessage) {
	t.Helper()
	files, _ := filepath.Glob("../../../vectors/october-main-text-v*.json")
	version := func(f string) int {
		v, _ := strconv.Atoi(strings.TrimSuffix(strings.TrimPrefix(filepath.Base(f), "october-main-text-v"), ".json"))
		return v
	}
	slices.SortFunc(files, func(a, b string) int { return version(a) - version(b) })
	if len(files) == 0 {
		t.Fatal("no shared examples found")
	}
	raw, err := os.ReadFile(files[len(files)-1])
	if err != nil {
		t.Fatal(err)
	}
	var doc struct {
		Parameters map[string]string `json:"parameters"`
		Cases      []json.RawMessage `json:"cases"`
	}
	if err := json.Unmarshal(raw, &doc); err != nil {
		t.Fatal(err)
	}
	return doc.Parameters, doc.Cases
}

func ints(ss ...string) []*big.Int {
	out := make([]*big.Int, len(ss))
	for i, s := range ss {
		out[i] = wei(s)
	}
	return out
}

func whole(s string) uint64 { v, _ := strconv.ParseUint(s, 10, 64); return v }

// exampleRound is a round of a case as rounds.jsonl and the index would
// hold it: the deployment's values but for the schedule, each node's fees
// and stake, a claim of each node at the given score paying paid (none
// when paid is nil), and the share mint, when given.
type exampleNode struct {
	name             string
	fees, stake      string
	score, paid      *big.Int
	validators, tres string
}

func exampleRound(params map[string]string, round uint64, schedule []*big.Int, nodes []exampleNode, shares *[2]*big.Int) (*index.RoundLine, *roundFacts, map[string]common.Address) {
	line := &index.RoundLine{Round: round, TotalStake: new(big.Int), Stake: map[common.Address]*big.Int{},
		Values: map[string][]*big.Int{
			"fee":          ints(params["node_cut_millionths"], "500000"),
			"emission":     ints(params["node_emission_share_millionths"], params["validator_emission_share_millionths"], params["treasury_emission_share_millionths"]),
			"schedule":     schedule,
			"reward_delay": ints(params["reward_delay_rounds"]),
			"buyback_cuts": ints(params["buyback_burn_ppm"], params["buyback_treasury_ppm"], params["buyback_validator_ppm"])}}
	f := &roundFacts{fees: map[common.Address]*big.Int{}, claims: map[common.Address]index.Claim{}}
	addr := map[string]common.Address{}
	for i, n := range nodes {
		a := common.BigToAddress(big.NewInt(int64(0xe00 + i)))
		addr[n.name] = a
		f.fees[a] = wei(n.fees)
		if st := wei(n.stake); st.Sign() > 0 {
			line.Stake[a] = st
			line.TotalStake.Add(line.TotalStake, st)
		}
		if n.paid != nil {
			f.claims[a] = index.Claim{Round: round, Score: n.score, Paid: n.paid, Cut: new(big.Int), Pot: n.paid, RanIn: round + 7}
		}
	}
	if shares != nil {
		f.shares = &index.Shares{Validators: shares[0], Treasury: shares[1], RanIn: round + 1}
	}
	return line, f, addr
}

// The three computed figures reproduce every figure the shared examples
// give for them, from each case's inputs, read at run time: every ceiling
// case and its two shares; the ceiling of each observed round of the four
// schedule cases from its triple; every round case's payments, compared as
// the chain's would be, each node's eligible reward at score 10^6, what
// was never minted; and round 8 of ledger-bought-split, where a drop of
// 840 counts from round 8.
func TestComputedFiguresAreTheSharedExamples(t *testing.T) {
	params, cases := sharedExamples(t)
	if params["emission_base_wei"] != emissionBase.String() || params["emission_half_life_rounds"] != "840" {
		t.Fatalf("the examples' EmissionBase %s and half-life %s are not the explorer's", params["emission_base_wei"], params["emission_half_life_rounds"])
	}
	deployment := ints("0", params["emission_half_life_rounds"], "1")
	checked := map[string]int{}
	for _, raw := range cases {
		var c struct {
			ID, Kind string
			Inputs   struct {
				Round string
				Nodes []struct {
					Node  string `json:"node"`
					Fees  string `json:"fees_micro_usdc"`
					Stake string `json:"stake_wei"`
					Score string `json:"score"`
				}
				Steps []struct {
					Step, Round, Action, Group string
					AtRound                    string   `json:"at_round"`
					Values                     []string `json:"values"`
				}
			}
			Expected struct {
				Ceiling    string          `json:"ceiling_wei"`
				Validators string          `json:"validators_wei"`
				Treasury   string          `json:"treasury_wei"`
				Paid       json.RawMessage `json:"paid_wei"`
				Minted     string          `json:"minted_wei"`
				Observed   []struct {
					Step    string
					Values  []string
					Ceiling string `json:"ceiling_wei"`
				}
			}
		}
		if err := json.Unmarshal(raw, &c); err != nil {
			t.Fatal(err)
		}
		switch c.Kind {
		case "ceiling":
			// A ceiling case counts the emission index r: on-chain round r + 1.
			got, err := ceiling(deployment, whole(c.Inputs.Round)+1)
			if err != nil {
				t.Fatal(err)
			}
			if c.Expected.Ceiling != "" && got.String() != c.Expected.Ceiling {
				t.Errorf("%s: ceiling %s, want %s", c.ID, got, c.Expected.Ceiling)
			}
			if c.Expected.Validators != "" && (partOf(got, wei(params["validator_emission_share_millionths"])).String() != c.Expected.Validators ||
				partOf(got, wei(params["treasury_emission_share_millionths"])).String() != c.Expected.Treasury) {
				t.Errorf("%s: shares of %s", c.ID, got)
			}
			checked["ceiling"]++
		case "parameters":
			at := map[string]string{}
			for _, s := range c.Inputs.Steps {
				if s.Action == "observe" {
					at[s.Step] = s.AtRound
				}
			}
			for _, o := range c.Expected.Observed {
				if o.Ceiling == "" {
					continue
				}
				got, err := ceiling(ints(o.Values...), whole(at[o.Step]))
				if err != nil || got.String() != o.Ceiling {
					t.Errorf("%s step %s: round %s's ceiling %v (%v), want %s", c.ID, o.Step, at[o.Step], got, err, o.Ceiling)
				}
				checked["observed"]++
			}
		case "round":
			round := whole(c.Inputs.Round) + 1
			var paid map[string]string
			if err := json.Unmarshal(c.Expected.Paid, &paid); err != nil {
				t.Fatalf("%s: %v", c.ID, err)
			}
			var nodes []exampleNode
			for _, n := range c.Inputs.Nodes {
				nodes = append(nodes, exampleNode{name: n.Node, fees: n.Fees, stake: n.Stake, score: wei(n.Score), paid: wei(paid[n.Node])})
			}
			line, f, addr := exampleRound(params, round, deployment, nodes, &[2]*big.Int{wei(c.Expected.Validators), wei(c.Expected.Treasury)})
			doc, _ := roundDoc(round, round+8, line, nil, f, nil)
			comp := doc.Computed
			if comp == nil || comp.Check.State != checkMatched || comp.Check.ClaimsCompared != len(nodes) {
				t.Errorf("%s: the chain's payments are not the explorer's: %+v", c.ID, comp)
				continue
			}
			for _, rn := range *doc.Nodes {
				var want exampleNode
				for _, n := range nodes {
					if addr[n.name] == rn.Address {
						want = n
					}
				}
				if want.score.Cmp(million) == 0 && rn.Computed.Eligible.big().Cmp(want.paid) != 0 {
					t.Errorf("%s: %s eligible %s, paid %s at score 10^6", c.ID, want.name, rn.Computed.Eligible.big(), want.paid)
				}
				if w := new(big.Int).Sub(rn.Computed.Eligible.big(), want.paid); rn.Computed.Withheld.big().Cmp(w) != 0 {
					t.Errorf("%s: %s withheld %s", c.ID, want.name, rn.Computed.Withheld.big())
				}
			}
			if c.Expected.Minted != "" {
				if want := new(big.Int).Sub(comp.Ceiling.big(), wei(c.Expected.Minted)); comp.NeverMinted.big().Cmp(want) != 0 {
					t.Errorf("%s: never minted %s, want %s", c.ID, comp.NeverMinted.big(), want)
				}
			}
			parts := new(big.Int).Add(comp.Capped.big(), comp.Withheld.big())
			parts.Add(parts, comp.Unclaimed.big()).Add(parts, comp.Expired.big())
			if parts.Cmp(comp.NeverMinted.big()) != 0 {
				t.Errorf("%s: the never-minted parts sum to %s, not %s", c.ID, parts, comp.NeverMinted.big())
			}
			checked["round"]++
		}
	}
	checked["bought-split"] = boughtSplitRound(t, params)
	t.Logf("checked: %v", checked)
	if checked["ceiling"] < 10 || checked["observed"] < 15 || checked["round"] < 9 || checked["bought-split"] != 1 {
		t.Errorf("cases checked: %v", checked)
	}
}

// boughtSplitRound checks round 8 of ledger-bought-split: a drop of 840,
// announced in round 1, counts from round 1 + the notice and records the
// triple R-05 gives, (q + 840, 840, E − 1), q the deployment's position in
// round E − 1. Its share mint is the example's, and its four nodes'
// eligible rewards, each claimed at score 10^6, with the share mint are
// what the example mints for the round.
func boughtSplitRound(t *testing.T, params map[string]string) int {
	var c struct {
		Inputs struct {
			Steps []struct {
				Round, Action, Group, Node, Holder string
				Values                             []string `json:"values"`
				Amount                             string   `json:"amount_wei"`
			}
		}
		Expected struct {
			Shares map[string]struct {
				Validators string `json:"validators_wei"`
				Treasury   string `json:"treasury_wei"`
			} `json:"shares_wei"`
			Minted map[string]string            `json:"minted_for_round_wei"`
			Fees   map[string]map[string]string `json:"fees_micro_usdc"`
		}
	}
	if err := json.Unmarshal(sharedCase(t, "ledger-bought-split"), &c); err != nil {
		t.Fatal(err)
	}
	var schedule []*big.Int
	stakes := map[string]*big.Int{}
	for _, s := range c.Inputs.Steps {
		switch {
		case s.Action == "announce" && s.Group == "3":
			from := whole(s.Round) + whole(params["notice_rounds"])
			q := new(big.Int).SetUint64(from - 2) // (0, 840, 1) in round from − 1
			schedule = []*big.Int{q.Add(q, wei(s.Values[0])), wei(s.Values[1]), new(big.Int).SetUint64(from - 1)}
		case s.Action == "bond":
			if stakes[s.Node] == nil {
				stakes[s.Node] = new(big.Int)
			}
			stakes[s.Node].Add(stakes[s.Node], wei(s.Amount))
		}
	}
	var nodes []exampleNode
	for name, fee := range c.Expected.Fees["8"] {
		st := "0"
		if stakes[name] != nil {
			st = stakes[name].String()
		}
		nodes = append(nodes, exampleNode{name: name, fees: fee, stake: st})
	}
	sh := c.Expected.Shares["8"]
	line, f, _ := exampleRound(params, 8, schedule, nodes, &[2]*big.Int{wei(sh.Validators), wei(sh.Treasury)})
	doc, _ := roundDoc(8, 16, line, nil, f, nil)
	if doc.Computed == nil || doc.Computed.Check.State != checkMatched || !doc.Computed.Check.SharesCompared {
		t.Errorf("ledger-bought-split round 8: the share mint does not agree: %+v", doc.Computed)
		return 0
	}
	minted := new(big.Int).Add(wei(sh.Validators), wei(sh.Treasury))
	minted.Add(minted, doc.Computed.Eligible.big())
	if minted.String() != c.Expected.Minted["8"] {
		t.Errorf("ledger-bought-split round 8: eligible rewards and shares %s, the example mints %s (ceiling %s)",
			minted, c.Expected.Minted["8"], doc.Computed.Ceiling.big())
	}
	return 1
}
