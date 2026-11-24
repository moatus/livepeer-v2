package index

import (
	"math/big"
	"testing"

	"github.com/ethereum/go-ethereum/common"
)

// A node's share is the last one counting by the round asked, with a later
// one pending: two settings in one round leave the second, and a setting
// from a later round finds the pending one counting.
func TestShareAtKeepsTheShareInForceAndThePendingOne(t *testing.T) {
	n := common.HexToAddress("0xa1")
	tt := newTotals()
	set := func(kept int64, from uint64) {
		tt.fold(&Event{Name: "FeeShareSet", Fields: map[string]any{"node": n, "kept": big.NewInt(kept), "fromRound": new(big.Int).SetUint64(from)}})
	}
	check := func(now uint64, kept int64, next int64, from uint64) {
		t.Helper()
		k, nx, f := tt.ShareAt(n, now)
		got := int64(-1)
		if nx != nil {
			got = nx.Int64()
		}
		if k.Int64() != kept || got != next || f != from {
			t.Errorf("round %d: kept %d, next %d from %d; want %d, %d from %d", now, k, got, f, kept, next, from)
		}
	}
	check(3, 1_000_000, -1, 0) // never set
	set(400_000, 5)            // in round 4
	set(500_000, 5)            // again in round 4: the second
	check(4, 1_000_000, 500_000, 5)
	check(5, 500_000, -1, 0)
	set(200_000, 9) // in round 8
	check(8, 500_000, 200_000, 9)
	check(9, 200_000, -1, 0)
	set(0, 10)
	set(1_000_000, 11)
	check(11, 1_000_000, -1, 0)
	check(10, 0, 1_000_000, 11)
}
