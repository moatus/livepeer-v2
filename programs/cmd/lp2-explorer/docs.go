package main

import (
	"github.com/ethereum/go-ethereum/common"
)

// Head is how every JSON document starts: the block every figure on it is
// read at and that block's time, the RPC provider's state, the index's
// progress, the scenario the labels file names, the chain's id once read
// (null before), and why each figure that is null was not read. A figure not read is null, never 0.
type Head struct {
	Block       *uint64  `json:"block"`
	BlockTime   *uint64  `json:"block_time"`
	RPC         RPCState `json:"rpc"`
	Index       Progress `json:"index"`
	Scenario    *string  `json:"scenario"`
	ChainID     *uint64  `json:"chain_id"` // the chain's id, once read
	Unavailable []string `json:"unavailable"`
}

// RPCState is the provider by scheme and host only, whether its last
// request was answered (null before the first), the failure's category
// from the first failed request until the next success, and the newest
// block it gave and that block's time.
type RPCState struct {
	Provider        string  `json:"provider"`
	Answering       *bool   `json:"answering"`
	Failure         *string `json:"failure"`
	NewestBlock     *uint64 `json:"newest_block"`
	NewestBlockTime *uint64 `json:"newest_block_time"`
}

// Progress is the index's: the deployment's first block, the last block
// committed, the newest block it is reading toward, the first block read
// after a start from a checkpoint, and whether it has caught up.
type Progress struct {
	FirstBlock  uint64  `json:"first_block"`
	Through     *uint64 `json:"through"`
	Newest      *uint64 `json:"newest"`
	ResumedFrom *uint64 `json:"resumed_from"`
	CaughtUp    bool    `json:"caught_up"`
	PageBlocks  uint64  `json:"page_blocks"`
}

// Named is an address with the name and the simulated mark the labels
// file gives it. Nothing on chain names an account.
type Named struct {
	Address   common.Address `json:"address"`
	Label     *string        `json:"label"`
	Simulated bool           `json:"simulated"`
}

// Flow is fees as settled tickets recorded them: the gross (what a ticket
// paid, which can be below its face), and the node and network amounts.
type Flow struct {
	Fees    *Int `json:"fees_usdc_micro"`
	Node    *Int `json:"node_usdc_micro"`
	Network *Int `json:"network_usdc_micro"`
}

// RoundFlow is a round's fees.
type RoundFlow struct {
	Round uint64 `json:"round"`
	Flow
}

// NamedFlow is the fees between a payer and a node.
type NamedFlow struct {
	Named
	Flow
}

// Buy is one Bought event of the executor in force for its round: its
// round, where it is on the chain, and what it spent, bought and burned.
type Buy struct {
	Round     uint64         `json:"round"`
	Block     uint64         `json:"block"`
	Tx        common.Hash    `json:"tx"`
	Executor  common.Address `json:"executor"`
	USDCIn    *Int           `json:"usdc_in_micro"`
	LPTBought *Int           `json:"lpt_bought_wei"`
	Burned    *Int           `json:"burned_wei"`
}

// ClaimRow is one Claimed event of a node.
type ClaimRow struct {
	Round uint64      `json:"round"`
	Score *Int        `json:"score"`
	Paid  *Int        `json:"paid_wei"`
	Cut   *Int        `json:"cut_wei"`
	Pot   *Int        `json:"pot_wei"`
	Block uint64      `json:"block"`
	Tx    common.Hash `json:"tx"`
}

