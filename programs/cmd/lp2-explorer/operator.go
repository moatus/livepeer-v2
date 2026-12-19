package main

// Operator mode: --node N --operator H. Every page carries N's setup
// status (OperatorStatus), the Activity page keeps only N's own jobs
// (activity.go), and /status.json is the status alone. Each step is read
// from the chain at the snapshot's block, by the loop: a page reads
// nothing. The steps are the container's own (programs/container/entrypoint):
// both keys hold test ETH, N is registered, H is N's operator, the bond
// counts, and N's service URI is published, without which no app's
// directory finds N. N is ready only when every step is read and done.

import (
	"fmt"
	"math/big"
	"net/http"

	"github.com/ethereum/go-ethereum/common"
	"github.com/ethereum/go-ethereum/common/hexutil"
)

// OperatorStatus is where the node's setup stands, and the one next step.
type OperatorStatus struct {
	State      string          `json:"state"` // ready, setup or unknown
	Next       string          `json:"next"`  // the next step, or what it waits for
	Node       common.Address  `json:"node"`
	Operator   common.Address  `json:"operator"`          // --operator
	Registry   *common.Address `json:"registry_operator"` // the Registry's operatorOf(node)
	ServiceURI *string         `json:"service_uri"`       // "" when none is published
	Round      *uint64         `json:"round"`
	BlocksLeft *uint64         `json:"round_blocks_left"` // until the next round can start, in the round clock's blocks
	Stake      *Int            `json:"stake_wei"`         // counting this round
	StakeNext  *Int            `json:"stake_next_wei"`    // counting from the next
	Gas        []KeyGas        `json:"gas"`               // the node key, then the operator key
	Steps      []SetupStep     `json:"steps"`
	LowGasWei  *Int            `json:"low_gas_below_wei"`
	Runners    *RunnerStatus   `json:"runners,omitempty"` // with --runner-port (runners.go); never part of State
}

// KeyGas is one key's test ETH: the exact address to send it to.
type KeyGas struct {
	Role    string         `json:"role"` // node or operator
	Address common.Address `json:"address"`
	Wei     *Int           `json:"eth_wei"`
	Low     *bool          `json:"low"`
}

// SetupStep is one step of setup: done, not done, or nil when not read.
type SetupStep struct {
	Key    string `json:"key"`
	Label  string `json:"label"`
	Done   *bool  `json:"done"`
	Detail string `json:"detail"` // what it waits for, empty when done
}

// The states.
const (
	opReady   = "ready"
	opSetup   = "setup"
	opUnknown = "unknown"
)

// StatusDoc is /status.json.
type StatusDoc struct {
	Head
	OperatorStatus
}

// operatorViews are what operator mode reads beside the node's own views.
type operatorViews struct {
	node, operator common.Address
	uri, next      *view
	eth            hexutil.Big
	ethErr         error
}

func newOperatorViews(registry, ledger, node, operator common.Address, round uint64) *operatorViews {
	return &operatorViews{node: node, operator: operator,
		uri: &view{what: "the service URI of " + node.Hex(), to: registry, method: "getServiceURI", args: []any{node}},
		next: &view{what: "the stake next round of " + node.Hex(), to: ledger, method: "stakeAt",
			args: []any{node, new(big.Int).SetUint64(round + 1)}}}
}

