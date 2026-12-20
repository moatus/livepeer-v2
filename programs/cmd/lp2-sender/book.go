package main

import (
	"log"
	"sync"
	"time"

	"github.com/ethereum/go-ethereum/common"
)

// book is the sender's state: the list, which is also the list file, and
// what it holds in memory only (which nodes are being paid now, when each
// may next be tried, when each joined). Every change to the list is
// written to the file before it is used.
type book struct {
	mu       sync.Mutex
	path     string
	max      int
	entries  []entry
	inFlight map[common.Address]bool
	nextTry  map[common.Address]time.Time
	joinedAt map[common.Address]time.Time
	onAccept func(common.Address)

	// Making room. With evictAfter 0 a listed node keeps its place for
	// ever. Otherwise, when the list is full and a new node joins, it takes
	// the place of a node that is gone: one not seen answering with a
	// challenge for evictAfter rounds, whose last attempt in this round,
	// made by this sender since it started, failed before any payment.
	evictAfter uint64
	round      uint64                    // the round the loop last read; 0 before it has read one
	failedIn   map[common.Address]uint64 // the round of a node's last attempt that failed at its challenge
	gone       map[common.Address]int64  // the issuedAt of each node removed to make room, so its old joins stay stale; kept in the list file
}

func openBook(path string, max int) (*book, error) {
	entries, gone, err := readBook(path)
	if err != nil {
		return nil, err
	}
	return &book{path: path, max: max, entries: entries, inFlight: map[common.Address]bool{},
		nextTry: map[common.Address]time.Time{}, joinedAt: map[common.Address]time.Time{},
		failedIn: map[common.Address]uint64{}, gone: gone}, nil
}

// setRound records the round the loop has read.
func (b *book) setRound(r uint64) {
	b.mu.Lock()
	defer b.mu.Unlock()
	b.round = r
}

// evictable is whether e is gone and may be removed to make room: not
// seen answering for evictAfter rounds, and its last attempt, in the
// current round, failed at its challenge. A node this sender has not yet
// tried since it started, or one that answered this round, is never
// evictable, so a restart after a long stop removes no live node.
func (b *book) evictable(e entry) bool {
	return b.evictAfter > 0 && b.round > 0 && e.SeenRound+b.evictAfter <= b.round && b.failedIn[e.Node] == b.round &&
		!b.inFlight[e.Node]
}

// stalest is the index of the evictable node seen longest ago, or -1.
func (b *book) stalest() int {
	at := -1
	for i, e := range b.entries {
		if b.evictable(e) && (at < 0 || e.SeenRound < b.entries[at].SeenRound) {
			at = i
		}
	}
	return at
}

// isDue is the once-per-round rule: a node is sent a paid request in a
// round only if it has not been sent one in that round or a later one.
// The round a node was last sent one is written to the list file before
// the request is sent, so a restarted sender does not send it another.
func isDue(e entry, round uint64) bool {
	return e.PaidRound < round
}

func (b *book) find(node common.Address) int {
	for i, e := range b.entries {
		if e.Node == node {
			return i
		}
	}
	return -1
}

func (b *book) list() []entry {
	b.mu.Lock()
	defer b.mu.Unlock()
	return append([]entry(nil), b.entries...)
}

// lastJoin is the issuedAt of the last join accepted for node.
func (b *book) lastJoin(node common.Address) (int64, bool) {
	b.mu.Lock()
	defer b.mu.Unlock()
	if i := b.find(node); i >= 0 {
		return b.entries[i].IssuedAt, true
	}
	t, ok := b.gone[node]
	return t, ok
}

// full says whether node would be refused for want of room: it is not
// listed and the list holds its most.
func (b *book) full(node common.Address) bool {
	b.mu.Lock()
	defer b.mu.Unlock()
	return b.find(node) < 0 && len(b.entries) >= b.max && b.stalest() < 0
}