// NetworkDoc is /network.json: the round, the economy at a glance (the
// headline, where the fees went, LPT minted and burned over the last
// ended rounds) and the validator set. Fees by round and the buys are
// in /rounds.json.
type NetworkDoc struct {
	Head
	Round           *uint64 `json:"round"`
	RoundStartBlock *uint64 `json:"round_start_block"`
	RoundStartTime  *uint64 `json:"round_start_time"`
	RoundLength     *uint64 `json:"round_length_blocks"`
	// The round clock counts Solidity's block.number: on Arbitrum the L1
	// block number, which RoundStartBlock and Head.Block, the L2 blocks,
	// are not. ClockBlock is that number at the page's block, and
	// RoundClockStart at the round's start; RoundLength is in it.
	ClockBlock      *uint64         `json:"clock_block"`
	RoundClockStart *uint64         `json:"round_start_clock_block"`
	TotalFees       *Int            `json:"total_fees_usdc_micro"`
	TotalStake      *Int            `json:"total_stake_wei"`
	LPTSupply       *Int            `json:"lpt_supply_wei"`
	NetworkHeld     *Int            `json:"network_held_usdc_micro"`
	Executor        *common.Address `json:"executor"`
	Validators      *[]Named        `json:"validators"`
	Headline        Headline        `json:"headline"`
	FeeFlow         FeeFlows        `json:"fee_flow"`
	Minted          MintedRounds    `json:"rounds"`
	ComputedCheck   *ComputedCheck  `json:"computed_check"`
	MFS             *MFSBalance     `json:"mfs"`
	Traders         []PoolTrader    `json:"traders"`
}

// PoolTrader is an account that traded at the deployment's pool, the one
// its buyback buys from, other than a buyback executor: the round of each
// swap whose output it took (Swap's to) and of each time it added depth
// (Mint's sender), from the pool's events. Listed in the order each first
// traded.
type PoolTrader struct {
	Named
	Swaps []uint64 `json:"swap_rounds"`
	Adds  []uint64 `json:"depth_added_rounds"`
}

// MFSBalance is how well the nodes' work matches their stake (R-08): the
// window (from, to: the first and last of the last 24 ended rounds that had
// fees and stake, counted of them), its balance, the mean of its rounds'
// (each the sum of the round's reward shares, a million when every node's
// fee share is its stake share), and each node's shares over the window
// taken together: its fees out of all fees over it, its stake summed over
// its rounds out of the total stake summed the same way, and the smaller.
// Rounds is each of the last 48 ended rounds' balance, null for one with no
// fees or no stake or whose stakes are not read. Null when no round of the
// window had fees and stake.
type MFSBalance struct {
	From    uint64         `json:"from"`
	To      uint64         `json:"to"`
	Counted int            `json:"rounds_counted"`
	Balance *Int           `json:"balance_ppm"`
	Nodes   []MFSNode      `json:"nodes"`
	Rounds  []RoundBalance `json:"rounds"`
}

// MFSNode is a node's shares over MFSBalance's window, in millionths,
// floored.
type MFSNode struct {
	Named
	FeeShare    *Int `json:"fee_share_ppm"`
	StakeShare  *Int `json:"stake_share_ppm"`
	RewardShare *Int `json:"reward_share_ppm"`
}

// RoundBalance is one round's MFS balance.
type RoundBalance struct {
	Round   uint64 `json:"round"`
	Balance *Int   `json:"balance_ppm"`
}

// Headline is the economy in six figures. Fees are FeeSettled's gross: in
// the last ended round, and in all. LPT minted is every Claimed's paid and
// every RoundSharesMinted's two amounts; burned is every counted buy's
// burned and every UnpaidBurned's amount; net is minted less burned, and
// may be negative. Supply is LPT's totalSupply at the block. In round 1
// no round has ended: the last round's fees are null, and so is
// FeeFlows.LastRound, which is not a figure that failed to be read and is
// not listed in "unavailable". A buy whose round's executor in force was
// not read may or may not count: every figure it would be in (burned and
// net here, the buy stages of a flow, a charted round's burn, a list of
// buys holding its round) is null until it is read, its reason listed.
type Headline struct {
	FeesLastRound *Int `json:"fees_last_round_usdc_micro"`
	Fees          *Int `json:"fees_usdc_micro"`
	Minted        *Int `json:"lpt_minted_wei"`
	Burned        *Int `json:"lpt_burned_wei"`
	Net           *Int `json:"lpt_net_wei"`
	Supply        *Int `json:"lpt_supply_wei"`
}

