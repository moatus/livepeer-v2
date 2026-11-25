package main

import (
	"fmt"
	"math/big"
	"sync"
)

// The three figures the explorer computes rather than reads: a round's
// ceiling (R-05), a node's eligible reward (R-08) and what was never
// minted for a round (R-09). Integers only: every step is math/big, and
// each division floors where the rulebook says.

// emissionBase is R-06's EmissionBase, 1,000 LPT in wei: fixed at
// deployment, and returned by no view. A deployment with another shows as
// disagreeing with the chain from its first compared payment.
var emissionBase = new(big.Int).Exp(big.NewInt(10), big.NewInt(21), nil)

// halfLifeSteps is R-05's grid: a position counts 840ths of a halving.
const halfLifeSteps = 840

var million = big.NewInt(1_000_000)

var (
	residues sync.Map // E(n) for n below 840, once computed
	base840  = new(big.Int).Exp(emissionBase, big.NewInt(halfLifeSteps), nil)
)

// emission is R-05's E(n): the largest c with c^840 × 2^n ≤
// EmissionBase^840. For n of 840 or more it is E(n mod 840) halved n / 840
// times, floored (R-05: floor(floor(x) / 2^k) = floor(x / 2^k)).
func emission(n uint64) *big.Int {
	k := n / halfLifeSteps
	if k >= 128 {
		return new(big.Int) // below 1 wei: EmissionBase is under 2^70
	}
	return new(big.Int).Rsh(residue(n%halfLifeSteps), uint(k))
}

// residue is E(m) for m below 840: the largest c with c^840 ≤
// floor(EmissionBase^840 / 2^m), by bisection between 0 and EmissionBase.
func residue(m uint64) *big.Int {
	if c, ok := residues.Load(m); ok {
		return c.(*big.Int)
	}
	target := new(big.Int).Rsh(base840, uint(m))
	lo, hi := new(big.Int), new(big.Int).Set(emissionBase)
	mid, pow, one, n840 := new(big.Int), new(big.Int), big.NewInt(1), big.NewInt(halfLifeSteps)
	for lo.Cmp(hi) < 0 {
		mid.Add(lo, hi).Add(mid, one).Rsh(mid, 1)
		if pow.Exp(mid, n840, nil).Cmp(target) <= 0 {
			lo.Set(mid)
		} else {
			hi.Sub(mid, one)
		}
	}
	residues.Store(m, lo)
	return lo
}

// ceiling is round R's ceiling under the schedule (p, H, s) in force for
// it (R-05, R-25): E(p + (R − s) × 840 / H).
func ceiling(schedule []*big.Int, round uint64) (*big.Int, error) {
	if len(schedule) != 3 {
		return nil, fmt.Errorf("the schedule has %d values, not 3", len(schedule))
	}
	p, h, s := schedule[0], schedule[1], schedule[2]
	if h.Sign() == 0 || new(big.Int).Mod(big.NewInt(halfLifeSteps), h).Sign() != 0 {
		return nil, fmt.Errorf("the half-life %s does not divide 840", h)
	}
	r := new(big.Int).SetUint64(round)
	if r.Cmp(s) < 0 {
		return nil, fmt.Errorf("round %d is before the schedule's first round, %s", round, s)
	}
	pos := new(big.Int).Sub(r, s)
	pos.Mul(pos, big.NewInt(halfLifeSteps)).Quo(pos, h).Add(pos, p)
	if !pos.IsUint64() {
		return new(big.Int), nil
	}
	return emission(pos.Uint64()), nil
}

// binding is which of a node's two shares binds (R-08): its fees against the
// round's when fee × totalStake ≤ stake × totalFee, its stake otherwise,
// and none when either total is 0, when the node is paid nothing. a and b
// are the share's numerator and denominator.
func binding(fee, totalFee, stake, totalStake *big.Int) (binds string, a, b *big.Int) {
	if totalFee.Sign() == 0 || totalStake.Sign() == 0 {
		return bindsNone, nil, nil
	}
	if new(big.Int).Mul(fee, totalStake).Cmp(new(big.Int).Mul(stake, totalFee)) <= 0 {
		return bindsFees, fee, totalFee
	}
	return bindsStake, stake, totalStake
}

const (
	bindsFees  = "fees"
	bindsStake = "stake"
	bindsNone  = "none"
)

// paidAt is R-08's one division: floor(C × n × a × score / (10^6 × b ×
// 10^6)); with score 10^6 it is the node's eligible reward. A node whose
// share binds none is paid 0.
func paidAt(c, nodeShare, a, b, score *big.Int) *big.Int {
	if a == nil || b == nil || b.Sign() == 0 {
		return new(big.Int)
	}
	num := new(big.Int).Mul(c, nodeShare)
	num.Mul(num, a).Mul(num, score)
	den := new(big.Int).Mul(million, b)
	den.Mul(den, million)
	return num.Quo(num, den)
}

// ppmOf is n / total in millionths, floored; nil when total is 0.
func ppmOf(n, total *big.Int) *big.Int {
	if total.Sign() == 0 {
		return nil
	}
	v := new(big.Int).Mul(n, million)
	return v.Quo(v, total)
}

// partOf is floor(c × part / 10^6): R-10's validators' or treasury's
// amount of the ceiling.
func partOf(c, part *big.Int) *big.Int {
	v := new(big.Int).Mul(c, part)
	return v.Quo(v, million)
}
