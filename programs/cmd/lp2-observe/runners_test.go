package main

import (
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/ethereum/go-ethereum/common"
	"github.com/ethereum/go-ethereum/crypto"
)

const payerA = "0x00000000000000000000000000000000000000b1"

func TestTheRunnersFile(t *testing.T) {
	good := `{"runners":[{"app":"word-count","port":19120,"capacity":1,"payers":["` + payerA + `"]},` +
		`{"app":"x9","port":29999,"capacity":8,"payers":["0x00000000000000000000000000000000000000B2","` + payerA + `"]}]}`
	rs, err := parseRunners([]byte(good), nil)
	if err != nil || len(rs) != 2 || rs[0].app != "word-count" || len(rs[1].payers) != 2 {
		t.Fatalf("%v %+v", err, rs)
	}
	if rs, err := parseRunners([]byte(` {"runners":[]} `), nil); err != nil || len(rs) != 0 {
		t.Fatalf("empty: %v", err)
	}
	one := func(fields string) string { return `{"runners":[{` + fields + `}]}` }
	base := `"port":19120,"capacity":1,"payers":["` + payerA + `"]`
	bad := map[string]string{
		"not an object":     `[]`,
		"no runners":        `{}`,
		"null runners":      `{"runners":null}`,
		"extra top field":   `{"runners":[],"x":1}`,
		"duplicate top key": `{"runners":[],"runners":[]}`,
		"trailing data":     `{"runners":[]} {}`,
		"not JSON":          `{"runners":[}`,
		"extra field":       one(`"app":"a",` + base + `,"url":"http://x"`),
		"duplicate key":     one(`"app":"a","app":"b",` + base),
		"no app":            one(base),
		"app type":          one(`"app":1,` + base),
		"app uppercase":     one(`"app":"Word",` + base),
		"app digit first":   one(`"app":"1a",` + base),
		"app trailing -":    one(`"app":"a-",` + base),
		"app too long":      one(`"app":"a` + strings.Repeat("b", 32) + `",` + base),
		"app path":          one(`"app":"a/b",` + base),
		"app unicode":       one(`"app":"aé",` + base),
		"reserved light":    one(`"app":"light",` + base),
		"reserved media":    one(`"app":"media",` + base),
		"reserved discover": one(`"app":"discovery",` + base),
		"reserved chat":     one(`"app":"chat",` + base),
		"port low":          one(`"app":"a","port":19099,"capacity":1,"payers":["` + payerA + `"]`),
		"port high":         one(`"app":"a","port":30000,"capacity":1,"payers":["` + payerA + `"]`),
		"port float":        one(`"app":"a","port":19120.0,"capacity":1,"payers":["` + payerA + `"]`),
		"port exp":          one(`"app":"a","port":1912e1,"capacity":1,"payers":["` + payerA + `"]`),
		"port string":       one(`"app":"a","port":"19120","capacity":1,"payers":["` + payerA + `"]`),
		"capacity 0":        one(`"app":"a","port":19120,"capacity":0,"payers":["` + payerA + `"]`),
		"capacity 9":        one(`"app":"a","port":19120,"capacity":9,"payers":["` + payerA + `"]`),
		"capacity missing":  one(`"app":"a","port":19120,"payers":["` + payerA + `"]`),
		"payers missing":    one(`"app":"a","port":19120,"capacity":1`),
		"payers empty":      one(`"app":"a","port":19120,"capacity":1,"payers":[]`),
		"payers string":     one(`"app":"a","port":19120,"capacity":1,"payers":"` + payerA + `"`),
		"payer short":       one(`"app":"a","port":19120,"capacity":1,"payers":["0x12"]`),
		"payer no 0x":       one(`"app":"a","port":19120,"capacity":1,"payers":["` + payerA[2:] + `"]`),
		"payer zero":        one(`"app":"a","port":19120,"capacity":1,"payers":["0x` + strings.Repeat("0", 40) + `"]`),
		"payer twice":       one(`"app":"a","port":19120,"capacity":1,"payers":["` + payerA + `","` + strings.ToUpper(payerA[:2]) + payerA[2:] + `"]`),
		"duplicate app":     `{"runners":[{"app":"a",` + base + `},{"app":"a","port":19121,"capacity":1,"payers":["` + payerA + `"]}]}`,
		"port conflict":     `{"runners":[{"app":"a",` + base + `},{"app":"b",` + base + `}]}`,
		"too many":          `{"runners":[` + strings.TrimSuffix(strings.Repeat(`{"app":"a",`+base+`},`, 9), ",") + `]}`,
		"too deep":          `{"runners":[],"x":[[[[[[[[[[1]]]]]]]]]]}`,
	}
	for name, b := range bad {
		if _, err := parseRunners([]byte(b), nil); err == nil {
			t.Errorf("%s: taken", name)
		}
	}
	if _, err := parseRunners([]byte(one(`"app":"a",`+base)), []int{19120}); err == nil {
		t.Error("a taken port was taken")
	}
}