// FeeFlow is where fees went, each stage a sum of the events that record
// it, never worked out from a rule: the fees and their node and network
// amounts (FeeSettled); what the buys spent, bought and burned (Bought,
// of the executor in force); what was bought and not burned and its split
// (BoughtCredited); the bought part nodes' claims paid (BoughtClaimed) and
// what closing burns burned of the nodes' amount (UnpaidBurned). Each is
// summed by the round its own event carries. BurnPPM is the burn share of
// R-25's group 8 in force for the round.
type FeeFlow struct {
	Fees         *Int `json:"fees_usdc_micro"`
	Node         *Int `json:"node_usdc_micro"`
	Network      *Int `json:"network_usdc_micro"`
	Spent        *Int `json:"spent_usdc_micro"`
	Bought       *Int `json:"lpt_bought_wei"`
	Burned       *Int `json:"lpt_burned_wei"`
	NotBurned    *Int `json:"not_burned_wei"`
	ToTreasury   *Int `json:"to_treasury_wei"`
	ToValidators *Int `json:"to_validators_wei"`
	ToNodes      *Int `json:"to_nodes_wei"`
	NodesPaid    *Int `json:"nodes_paid_wei"`
	NodesBurned  *Int `json:"nodes_burned_wei"`
	BurnPPM      *Int `json:"burn_ppm"`
}

// AllTimeFlow is every round's flow, with the network share held now
// (networkHeld), which no round's events give; its burn share is the
// current round's.
type AllTimeFlow struct {
	FeeFlow
	Held *Int `json:"network_held_usdc_micro"`
}

// RoundFeeFlow is one round's flow.
type RoundFeeFlow struct {
	Round uint64 `json:"round"`
	FeeFlow
}

// FeeFlows is the flow in all, and in the last ended round: null while no
// round has ended.
type FeeFlows struct {
	AllTime   *AllTimeFlow  `json:"all_time"`
	LastRound *RoundFeeFlow `json:"last_round"`
}

// MintedRounds is LPT minted and burned in each of the last ended rounds,
// from and to, oldest first, each placed in the round its transaction ran
// in (the RoundStarted before it): what claims minted to nodes, the share
// mints' validators' and treasury's amounts, and what buys and closing
// burns burned.
type MintedRounds struct {
	From   *uint64       `json:"from"`
	To     *uint64       `json:"to"`
	Minted []MintedRound `json:"minted"`
}

// MintedRound is one round of MintedRounds.
type MintedRound struct {
	Round      uint64 `json:"round"`
	Nodes      *Int   `json:"nodes_wei"`
	Validators *Int   `json:"validators_wei"`
	Treasury   *Int   `json:"treasury_wei"`
	Burned     *Int   `json:"burned_wei"`
}

// RoundsDoc is /rounds.json: lists keyed by round, from and to (the
// newest rounds by default, ?from=A&to=B for others): every round's fees
// with its node and network amounts, and every buy of the executor in
// force for its round, oldest first: null while a round of the window has
// a buy whose executor in force was not read.
//
// It also holds the Rounds page: the paid-later grid, which is the same
// whatever window is asked, and one row per round of the window.
type RoundsDoc struct {
	Head
	From        *uint64      `json:"from"`
	To          *uint64      `json:"to"`
	FeesByRound *[]RoundFlow `json:"fees_by_round"`
	Buys        *[]Buy       `json:"buys"`
	Rows        *[]RoundRow  `json:"rounds"`
	Grid        *Grid        `json:"grid"`
}

// RoundRow is one round of the Rounds table: its fees (FeeSettled); what
// was minted for it (its claims' paid and its share mint); what was burned
// in it (the buys of the round and the closing burns that ran in it, null
// while a buy of it has an executor in force not read); its buy; and, for
// an ended round, what was never minted for it, computed (RowComputed).
type RoundRow struct {
	Round    uint64       `json:"round"`
	Fees     *Int         `json:"fees_usdc_micro"`
	Minted   *Int         `json:"minted_wei"`
	Burned   *Int         `json:"burned_wei"`
	Buy      *RoundBuy    `json:"buy"`
	Computed *RowComputed `json:"computed"`
}