// status is the setup status at the snapshot s, its reasons added to r.
func (o *operatorViews) status(s *snapshot, r *reasons) *OperatorStatus {
	st := blankStatus(o.node, o.operator, s.chainID)
	net := s.network
	st.Round = net.Round
	if net.RoundClockStart != nil && net.RoundLength != nil && net.ClockBlock != nil {
		end := *net.RoundClockStart + *net.RoundLength
		left := uint64(0)
		if end > *net.ClockBlock {
			left = end - *net.ClockBlock
		}
		st.BlocksLeft = &left
	}
	if d := s.nodes[o.node]; d != nil {
		n := d.Node
		st.Registry, st.Stake = n.Operator, n.Stake
		st.Gas[0].Wei, st.Gas[0].Low = n.ETH, n.LowGas
		if n.Registered != nil {
			st.Steps[1].Done = n.Registered
		}
	}
	st.StakeNext = r.int(o.next)
	if o.uri.err == nil {
		u := o.uri.out[0].(string)
		st.ServiceURI = &u
	} else {
		r.add(o.uri.what, o.uri.err)
	}
	if o.ethErr == nil {
		st.Gas[1].Wei = newInt(o.eth.ToInt())
		low := o.eth.ToInt().Cmp(lowGasFor(s.chainID)) < 0
		st.Gas[1].Low = &low
	} else {
		r.add("the ETH of "+o.operator.Hex(), o.ethErr)
	}
	st.decide(chainName(s.chainID))
	return st
}

// blankStatus is the status before anything is read.
func blankStatus(node, operator common.Address, chainID *uint64) *OperatorStatus {
	return &OperatorStatus{State: opUnknown, Next: "Reading the chain: nothing is known yet.", Node: node, Operator: operator,
		LowGasWei: newInt(lowGasFor(chainID)),
		Gas:       []KeyGas{{Role: "node", Address: node}, {Role: "operator", Address: operator}},
		Steps: []SetupStep{{Key: "gas", Label: "Test ETH for both keys"}, {Key: "registered", Label: "Registered"},
			{Key: "operator", Label: "Operator key accepted"}, {Key: "bond", Label: "Bond counts"},
			{Key: "listed", Label: "Listed for apps"}}}
}

func yes(b bool) *bool { return &b }

// decide marks each step from what was read, and sets State and Next.
func (st *OperatorStatus) decide(chain string) {
	node, op := st.Gas[0], st.Gas[1]
	gas := &st.Steps[0]
	var empty []string
	for _, g := range st.Gas {
		if g.Wei != nil && g.Wei.big().Sign() == 0 {
			empty = append(empty, fmt.Sprintf("the %s key %s", g.Role, g.Address.Hex()))
		}
	}
	switch {
	case len(empty) > 0:
		gas.Done = yes(false)
		gas.Detail = "Send test ETH on " + chain + " to " + joinAnd(empty) + ", or wait for the kit's activation grant."
	case node.Wei != nil && op.Wei != nil:
		gas.Done = yes(true)
	}
	if reg := &st.Steps[1]; reg.Done != nil && !*reg.Done {
		reg.Detail = "The node key registers itself once it holds test ETH."
	}
	if opStep := &st.Steps[2]; st.Registry != nil {
		opStep.Done = yes(*st.Registry == st.Operator)
		switch {
		case *opStep.Done:
		case *st.Registry == st.Node:
			opStep.Detail = "The node key proposes the operator key " + st.Operator.Hex() + " and it accepts; both need test ETH."
		default:
			opStep.Detail = "The Registry names " + st.Registry.Hex() + " as the node's operator, not " + st.Operator.Hex() + " (--operator)."
		}
	}
	if bond := &st.Steps[3]; st.Stake != nil {
		bond.Done = yes(st.Stake.big().Sign() > 0)
		switch {
		case *bond.Done:
		case st.StakeNext != nil && st.StakeNext.big().Sign() > 0 && st.Round != nil:
			bond.Detail = fmt.Sprintf("The bond counts from round %d", *st.Round+1)
			if st.BlocksLeft != nil {
				bond.Detail += fmt.Sprintf(", in about %d blocks", *st.BlocksLeft)
			}
			bond.Detail += "."
		default:
			bond.Detail = "Waiting for the faucet's test LPT grant, which the operator key then bonds to the node."
		}
	}
	if listed := &st.Steps[4]; st.ServiceURI != nil {
		listed.Done = yes(*st.ServiceURI != "")
		if !*listed.Done {
			listed.Detail = "No service URI is published on the Registry, so apps cannot find the node: the kit publishes it with LP2_PUBLISH_SERVICE_URI=1."
		}
	}
	st.State, st.Next = opReady, ""
	for _, s := range st.Steps {
		if s.Done == nil {
			st.State, st.Next = opUnknown, s.Label+": not read; the page lists what could not be read."
			return
		}
		if !*s.Done {
			st.State, st.Next = opSetup, s.Detail
			return
		}
	}
	under := "under the warning level"
	if st.LowGasWei != nil {
		under = "under " + units(st.LowGasWei.big(), 18) + " ETH"
	}
	switch {
	case low(node.Low):
		st.Next = "Top up test ETH for the node key " + node.Address.Hex() + ": it pays for redeeming tickets and holds " + under + "."
	case low(op.Low):
		st.Next = "Top up test ETH for the operator key " + op.Address.Hex() + ": it pays for claims and holds " + under + "."
	default:
		// The chain shows the setup is complete, not that the node answers.
		st.Next = "Your bond is active and your service address is published."
	}
}

