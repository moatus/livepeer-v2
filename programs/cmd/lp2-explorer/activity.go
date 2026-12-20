package main

// The Activity page: the jobs an app finished, each with its payment.
//
//	/activity                 the newest jobs, and one of them in full
//	/activity?id=<id>         that job stays selected as others arrive
//	/activity?kind=<kind>     the jobs of one workload
//	/activity?pause=1         the browser does not load the page again
//	/activity.json            the same, with the same query
//	/activity/image?id=<id>   a job's input image
//
// The jobs are lines of the file --activity names, which the app appends
// to, one JSON object each (activityLine). What a line says is the app's
// word, and nothing in it is a payment: a job is settled only when the
// explorer's own index holds the one FeeSettled event of its ticket, its
// payer and its orchestrator, and the amounts are that event's. A ticket
// pays the first job in the file that carries it and no later one.
//
// In operator mode (--operator, operator.go) the page is the node's own:
// only a line of its node that the node observed (source "node") is a job,
// every other line is counted apart and left out, and each FeeSettled to
// the node whose ticket no job carried is listed apart, never counted as a
// job. A job's ticket waiting for its FeeSettled is pending; how much it
// will pay is not in the file, so pending is a count.
//
// With --activity-history (never in operator mode) a job that leaves the
// newest activityKeep stays nameable by its id: the explorer keeps what
// the line said of it but its input, output and image, for the newest
// activityHistory such jobs, so its link still shows it and its payment.
// The file is read from its start again after a restart or when it is
// replaced, so the jobs are again those of the file.

import (
	"bufio"
	"bytes"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"image/jpeg"
	"io"
	"math/big"
	"net/http"
	"net/url"
	"os"
	"regexp"
	"strings"
	"sync"
	"time"
	"unicode"
	"unicode/utf8"

	"github.com/ethereum/go-ethereum/common"
	"github.com/ethereum/go-ethereum/common/hexutil"

	"lp2core/programs/index"
)

const (
	activityRows    = 12        // the jobs the page lists
	activityWindow  = 100       // the newest jobs its figures are of
	activityKeep    = 1000      // the newest jobs a link can name
	activityHistory = 20000     // with --activity-history, the older jobs a link can still name
	activityRefresh = 5         // seconds between loads of the page
	activityLineMax = 512 << 10 // a longer line is skipped
	activityReadMax = 32 << 20  // the most one request reads of the file
	activityText    = 500       // characters kept of an input or output
	activityImage   = 256 << 10 // bytes of a JPEG
	activityPixels  = 2048      // its sides
)

// activityLine is a line of the file.
type activityLine struct {
	ID      string `json:"id"`
	At      string `json:"at"`
	Kind    string `json:"kind"`
	Input   string `json:"input"`
	Output  string `json:"output"`
	Image   string `json:"image"`
	Node    string `json:"node"`
	Payer   string `json:"payer"`
	Ticket  string `json:"ticket"`
	Latency int    `json:"latency_ms"`
	Status  int    `json:"status"`
	// Any JSON value is taken, so that a bad one leaves out itself and not
	// the job (origin).
	Source any `json:"source"`
	Via    any `json:"via"`
	Worker any `json:"worker"`
}

// ticketKey is what a job and its payment share.
type ticketKey struct {
	ticket      common.Hash
	payer, node common.Address
}

// job is a line read.
type job struct {
	id, kind, input, output string
	source, via, worker     string // empty when the line has none that is usable
	at                      uint64
	image                   []byte // a whole JPEG, or nil
	key                     ticketKey
	latency, status         int
	reused                  bool // an earlier line carries the same ticket
}

var (
	kindForm    = regexp.MustCompile(`^[a-z0-9][a-z0-9_-]{0,31}$`)
	sourceForm  = regexp.MustCompile(`^(form|script|api|node)$`)
	viaForm     = regexp.MustCompile(`^(Inference Gateway|Builder Core|Orchestrator)$`)
	workerForm  = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$`)
	appNameForm = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9._-]*(/[A-Za-z0-9][A-Za-z0-9._-]*)*$`)
)