// RowComputed is a round's never-minted figure as its page computes it,
// and the round's check: matched, unchecked or disagrees, or "catching
// up" while its line of rounds.jsonl is not read. NeverMinted is null
// while the round's shares are not minted, while it disagrees with the
// chain, and while catching up; Null says which.
type RowComputed struct {
	NeverMinted *Int   `json:"never_minted_wei"`
	Check       string `json:"check"`
	Null        string `json:"null_because,omitempty"`
}

// Grid is the paid-later grid: where each node's reward of each of the
// last rounds stands (R-12). Its columns are the last d + 5 rounds to the
// current one, d the reward delay in force for the current round, at most
// gridMax; each cell's state is from the delay in force for its own
// round. Rows are the first gridRows registered nodes by stake now; every
// other registered node is counted in Others.
type Grid struct {
	Columns []GridColumn `json:"columns"`
	Nodes   []GridRow    `json:"nodes"`
	Others  []GridCounts `json:"others"`
}

// GridColumn is a round of the grid and the reward delay in force for it
// (null when not read).
type GridColumn struct {
	Round       uint64 `json:"round"`
	RewardDelay *Int   `json:"reward_delay"`
}

// GridRow is one node's row of the grid: a cell for each column.
type GridRow struct {
	Named
	Stake *Int       `json:"stake_wei"`
	Cells []GridCell `json:"cells"`
}

// GridCell is where a node's reward of one round stands: its state and
// window (rewardState with the round's own delay; null when the delay or
// the claim is not read), its fees, and for a claimed round what the
// claim paid, the score it applied and the round it ran in.
type GridCell struct {
	Round          uint64  `json:"round"`
	State          *string `json:"state"`
	ClaimableFrom  *uint64 `json:"claimable_from"`
	ClaimableUntil *uint64 `json:"claimable_until"`
	Fees           *Int    `json:"fees_usdc_micro"`
	Paid           *Int    `json:"paid_wei"`
	Score          *Int    `json:"claim_score"`
	ClaimedIn      *uint64 `json:"claimed_in"`
}

// GridCounts is a node not drawn in the grid: how many of its cells in the
// grid's columns are in each state, and those whose state is not read.
type GridCounts struct {
	Named
	Stake     *Int `json:"stake_wei"`
	Waiting   int  `json:"waiting"`
	Claimable int  `json:"claimable"`
	Claimed   int  `json:"claimed"`
	Expired   int  `json:"expired"`
	NotRead   int  `json:"not_read"`
}

// NodeRow is one registered node in /orchestrators.json.
type NodeRow struct {
	Named
	RegisteredRound *uint64 `json:"registered_round"`
	Stake           *Int    `json:"stake_wei"`
	Cut             *Int    `json:"cut_millionths"`
	ScoreNow        *Int    `json:"score_now"`
	FeesThisRound   *Int    `json:"fees_this_round_usdc_micro"`
	Flow
	Claims  int  `json:"claims"`
	LPTPaid *Int `json:"lpt_paid_wei"`
	// FeeShareKept is what the node keeps of its USDC half this round.
	FeeShareKept *Int `json:"fee_share_kept_millionths"`
	// Seated is whether the node is in the validator set this round
	// (membersAt); StakeShare its stake this round over the total
	// (stakeAt / totalStakeAt), in millionths, floored.
	Seated      *bool        `json:"seated"`
	StakeShare  *Int         `json:"stake_share_ppm"`
	LatestClaim *LatestClaim `json:"latest_claim"`
}

