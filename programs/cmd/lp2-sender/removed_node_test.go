package main

import (
	"testing"

	"github.com/ethereum/go-ethereum/crypto"
)

// A node removed to make room stays removed across a restart: its join
// from before, still fresh, is stale after the list file is opened again,
// and a newer one lists it when there is room.
func TestARemovedNodesJoinsStayStaleAfterARestart(t *testing.T) {
	fx := newJoinFixture(t, 1)
	b := fx.j.book
	b.evictAfter = 1
	k, _ := crypto.GenerateKey()
	gone := crypto.PubkeyToAddress(k.PublicKey)
	fx.registered[gone] = true
	fx.recipient["https://gone.example"] = gone
	fx.recipient["https://n.example"] = fx.addr
	now := fx.now.Unix()
	oldJoin := fx.body(t, k, gone, "https://gone.example", now-10)
	b.setRound(1)
	if status, s, _ := fx.post(t, oldJoin); status != 200 || s != "listed" {
		t.Fatalf("the first node: HTTP %d %s", status, s)
	}
	b.setRound(2)
	b.answered(gone, 2, false)
	if status, s, _ := fx.post(t, fx.body(t, fx.key, fx.addr, "https://n.example", now)); status != 200 || s != "listed" {
		t.Fatalf("the new node: HTTP %d %s, want 200 listed", status, s)
	}

	// Restarted at once, with room for two.
	reopened, err := openBook(b.path, 2)
	if err != nil {
		t.Fatal(err)
	}
	fx.j.book = reopened
	if status, code, _ := fx.post(t, oldJoin); status != 400 || code != codeStale {
		t.Fatalf("the removed node's old join after a restart: HTTP %d %s, want 400 %s", status, code, codeStale)
	}
	if status, s, _ := fx.post(t, fx.body(t, k, gone, "https://gone.example", now-9)); status != 200 || s != "listed" {
		t.Fatalf("the removed node's newer join: HTTP %d %s, want 200 listed", status, s)
	}
}
