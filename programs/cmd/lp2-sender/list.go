package main

import (
	"bufio"
	"bytes"
	"fmt"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"strings"

	"github.com/ethereum/go-ethereum/common"
)

// entry is one line of the list: a node that joined, the URL it signed,
// the issuedAt of its last accepted join, the last round it was sent a
// paid request in (0: none yet), and the last round it answered with a
// challenge paying it (0: none yet), which is how long it has been seen
// alive.
type entry struct {
	Node      common.Address
	URL       string
	IssuedAt  int64
	PaidRound uint64
	SeenRound uint64
}

const listHeader = "# lp2-sender's list of nodes, written by lp2-sender alone: node url issuedAt paidRound seenRound\n"

// removedTag begins the comment line "# removed node issuedAt" that keeps,
// in the same file and the same atomic write as the list, the issuedAt of
// the last join accepted for a node removed to make room, so its earlier
// joins stay stale after a restart. Being a comment, it is skipped by
// parseList and by earlier senders.
const removedTag = "# removed "

// parseList reads the list file's lines: "node url issuedAt paidRound
// seenRound", with blank lines and # comments skipped. A line of the
// earlier four fields, with no seenRound, is read as seen in its
// paidRound. Any other line is an error,
// naming its line number: the sender is the list's only writer, so a
// line it cannot read is not dropped, which would lose it at the next
// write.
func parseList(data []byte) ([]entry, error) {
	var out []entry
	listed := map[common.Address]bool{}
	sc := bufio.NewScanner(bytes.NewReader(data))
	sc.Buffer(make([]byte, 0, 4096), 1<<20)
	for line := 1; sc.Scan(); line++ {
		text := strings.TrimSpace(sc.Text())
		if text == "" || strings.HasPrefix(text, "#") {
			continue
		}
		f := strings.Fields(text)
		if (len(f) != 4 && len(f) != 5) || !common.IsHexAddress(f[0]) {
			return nil, fmt.Errorf("line %d: want \"node url issuedAt paidRound seenRound\"", line)
		}
		issued, err := strconv.ParseInt(f[2], 10, 64)
		if err != nil || issued <= 0 {
			return nil, fmt.Errorf("line %d: issuedAt %q is not a positive whole number of seconds", line, f[2])
		}
		paid, err := strconv.ParseUint(f[3], 10, 64)
		if err != nil {
			return nil, fmt.Errorf("line %d: paidRound %q is not a whole number", line, f[3])
		}
		seen := paid
		if len(f) == 5 {
			if seen, err = strconv.ParseUint(f[4], 10, 64); err != nil {
				return nil, fmt.Errorf("line %d: seenRound %q is not a whole number", line, f[4])
			}
		}
		e := entry{Node: common.HexToAddress(f[0]), URL: f[1], IssuedAt: issued, PaidRound: paid, SeenRound: seen}
		if listed[e.Node] {
			return nil, fmt.Errorf("line %d: node %s is listed twice", line, e.Node)
		}
		listed[e.Node] = true
		out = append(out, e)
	}
	return out, sc.Err()
}

// parseRemoved reads the list file's "# removed node issuedAt" lines.
func parseRemoved(data []byte) (map[common.Address]int64, error) {
	out := map[common.Address]int64{}
	sc := bufio.NewScanner(bytes.NewReader(data))
	sc.Buffer(make([]byte, 0, 4096), 1<<20)
	for line := 1; sc.Scan(); line++ {
		text := strings.TrimSpace(sc.Text())
		if !strings.HasPrefix(text, removedTag) {
			continue
		}
		f := strings.Fields(strings.TrimPrefix(text, removedTag))
		if len(f) != 2 || !common.IsHexAddress(f[0]) {
			return nil, fmt.Errorf("line %d: want \"%snode issuedAt\"", line, removedTag)
		}
		issued, err := strconv.ParseInt(f[1], 10, 64)
		if err != nil || issued <= 0 {
			return nil, fmt.Errorf("line %d: issuedAt %q is not a positive whole number of seconds", line, f[1])
		}
		out[common.HexToAddress(f[0])] = issued
	}
	return out, sc.Err()
}

// formatList is the list file's text for entries, in their order.
func formatList(entries []entry) []byte { return formatBook(entries, nil) }

// formatBook is the list file's text for entries, in their order, and
// for the removed nodes' last joins.
func formatBook(entries []entry, removed map[common.Address]int64) []byte {
	var b bytes.Buffer
	b.WriteString(listHeader)
	for _, e := range entries {
		fmt.Fprintf(&b, "%s %s %d %d %d\n", strings.ToLower(e.Node.Hex()), e.URL, e.IssuedAt, e.PaidRound, e.SeenRound)
	}
	nodes := make([]string, 0, len(removed))
	for n, issued := range removed {
		nodes = append(nodes, fmt.Sprintf("%s%s %d\n", removedTag, strings.ToLower(n.Hex()), issued))
	}
	sort.Strings(nodes)
	for _, l := range nodes {
		b.WriteString(l)
	}
	return b.Bytes()
}

// readList reads the list file; a file that does not exist is an empty list.
func readList(path string) ([]entry, error) {
	out, _, err := readBook(path)
	return out, err
}

// readBook reads the list file and its removed nodes' last joins.
func readBook(path string) ([]entry, map[common.Address]int64, error) {
	data, err := os.ReadFile(path)
	if os.IsNotExist(err) {
		return nil, map[common.Address]int64{}, nil
	}
	if err != nil {
		return nil, nil, err
	}
	out, err := parseList(data)
	if err != nil {
		return nil, nil, fmt.Errorf("%s: %w", path, err)
	}
	removed, err := parseRemoved(data)
	if err != nil {
		return nil, nil, fmt.Errorf("%s: %w", path, err)
	}
	return out, removed, nil
}

// writeList replaces the list file with entries and no removed nodes.
func writeList(path string, entries []entry) error { return writeBook(path, entries, nil) }

// writeBook replaces the list file atomically: the new text goes to a
// file beside it, which is flushed to disk and then renamed over it. A
// reader, or a sender restarted after a crash, sees the old list or the
// new one, never part of one.
func writeBook(path string, entries []entry, removed map[common.Address]int64) error {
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
	if _, err := tmp.Write(formatBook(entries, removed)); err != nil {
		return err
	}
	if err := tmp.Chmod(0o644); err != nil {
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
	if d, err := os.Open(dir); err == nil {
		d.Sync()
		d.Close()
	}
	return nil
}
