package main

import (
	"os"
	"strings"
	"testing"

	"github.com/ethereum/go-ethereum/common"
)

// A removed node's record is written with the list, dropped when the node
// is listed again, and kept only while a join it makes stale could still
// be fresh.
func TestARemovedNodesRecordIsKeptOnlyWhileNeeded(t *testing.T) {
	b := newBook(t, entry{nodeA, "http://a.example", 1000, 0, 0})
	b.max, b.evictAfter = 1, 1
	b.setRound(5)
	b.answered(nodeA, 5, false)
	if _, ref := b.accept(entry{Node: nodeB, URL: "http://b.example", IssuedAt: 1000}); ref != nil {
		t.Fatal(ref)
	}
	if data, _ := os.ReadFile(b.path); !strings.Contains(string(data), removedTag+strings.ToLower(nodeA.Hex())+" 1000\n") {
		t.Fatalf("the removed node is not recorded:\n%s", data)
	}
	b.max = 2
	if _, ref := b.accept(entry{Node: nodeA, URL: "http://a.example", IssuedAt: 1001}); ref != nil {
		t.Fatal(ref)
	}
	if data, _ := os.ReadFile(b.path); strings.Contains(string(data), removedTag) {
		t.Fatalf("a listed node is still recorded as removed:\n%s", data)
	}

	nodeC := common.HexToAddress("0x00000000000000000000000000000000000000cc")
	b.gone[nodeC] = 1000
	for _, c := range []struct {
		issued int64
		kept   bool
	}{{1000 + 2*joinWindow, true}, {1000 + 2*joinWindow + 1, false}} {
		if _, ref := b.accept(entry{Node: nodeB, URL: "http://b.example", IssuedAt: c.issued}); ref != nil {
			t.Fatal(ref)
		}
		if _, gone, err := readBook(b.path); err != nil || (gone[nodeC] == 1000) != c.kept {
			t.Fatalf("after a join issued at %d: removed %v, %v; want node c kept %v", c.issued, gone, err, c.kept)
		}
	}
}

// The removed nodes' lines are comments: a list file holding them reads
// as the same list to parseList, as it did to earlier senders.
func TestRemovedLinesAreCommentsToTheList(t *testing.T) {
	entries := []entry{{nodeA, "http://a.example", 5, 2, 3}}
	data := formatBook(entries, map[common.Address]int64{nodeB: 7})
	got, err := parseList(data)
	if err != nil || len(got) != 1 || got[0] != entries[0] {
		t.Fatalf("parseList: %v, %v", got, err)
	}
	removed, err := parseRemoved(data)
	if err != nil || len(removed) != 1 || removed[nodeB] != 7 {
		t.Fatalf("parseRemoved: %v, %v", removed, err)
	}
	if _, err := parseRemoved([]byte(removedTag + "0xnot 7\n")); err == nil {
		t.Fatal("a removed line it cannot read was accepted")
	}
}