// LatestClaim is the node's claim of the latest round it claimed: what it
// paid and its split into the node's cut and its holders' pot (Claimed),
// and the bought part it paid and that part's cut (BoughtClaimed, null
// with none).
type LatestClaim struct {
	Round      uint64 `json:"round"`
	InRound    uint64 `json:"in_round"`
	Score      *Int   `json:"score"`
	Paid       *Int   `json:"paid_wei"`
	Cut        *Int   `json:"cut_wei"`
	Pot        *Int   `json:"pot_wei"`
	BoughtPaid *Int   `json:"bought_paid_wei"`
	BoughtCut  *Int   `json:"bought_cut_wei"`
}

// OrchestratorsDoc is /orchestrators.json.
type OrchestratorsDoc struct {
	Head
	Orchestrators *[]NodeRow `json:"orchestrators"`
}

// NodeDoc is /orchestrators/<address>.json: everything the node's page
// shows, as node and testnet, then its fees by payer, and its fees by
// round and its claims of the rounds from and to (the newest by default,
// ?from=A&to=B for others), its latest claim, its row of the paid-later
// grid and its holders.
type NodeDoc struct {
	Head
	Label       *string      `json:"label"`
	Simulated   bool         `json:"simulated"`
	Node        Node         `json:"node"`
	Testnet     Testnet      `json:"testnet"`
	FeesByPayer *[]NamedFlow `json:"fees_by_payer"`
	From        *uint64      `json:"from"`
	To          *uint64      `json:"to"`
	FeesByRound *[]RoundFlow `json:"fees_by_round"`
	Claims      *[]ClaimRow  `json:"claims"`
	Fees        *NodeFees    `json:"fee_share"`
	LatestClaim *LatestClaim `json:"latest_claim"`
	PaidLater   *GridRow     `json:"paid_later"`
	Holders     *[]Holder    `json:"holders"`
}

// Holder is an account the StakeLedger's events pair with the node, other
// than the node itself (its own bond is Node.Bond), and its bond with the
// node at the page's round, bondAt(holder, node, round): the stake it
// counts for the node from that round's start. A holder stays listed when
// its bond falls to zero; a bond that was not read is null, its reason in
// unavailable.
type Holder struct {
	Named
	Bond *Int `json:"bond_wei"`
}

// NodeFees is the holders' share of the node's USDC half (R-24), from the
// Broker's events: the share in force this round and one counting from a
// later round, each round's pot, what each holder withdrew from the pots,
// and what the pots of rounds with no stake paid each payout address.
type NodeFees struct {
	Kept     *Int          `json:"kept_millionths"`
	Next     *Int          `json:"next_kept_millionths"`
	NextFrom *uint64       `json:"next_from_round"`
	Pots     []FeePot      `json:"pots"`
	Holders  []NamedAmount `json:"withdrawn_by_holder"`
	Released []NamedAmount `json:"released_to_payout"`
}

// FeePot is everything added to the node's pot of a round.
type FeePot struct {
	Round uint64 `json:"round"`
	Pot   *Int   `json:"pot_usdc_micro"`
}

// NamedAmount is an amount of USDC paid to an address.
type NamedAmount struct {
	Named
	Amount *Int `json:"usdc_micro"`
}

// Node is the node shown.
type Node struct {
	Address    common.Address  `json:"address"`
	Registered *bool           `json:"registered"`
	Operator   *common.Address `json:"operator"`
	Payout     *common.Address `json:"payout"`
	Bond       *Int            `json:"bond_wei"`
	Stake      *Int            `json:"stake_wei"`
	Cut        *Int            `json:"cut_millionths"`
	ScoreNow   *Int            `json:"score_now"`
	PayoutUSDC *Int            `json:"payout_usdc_micro"`
	ETH        *Int            `json:"eth_wei"`
	LowGas     *bool           `json:"low_gas"`
	LowGasWei  *Int            `json:"low_gas_below_wei"`
	Rounds     []Round         `json:"rounds"`
}