// Native apps can have a namespace. Keep a name from discovery or a
// runner's job, never a service URL, query string or session path.
func appName(v any) string {
	if s, ok := v.(string); ok && len(s) <= 160 && appNameForm.MatchString(s) {
		return s
	}
	return ""
}

// origin is v when it is text of that form, and empty otherwise.
func origin(v any, form *regexp.Regexp) string {
	if s, ok := v.(string); ok && form.MatchString(s) {
		return s
	}
	return ""
}

// plain is an app's text as the page shows it: what does not print
// (controls, marks that reorder text) as spaces, cut to activityText.
func plain(s string) string {
	s = strings.Map(func(r rune) rune {
		if !unicode.IsPrint(r) {
			return ' '
		}
		return r
	}, s)
	s = strings.TrimSpace(s)
	if r := []rune(s); len(r) > activityText {
		s = string(r[:activityText]) + "…"
	}
	return s
}

// smallJPEG is the image a line carries, or nil when it is not a whole
// JPEG within the limits: its size is read before any of it is decoded.
func smallJPEG(b64 string) []byte {
	if b64 == "" || base64.StdEncoding.DecodedLen(len(b64)) > activityImage+2 {
		return nil
	}
	raw, err := base64.StdEncoding.DecodeString(b64)
	if err != nil {
		return nil
	}
	c, err := jpeg.DecodeConfig(bytes.NewReader(raw))
	if err != nil || c.Width < 1 || c.Height < 1 || c.Width > activityPixels || c.Height > activityPixels {
		return nil
	}
	if _, err := jpeg.Decode(bytes.NewReader(raw)); err != nil {
		return nil
	}
	return raw
}

// readJob reads a line, or says why it is not a job. A bad image is left
// out, and so is a bad source, via or worker; anything else wrong refuses
// the line.
func readJob(line []byte) (*job, error) {
	var l activityLine
	if err := json.Unmarshal(line, &l); err != nil {
		return nil, err
	}
	at, err := time.Parse(time.RFC3339, l.At)
	switch {
	case l.ID == "" || len(l.ID) > 128 || !utf8.ValidString(l.ID) || strings.ContainsFunc(l.ID, func(r rune) bool { return !unicode.IsPrint(r) }):
		return nil, errors.New("no usable id")
	case err != nil || at.Unix() <= 0:
		return nil, errors.New("no usable time")
	case !kindForm.MatchString(l.Kind):
		return nil, errors.New("no usable kind")
	case !common.IsHexAddress(l.Node) || !common.IsHexAddress(l.Payer):
		return nil, errors.New("no usable node or payer")
	case l.Latency < 0 || l.Status < 0 || l.Status > 999:
		return nil, errors.New("no usable latency or status")
	}
	j := &job{id: l.ID, kind: l.Kind, input: plain(l.Input), output: plain(l.Output), at: uint64(at.Unix()),
		image: smallJPEG(l.Image), latency: l.Latency, status: l.Status,
		source: origin(l.Source, sourceForm), via: origin(l.Via, viaForm), worker: origin(l.Worker, workerForm),
		key: ticketKey{payer: common.HexToAddress(l.Payer), node: common.HexToAddress(l.Node)}}
	if l.Kind == "runner" {
		j.worker = appName(l.Worker)
	}
	if l.Ticket != "" {
		h, err := hexutil.Decode(l.Ticket)
		if err != nil || len(h) != common.HashLength {
			return nil, errors.New("no usable ticket")
		}
		j.key.ticket = common.BytesToHash(h)
	}
	return j, nil
}

// activityLog reads the file as it grows: each request reads what was
// appended since the last, up to the last whole line.
type activityLog struct {
	path    string
	scope   *common.Address // operator mode: only this node's own observed jobs
	history bool            // --activity-history: older jobs stay nameable

	mu       sync.Mutex
	info     os.FileInfo
	offset   int64
	skipping bool   // inside a line longer than activityLineMax
	jobs     []*job // the newest activityKeep, oldest first; never changed once here
	// paid is every ticket a line has carried, so that one no longer kept
	// still holds its payment.
	paid    map[ticketKey]bool
	refused int // lines that are no job, or repeat the id of a job kept or remembered
	other   int // jobs outside the scope, left out
	// With history: the jobs no longer kept, by id, with no input, output
	// or image, and their ids oldest first, the newest activityHistory.
	older    map[string]*job
	olderIDs []string
}

