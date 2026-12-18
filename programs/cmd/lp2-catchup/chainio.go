package main

import (
	"context"
	"errors"
	"fmt"
	"math/big"
	"strings"

	ethereum "github.com/ethereum/go-ethereum"
	"github.com/ethereum/go-ethereum/accounts/abi"
	"github.com/ethereum/go-ethereum/common"
	"github.com/ethereum/go-ethereum/common/hexutil"
	"github.com/ethereum/go-ethereum/core/types"
	"github.com/ethereum/go-ethereum/crypto"
	"github.com/ethereum/go-ethereum/ethclient"
	"github.com/ethereum/go-ethereum/rpc"

	"lp2core/programs/chain"
)

// The calls this program makes, as contracts/interfaces declares them.
const catchupABI = `[
 {"type":"function","name":"getContract","stateMutability":"view","inputs":[{"name":"id","type":"bytes32"}],"outputs":[{"name":"","type":"address"}]},
 {"type":"function","name":"currentRound","stateMutability":"view","inputs":[],"outputs":[{"name":"","type":"uint256"}]},
 {"type":"function","name":"blockHashForRound","stateMutability":"view","inputs":[{"name":"round","type":"uint256"}],"outputs":[{"name":"","type":"bytes32"}]},
 {"type":"function","name":"usedTickets","stateMutability":"view","inputs":[{"name":"ticketHash","type":"bytes32"}],"outputs":[{"name":"","type":"bool"}]},
 {"type":"function","name":"redeemWinningTicket","stateMutability":"nonpayable","inputs":[{"name":"t","type":"tuple","components":[{"name":"recipient","type":"address"},{"name":"sender","type":"address"},{"name":"faceValue","type":"uint256"},{"name":"winProb","type":"uint256"},{"name":"senderNonce","type":"uint256"},{"name":"recipientRandHash","type":"bytes32"},{"name":"auxData","type":"bytes"}]},{"name":"sig","type":"bytes"},{"name":"recipientRand","type":"uint256"}],"outputs":[]},
 {"type":"event","name":"FeeSettled","anonymous":false,"inputs":[{"name":"round","type":"uint256","indexed":true},{"name":"node","type":"address","indexed":true},{"name":"payer","type":"address","indexed":true},{"name":"ticketHash","type":"bytes32","indexed":false},{"name":"gross","type":"uint256","indexed":false},{"name":"nodeAmount","type":"uint256","indexed":false},{"name":"networkAmount","type":"uint256","indexed":false},{"name":"payout","type":"address","indexed":false}]}
]`

var parsedABI = func() abi.ABI {
	a, err := abi.JSON(strings.NewReader(catchupABI))
	if err != nil {
		panic(err)
	}
	return a
}()

// head is a block as the chain reports it. L1 is the protocol's block
// clock: Arbitrum's l1BlockNumber, or the block's own number on a chain
// that reports none, as the node reads it. HasL1 says which.
type head struct {
	Number *big.Int
	Hash   common.Hash
	L1     *big.Int
	HasL1  bool
}

// chainAPI is what a pass asks of the chain. Reads are pinned to a block
// hash, so the answers of one pass agree with each other.
type chainAPI interface {
	ChainID(ctx context.Context) (*big.Int, error)
	Head(ctx context.Context, tag string) (head, error)
	Call(ctx context.Context, at common.Hash, to common.Address, method string, args ...any) ([]any, error)
	// Simulate runs data from `from` as a call at the newest block; code
	// is the refusal's stable code, or "" when it would succeed.
	Simulate(ctx context.Context, from, to common.Address, data []byte) (code string, err error)
	Estimate(ctx context.Context, from, to common.Address, data []byte) (uint64, error)
	Nonces(ctx context.Context, a common.Address) (latest, pending uint64, err error)
	Balance(ctx context.Context, a common.Address) (*big.Int, error)
	Fees(ctx context.Context) (baseFee, tip *big.Int, err error)
	SendTransaction(ctx context.Context, tx *types.Transaction) error
	// Receipt is nil, with no error, while the transaction is not mined.
	Receipt(ctx context.Context, hash common.Hash) (*types.Receipt, error)
}

type rpcChain struct {
	raw    *rpc.Client
	client *ethclient.Client
}

func dialChain(ctx context.Context, url string) (*rpcChain, error) {
	c, err := chain.DialRPC(ctx, url)
	if err != nil {
		return nil, err
	}
	return &rpcChain{raw: c, client: ethclient.NewClient(c)}, nil
}

