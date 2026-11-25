package main

import (
	"fmt"
	"html/template"
	"math/big"
	"net/http"
	"net/url"
	"slices"
)

// roundsPage is the Rounds page's own figures, besides the frame.
type roundsPage struct {
	frame
	Doc  RoundsDoc
	Read bool
	Rows []RoundRow // newest first
	// Older and Newer are the links to the windows before and after the
	// one shown; empty at either end.
	Older, Newer string
}

func (e *explorer) roundsPage(w http.ResponseWriter, q url.Values) {
	v := e.served()
	f := e.frame(v, "Rounds", "rounds", "/rounds.json", crumb{Label: "Rounds"})
	doc, err := v.roundsList(q)
	if err != nil {
		f.Title = "Not these rounds"
		writePage(w, http.StatusBadRequest, "missing", missingPage{frame: f, What: err.Error() + "."})
		return
	}
	if q.Encode() != "" {
		f.JSON += "?" + q.Encode()
	}
	p := roundsPage{frame: f, Doc: doc, Read: doc.Rows != nil}
	if doc.Rows != nil {
		p.Rows = slices.Clone(*doc.Rows)
		slices.Reverse(p.Rows)
		if *doc.From > 1 {
			p.Older = fmt.Sprintf("/rounds?to=%d", *doc.From-1)
		}
		if now := v.newest(); *doc.To < now {
			p.Newer = fmt.Sprintf("/rounds?from=%d", *doc.To+1)
		}
	}
	writePage(w, http.StatusOK, "rounds", p)
}

// cellView is a cell of the paid-later grid as drawn: its colour class,
// its two lines and its title.
type cellView struct {
	Class, Head, Sub, Title string
}

// Cell is how a cell of the paid-later grid is drawn: the current round
// is earning; an ended one waiting, claimable, claimed (what it paid, the
// round the claim ran in and its score) or expired. Its title gives the
// round's delay and its claim window.
func (f frame) Cell(c GridCell, col GridColumn) cellView {
	delay := "not read"
	if col.RewardDelay != nil {
		delay = col.RewardDelay.big().String()
	}
	if c.State == nil {
		return cellView{Class: "unknown", Head: f.Missing, Title: fmt.Sprintf("Round %d, reward delay %s: %s", c.Round, delay, f.Missing)}
	}
	v := cellView{Class: *c.State}
	window := ""
	if c.ClaimableFrom != nil && c.ClaimableUntil != nil {
		window = fmt.Sprintf("; claimable in rounds %d to %d", *c.ClaimableFrom, *c.ClaimableUntil)
	}
	switch *c.State {
	case stateWaiting:
		v.Head, v.Sub = "waiting", fmt.Sprintf("from r%d", *c.ClaimableFrom)
		if f.Net != nil && f.Net.Round != nil && *f.Net.Round == c.Round {
			v.Class, v.Head, v.Sub = "earning", "earning now", "fees "+f.USDC(c.Fees)
		}
	case stateClaimable:
		v.Head, v.Sub = "claimable", fmt.Sprintf("until r%d", *c.ClaimableUntil)
	case stateExpired:
		v.Head, v.Sub = "expired", "never minted"
	case stateClaimed:
		paid := f.Missing
		if c.Paid != nil {
			paid, _ = roundUnits(c.Paid.big(), 18, 2)
		}
		v.Head = "paid " + paid
		in := "in r?"
		if c.ClaimedIn != nil {
			in = fmt.Sprintf("in r%d", *c.ClaimedIn)
		}
		v.Sub = in + " · " + f.Score(c.Score)
	}
	v.Title = fmt.Sprintf("Round %d, reward delay %s: %s%s; fees %s", c.Round, delay, *c.State, window, f.USDC(c.Fees))
	if c.Paid != nil {
		v.Title += fmt.Sprintf("; paid %s LPT", units(c.Paid.big(), 18))
	}
	return v
}

// Width is n as a share of whole, for a bar's CSS width; 0% while either
// is not read.
func (f frame) Width(n *Int, whole int64) string {
	return fmt.Sprintf("%.2f%%", 100*share(nilBig(n), big.NewInt(whole)))
}

