package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"math/big"
	"os"
	"path/filepath"
	"time"

	"github.com/ethereum/go-ethereum/common"
	"github.com/ethereum/go-ethereum/common/hexutil"
	"github.com/ethereum/go-ethereum/core/types"
)

// A transfer's outcomes. Only planned and signed are still to be settled.
const (
	planned  = "planned"  // to be signed and sent
	signed   = "signed"   // signed and written down; may be in flight
	sent     = "sent"     // mined with a successful receipt
	skipped  = "skipped"  // the key held enough already: nothing sent
	reverted = "reverted" // mined and reverted: not sent, and not tried again
)

// transfer is one key's part of an activation. Raw is the signed
// transaction, byte for byte, so one sent again after a restart is the
// same transaction, with the same nonce, and can be mined at most once.
type transfer struct {
	To      common.Address `json:"to"`
	Balance string         `json:"balanceWei"` // what the key held when the grant was planned
	Amount  string         `json:"amountWei"`  // what it is sent: the grant less that balance
	Outcome string         `json:"outcome"`
	Nonce   uint64         `json:"nonce,omitempty"`
	Tx      common.Hash    `json:"tx,omitempty"`
	Raw     hexutil.Bytes  `json:"raw,omitempty"`
	Block   uint64         `json:"block,omitempty"`
}

func (t *transfer) amount() *big.Int {
	a, _ := new(big.Int).SetString(t.Amount, 10)
	return a
}

func (t *transfer) open() bool { return t.Outcome == planned || t.Outcome == signed }

// record is one pair's activation: it claims both addresses for good.
type record struct {
	Node      common.Address `json:"node"`
	Operator  common.Address `json:"operator"`
	At        time.Time      `json:"at"`
	Client    string         `json:"client,omitempty"` // the client's address key, kept for a day for the per-address limit
	Transfers []*transfer    `json:"transfers"`
}

func (r *record) open() bool {
	for _, t := range r.Transfers {
		if t.open() {
			return true
		}
	}
	return false
}

// state is the service's one file: whose it is, and every activation.
type state struct {
	ChainID     uint64         `json:"chainId"`
	Controller  common.Address `json:"controller"`
	Gas         common.Address `json:"gas"`
	Activations []*record      `json:"activations"`
}

// check holds each transfer to what its raw bytes say: a plain transfer
// of amountWei from the gas key to the key, on the chain, at nonce. A file
// that fails it is refused, never repaired: it is the only record of a
// transfer that may be in flight.
func (s *state) check() error {
	seen := map[common.Address]bool{}
	for i, r := range s.Activations {
		if r.Node == r.Operator || seen[r.Node] || seen[r.Operator] {
			return fmt.Errorf("activation %d claims an address claimed already", i)
		}
		seen[r.Node], seen[r.Operator] = true, true
		for _, t := range r.Transfers {
			if t.To != r.Node && t.To != r.Operator {
				return fmt.Errorf("activation %d sends to %s, not one of its keys", i, t.To)
			}
			a, ok := new(big.Int).SetString(t.Amount, 10)
			if !ok || a.Sign() < 0 {
				return fmt.Errorf("activation %d: amountWei %q is not a whole number", i, t.Amount)
			}
			switch t.Outcome {
			case planned, skipped:
				continue
			case signed, sent, reverted:
			default:
				return fmt.Errorf("activation %d: outcome %q is not one the service writes", i, t.Outcome)
			}
			tx := new(types.Transaction)
			if err := tx.UnmarshalBinary(t.Raw); err != nil {
				return fmt.Errorf("activation %d: raw is not a signed transaction: %w", i, err)
			}
			from, err := types.Sender(types.LatestSignerForChainID(new(big.Int).SetUint64(s.ChainID)), tx)
			switch {
			case err != nil:
				return fmt.Errorf("activation %d: raw's signature: %w", i, err)
			case from != s.Gas || tx.Hash() != t.Tx || tx.Nonce() != t.Nonce:
				return fmt.Errorf("activation %d: raw is not tx %s at nonce %d from %s", i, t.Tx, t.Nonce, s.Gas)
			case tx.To() == nil || *tx.To() != t.To || tx.Value().Cmp(a) != 0 || len(tx.Data()) != 0:
				return fmt.Errorf("activation %d: raw is not a plain transfer of amountWei to %s", i, t.To)
			}
		}
	}
	return nil
}

// readState reads the file; with none, the state is empty. A file of
// another chain, Controller or gas key is refused: a state directory
// belongs to one deployment and one key.
func readState(path string, chainID uint64, controller, gas common.Address) (*state, error) {
	empty := &state{ChainID: chainID, Controller: controller, Gas: gas}
	data, err := os.ReadFile(path)
	if errors.Is(err, os.ErrNotExist) {
		return empty, nil
	}
	if err != nil {
		return nil, err
	}
	var s state
	dec := json.NewDecoder(bytes.NewReader(data))
	dec.DisallowUnknownFields()
	if err := dec.Decode(&s); err != nil {
		return nil, fmt.Errorf("%s: %w", path, err)
	}
	if s.ChainID != chainID || s.Controller != controller || s.Gas != gas {
		return nil, fmt.Errorf("%s is for chain %d, Controller %s and gas key %s, not chain %d, Controller %s and gas key %s: "+
			"a state directory belongs to one deployment and one key", path, s.ChainID, s.Controller, s.Gas, chainID, controller, gas)
	}
	if err := s.check(); err != nil {
		return nil, fmt.Errorf("%s: %w", path, err)
	}
	return &s, nil
}

// writeState replaces the file atomically: the new text goes to a file
// beside it, which is flushed to disk and renamed over it, and the folder
// is flushed. A service stopped at any moment leaves the old state or the
// new one, never part of one.
func writeState(path string, s *state) error {
	data, err := json.MarshalIndent(s, "", "  ")
	if err != nil {
		return err
	}
	dir := filepath.Dir(path)
	tmp, err := os.CreateTemp(dir, "."+filepath.Base(path)+".*")
	if err != nil {
		return err
	}
	done := false
	defer func() {
		if !done {
			tmp.Close()
			os.Remove(tmp.Name())
		}
	}()
	if _, err := tmp.Write(append(data, '\n')); err != nil {
		return err
	}
	if err := tmp.Chmod(0o600); err != nil {
		return err
	}
	if err := tmp.Sync(); err != nil {
		return err
	}
	if err := tmp.Close(); err != nil {
		return err
	}
	if err := os.Rename(tmp.Name(), path); err != nil {
		return err
	}
	done = true
	d, err := os.Open(dir)
	if err != nil {
		return err
	}
	defer d.Close()
	return d.Sync()
}
