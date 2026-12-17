package main

import (
	"bytes"
	"context"
	"encoding/base64"
	"encoding/json"
	"image"
	"image/jpeg"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"syscall"
	"testing"
	"time"

	"github.com/ethereum/go-ethereum/common"
)

// ticketOf is the ticket settled's event at block b pays.
func ticketOf(b uint64) string { return common.Hash{byte(b)}.Hex() }

func jpegOf(t *testing.T, width, height int) string {
	t.Helper()
	var b bytes.Buffer
	if err := jpeg.Encode(&b, image.NewGray(image.Rect(0, 0, width, height)), nil); err != nil {
		t.Fatal(err)
	}
	return base64.StdEncoding.EncodeToString(b.Bytes())
}

// jobLine is a finished job paid with the ticket of block 150, changed by with.
func jobLine(id string, with map[string]any) string {
	m := map[string]any{"id": id, "at": "2026-12-16T12:00:00Z", "kind": "frame", "input": "a photo", "output": "a cat",
		"node": nodeAt.Hex(), "payer": payerAt.Hex(), "ticket": ticketOf(150), "latency_ms": 42, "status": 200}
	for k, v := range with {
		m[k] = v
	}
	b, _ := json.Marshal(m)
	return string(b) + "\n"
}

func appendTo(t *testing.T, path, s string) {
	t.Helper()
	f, err := os.OpenFile(path, os.O_CREATE|os.O_APPEND|os.O_WRONLY, 0o644)
	if err == nil {
		_, err = f.WriteString(s)
		f.Close()
	}
	if err != nil {
		t.Fatal(err)
	}
}

// withActivity is an explorer of the fake deployment that has read the
// chain, and a log holding lines.
func withActivity(t *testing.T, lines ...string) (http.Handler, *explorer, string) {
	t.Helper()
	f := newFake()
	f.logs = deployment()
	cfg := testConfig
	cfg.activity = filepath.Join(t.TempDir(), "activity.jsonl")
	if len(lines) > 0 {
		appendTo(t, cfg.activity, strings.Join(lines, ""))
	}
	e := newTestExplorer(t, f, cfg)
	e.cycle(context.Background())
	return handler(e), e, cfg.activity
}

func activityOf(t *testing.T, e *explorer, query string) ActivityDoc {
	t.Helper()
	doc, found := e.activityDoc(e.served(), httptest.NewRequest("GET", "/activity?"+query, nil).URL.Query())
	if !found {
		t.Fatalf("%s: not found", query)
	}
	return doc
}

// Only the FeeSettled event of a job's own ticket, payer and orchestrator
// settles it, whatever its line says, and only the first job with it.
func TestAJobIsSettledOnlyByItsOwnTicket(t *testing.T) {
	_, e, _ := withActivity(t,
		jobLine("paid", nil),
		jobLine("again", nil),
		jobLine("other-node", map[string]any{"node": validatorAt.Hex()}),
		jobLine("other-payer", map[string]any{"payer": traderAt.Hex()}),
		jobLine("other-ticket", map[string]any{"ticket": ticketOf(151)}),
		jobLine("no-ticket", map[string]any{"ticket": ""}),
		jobLine("says-so", map[string]any{"ticket": ticketOf(152), "settled": true, "gross": 9, "tx": ticketOf(1)}))
	doc := activityOf(t, e, "")
	if !doc.Read || doc.Total != 7 || doc.Settled != 1 || doc.Operators != 2 || doc.Fees.big().Int64() != 1_000_000 || doc.Warning != "" {
		t.Errorf("figures: %+v", doc)
	}
	for _, r := range doc.Rows {
		if r.Settled != (r.ID == "paid") || r.Reused != (r.ID == "again") || !r.Settled && (r.Tx != "" || r.Gross != nil || r.Round != 0) {
			t.Errorf("%+v", r)
		}
	}
	p := activityOf(t, e, "id=paid").Selected
	if p.Gross.big().Int64() != 1_000_000 || p.NodeAmount.big().Int64() != 500_000 || p.NetworkAmount.big().Int64() != 500_000 ||
		p.Round != 2 || p.Block != 150 || common.HexToHash(p.Tx).Big().Int64() != 150 {
		t.Errorf("the payment: %+v", p)
	}
	// A ticket stays its first job's once that job is no longer kept.
	e.activity.mu.Lock()
	for i := range activityKeep {
		e.activity.add([]byte(jobLine("later-"+string(rune(0x4e00+i)), map[string]any{"ticket": ""})))
	}
	e.activity.add([]byte(jobLine("much-later", nil)))
	e.activity.mu.Unlock()
	if r := activityOf(t, e, "").Selected; r.ID != "much-later" || r.Settled || !r.Reused {
		t.Errorf("a ticket used again after its job went: %+v", r)
	}
}

