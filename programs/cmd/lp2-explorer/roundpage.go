package main

import (
	"fmt"
	"html/template"
	"math/big"
	"net/http"
	"strings"
)

// drawn is how many nodes the round page draws apart, by eligible reward:
// named in the MFS graph, a segment each in the budget bar. The rest are
// one "others" segment, and every node stays in the table.
const drawn = 8

// roundPage is the round page's own figures, besides the frame.
type roundPage struct {
	frame
	Doc  RoundDoc
	Read bool
	// BuyUnread is a buy of the round whose executor in force was not
	// read: unknown, never "none".
	BuyUnread bool
	Budget    []budgetSeg
	Claims    []RoundNode
}

// budgetSeg is one part of where a round's ceiling went.
type budgetSeg struct {
	Class, Label string
	Amount       *Int
	Width        string // its share of the ceiling, as a CSS width
}

// Mark is the title of a computed figure's mark: what checked it, or that
// nothing has.
func (p roundPage) Mark() string {
	c := p.Doc.Computed
	if c == nil {
		return "computed from the rulebook"
	}
	if c.Check.State == checkUnchecked {
		return "computed from the rulebook; unchecked: no payment on chain constrains it yet"
	}
	var what []string
	if n := c.Check.ClaimsCompared; n > 0 {
		what = append(what, fmt.Sprintf("%d claim%s above score 0", n, map[bool]string{true: "", false: "s"}[n == 1]))
	}
	if c.Check.SharesCompared {
		what = append(what, "the share mint")
	}
	return "computed from the rulebook; the round's payments on chain agree (" + strings.Join(what, ", ") + ")"
}

// NodeMark is the mark of a node's eligible reward: observed only through
// a claim above score 0.
func (p roundPage) NodeMark(n RoundNode) string {
	if n.Claim != nil && n.Claim.Score != nil && n.Claim.Score.big().Sign() > 0 {
		return p.Mark() + "; this node's claim agrees with it"
	}
	return p.Mark() + "; not observed: the node has no claim above score 0"
}

// Unchecked says whether the round's computed figures are unchecked.
func (p roundPage) Unchecked() bool {
	return p.Doc.Computed != nil && p.Doc.Computed.Check.State == checkUnchecked
}

// Disagrees says whether the round's figures disagree with the chain.
func (p roundPage) Disagrees() bool {
	return p.Doc.Computed != nil && p.Doc.Computed.Check.State == checkDisagrees
}

// Plain is an LPT figure in full, for a title.
func (f frame) Plain(n *Int) string {
	if n == nil {
		return f.Missing
	}
	return units(n.big(), 18)
}

// Share is a share in millionths as a percentage.
func (f frame) Share(n *Int) string { return f.figure(n, 4, "%") }

// Short is a share in millionths as a percentage to one decimal, the
// exact figure its title.
func (f frame) Short(n *Int) template.HTML {
	if n == nil {
		return template.HTML(template.HTMLEscapeString(f.Missing))
	}
	return template.HTML(fmt.Sprintf(`<span title="%s">%.1f%%</span>`, template.HTMLEscapeString(f.Share(n)), share(n.big(), million)*100))
}

// Rest is what a share in millionths leaves of 100 %.
func (f frame) Rest(n *Int) string {
	if n == nil {
		return f.Missing
	}
	return f.Share(newInt(new(big.Int).Sub(million, n.big())))
}

// Binds is which share binds, in words.
func (f frame) Binds(b *string) string {
	switch {
	case b == nil:
		return f.Missing
	case *b == bindsNone:
		return "no fees or no stake in the round: paid nothing"
	}
	return "capped by " + *b
}

// budget is where the round's ceiling went, part by part: what each of the
// first nodes was paid, the others' together, the validators' and
// treasury's amounts, and what was never minted (withheld by score,
// capped, expired, unclaimed). Nil unless every part is known.
func budget(d RoundDoc) []budgetSeg {
	c := d.Computed
	if c == nil || c.NeverMinted == nil || d.Shares == nil || d.Nodes == nil {
		return nil
	}
	var segs []budgetSeg
	add := func(class, label string, n *big.Int) {
		segs = append(segs, budgetSeg{Class: class, Label: label, Amount: newInt(n)})
	}
	others, count := new(big.Int), 0
	for i, n := range *d.Nodes {
		paid := new(big.Int)
		if n.Claim != nil {
			paid = n.Claim.Paid.big()
		}
		if i < drawn {
			add("node", "Paid to "+name(n.Named), paid)
			continue
		}
		others.Add(others, paid)
		count++
	}
	if count > 0 {
		add("node others", fmt.Sprintf("Paid to %d others", count), others)
	}
	add("validators", "To the validators", d.Shares.Validators.big())
	add("treasury", "To the treasury", d.Shares.Treasury.big())
	add("withheld", "Withheld by score", c.Withheld.big())
	add("never-minted", "Never minted: capped by stake, and rounding", c.Capped.big())
	add("never-minted expired", "Never minted: expired unclaimed", c.Expired.big())
	add("unclaimed", "Not claimed yet", c.Unclaimed.big())
	for i := range segs {
		segs[i].Width = fmt.Sprintf("%.4f%%", 100*share(segs[i].Amount.big(), c.Ceiling.big()))
	}
	return segs
}

func pct(n *Int) string {
	if n == nil {
		return "not read"
	}
	return units(n.big(), 4) + "%"
}

func (e *explorer) roundPage(w http.ResponseWriter, round uint64) {
	v := e.served()
	title := fmt.Sprintf("Round %d", round)
	f := e.frame(v, title, "rounds", fmt.Sprintf("/rounds/%d.json", round), crumb{Label: "Rounds", Href: "/rounds"}, crumb{Label: title})
	doc, found, reason := e.roundOf(v, round)
	if !found {
		e.missing(w, f, reason+".")
		return
	}
	f.Head = doc.Head
	p := roundPage{frame: f, Doc: doc, Read: v.snap != nil, Budget: budget(doc)}
	if v.snap != nil {
		if facts := v.snap.rounds[round]; facts != nil {
			p.BuyUnread = facts.unread
		}
	}
	if doc.Nodes != nil {
		for _, n := range *doc.Nodes {
			if n.Claim != nil {
				p.Claims = append(p.Claims, n)
			}
		}
	}
	writePage(w, http.StatusOK, "round", p)
}