// read is the jobs kept, oldest first, and what a reader should know of
// the file, empty when nothing.
func (a *activityLog) read() (jobs []*job, warning string) {
	jobs, warning, _ = a.readAll()
	return jobs, warning
}

// readAll is read, and the jobs left out by the scope.
func (a *activityLog) readAll() (jobs []*job, warning string, other int) {
	a.mu.Lock()
	defer a.mu.Unlock()
	behind, err := a.catchUp()
	var why []string
	switch {
	case errors.Is(err, os.ErrNotExist):
		why = append(why, "No job has been recorded yet.")
	case err != nil:
		why = append(why, "The activity log cannot be read now.")
	case behind:
		why = append(why, "The activity log is still being read, so newer jobs are missing.")
	}
	if a.refused > 0 {
		why = append(why, fmt.Sprintf("%d unreadable or repeated lines of the activity log are left out.", a.refused))
	}
	return append([]*job(nil), a.jobs...), strings.Join(why, " "), a.other
}

// unmatched is each of settlements to node whose ticket no job of the
// file has carried, newest first.
func (a *activityLog) unmatched(settlements []index.Settlement, node common.Address) []index.Settlement {
	a.mu.Lock()
	defer a.mu.Unlock()
	var out []index.Settlement
	for i := len(settlements) - 1; i >= 0; i-- {
		s := settlements[i]
		if s.Node == node && !a.paid[ticketKey{s.Ticket, s.Payer, s.Node}] {
			out = append(out, s)
		}
	}
	return out
}

func (a *activityLog) catchUp() (behind bool, err error) {
	// Asked before it is opened: opening a pipe would wait for its writer.
	info, err := os.Stat(a.path)
	if err != nil {
		return false, err
	}
	if !info.Mode().IsRegular() {
		return false, errors.New("not a file")
	}
	if a.info == nil || !os.SameFile(a.info, info) || info.Size() < a.offset {
		a.offset, a.skipping, a.jobs, a.paid, a.refused, a.other = 0, false, nil, map[ticketKey]bool{}, 0, 0
		a.older, a.olderIDs = map[string]*job{}, nil
	}
	a.info = info
	if info.Size() == a.offset {
		return false, nil
	}
	f, err := os.Open(a.path)
	if err != nil {
		return false, err
	}
	defer f.Close()
	end := min(info.Size(), a.offset+activityReadMax)
	r := bufio.NewReaderSize(io.NewSectionReader(f, a.offset, end-a.offset), activityLineMax)
	for {
		line, err := r.ReadSlice('\n')
		switch {
		case err == nil && a.skipping:
			a.skipping = false // the end of a line already refused
		case err == nil:
			a.add(line)
		case errors.Is(err, bufio.ErrBufferFull):
			if !a.skipping {
				a.skipping = true
				a.refused++
			}
		case errors.Is(err, io.EOF):
			// A line not ended yet is read again once it is.
			return end < info.Size(), nil
		default:
			return false, err
		}
		a.offset += int64(len(line))
	}
}

func (a *activityLog) add(line []byte) {
	if len(bytes.TrimSpace(line)) == 0 {
		return
	}
	j, err := readJob(line)
	if err != nil || find(a.jobs, j.id) != nil || a.older[j.id] != nil {
		a.refused++
		return
	}
	if a.scope != nil && (j.key.node != *a.scope || j.source != "node") {
		a.other++
		return
	}
	if j.key.ticket != (common.Hash{}) {
		j.reused = a.paid[j.key]
		a.paid[j.key] = true
	}
	a.jobs = append(a.jobs, j)
	if len(a.jobs) > activityKeep {
		if a.history {
			a.remember(a.jobs[0])
		}
		a.jobs = append([]*job(nil), a.jobs[1:]...)
	}
}

// remember keeps a job leaving the newest activityKeep as a copy without
// what the app sent and answered, forgetting the oldest beyond
// activityHistory.
func (a *activityLog) remember(j *job) {
	old := *j
	old.input, old.output, old.image = "", "", nil
	a.older[old.id] = &old
	a.olderIDs = append(a.olderIDs, old.id)
	if len(a.olderIDs) > activityHistory {
		delete(a.older, a.olderIDs[0])
		a.olderIDs = a.olderIDs[1:]
	}
}