// Before the chain is read no payment is known, and the page says so.
func TestActivityBeforeTheChainIsRead(t *testing.T) {
	cfg := testConfig
	cfg.activity = filepath.Join(t.TempDir(), "activity.jsonl")
	e := newTestExplorer(t, newFake(), cfg)
	if doc := activityOf(t, e, ""); doc.Read || doc.Fees != nil || doc.Selected != nil ||
		!strings.Contains(doc.Warning, "No job has been recorded") || !strings.Contains(doc.Warning, "has not been read") {
		t.Errorf("%+v", doc)
	}
	if w := serveOne(handler(e), httptest.NewRequest("GET", "/activity", nil)); w.Code != http.StatusOK {
		t.Errorf("the page: %d %s", w.Code, w.Body)
	}
}

// The log is read as it grows: a line not ended waits, a line that is no
// job is counted and left out, and a file begun again is read again.
func TestTheActivityLogIsReadAsItGrows(t *testing.T) {
	_, e, path := withActivity(t, "{\n", "null\n", jobLine("a", nil), jobLine("a", map[string]any{"output": "replaced"}),
		jobLine("bad-node", map[string]any{"node": "0x1"}), jobLine("bad-ticket", map[string]any{"ticket": "0x12"}),
		jobLine("bad-kind", map[string]any{"kind": "<b>"}), jobLine("bad-time", map[string]any{"at": "now"}),
		`{"id":"long","input":"`+strings.Repeat("x", 3*activityLineMax)+"\"}\n", jobLine("b", nil))
	doc := activityOf(t, e, "id=a")
	if doc.Total != 2 || doc.Selected.Output != "a cat" || !strings.HasPrefix(doc.Warning, "8 unreadable") {
		t.Errorf("%d jobs, %q", doc.Total, doc.Warning)
	}
	line := jobLine("c", nil)
	appendTo(t, path, line[:20])
	if doc := activityOf(t, e, ""); doc.Total != 2 || !strings.HasPrefix(doc.Warning, "8 unreadable") {
		t.Errorf("with a line not ended: %d jobs, %q", doc.Total, doc.Warning)
	}
	appendTo(t, path, line[20:])
	if doc := activityOf(t, e, ""); doc.Total != 3 || doc.Selected.ID != "c" {
		t.Errorf("once it ended: %+v", doc.Selected)
	}
	if err := os.WriteFile(path, []byte(jobLine("new", nil)), 0o644); err != nil {
		t.Fatal(err)
	}
	if doc := activityOf(t, e, ""); doc.Total != 1 || doc.Settled != 1 || doc.Warning != "" {
		t.Errorf("begun again: %+v", doc)
	}
	// A pipe is refused, not waited on.
	os.Remove(path)
	if err := syscall.Mkfifo(path, 0o600); err != nil {
		t.Fatal(err)
	}
	if doc := activityOf(t, e, ""); !strings.Contains(doc.Warning, "cannot be read") {
		t.Errorf("a pipe: %q", doc.Warning)
	}
}

