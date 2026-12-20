package orchestrator

import (
	"encoding/json"
	"math/big"
	"testing"

	"github.com/ethereum/go-ethereum/crypto"
	"github.com/livepeer/node/pm"
	"github.com/stretchr/testify/require"
)

// Run in the pinned node's own package while building the operator image.
func TestKitFixedTickets(t *testing.T) {
	require.True(t, perAppTickets)
	e, _, key, _ := newRecipientTestEngine(t)
	payer := crypto.PubkeyToAddress(key.PublicKey)
	rate := big.NewRat(1_000_000, 1)
	for usd, face := range map[string]int64{
		"0.999999": 1_000_000, "1": 1_000_000, "0.000002": 2, "2.75": 2_750_000, "10": 10_000_000,
	} {
		quote := priceInfo{Price: json.Number(usd), Unit: "fixed"}
		require.NoError(t, normalizePriceAt(&quote, rate))
		require.Equal(t, usd, quote.PriceUSD.String())
		price, paid := paymentPrice(quote)
		require.True(t, paid)
		require.Equal(t, face-1, price)
		_, err := e.MakeChallenge(t.Context(), "app", usd, payer, price, quote.Unit, "https://orch.example")
		require.NoError(t, err)
		_, err = e.RefreshChallenge(t.Context(), usd, payer, "https://orch.example")
		require.NoError(t, err)
		info, err := e.ChallengeInfo(usd)
		require.NoError(t, err)
		params := pm.TicketParams{
			FaceValue: new(big.Int).SetBytes(info.TicketParams.FaceValue),
			WinProb:   new(big.Int).SetBytes(info.TicketParams.WinProb),
		}
		require.Equal(t, face, params.FaceValue.Int64())
		count, err := pm.RemoteBatchSize(params, big.NewRat(info.Price.PricePerUnit, 1), new(big.Rat))
		require.NoError(t, err)
		require.Equal(t, 1, count)
	}
	for _, usd := range []string{"0", "0.000001", "1.0000001"} {
		require.Error(t, normalizePriceAt(&priceInfo{Price: json.Number(usd), Unit: "fixed"}, rate))
	}
	require.Equal(t, int64(10), e.faceValue.Int64())
}