// Round is one recent round of the node: its fees and stake as the claim
// reads them, and where its reward stands. A claimed round carries the
// score its claim applied and what it paid; an unclaimed one has no claim
// score, and the score a claim made now would read is the node's ScoreNow.
type Round struct {
	Round          uint64  `json:"round"`
	Fees           *Int    `json:"fees_usdc_micro"`
	Stake          *Int    `json:"stake_wei"`
	State          *string `json:"state"`
	ClaimableFrom  *uint64 `json:"claimable_from"`
	ClaimableUntil *uint64 `json:"claimable_until"`
	Claimed        *bool   `json:"claimed"`
	ClaimScore     *Int    `json:"claim_score"`
	Paid           *Int    `json:"paid_wei"`
	Pot            *Int    `json:"pot_wei"`
	Part           *Int    `json:"part_wei"`
	PartWithdrawn  *bool   `json:"part_withdrawn"`
}

// Testnet is what the node's page shows of the whole deployment.
type Testnet struct {
	Round           *uint64           `json:"round"`
	RoundStartBlock *uint64           `json:"round_start_block"`
	RoundStartTime  *uint64           `json:"round_start_time"`
	TotalFees       *Int              `json:"total_fees_usdc_micro"`
	Validators      *[]common.Address `json:"validators"`
	Executor        *common.Address   `json:"executor"`
	Buys            *[]Buy            `json:"buys"`
}

// AppRow is one payer in /apps.json: its deposit now and the release
// pending from it (earmarkOf(payer, address(0))), what it funded (each
// Funded's deposit and earmark) and had released, and its fees.
type AppRow struct {
	Named
	Deposit        *Int `json:"deposit_usdc_micro"`
	DepositPending *Int `json:"deposit_pending_usdc_micro"`
	Funded         *Int `json:"funded_usdc_micro"`
	Released       *Int `json:"released_usdc_micro"`
	Flow
}

// AppsDoc is /apps.json: the payer-by-node grid, and every payer.
type AppsDoc struct {
	Head
	Grid *AppsGrid `json:"grid"`
	Apps *[]AppRow `json:"apps"`
}

// AppsGrid is the fees each payer paid each node (FeeSettled's gross),
// all-time and in the last ended round (null in round 1): the first
// gridRows payers by all-time fees by the first gridRows nodes by
// all-time fees, each row with an "others" cell for the other nodes, and
// an "others" row for the other payers.
type AppsGrid struct {
	LastRound   *uint64       `json:"last_round"`
	Payers      []Named       `json:"payers"`
	Nodes       []Named       `json:"nodes"`
	OtherPayers int           `json:"other_payers"`
	OtherNodes  int           `json:"other_nodes"`
	Rows        []AppsGridRow `json:"rows"`
}

// AppsGridRow is a payer's row of the grid, or with Payer null the other
// payers': a cell for each node of the grid, then, with other nodes, one
// with Node null for them.
type AppsGridRow struct {
	Payer *common.Address `json:"payer"`
	Cells []PairFees      `json:"cells"`
}

// PairFees is what a payer, or the other payers, paid a node, or the other
// nodes.
type PairFees struct {
	Node      *common.Address `json:"node"`
	AllTime   *Int            `json:"all_time_fees_usdc_micro"`
	LastRound *Int            `json:"last_round_fees_usdc_micro"`
}

// AppDoc is /apps/<address>.json: the payer's row, its fees by round of
// the rounds from and to (the newest by default, ?from=A&to=B for
// others), and by node.
type AppDoc struct {
	Head
	AppRow
	From        *uint64     `json:"from"`
	To          *uint64     `json:"to"`
	FeesByRound []RoundFlow `json:"fees_by_round"`
	ByNode      []NamedFlow `json:"by_node"`
}

// The states of a round's reward (R-12).
const (
	stateWaiting   = "waiting"   // before its first claimable round
	stateClaimable = "claimable" // in its window and not claimed
	stateClaimed   = "claimed"
	stateExpired   = "expired" // its window passed unclaimed: never minted
)

// claimWindow is R-12's: round n is claimable in rounds n + d to n + d + 21.
const claimWindow = 21