func TestTheActivityPages(t *testing.T) {
	hostile := `"><script>alert(1)</script><img src=x onerror=alert(2)>` + "‮\x00"
	id := `x"&kind=<i>/../#`
	h, e, path := withActivity(t, jobLine("photo", map[string]any{"image": jpegOf(t, 64, 48)}),
		jobLine("not-an-image", map[string]any{"image": base64.StdEncoding.EncodeToString([]byte("<svg onload=alert(1)>"))}),
		jobLine("too-wide", map[string]any{"image": jpegOf(t, activityPixels+1, 1)}),
		jobLine("cut-short", map[string]any{"image": jpegOf(t, 64, 48)[:400]}),
		jobLine(id, map[string]any{"kind": "echo", "input": hostile, "output": hostile, "ticket": ""}))
	open := func(path string) *httptest.ResponseRecorder {
		return serveOne(h, httptest.NewRequest("GET", path, nil))
	}

	for _, r := range activityOf(t, e, "kind=frame").Rows {
		w := open("/activity/image?id=" + r.ID)
		if (r.Image != "") != (r.ID == "photo") || (w.Code == http.StatusOK) != (r.ID == "photo") {
			t.Errorf("%s: image %q, %d", r.ID, r.Image, w.Code)
		}
		if w.Code == http.StatusOK && (w.Header().Get("Content-Type") != "image/jpeg" || w.Header().Get("X-Content-Type-Options") != "nosniff") {
			t.Errorf("the image's headers: %v", w.Header())
		}
	}
	doc := activityOf(t, e, "kind=echo")
	if doc.Total != 1 || doc.Selected.ID != id || doc.Pinned || strings.ContainsAny(doc.Selected.Input, "‮\x00") {
		t.Errorf("the echo jobs: %+v", doc)
	}

	for _, p := range []string{"/activity", "/activity?id=photo", "/activity?kind=echo", "/activity?kind=%22%3E%3Cscript%3E", "/activity?pause=1",
		"/activity?id=x%22%26kind%3D%3Ci%3E%2F..%2F%23"} {
		w := open(p)
		page := w.Body.String()
		if w.Code != http.StatusOK {
			t.Fatalf("%s: %d %s", p, w.Code, page)
		}
		for _, fault := range pageFaults(page) {
			t.Errorf("%s %s", p, fault)
		}
		if strings.Contains(page, `content="5"`) == strings.Contains(p, "pause=1") {
			t.Errorf("%s: its refresh does not follow pause", p)
		}
		if !strings.Contains(page, `<a href="/activity" aria-current="page">`) || w.Header().Get("Content-Security-Policy") != policy {
			t.Errorf("%s: no navigation entry, or no policy", p)
		}
	}
	page := get(t, h, "/activity?id=photo")
	// A refresh of a URL with a fragment can scroll the old page without
	// fetching a newly settled payment. Only paused links may jump to a row.
	if !strings.Contains(page, `class="activity-item" href="/activity?id=photo"`) ||
		!strings.Contains(get(t, h, "/activity?kind=frame&pause=1"), `href="/activity?id=photo&amp;kind=frame&amp;pause=1#request"`) {
		t.Error("the feed must keep the live request URL free of fragments and preserve a paused selection")
	}
	for _, want := range []string{"a cat", "1 USDC", "0.5 USDC", "/activity/image?id=photo", common.BigToHash(u(150)).Hex(),
		"/rounds/2", "/orchestrators/" + nodeAt.Hex(), "/apps/" + payerAt.Hex()} {
		if !strings.Contains(page, want) {
			t.Errorf("the paid job's page lacks %q", want)
		}
	}
	if w := open("/activity?id=gone"); w.Code != http.StatusNotFound || !strings.Contains(w.Body.String(), "No job with this id") {
		t.Errorf("a job not kept: %d", w.Code)
	}
	if w := open("/activity.json?id=gone"); w.Code != http.StatusNotFound {
		t.Errorf("its JSON: %d", w.Code)
	}
	if m := getJSON(t, h, "/activity.json?id=photo"); m["selected"].(map[string]any)["gross_usdc_micro"] != "1000000" || m["pinned"] != true {
		t.Errorf("the JSON: %v", m)
	}
	// The pinned job stays selected as others finish.
	appendTo(t, path, jobLine("newer", nil))
	if doc := activityOf(t, e, "id=photo"); doc.Selected.ID != "photo" || doc.Rows[0].ID != "newer" {
		t.Errorf("pinned: %+v", doc.Selected)
	}
}