// RowMark is the title of a never-minted figure in the Rounds table.
func (f frame) RowMark(c *RowComputed) string {
	switch c.Check {
	case checkMatched:
		return "computed from the rulebook; the round's payments on chain agree"
	case checkUnchecked:
		return "computed from the rulebook; unchecked: no payment on chain constrains it yet"
	}
	return "computed from the rulebook"
}

// Below says whether a score is read and under 1.
func (f frame) Below(n *Int) bool { return n != nil && n.big().Cmp(million) < 0 }

// ClaimWhole is all a claim paid: its emission (Claimed: paid, cut, pot)
// and its part of what was bought and not burned (BoughtClaimed: paid,
// cut), which is paid beside the emission into the same cut and the same
// pot (R-28); BoughtPot is the bought part's pot, null with no bought part.
type ClaimWhole struct{ Paid, Cut, Pot, BoughtPot *Int }

// Whole is the whole of a claim, its emission and its bought part
// together.
func (c *LatestClaim) Whole() ClaimWhole {
	if c.BoughtPaid == nil {
		return ClaimWhole{Paid: c.Paid, Cut: c.Cut, Pot: c.Pot}
	}
	pot := new(big.Int).Sub(c.BoughtPaid.big(), c.BoughtCut.big())
	return ClaimWhole{Paid: newInt(new(big.Int).Add(c.Paid.big(), c.BoughtPaid.big())),
		Cut: newInt(new(big.Int).Add(c.Cut.big(), c.BoughtCut.big())),
		Pot: newInt(new(big.Int).Add(c.Pot.big(), pot)), BoughtPot: newInt(pot)}
}

// Split is a node's latest claim drawn as one bar, the node's cut and its
// holders' pot, each the whole of the claim; its title names the emission
// and the bought part apart.
func (f frame) Split(c *LatestClaim) template.HTML {
	if c == nil {
		return `<span class="dim">none yet</span>`
	}
	w := c.Whole()
	paid := w.Paid.big()
	width := func(n *Int) string { return fmt.Sprintf("%.2f%%", 100*share(n.big(), paid)) }
	short := func(n *Int) string { v, _ := roundUnits(n.big(), 18, 2); return v }
	title := fmt.Sprintf("round %d, claimed in round %d at score %s: emission (Claimed) %s LPT, cut %s LPT, holders' pot %s LPT",
		c.Round, c.InRound, f.Score(c.Score), units(c.Paid.big(), 18), units(c.Cut.big(), 18), units(c.Pot.big(), 18))
	text := fmt.Sprintf("r%d: node %s · holders %s", c.Round, short(w.Cut), short(w.Pot))
	if w.BoughtPot != nil {
		title += fmt.Sprintf("; and bought and not burned (BoughtClaimed) %s LPT, cut %s LPT, holders' pot %s LPT; in all %s LPT, cut %s LPT, holders' pot %s LPT",
			units(c.BoughtPaid.big(), 18), units(c.BoughtCut.big(), 18), units(w.BoughtPot.big(), 18),
			units(w.Paid.big(), 18), units(w.Cut.big(), 18), units(w.Pot.big(), 18))
		text += " · with bought " + short(c.BoughtPaid)
	}
	return template.HTML(fmt.Sprintf(`<span class="claimsplit" title="%s"><span class="bar two"><span class="fill" style="width:%s"></span><span class="pot" style="width:%s"></span></span><span class="cs">%s</span></span>`,
		template.HTMLEscapeString(title), width(w.Cut), width(w.Pot), template.HTMLEscapeString(text)))
}

// Whole is a whole number, or Missing.
func (f frame) Whole(n *Int) string { return f.figure(n, 0, "") }

// Seated is a node's seat this round, in words.
func (f frame) Seated(b *bool) string {
	switch {
	case b == nil:
		return f.Missing
	case *b:
		return "✓ seated"
	}
	return "not seated"
}

// Sign is the figure's sign, for a page.
func (n *Int) Sign() int { return n.big().Sign() }