// recentRounds is how many rounds before the current one a node's page
// lists: with the deployment's reward delay of 7, every round still
// claimable.
const recentRounds = 7 + claimWindow

// rewardState is where round n's reward stands in round now, with d the
// reward delay in force for n: claimable in rounds n + d to n + d + 21
// (R-12), from and until.
func rewardState(n, now, d uint64, claimed bool) (state string, from, until uint64) {
	from, until = n+d, n+d+claimWindow
	switch {
	case claimed:
		return stateClaimed, from, until
	case now < from:
		return stateWaiting, from, until
	case now <= until:
		return stateClaimable, from, until
	}
	return stateExpired, from, until
}

// RoundDoc is /rounds/<R>.json: how round R's rewards were divided. What
// R fixes and only views give (its parameter values and stakes) is from
// the index's rounds.jsonl; fees, claims, share mints and buys are sums of
// events. Three figures are computed from the rulebook and sit under
// "computed" (RoundComputed). Values and stakes are null until the
// round has ended and its line is read ("catching up").
type RoundDoc struct {
	Head
	Round      uint64         `json:"round"`
	Ended      *bool          `json:"ended"`
	Previous   *uint64        `json:"previous"`
	Next       *uint64        `json:"next"`
	Values     *RoundValues   `json:"values"`
	Fees       *Int           `json:"fees_usdc_micro"`
	TotalStake *Int           `json:"total_stake_wei"`
	Shares     *SharesMinted  `json:"shares_minted"`
	Minted     *Int           `json:"minted_wei"`
	Buy        *RoundBuy      `json:"buy"`
	Bought     *RoundBought   `json:"bought"`
	Nodes      *[]RoundNode   `json:"nodes"`
	Computed   *RoundComputed `json:"computed"`
}

// RoundValues is valuesAt of R-25's groups 1, 2, 3, 4 and 8 for the round.
type RoundValues struct {
	Fee         []*Int `json:"fee"`
	Emission    []*Int `json:"emission"`
	Schedule    []*Int `json:"schedule"`
	RewardDelay []*Int `json:"reward_delay"`
	BuybackCuts []*Int `json:"buyback_cuts"`
}

// SharesMinted is the round's RoundSharesMinted (R-10) and the round the
// mint ran in.
type SharesMinted struct {
	Validators *Int   `json:"validators_wei"`
	Treasury   *Int   `json:"treasury_wei"`
	InRound    uint64 `json:"in_round"`
}

// RoundBuy is the sum of the round's buys by the executor in force for it
// (Bought).
type RoundBuy struct {
	Buys      int  `json:"buys"`
	USDCIn    *Int `json:"usdc_in_micro"`
	LPTBought *Int `json:"lpt_bought_wei"`
	Burned    *Int `json:"burned_wei"`
}

// RoundBought is what was bought in the round and not burned (R-28): its
// hand-over to Claims and split (BoughtCredited), what the nodes' claims
// paid of the nodes' part (BoughtClaimed) and what its closing burn burned
// (UnpaidBurned, null until it runs).
type RoundBought struct {
	NotBurned    *Int `json:"not_burned_wei"`
	ToTreasury   *Int `json:"to_treasury_wei"`
	ToValidators *Int `json:"to_validators_wei"`
	ToNodes      *Int `json:"to_nodes_wei"`
	NodesPaid    *Int `json:"nodes_paid_wei"`
	NodesBurned  *Int `json:"nodes_burned_wei"`
}