// earlier is the job of id among those no longer kept, or nil.
func (a *activityLog) earlier(id string) *job {
	a.mu.Lock()
	defer a.mu.Unlock()
	return a.older[id]
}

func find(jobs []*job, id string) *job {
	for _, j := range jobs {
		if j.id == id {
			return j
		}
	}
	return nil
}

// ActivityDoc is /activity.json: the newest jobs of the file, of Kind when
// it is set, the one selected, and figures over the newest Window of them.
// While Read is false the chain has not been read, and no job's payment is
// known either way.
type ActivityDoc struct {
	Head
	Read      bool          `json:"read"`
	Kind      string        `json:"kind"`
	Paused    bool          `json:"paused"`
	Pinned    bool          `json:"pinned"`
	Archived  bool          `json:"archived,omitempty"` // the selected receipt no longer includes job content
	Warning   string        `json:"warning"`
	Window    int           `json:"window"`
	Total     int           `json:"total"`
	Settled   int           `json:"settled"`
	Operators int           `json:"operators"` // the orchestrators that answered one with a 2xx
	Fees      *Int          `json:"fees_usdc_micro"`
	Rows      []ActivityRow `json:"rows"`
	Selected  *ActivityRow  `json:"selected"`

	// Scope is "node" in operator mode, its jobs Node's own, and "all"
	// otherwise. OtherJobs are the lines the scope left out. Over the
	// window: Pending jobs carry a ticket first and have no FeeSettled yet,
	// NoTicket jobs carry none, Failed jobs answered other than 2xx (which
	// may still be settled), and NodeFees is the node amount of the
	// settled ones. Unmatched is operator mode's, once the chain is read.
	Scope     string          `json:"scope"`
	Node      *common.Address `json:"node"`
	OtherJobs int             `json:"other_jobs"`
	Pending   int             `json:"pending"`
	NoTicket  int             `json:"no_ticket"`
	Failed    int             `json:"failed"`
	NodeFees  *Int            `json:"node_usdc_micro"`
	Unmatched *Unmatched      `json:"unmatched"`
	// HasRunners is true when any job kept, of any kind, is a runner's.
	HasRunners bool `json:"has_runners"`
}

// Unmatched is every FeeSettled to the node whose ticket no job of the
// file carried: its count and sums, and the newest activityRows of them.
type Unmatched struct {
	Count      int         `json:"count"`
	Gross      *Int        `json:"gross_usdc_micro"`
	NodeAmount *Int        `json:"node_usdc_micro"`
	Rows       []TicketRow `json:"rows"`
}

// TicketRow is one FeeSettled event.
type TicketRow struct {
	Ticket        string `json:"ticket"`
	Payer         Named  `json:"payer"`
	Gross         *Int   `json:"gross_usdc_micro"`
	NodeAmount    *Int   `json:"node_usdc_micro"`
	NetworkAmount *Int   `json:"network_usdc_micro"`
	Round         uint64 `json:"round"`
	Tx            string `json:"tx"`
	Block         uint64 `json:"block"`
}

// ActivityRow is a job: what the app says of it, then, when Settled, its
// ticket's FeeSettled event. Reused is a job whose ticket an earlier one
// carries. Source (form, script or api), Via and Worker are where the app
// says the job came from, the path it took and what did the work, each left
// out when the line has none that is usable.
type ActivityRow struct {
	ID        string `json:"id"`
	At        uint64 `json:"at"`
	Kind      string `json:"kind"`
	Input     string `json:"input"`
	Output    string `json:"output"`
	Image     string `json:"image"`
	Node      Named  `json:"node"`
	Payer     Named  `json:"payer"`
	Ticket    string `json:"ticket"`
	LatencyMS int    `json:"latency_ms"`
	Status    int    `json:"status"`
	Reused    bool   `json:"reused"`
	Source    string `json:"source,omitempty"`
	Via       string `json:"via,omitempty"`
	Worker    string `json:"worker,omitempty"`

	Settled       bool   `json:"settled"`
	Gross         *Int   `json:"gross_usdc_micro"`
	NodeAmount    *Int   `json:"node_usdc_micro"`
	NetworkAmount *Int   `json:"network_usdc_micro"`
	Round         uint64 `json:"round"`
	Tx            string `json:"tx"`
	Block         uint64 `json:"block"`
}