func low(b *bool) bool { return b != nil && *b }

func joinAnd(s []string) string {
	switch len(s) {
	case 0:
		return ""
	case 1:
		return s[0]
	}
	out := ""
	for i, x := range s[:len(s)-1] {
		if i > 0 {
			out += ", "
		}
		out += x
	}
	return out + " and " + s[len(s)-1]
}

// chainName names a chain for a reader.
func chainName(id *uint64) string {
	if id == nil {
		return "the deployment's chain"
	}
	switch *id {
	case 421614:
		return "Arbitrum Sepolia (chain 421614)"
	case 42161:
		return "Arbitrum One (chain 42161)"
	}
	return fmt.Sprintf("chain %d", *id)
}

// blockExplorer is the public block explorer of a chain; empty for a
// chain with none, such as a local one.
func blockExplorer(id *uint64) string {
	if id == nil {
		return ""
	}
	switch *id {
	case 421614:
		return "https://sepolia.arbiscan.io"
	case 42161:
		return "https://arbiscan.io"
	}
	return ""
}

// hexOf is a hash or address as hex; empty for anything else.
func hexOf(v any) string {
	switch x := v.(type) {
	case string:
		return x
	case common.Hash:
		return x.Hex()
	case *common.Hash:
		if x != nil {
			return x.Hex()
		}
	case common.Address:
		return x.Hex()
	case *common.Address:
		if x != nil {
			return x.Hex()
		}
	}
	return ""
}

// TxURL is a transaction's page at the chain's block explorer; empty when
// the chain has none.
func (f frame) TxURL(tx any) string {
	base, h := blockExplorer(f.Head.ChainID), hexOf(tx)
	if base == "" || h == "" {
		return ""
	}
	return base + "/tx/" + h
}

// AddressURL is an address's page at the chain's block explorer; empty
// when the chain has none.
func (f frame) AddressURL(a any) string {
	base, h := blockExplorer(f.Head.ChainID), hexOf(a)
	if base == "" || h == "" {
		return ""
	}
	return base + "/address/" + h
}

// ChainID is the chain's id, once read.
func (f frame) ChainID() *uint64 { return f.Head.ChainID }

// operatorStatus is what v shows of the node's setup; nil without --operator.
func (e *explorer) operatorStatus(v served) *OperatorStatus {
	if e.cfg.operator == nil || e.cfg.node == nil {
		return nil
	}
	st := blankStatus(*e.cfg.node, *e.cfg.operator, v.ChainID)
	if v.snap != nil && v.snap.operator != nil {
		c := *v.snap.operator
		st = &c
	}
	if e.runners != nil {
		st.Runners = e.runners.status()
	}
	return st
}

func (e *explorer) handleStatus(mux *http.ServeMux, writeJSON func(http.ResponseWriter, int, any)) {
	mux.HandleFunc("GET /status.json", func(w http.ResponseWriter, r *http.Request) {
		v := e.served()
		writeJSON(w, http.StatusOK, StatusDoc{Head: v.Head, OperatorStatus: *e.operatorStatus(v)})
	})
}