// Where a job came from is shown as the app wrote it when it is one of the
// values the app writes, and left out, the job kept, when it is not. It
// settles nothing.
func TestWhereAJobCameFrom(t *testing.T) {
	from := func(source, via, worker any) map[string]any {
		return map[string]any{"source": source, "via": via, "worker": worker, "ticket": ""}
	}
	h, e, _ := withActivity(t, jobLine("old", nil),
		jobLine("form", from("form", "Inference Gateway", "qwen2.5-0.5b-instruct")),
		jobLine("script", from("script", "Builder Core", "FFmpeg")),
		jobLine("api", from("api", "Builder Core", strings.Repeat("w", 64))),
		jobLine("bad-text", from("Form", "http://127.0.0.1:1/?key=secret", "http://x.test/?key=secret")),
		jobLine("bad-marks", from("api\n", "<b>", "a\u202eb")),
		jobLine("bad-type", from(7, []string{"Builder Core"}, map[string]any{"a": 1})),
		jobLine("too-long", from(nil, "", strings.Repeat("w", 65))))
	want := map[string][3]string{
		"form":   {"form", "Inference Gateway", "qwen2.5-0.5b-instruct"},
		"script": {"script", "Builder Core", "FFmpeg"},
		"api":    {"api", "Builder Core", strings.Repeat("w", 64)},
	}
	doc := activityOf(t, e, "")
	if doc.Total != 8 || doc.Settled != 1 || doc.Warning != "" {
		t.Errorf("%d jobs, %d settled, %q", doc.Total, doc.Settled, doc.Warning)
	}
	for _, r := range doc.Rows {
		if got := [3]string{r.Source, r.Via, r.Worker}; got != want[r.ID] || r.Settled != (r.ID == "old") {
			t.Errorf("%s: %q, settled %v", r.ID, got, r.Settled)
		}
	}
	for _, id := range []string{"old", "form", "bad-type"} {
		m := getJSON(t, h, "/activity.json?id="+id)["selected"].(map[string]any)
		for i, k := range []string{"source", "via", "worker"} {
			if got, ok := m[k]; ok != (id == "form") || ok && got != want[id][i] {
				t.Errorf("%s's JSON: %s is %v", id, k, got)
			}
		}
	}
}

func TestAnOldTicketWithNoSettlement(t *testing.T) {
	h, e, _ := withActivity(t, jobLine("waiting", map[string]any{"ticket": ticketOf(99)}))
	e.cfg.senderPort = 28716
	start := time.Date(2026, 12, 16, 12, 0, 0, 0, time.UTC)
	for _, minutes := range []int{1, 3} {
		e.now = func() time.Time { return start.Add(time.Duration(minutes) * time.Minute) }
		page := get(t, h, "/activity?id=waiting")
		if !strings.Contains(page, "Unconfirmed") || strings.Contains(page, "expired") ||
			strings.Contains(page, "usually takes about a minute") != (minutes == 1) ||
			strings.Contains(page, "Sent 3 min ago. No matching settlement.") != (minutes == 3) {
			t.Errorf("unexpected payment message after %d minutes", minutes)
		}
	}
}

// --sender-port is a TCP port, or the start is refused.
func TestTheSenderPort(t *testing.T) {
	for s, want := range map[string]int{"": 0, "1": 1, "28716": 28716, "65535": 65535} {
		if got, err := tcpPort(s); got != want || err != nil {
			t.Errorf("%q: %d, %v", s, got, err)
		}
	}
	for _, s := range []string{"0", "65536", "-1", "+80", "80/x", "http://127.0.0.1:80", " 80"} {
		if got, err := tcpPort(s); err == nil {
			t.Errorf("%q: taken as %d", s, got)
		}
	}
}

// Without --activity there is no such page and no link to one.
func TestNoActivityPageUnlessAsked(t *testing.T) {
	e := newTestExplorer(t, newFake(), testConfig)
	h := handler(e)
	for _, p := range []string{"/activity", "/activity.json", "/activity/image?id=a"} {
		if w := serveOne(h, httptest.NewRequest("GET", p, nil)); w.Code != http.StatusNotFound {
			t.Errorf("%s: %d", p, w.Code)
		}
	}
	if strings.Contains(get(t, h, "/network"), "/activity") {
		t.Error("the navigation links to it")
	}
}