func (c *rpcChain) ChainID(ctx context.Context) (*big.Int, error) { return c.client.ChainID(ctx) }

func (c *rpcChain) Head(ctx context.Context, tag string) (head, error) {
	var h *struct {
		Number        *hexutil.Big `json:"number"`
		Hash          common.Hash  `json:"hash"`
		L1BlockNumber *hexutil.Big `json:"l1BlockNumber"`
	}
	if err := c.raw.CallContext(ctx, &h, "eth_getBlockByNumber", tag, false); err != nil {
		return head{}, err
	}
	if h == nil || h.Number == nil || h.Hash == (common.Hash{}) {
		return head{}, fmt.Errorf("the chain reports no %s block", tag)
	}
	out := head{Number: h.Number.ToInt(), Hash: h.Hash, L1: h.Number.ToInt()}
	if h.L1BlockNumber != nil {
		out.L1, out.HasL1 = h.L1BlockNumber.ToInt(), true
	}
	return out, nil
}

func (c *rpcChain) Call(ctx context.Context, at common.Hash, to common.Address, method string, args ...any) ([]any, error) {
	data, err := parsedABI.Pack(method, args...)
	if err != nil {
		return nil, err
	}
	out, err := c.client.CallContractAtHash(ctx, ethereum.CallMsg{To: &to, Data: data}, at)
	if err != nil {
		return nil, fmt.Errorf("%s: %w", method, err)
	}
	res, err := parsedABI.Unpack(method, out)
	if err != nil {
		return nil, fmt.Errorf("%s at %s gave no answer this program reads", method, to.Hex())
	}
	return res, nil
}

func (c *rpcChain) Simulate(ctx context.Context, from, to common.Address, data []byte) (string, error) {
	_, err := c.client.CallContract(ctx, ethereum.CallMsg{From: from, To: &to, Data: data}, nil)
	if err == nil {
		return "", nil
	}
	if code := chain.RefusedCode(err); code != "" {
		return code, nil
	}
	return "", err
}

func (c *rpcChain) Estimate(ctx context.Context, from, to common.Address, data []byte) (uint64, error) {
	return c.client.EstimateGas(ctx, ethereum.CallMsg{From: from, To: &to, Data: data})
}

func (c *rpcChain) Nonces(ctx context.Context, a common.Address) (uint64, uint64, error) {
	latest, err := c.client.NonceAt(ctx, a, nil)
	if err != nil {
		return 0, 0, err
	}
	pending, err := c.client.PendingNonceAt(ctx, a)
	return latest, pending, err
}

func (c *rpcChain) Balance(ctx context.Context, a common.Address) (*big.Int, error) {
	return c.client.BalanceAt(ctx, a, nil)
}

func (c *rpcChain) Fees(ctx context.Context) (*big.Int, *big.Int, error) {
	h, err := c.client.HeaderByNumber(ctx, nil)
	if err != nil {
		return nil, nil, err
	}
	if h.BaseFee == nil {
		return nil, nil, errors.New("the chain reports no base fee")
	}
	tip, err := c.client.SuggestGasTipCap(ctx)
	return h.BaseFee, tip, err
}

func (c *rpcChain) SendTransaction(ctx context.Context, tx *types.Transaction) error {
	return c.client.SendTransaction(ctx, tx)
}

func (c *rpcChain) Receipt(ctx context.Context, hash common.Hash) (*types.Receipt, error) {
	r, err := c.client.TransactionReceipt(ctx, hash)
	if errors.Is(err, ethereum.NotFound) {
		return nil, nil
	}
	return r, err
}

// resolve finds a contract by the name the node gives the Controller.
func resolve(ctx context.Context, c chainAPI, at common.Hash, controller common.Address, name string) (common.Address, error) {
	out, err := c.Call(ctx, at, controller, "getContract", crypto.Keccak256Hash([]byte(name)))
	if err != nil {
		return common.Address{}, err
	}
	a := out[0].(common.Address)
	if a == (common.Address{}) {
		return a, fmt.Errorf("the Controller names no %s", name)
	}
	return a, nil
}

func used(ctx context.Context, c chainAPI, at common.Hash, broker common.Address, ticket common.Hash) (bool, error) {
	out, err := c.Call(ctx, at, broker, "usedTickets", ticket)
	if err != nil {
		return false, err
	}
	return out[0].(bool), nil
}