// settlements is the payment of each job that has one.
func (v served) settlements(jobs []*job) map[*job]index.Settlement {
	out := map[*job]index.Settlement{}
	if v.snap == nil {
		return out
	}
	want := map[ticketKey]*job{}
	for _, j := range jobs {
		if j.key.ticket != (common.Hash{}) && !j.reused {
			want[j.key] = j
		}
	}
	for _, s := range v.snap.settlements {
		if j := want[ticketKey{s.Ticket, s.Payer, s.Node}]; j != nil {
			out[j] = s // the Broker pays a ticket once
		}
	}
	return out
}

func (v served) activityRow(j *job, paid map[*job]index.Settlement) ActivityRow {
	r := ActivityRow{ID: j.id, At: j.at, Kind: j.kind, Input: j.input, Output: j.output, Node: v.names.named(j.key.node),
		Payer: v.names.named(j.key.payer), LatencyMS: j.latency, Status: j.status, Reused: j.reused,
		Source: j.source, Via: j.via, Worker: j.worker}
	if j.image != nil {
		r.Image = "/activity/image?id=" + url.QueryEscape(j.id)
	}
	if j.key.ticket != (common.Hash{}) {
		r.Ticket = j.key.ticket.Hex()
	}
	if s, ok := paid[j]; ok {
		r.Settled, r.Round, r.Tx, r.Block = true, s.Round, s.Tx.Hex(), s.Block
		r.Gross, r.NodeAmount, r.NetworkAmount = newInt(s.Flow.Gross), newInt(s.Flow.Node), newInt(s.Flow.Network)
	}
	return r
}

// unmatched is the Unmatched of settlements, newest first.
func (v served) unmatched(settlements []index.Settlement) *Unmatched {
	u := &Unmatched{Count: len(settlements), Rows: []TicketRow{}}
	gross, node := new(big.Int), new(big.Int)
	for i, s := range settlements {
		gross.Add(gross, s.Flow.Gross)
		node.Add(node, s.Flow.Node)
		if i < activityRows {
			u.Rows = append(u.Rows, TicketRow{Ticket: s.Ticket.Hex(), Payer: v.names.named(s.Payer), Gross: newInt(s.Flow.Gross),
				NodeAmount: newInt(s.Flow.Node), NetworkAmount: newInt(s.Flow.Network), Round: s.Round, Tx: s.Tx.Hex(), Block: s.Block})
		}
	}
	u.Gross, u.NodeAmount = newInt(gross), newInt(node)
	return u
}

