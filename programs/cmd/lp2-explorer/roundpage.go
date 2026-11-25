package main

import (
	"fmt"
	"html/template"
	"math/big"
	"net/http"
	"strings"
)

// drawn is how many nodes the round page draws apart, by eligible reward:
// labelled in the scatter, a segment each in the budget bar. The rest are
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

// scatter is each node's fee share against its stake share, drawn on the
// server: across, its share of the round's stake; up, its share of the
// fees; the diagonal where the two are equal. A node above it is capped by
// its stake, below by its fees. The first drawn nodes are labelled; every
// dot's title gives its figures. A node with a share not known (not read,
// or of a total of 0) has no dot: a note under the plot counts them.
func scatter(all []RoundNode) template.HTML {
	var nodes []RoundNode
	for _, n := range all {
		if n.FeeShare != nil && n.StakeShare != nil {
			nodes = append(nodes, n)
		}
	}
	note := ""
	if k := len(all) - len(nodes); k > 0 {
		note = fmt.Sprintf(`<p class="empty">%d node%s not drawn: a share not read, or of a round with no fees or no stake</p>`,
			k, map[bool]string{true: "", false: "s"}[k == 1])
	}
	if len(nodes) == 0 {
		return template.HTML(note)
	}
	ppm := func(n *Int) float64 { return share(n.big(), million) }
	top := 0.1
	for _, n := range nodes {
		top = max(top, ppm(n.FeeShare), ppm(n.StakeShare))
	}
	top = float64(int(top*10+0.999)) / 10 // up to a tenth
	const w, h, pad = 400.0, 300.0, 36.0
	x := func(v float64) float64 { return pad + (w-2*pad)*v/top }
	y := func(v float64) float64 { return h - pad - (h-2*pad)*v/top }
	var b strings.Builder
	fmt.Fprintf(&b, `<svg class="scatter" viewBox="0 0 %g %g" role="img" aria-label="Each node's share of fees against its share of stake">`, w, h)
	fmt.Fprintf(&b, `<line class="axisline" x1="%g" y1="%g" x2="%g" y2="%g"/><line class="axisline" x1="%g" y1="%g" x2="%g" y2="%g"/>`,
		x(0), y(0), x(top), y(0), x(0), y(0), x(0), y(top))
	fmt.Fprintf(&b, `<line class="diagonal" x1="%g" y1="%g" x2="%g" y2="%g"/>`, x(0), y(0), x(top), y(top))
	fmt.Fprintf(&b, `<text class="tick" x="%g" y="%g">0%%</text><text class="tick" x="%g" y="%g" text-anchor="end">%.0f%%</text><text class="tick" x="%g" y="%g">%.0f%%</text>`,
		x(0)-4, y(0)+14, x(top), y(0)+14, top*100, x(0)-30, y(top)+4, top*100)
	fmt.Fprintf(&b, `<text class="tick" x="%g" y="%g" text-anchor="middle">Share of stake</text>`, x(top/2), h-6)
	fmt.Fprintf(&b, `<text class="tick" x="12" y="%g" text-anchor="middle" transform="rotate(-90 12 %g)">Share of fees</text>`, y(top/2), y(top/2))
	for i, n := range nodes {
		cx, cy := x(ppm(n.StakeShare)), y(ppm(n.FeeShare))
		binds := "not read"
		if n.Binds != nil {
			binds = *n.Binds
		}
		label := name(n.Named)
		fmt.Fprintf(&b, `<g><title>%s: fee share %s, stake share %s, capped by %s</title><circle class="dot" cx="%.2f" cy="%.2f" r="5"/>`,
			template.HTMLEscapeString(label), pct(n.FeeShare), pct(n.StakeShare), binds, cx, cy)
		if i < drawn {
			fmt.Fprintf(&b, `<text class="label" x="%.2f" y="%.2f">%s</text>`, cx+8, cy-6, template.HTMLEscapeString(label))
		}
		b.WriteString(`</g>`)
	}
	b.WriteString(`</svg>`)
	b.WriteString(note)
	return template.HTML(b.String())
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
