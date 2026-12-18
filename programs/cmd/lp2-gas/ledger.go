package main

import (
	"context"
	"crypto/ecdsa"
	"errors"
	"math/big"

	ethereum "github.com/ethereum/go-ethereum"
	"github.com/ethereum/go-ethereum/common"
	"github.com/ethereum/go-ethereum/core/types"
	"github.com/ethereum/go-ethereum/crypto"
	"github.com/ethereum/go-ethereum/ethclient"
)

// ledger is what the service asks of the chain. Every address it is given
// is one the service checked first: its own, or a key that signed a
// request. The live one is the chain through its JSON-RPC; the tests' one
// is a chain in memory.
type ledger interface {
	Balance(ctx context.Context, a common.Address) (*big.Int, error)
	// Nonce is the gas key's next nonce: of the newest block, or counting
	// its transactions waiting to be mined too.
	Nonce(ctx context.Context, pending bool) (uint64, error)
	// Cost is the most gas a transfer to `to` may cost now.
	Cost(ctx context.Context, to common.Address) (*big.Int, error)
	// Prepare signs a plain transfer of amount to `to` at nonce and gives
	// its bytes, its hash and the most gas it may cost. Nothing is sent.
	Prepare(ctx context.Context, nonce uint64, to common.Address, amount *big.Int) (raw []byte, hash common.Hash, maxCost *big.Int, err error)
	Broadcast(ctx context.Context, raw []byte) error
	Receipt(ctx context.Context, hash common.Hash) (*types.Receipt, error) // nil when there is none
}

// rpcLedger is the chain through its JSON-RPC, signing as the gas key.
type rpcLedger struct {
	c       *ethclient.Client
	key     *ecdsa.PrivateKey
	self    common.Address
	chainID *big.Int
}

func newRPCLedger(c *ethclient.Client, key *ecdsa.PrivateKey, chainID uint64) *rpcLedger {
	return &rpcLedger{c: c, key: key, self: crypto.PubkeyToAddress(key.PublicKey), chainID: new(big.Int).SetUint64(chainID)}
}

func (l *rpcLedger) Balance(ctx context.Context, a common.Address) (*big.Int, error) {
	return l.c.BalanceAt(ctx, a, nil)
}

func (l *rpcLedger) Nonce(ctx context.Context, pending bool) (uint64, error) {
	if pending {
		return l.c.PendingNonceAt(ctx, l.self)
	}
	return l.c.NonceAt(ctx, l.self, nil)
}

// fees are the gas limit, the fee cap and the tip of a transfer to `to`:
// the estimate and a fifth more (on Arbitrum it includes the parent
// chain's data cost), and twice the base fee plus the tip.
func (l *rpcLedger) fees(ctx context.Context, to common.Address, amount *big.Int) (uint64, *big.Int, *big.Int, error) {
	head, err := l.c.HeaderByNumber(ctx, nil)
	if err != nil {
		return 0, nil, nil, err
	}
	if head.BaseFee == nil {
		return 0, nil, nil, errors.New("the chain's blocks have no base fee")
	}
	tip, err := l.c.SuggestGasTipCap(ctx)
	if err != nil {
		return 0, nil, nil, err
	}
	gas, err := l.c.EstimateGas(ctx, ethereum.CallMsg{From: l.self, To: &to, Value: amount})
	if err != nil {
		return 0, nil, nil, err
	}
	feeCap := new(big.Int).Add(new(big.Int).Mul(head.BaseFee, big.NewInt(2)), tip)
	return gas + gas/5, feeCap, tip, nil
}

func (l *rpcLedger) Cost(ctx context.Context, to common.Address) (*big.Int, error) {
	gas, feeCap, _, err := l.fees(ctx, to, big.NewInt(1))
	if err != nil {
		return nil, err
	}
	return new(big.Int).Mul(new(big.Int).SetUint64(gas), feeCap), nil
}

func (l *rpcLedger) Prepare(ctx context.Context, nonce uint64, to common.Address, amount *big.Int) ([]byte, common.Hash, *big.Int, error) {
	gas, feeCap, tip, err := l.fees(ctx, to, amount)
	if err != nil {
		return nil, common.Hash{}, nil, err
	}
	tx, err := types.SignNewTx(l.key, types.LatestSignerForChainID(l.chainID), &types.DynamicFeeTx{
		ChainID: l.chainID, Nonce: nonce, GasTipCap: tip, GasFeeCap: feeCap, Gas: gas, To: &to, Value: amount,
	})
	if err != nil {
		return nil, common.Hash{}, nil, err
	}
	raw, err := tx.MarshalBinary()
	if err != nil {
		return nil, common.Hash{}, nil, err
	}
	return raw, tx.Hash(), new(big.Int).Mul(new(big.Int).SetUint64(gas), feeCap), nil
}

func (l *rpcLedger) Broadcast(ctx context.Context, raw []byte) error {
	tx := new(types.Transaction)
	if err := tx.UnmarshalBinary(raw); err != nil {
		return err
	}
	return l.c.SendTransaction(ctx, tx)
}

func (l *rpcLedger) Receipt(ctx context.Context, hash common.Hash) (*types.Receipt, error) {
	r, err := l.c.TransactionReceipt(ctx, hash)
	if errors.Is(err, ethereum.NotFound) {
		return nil, nil
	}
	return r, err
}