// RoundNode is one node in the round: its fees (FeeSettled) and stake
// (rounds.jsonl), its two shares in millionths, floored, the smaller of
// them, its reward share, and which binds (R-08: fees when fee ×
// totalStake ≤ stake × totalFee, stake otherwise, none when either total
// is 0, null until the stakes are read); where its
// reward stands, its claim (Claimed, and BoughtClaimed's part), and its
// computed eligible reward and the part its claim's score withheld.
type RoundNode struct {
	Named
	Fees       *Int `json:"fees_usdc_micro"`
	Stake      *Int `json:"stake_wei"`
	FeeShare   *Int `json:"fee_share_ppm"`
	StakeShare *Int `json:"stake_share_ppm"`
	// RewardShare is the smaller of the two (R-08), null while either is.
	RewardShare *Int          `json:"reward_share_ppm"`
	Binds       *string       `json:"binds"`
	State       *string       `json:"state"`
	Claim       *RoundClaim   `json:"claim"`
	Computed    *NodeComputed `json:"computed"`
}

// RoundClaim is a node's Claimed event of the round, the round it ran in,
// and the bought part it paid (BoughtClaimed, null with none).
type RoundClaim struct {
	InRound    uint64 `json:"in_round"`
	Score      *Int   `json:"score"`
	Paid       *Int   `json:"paid_wei"`
	Cut        *Int   `json:"cut_wei"`
	Pot        *Int   `json:"pot_wei"`
	BoughtPaid *Int   `json:"bought_paid_wei"`
}

// NodeComputed is a node's eligible reward, R-08's one division at score
// 10^6, and what its claim's score withheld of it (null before a claim).
type NodeComputed struct {
	Eligible *Int `json:"eligible_wei"`
	Withheld *Int `json:"withheld_by_score_wei"`
}

// RoundComputed is the round's computed figures: the ceiling (R-05); the
// nodes' part of it, the ceiling less the validators' and treasury's
// amounts minted; the nodes' eligible rewards summed; and what was never
// minted (R-09), the ceiling less what was minted for the round, split
// into capped (the nodes' part less the eligible rewards: the stake cap
// and R-08's rounding), withheld by score, expired and unclaimed (the
// eligible rewards of nodes whose window closed unclaimed, and of those
// still to claim). Final once the round's claim window has closed and its
// shares are minted. Check is how the round's payments on chain compare.
// A figure is null with its reason in "unavailable": every one while the
// round disagrees with the chain, and what was never minted while the
// shares are not minted.
type RoundComputed struct {
	Ceiling     *Int  `json:"ceiling_wei"`
	NodePart    *Int  `json:"node_part_wei"`
	Eligible    *Int  `json:"eligible_wei"`
	Capped      *Int  `json:"capped_wei"`
	Withheld    *Int  `json:"withheld_by_score_wei"`
	Unclaimed   *Int  `json:"unclaimed_wei"`
	Expired     *Int  `json:"expired_wei"`
	NeverMinted *Int  `json:"never_minted_wei"`
	Final       bool  `json:"final"`
	Check       Check `json:"check"`
}

// Check is how a round's payments on chain compare with the rulebook's
// figures from the explorer's inputs: every Claimed of the round against
// R-08's division at its score, and RoundSharesMinted against R-10's two.
// A claim at score 0 pays 0 whatever the ceiling is, and is counted apart;
// a share mint constrains nothing when both its shares are 0. State is
// "disagrees" when any differs, "matched" when a share mint that
// constrains or a claim above score 0 was compared and all agree, and
// "unchecked" when nothing that constrains has been observed.
type Check struct {
	State           string `json:"state"`
	ClaimsCompared  int    `json:"claims_compared"`
	ZeroScoreClaims int    `json:"zero_score_claims"`
	SharesCompared  bool   `json:"shares_compared"`
}

// The states of a round's check.
const (
	checkMatched   = "matched"
	checkUnchecked = "unchecked"
	checkDisagrees = "disagrees"
)

// ComputedCheck is /network.json's count of ended rounds by their check:
// matched, unchecked, the rounds that disagree with the chain, and the
// ended rounds whose values and stakes the index has not read yet.
type ComputedCheck struct {
	Matched     int      `json:"matched"`
	Unchecked   int      `json:"unchecked"`
	Disagreeing []uint64 `json:"disagreeing_rounds"`
	CatchingUp  int      `json:"catching_up"`
}