// activityDoc is the document q asks for; found is false when it names a
// job that is not kept.
func (e *explorer) activityDoc(v served, q url.Values) (doc ActivityDoc, found bool) {
	jobs, warning, other := e.activity.readAll()
	doc = ActivityDoc{Head: v.Head, Read: v.snap != nil, Kind: q.Get("kind"), Paused: q.Get("pause") == "1",
		Pinned: q.Get("id") != "", Warning: warning, Window: activityWindow, Rows: []ActivityRow{}, Scope: "all",
		OtherJobs: other}
	if scope := e.activity.scope; scope != nil {
		doc.Scope, doc.Node = "node", scope
	}
	if !doc.Read {
		doc.Warning = strings.TrimSpace(warning + " The chain has not been read yet, so no payment is known.")
	}
	for _, j := range jobs {
		if j.kind == "runner" {
			doc.HasRunners = true
			break
		}
	}
	var recent []*job // newest first
	for i := len(jobs) - 1; i >= 0 && len(recent) < activityWindow; i-- {
		if doc.Kind == "" || jobs[i].kind == doc.Kind {
			recent = append(recent, jobs[i])
		}
	}
	var selected *job
	if doc.Pinned {
		if selected = find(jobs, q.Get("id")); selected == nil {
			if selected = e.activity.earlier(q.Get("id")); selected == nil {
				return doc, false
			}
			doc.Archived = true
		}
	} else if len(recent) > 0 {
		selected = recent[0]
	}
	asked := recent
	if selected != nil {
		asked = append(asked[:len(asked):len(asked)], selected)
	}
	paid := v.settlements(asked)
	doc.Total = len(recent)
	fees, nodeFees, operators := new(big.Int), new(big.Int), map[common.Address]bool{}
	for i, j := range recent {
		if i < activityRows {
			doc.Rows = append(doc.Rows, v.activityRow(j, paid))
		}
		if j.status/100 == 2 {
			operators[j.key.node] = true
		} else {
			doc.Failed++
		}
		s, settled := paid[j]
		switch {
		case settled:
			doc.Settled++
			fees.Add(fees, s.Flow.Gross)
			nodeFees.Add(nodeFees, s.Flow.Node)
		case j.key.ticket == (common.Hash{}):
			doc.NoTicket++
		case !j.reused:
			doc.Pending++
		}
	}
	doc.Operators = len(operators)
	if doc.Read {
		doc.Fees, doc.NodeFees = newInt(fees), newInt(nodeFees)
	}
	if doc.Node != nil && v.snap != nil {
		doc.Unmatched = v.unmatched(e.activity.unmatched(v.snap.settlements, *doc.Node))
	}
	if selected != nil {
		r := v.activityRow(selected, paid)
		doc.Selected = &r
	}
	return doc, true
}

type activityPage struct {
	frame
	Doc           ActivityDoc
	SenderPort    int  // the loopback port of the page that sends a job (--sender-port); 0 when unset
	PublicGateway bool // this deployment has a hosted request page
}

// The local sender normally sees a payment within a minute. The age can
// tell us when to suggest a check, but it cannot tell us a ticket expired.
func (p activityPage) Delayed(at uint64) bool {
	return p.SenderPort != 0 && p.Now.Sub(time.Unix(int64(at), 0)) >= 2*time.Minute
}

func (e *explorer) handleActivity(mux *http.ServeMux, writeJSON func(http.ResponseWriter, int, any)) {
	const missing = "No job with this id is among those kept."
	mux.HandleFunc("GET /activity", func(w http.ResponseWriter, r *http.Request) {
		v, q := e.served(), r.URL.Query()
		doc, found := e.activityDoc(v, q)
		link := "/activity.json"
		if r.URL.RawQuery != "" {
			link += "?" + q.Encode()
		}
		f := e.frame(v, "Activity", "activity", link, crumb{Label: "Activity"})
		f.Reload, f.Still = activityRefresh, doc.Paused
		if !found {
			e.missing(w, f, missing)
			return
		}
		w.Header().Set("Content-Security-Policy", policy)
		// Other deployments share Arbitrum Sepolia. The hosted gateway buys
		// work only on the deployment with this Controller.
		hosted := e.cfg.controller == common.HexToAddress("0x74671f36CA307674F7f02Da53a127Eb6408FfD62")
		writePage(w, http.StatusOK, "activity", activityPage{frame: f, Doc: doc, SenderPort: e.cfg.senderPort,
			PublicGateway: hosted && e.cfg.senderPort == 0})
	})
	mux.HandleFunc("GET /activity.json", func(w http.ResponseWriter, r *http.Request) {
		doc, found := e.activityDoc(e.served(), r.URL.Query())
		if !found {
			writeJSON(w, http.StatusNotFound, map[string]string{"error": missing})
			return
		}
		writeJSON(w, http.StatusOK, doc)
	})
	mux.HandleFunc("GET /activity/image", func(w http.ResponseWriter, r *http.Request) {
		jobs, _ := e.activity.read()
		j := find(jobs, r.URL.Query().Get("id"))
		if j == nil || j.image == nil {
			http.NotFound(w, r)
			return
		}
		w.Header().Set("Content-Type", "image/jpeg")
		w.Header().Set("X-Content-Type-Options", "nosniff")
		w.Header().Set("Cache-Control", "no-cache")
		w.Header().Set("ETag", fmt.Sprintf(`"%x"`, sha256.Sum256(j.image)))
		http.ServeContent(w, r, "", time.Time{}, bytes.NewReader(j.image))
	})
}