// accept lists e, or updates the URL and issuedAt of the node already
// listed, keeping the round it was last paid in, and writes the list.
// The freshness and room checks are made again here, under the lock, so
// two joins at once cannot both pass them.
func (b *book) accept(e entry) (bool, *refusal) {
	b.mu.Lock()
	i := b.find(e.Node)
	next := append([]entry(nil), b.entries...)
	if t, ok := b.gone[e.Node]; i < 0 && ok && e.IssuedAt <= t {
		b.mu.Unlock()
		return false, refuse(codeStale, "issuedAt %d is not newer than the last join accepted for the node, %d", e.IssuedAt, t)
	}
	var evicted *entry
	// A node joining has just answered with a challenge paying it.
	e.SeenRound = b.round
	if i >= 0 {
		if e.IssuedAt <= next[i].IssuedAt {
			b.mu.Unlock()
			return false, refuse(codeStale, "issuedAt %d is not newer than the last join accepted for the node, %d", e.IssuedAt, next[i].IssuedAt)
		}
		e.PaidRound = next[i].PaidRound
		e.SeenRound = max(e.SeenRound, next[i].SeenRound)
		next[i] = e
	} else {
		if len(next) >= b.max {
			at := b.stalest()
			if at < 0 {
				b.mu.Unlock()
				return false, refuse(codeFull, "the list holds its most nodes")
			}
			evicted = &entry{}
			*evicted = next[at]
			next = append(next[:at], next[at+1:]...)
		}
		next = append(next, e)
	}
	// The removed nodes' last joins, as they are once e is accepted. One
	// is kept only while a join it makes stale could still be fresh:
	// e.IssuedAt is within joinWindow of the clock, so a join no newer
	// than one more than 2*joinWindow older is refused as too old.
	gone := map[common.Address]int64{}
	for n, t := range b.gone {
		if n != e.Node && t >= e.IssuedAt-2*joinWindow {
			gone[n] = t
		}
	}
	if evicted != nil {
		gone[evicted.Node] = evicted.IssuedAt
	}
	if err := writeBook(b.path, next, gone); err != nil {
		b.mu.Unlock()
		return false, refuse(codeUnavailable, "could not write the list: %v", err)
	}
	b.entries = next
	b.gone = gone
	b.joinedAt[e.Node] = time.Now()
	delete(b.nextTry, e.Node)
	if evicted != nil {
		delete(b.failedIn, evicted.Node)
		delete(b.nextTry, evicted.Node)
		delete(b.joinedAt, evicted.Node)
		log.Printf("removed: node %s at %s, not seen answering since round %d (now round %d), to make room for node %s",
			evicted.Node, evicted.URL, evicted.SeenRound, b.round, e.Node)
	}
	b.mu.Unlock()
	if b.onAccept != nil {
		b.onAccept(e.Node)
	}
	return i >= 0, nil
}

// take returns the nodes due in round that are not being paid now and
// whose retry wait has passed, and marks them as being paid.
func (b *book) take(round uint64, now time.Time) []entry {
	b.mu.Lock()
	defer b.mu.Unlock()
	var out []entry
	for _, e := range b.entries {
		if isDue(e, round) && !b.inFlight[e.Node] && !now.Before(b.nextTry[e.Node]) {
			b.inFlight[e.Node] = true
			out = append(out, e)
		}
	}
	return out
}

// markPaid records, in the list file, that node is sent its paid request
// for round. It is called before the request is sent.
func (b *book) markPaid(node common.Address, round uint64) error {
	b.mu.Lock()
	defer b.mu.Unlock()
	i := b.find(node)
	if i < 0 {
		return nil
	}
	next := append([]entry(nil), b.entries...)
	next[i].PaidRound = round
	next[i].SeenRound = max(next[i].SeenRound, round)
	if err := writeBook(b.path, next, b.gone); err != nil {
		return err
	}
	b.entries = next
	return nil
}

// answered records that node answered in round with a challenge paying
// it, writing the list when that is a later round than it has. ok false
// records instead that its attempt in round failed at the challenge.
func (b *book) answered(node common.Address, round uint64, ok bool) error {
	b.mu.Lock()
	defer b.mu.Unlock()
	i := b.find(node)
	if i < 0 {
		return nil
	}
	if !ok {
		b.failedIn[node] = round
		return nil
	}
	delete(b.failedIn, node)
	if b.entries[i].SeenRound >= round {
		return nil
	}
	next := append([]entry(nil), b.entries...)
	next[i].SeenRound = round
	if err := writeBook(b.path, next, b.gone); err != nil {
		return err
	}
	b.entries = next
	return nil
}

// done ends a node's attempt. With retry, it may be tried again in the
// same round after wait.
func (b *book) done(node common.Address, retry bool, wait time.Duration) {
	b.mu.Lock()
	defer b.mu.Unlock()
	delete(b.inFlight, node)
	if retry {
		b.nextTry[node] = time.Now().Add(wait)
	}
}

// firstRelay returns how long ago node's join was accepted, once: for
// the first relay after a join.
func (b *book) firstRelay(node common.Address) (time.Duration, bool) {
	b.mu.Lock()
	defer b.mu.Unlock()
	t, ok := b.joinedAt[node]
	if ok {
		delete(b.joinedAt, node)
	}
	return time.Since(t), ok
}