func TestSetupReadsTheRunnersFileOnce(t *testing.T) {
	dir := t.TempDir()
	act, path := filepath.Join(dir, "activity.jsonl"), filepath.Join(dir, "runners.json")
	os.WriteFile(path, []byte(`{"runners":[{"app":"word-count","port":19120,"capacity":1,"payers":["`+payerA+`"]}]}`), 0o644)
	o, err := setup("0.0.0.0:8935", "http://127.0.0.1:18935", node.Hex(), act, path)
	if err != nil {
		t.Fatal(err)
	}
	os.WriteFile(path, []byte(`{"runners":[]}`), 0o644)
	if a := o.apps["word-count"]; a.kind != "runner" || a.worker != "word-count" || !a.payers[common.HexToAddress(payerA)] {
		t.Fatalf("%+v", a)
	}
	if o.apps["light"].payers != nil || o.apps["media"].payers != nil {
		t.Fatal("a built-in app was restricted")
	}
	for _, body := range []string{`{"runners":[{"app":"a","port":18935,"capacity":1,"payers":["` + payerA + `"]}]}`, `{`, ``} {
		os.WriteFile(path, []byte(body), 0o644)
		if _, err := setup("0.0.0.0:19500", "http://127.0.0.1:18935", node.Hex(), act, path); err == nil {
			t.Errorf("%q: started", body)
		}
	}
	os.WriteFile(path, []byte(`{"runners":[{"app":"a","port":19500,"capacity":1,"payers":["`+payerA+`"]}]}`), 0o644)
	if _, err := setup("0.0.0.0:19500", "http://127.0.0.1:18935", node.Hex(), act, path); err == nil {
		t.Error("a runner on the listen port started")
	}
	if _, err := setup("0.0.0.0:8935", "http://127.0.0.1:18935", node.Hex(), act, filepath.Join(dir, "none")); err == nil {
		t.Error("a missing file started")
	}
	if code := checkRunners(path, "0.0.0.0:19500", ""); code != 1 {
		t.Errorf("--check-runners: exit %d, want 1", code)
	}
	if code := checkRunners(path, "", ""); code != 0 {
		t.Errorf("--check-runners: exit %d, want 0", code)
	}
}

// runnerFront is an observer with word-count, paid for by payer, in front
// of the fake node.
func runnerFront(t *testing.T, upstream string, payer common.Address) (*httptest.Server, *lines) {
	u, err := loopback(upstream)
	if err != nil {
		t.Fatal(err)
	}
	l := &lines{}
	srv := httptest.NewServer(newObserver(u, node, l, []runner{{app: "word-count", port: 19120, capacity: 1, payers: []common.Address{payer}}}))
	t.Cleanup(srv.Close)
	return srv, l
}

func TestAListedAppTakesOnlyItsOwnPayers(t *testing.T) {
	allowed, _ := crypto.GenerateKey()
	other, _ := crypto.GenerateKey()
	allowedAddr, otherAddr := crypto.PubkeyToAddress(allowed.PublicKey), crypto.PubkeyToAddress(other.PublicKey)
	up, got := fakeNode(t, func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		w.Write([]byte(`{"words":3}`))
	})
	obs, l := runnerFront(t, up.URL, allowedAddr)
	body := `{"text":"Livepeer works now"}`

	// Refused here, without reaching the node: a signer not listed (even
	// naming a listed payer in its header), a ticket to another node, a
	// payment that is not a signed ticket, and a route other than the root.
	wrongSigner, _ := payment(t, other, node, 1)
	h := paidHeaders(wrongSigner, otherAddr)
	h["Livepeer-Payer-Address"] = allowedAddr.Hex()
	otherNode, _ := payment(t, allowed, common.HexToAddress("0x00000000000000000000000000000000000000a2"), 2)
	for name, hdr := range map[string]map[string]string{
		"unlisted signer": h, "other node": paidHeaders(otherNode, allowedAddr),
		"not a ticket": paidHeaders("bm90IGEgdGlja2V0", allowedAddr),
	} {
		if code, _ := send(t, "POST", obs.URL+"/apps/word-count/app", body, hdr); code != 403 {
			t.Errorf("%s: HTTP %d, want 403", name, code)
		}
	}
	good, hash := payment(t, allowed, node, 3)
	for _, path := range []string{"/apps/word-count/app/x", "/apps/word-count/app?x=1", "/apps/word-count/app/?", "/apps/word-count/session"} {
		if code, _ := send(t, "POST", obs.URL+path, body, paidHeaders(good, allowedAddr)); code != 404 {
			t.Errorf("%s: HTTP %d, want 404", path, code)
		}
	}
	if code, _ := send(t, "GET", obs.URL+"/apps/word-count/app", "", paidHeaders(good, allowedAddr)); code != 404 {
		t.Errorf("GET: HTTP %d, want 404", code)
	}
	if len(*got) != 0 {
		t.Fatalf("the node was sent %d refused requests", len(*got))
	}

	// A listed payer's own ticket goes on unchanged, at either root.
	for i, path := range []string{"/apps/word-count/app", "/apps/word-count/app/"} {
		pay, _ := payment(t, allowed, node, uint32(10+i))
		if i == 0 {
			pay = good
		}
		code, answer := send(t, "POST", obs.URL+path, body, paidHeaders(pay, otherAddr))
		if code != 200 || answer != `{"words":3}` {
			t.Fatalf("%s: HTTP %d %q", path, code, answer)
		}
	}
	if len(*got) != 2 || (*got)[0].body != body || (*got)[0].uri != "/apps/word-count/app" || (*got)[1].uri != "/apps/word-count/app/" {
		t.Fatalf("%+v", *got)
	}
	ls := l.all()
	if len(ls) != 2 {
		t.Fatalf("%d lines", len(ls))
	}
	x := ls[0]
	if x.Kind != "runner" || x.Worker != "word-count" || x.Via != "Orchestrator" || x.Source != "node" ||
		x.Payer != lower(allowedAddr) || x.Ticket != strings.ToLower(hash.Hex()) || x.Status != 200 {
		t.Fatalf("%+v", x)
	}
}

