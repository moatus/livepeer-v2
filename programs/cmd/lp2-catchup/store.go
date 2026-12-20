package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"os/exec"
	"strings"

	"github.com/ethereum/go-ethereum/common"
)

// The node's ticket store migrations this program reads, by version, file
// and SHA-256, as the node's migrations table records them. Any other
// schema is refused: the queries below are written for this one.
var pinnedMigrations = []migration{
	{1, "001_initial.sql", "02186f908213b9c9b41432e724691d72d721744b3feff9e8dc7c677921e4d0c6"},
	{2, "002_redemption_transactions.sql", "2de819942e22a697c12b6a21b67a44f9ef2b6518f80f8bc65708dba6b109cfdd"},
	{3, "003_ticket_enqueue_time.sql", "2151a98edb09677d3c66dee4b9346bc1eb6fa4b0ff4e288b37e7f557d2dba85b"},
}

type migration struct {
	Version  int    `json:"version"`
	Filename string `json:"filename"`
	SHA256   string `json:"sha256"`
}

// storedTicket is one winning_tickets row with its redemption state. The
// byte fields are hex, as the query gives them. Sig and Rand are the
// ticket's secrets until it is redeemed: they are never printed.
type storedTicket struct {
	Seq       int64   `json:"seq"`
	Payer     string  `json:"payer"`
	Recipient string  `json:"recipient"`
	Face      string  `json:"face"`
	WinProb   string  `json:"win_prob"`
	Nonce     int64   `json:"nonce"`
	Rand      string  `json:"rand"`
	RandHash  string  `json:"rand_hash"`
	Sig       string  `json:"sig"`
	Round     int64   `json:"round"`
	RoundHash string  `json:"round_hash"`
	Expiry    string  `json:"expiry"`
	Redeemed  int     `json:"redeemed"`
	HasTx     int     `json:"has_tx"`
	Phase     *string `json:"phase"`
	Txs       int     `json:"txs"`
}

func (t storedTicket) phase() string {
	if t.Phase == nil {
		return ""
	}
	return *t.Phase
}

// readStore reads the payers' tickets from the node's database, read-only,
// through the sqlite3 program, after checking the schema is the pinned one.
// Nothing is written: sqlite3 opens the file read-only and in safe mode.
func readStore(ctx context.Context, path string, payers []common.Address) ([]storedTicket, error) {
	var got []migration
	if err := query(ctx, path, `SELECT version,filename,sha256 FROM migrations ORDER BY version;`, &got); err != nil {
		return nil, err
	}
	if len(got) != len(pinnedMigrations) {
		return nil, fmt.Errorf("the database has %d migrations, not the %d this program reads", len(got), len(pinnedMigrations))
	}
	for i, m := range got {
		if m != pinnedMigrations[i] {
			return nil, fmt.Errorf("the database's migration %d is not the pinned one", m.Version)
		}
	}
	quoted := make([]string, len(payers))
	for i, p := range payers {
		// A parsed address prints as 0x and hex only, so it is safe to quote.
		quoted[i] = "'" + strings.ToLower(p.Hex()) + "'"
	}
	var rows []storedTicket
	err := query(ctx, path, `SELECT w.seq, w.payer_address AS payer, w.recipient,
 hex(w.face_value) AS face, hex(w.win_prob) AS win_prob, w.ticket_nonce AS nonce,
 hex(w.recipient_rand) AS rand, w.recipient_rand_hash AS rand_hash, hex(w.sig) AS sig,
 w.creation_round AS round, w.creation_round_block_hash AS round_hash,
 w.params_expiration_block AS expiry, w.redeemed_at IS NOT NULL AS redeemed,
 w.tx_hash IS NOT NULL AS has_tx, a.phase,
 (SELECT count(*) FROM redemption_transactions t WHERE t.sig=w.sig) AS txs
FROM winning_tickets w LEFT JOIN redemption_attempts a ON a.sig=w.sig
WHERE lower(w.payer_address) IN (`+strings.Join(quoted, ",")+`) ORDER BY w.seq;`, &rows)
	return rows, err
}

// query runs one statement and decodes its JSON rows. The statement goes
// on stdin, so no argument carries it, and the answer comes back on a pipe.
// An error says what failed, never what the answer held.
func query(ctx context.Context, path, statement string, into any) error {
	cmd := exec.CommandContext(ctx, "sqlite3", "-readonly", "-safe", "-bail", "-json", "-cmd", ".timeout 5000", path)
	cmd.Stdin = strings.NewReader(statement)
	var out, stderr bytes.Buffer
	cmd.Stdout, cmd.Stderr = &out, &stderr
	if err := cmd.Run(); err != nil {
		var exitErr *exec.ExitError
		if errors.As(err, &exitErr) {
			first, _, _ := strings.Cut(strings.TrimSpace(stderr.String()), "\n")
			return fmt.Errorf("sqlite3 could not read the database: %s", first)
		}
		return fmt.Errorf("sqlite3: %w", err)
	}
	// No rows print nothing at all.
	if len(bytes.TrimSpace(out.Bytes())) == 0 {
		out.Reset()
		out.WriteString("[]")
	}
	if err := json.Unmarshal(out.Bytes(), into); err != nil {
		return errors.New("the database's answer does not decode as the pinned schema's rows")
	}
	return nil
}