func TestAListedAppsPaymentChallengeCarriesNothingElse(t *testing.T) {
	allowed, _ := crypto.GenerateKey()
	up, got := fakeNode(t, func(w http.ResponseWriter, r *http.Request) {
		// As the node asks for payment (orchestrator.challenge).
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(402)
		w.Write([]byte(`{"payment_params":"cA==","orchestrator":"x","manifest_id":"session_1","payment_url":"x"}`))
	})
	obs, l := runnerFront(t, up.URL, crypto.PubkeyToAddress(allowed.PublicKey))
	stranger := "0x00000000000000000000000000000000000000c3"
	// As Builder Core sends its first, unpaid request: the whole body, its
	// payer, and no payment. Any payer may ask for a challenge.
	code, answer := send(t, "POST", obs.URL+"/apps/word-count/app/", `{"text":"secret"}`, map[string]string{
		"Livepeer-Payer-Address": stranger, "Content-Type": "application/json", "Livepeer-Segment": "c2Vn",
		"Authorization": "Bearer x", "Livepeer-Session-Token": "t"})
	if code != 402 || !strings.Contains(answer, "payment_params") {
		t.Fatalf("HTTP %d %q", code, answer)
	}
	if len(*got) != 1 {
		t.Fatalf("%d sent", len(*got))
	}
	s := (*got)[0]
	if s.body != "" || s.header.Get("Livepeer-Payer-Address") != stranger || s.header.Get("Authorization") != "" ||
		s.header.Get("Livepeer-Segment") != "" || s.header.Get("Livepeer-Session-Token") != "" {
		t.Fatalf("passed on: %+v", s)
	}
	if len(l.all()) != 0 {
		t.Fatal("a challenge was recorded")
	}
}

func TestAnUnpricedListedAppsAnswerIsNotPassedOn(t *testing.T) {
	allowed, _ := crypto.GenerateKey()
	up, _ := fakeNode(t, func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/apps/word-count/app" {
			w.Write([]byte(`{"words":0}`)) // the node ran it unpaid
			return
		}
		nodeError(w, 404, "runner not found")
	})
	obs, _ := runnerFront(t, up.URL, crypto.PubkeyToAddress(allowed.PublicKey))
	if code, answer := send(t, "POST", obs.URL+"/apps/word-count/app", `{}`, nil); code != 502 || strings.Contains(answer, "words") {
		t.Fatalf("HTTP %d %q", code, answer)
	}
	// The node's own refusal is passed on.
	if code, answer := send(t, "POST", obs.URL+"/apps/word-count/app/", `{}`, nil); code != 404 || answer != `{"error":"runner not found"}` {
		t.Fatalf("HTTP %d %q", code, answer)
	}
}

func TestBuiltInAppsAreUnchangedByTheRunnersFile(t *testing.T) {
	allowed, _ := crypto.GenerateKey()
	other, _ := crypto.GenerateKey()
	up, got := fakeNode(t, func(w http.ResponseWriter, r *http.Request) { w.Write([]byte("ok")) })
	obs, l := runnerFront(t, up.URL, crypto.PubkeyToAddress(allowed.PublicKey))
	pay, _ := payment(t, other, node, 1)
	if code, _ := send(t, "POST", obs.URL+"/apps/light/app/v1/x?y=1", "hi", paidHeaders(pay, crypto.PubkeyToAddress(other.PublicKey))); code != 200 {
		t.Fatalf("light: HTTP %d", code)
	}
	if code, _ := send(t, "POST", obs.URL+"/apps/media/app", "m", nil); code != 200 {
		t.Fatalf("media unpaid: HTTP %d", code)
	}
	if code, _ := send(t, "GET", obs.URL+"/discovery", "", nil); code != 200 {
		t.Fatalf("discovery: HTTP %d", code)
	}
	if len(*got) != 3 || (*got)[0].body != "hi" || (*got)[1].body != "m" {
		t.Fatalf("%+v", *got)
	}
	if ls := l.all(); len(ls) != 1 || ls[0].Kind != "relay" || ls[0].Worker != "light" {
		t.Fatalf("%+v", ls)
	}
	if code, _ := send(t, "POST", obs.URL+"/apps/other/app", "", nil); code != 404 {
		t.Fatalf("an unlisted app: HTTP %d", code)
	}
}
