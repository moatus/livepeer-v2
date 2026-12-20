package main

import (
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/ethereum/go-ethereum/common"
	"github.com/ethereum/go-ethereum/crypto"
)

// nativeDiscovery is a node's discovery listing a single-shot app whose ID
// is not its name, a persistent one, one free and one at another price.
const nativeDiscovery = `[{"address":"https://node.example","runners":[
 {"url":"https://node.example/apps/light/app","app":"light","mode":"single-shot","price_info":{"price":1,"price_usd":0.999999,"currency":"wei","unit":"fixed"}},
 {"url":"https://node.example/apps/r-a_2/app","app":"media/ffmpeg-info","mode":"single-shot","price_info":{"price":1,"price_usd":0.999999,"currency":"wei","unit":"fixed"}},
 {"url":"https://node.example/apps/r_p1/session","app":"ffmpeg-trim","mode":"persistent","price_info":{"price":1,"price_usd":0.9999990,"currency":"wei","unit":"fixed"}},
 {"url":"https://node.example/apps/free/app","app":"free","mode":"single-shot","price_info":{"price":0,"currency":"wei","unit":"fixed"}},
 {"url":"https://node.example/apps/dear/app","app":"dear","mode":"single-shot","price_info":{"price":2,"price_usd":2,"currency":"wei","unit":"fixed"}}]}]`

func nativeFront(t *testing.T, upstream string, payer common.Address) (*httptest.Server, *lines) {
	u, err := loopback(upstream)
	if err != nil {
		t.Fatal(err)
	}
	l := &lines{}
	o := newObserver(u, node, l, nil)
	if err := o.enableNative(payer.Hex(), "0.999999"); err != nil {
		t.Fatal(err)
	}
	srv := httptest.NewServer(o)
	t.Cleanup(srv.Close)
	return srv, l
}

// sent is what the fake node was sent, discovery reads left out.
func sent(got *[]seen) []seen {
	var out []seen
	for _, s := range *got {
		if s.uri != "/discovery" {
			out = append(out, s)
		}
	}
	return out
}

// The node sets a read deadline on a reservation, even while it fetches
// the price from the chain. After it fires the server can still reply on
// that connection, but its context can stay cancelled for later requests.
func TestSlowReservationDoesNotCancelNextRelayQuote(t *testing.T) {
	up, _ := fakeNode(t, func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/discovery":
			w.Write([]byte(nativeDiscovery))
		case "/apps/r_p1/session":
			if err := http.NewResponseController(w).SetReadDeadline(time.Now().Add(20 * time.Millisecond)); err != nil {
				t.Error(err)
			}
			select {
			case <-r.Context().Done():
			case <-time.After(2 * time.Second):
				t.Error("reservation did not time out")
			}
			nodeError(w, http.StatusBadGateway, "payment challenge unavailable")
		case "/apps/light/app":
			if r.Context().Err() != nil {
				nodeError(w, http.StatusBadGateway, "payment challenge unavailable")
				return
			}
			w.WriteHeader(http.StatusPaymentRequired)
		}
	})
	srv, _ := nativeFront(t, up.URL, node)
	headers := map[string]string{"Livepeer-Payer-Address": node.Hex()}
	if code, _ := send(t, "POST", srv.URL+"/apps/r_p1/session", "", headers); code != http.StatusBadGateway {
		t.Fatalf("slow reservation: HTTP %d, want 502", code)
	}
	if code, _ := send(t, "POST", srv.URL+"/apps/light/app", "", headers); code != http.StatusPaymentRequired {
		t.Fatalf("next relay quote: HTTP %d, want 402", code)
	}
}

func TestNativeAppsArePaidForByTheirPayersOnly(t *testing.T) {
	allowed, _ := crypto.GenerateKey()
	other, _ := crypto.GenerateKey()
	allowedAddr, otherAddr := crypto.PubkeyToAddress(allowed.PublicKey), crypto.PubkeyToAddress(other.PublicKey)
	up, got := fakeNode(t, func(w http.ResponseWriter, r *http.Request) {
		switch {
		case r.URL.Path == "/discovery":
			w.Write([]byte(nativeDiscovery))
		case r.Header.Get("Livepeer-Payment") == "":
			w.Header().Set("Content-Type", "application/json")
			w.WriteHeader(http.StatusPaymentRequired)
			w.Write([]byte(`{"payment_params":"x"}`))
		default:
			w.Write([]byte(`{"ok":true}`))
		}
	})
	srv, l := nativeFront(t, up.URL, allowedAddr)

	// The unpaid request for the 402 carries nothing of the caller's, and
	// the 402 is marked native for a listed payer only.
	for _, c := range []struct {
		payer common.Address
		mark  string
	}{{allowedAddr, "1"}, {otherAddr, ""}} {
		req, _ := http.NewRequest("POST", srv.URL+"/apps/r-a_2/app/probe", strings.NewReader(`{"secret":"x"}`))
		req.Header.Set("Livepeer-Payer-Address", c.payer.Hex())
		req.Header.Set("Authorization", "Bearer x")
		resp, err := http.DefaultClient.Do(req)
		if err != nil {
			t.Fatal(err)
		}
		resp.Body.Close()
		if resp.StatusCode != 402 || resp.Header.Get("X-Livepeer-Native") != c.mark {
			t.Fatalf("402 for %s: %d mark %q", c.payer.Hex(), resp.StatusCode, resp.Header.Get("X-Livepeer-Native"))
		}
	}
	for _, s := range sent(got) {
		if s.body != "" || s.header.Get("Authorization") != "" {
			t.Fatalf("the unpaid request carried the caller's body or headers: %+v", s)
		}
	}

	// Another payer's ticket never reaches the node.
	pay, _ := payment(t, other, node, 1)
	before := len(sent(got))
	if code, _ := send(t, "POST", srv.URL+"/apps/r-a_2/app/probe", `{}`, paidHeaders(pay, otherAddr)); code != 403 {
		t.Fatalf("another payer: %d", code)
	}
	// Nor does a ticket made out to another node.
	pay, _ = payment(t, allowed, common.HexToAddress("0x00000000000000000000000000000000000000b2"), 2)
	if code, _ := send(t, "POST", srv.URL+"/apps/r-a_2/app/probe", `{}`, paidHeaders(pay, allowedAddr)); code != 403 {
		t.Fatalf("another recipient: %d", code)
	}
	if len(sent(got)) != before {
		t.Fatal("a refused payment reached the node")
	}

	// The listed payer's job goes on whole, to its subpath, and is logged
	// as a runner job by its name and ID, with no content.
	pay, hash := payment(t, allowed, node, 3)
	code, body := send(t, "POST", srv.URL+"/apps/r-a_2/app/probe", `{"text":"hi"}`, paidHeaders(pay, allowedAddr))
	if code != 200 || body != `{"ok":true}` {
		t.Fatalf("paid job: %d %s", code, body)
	}
	last := sent(got)[len(sent(got))-1]
	if last.uri != "/apps/r-a_2/app/probe" || last.body != `{"text":"hi"}` {
		t.Fatalf("the node was sent %+v", last)
	}
	ls := l.all()
	if len(ls) != 1 || ls[0].Kind != "runner" || ls[0].Worker != "media/ffmpeg-info" || ls[0].AppID != "r-a_2" ||
		ls[0].Ticket != strings.ToLower(hash.Hex()) || ls[0].Payer != lower(allowedAddr) {
		t.Fatalf("lines %+v", ls)
	}
}

func TestOnlyListedPricedNativeRoutesPassOn(t *testing.T) {
	payer := common.HexToAddress("0x00000000000000000000000000000000000000c3")
	up, got := fakeNode(t, func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/discovery" {
			w.Write([]byte(nativeDiscovery))
			return
		}
		nodeError(w, 402, "payment required")
	})
	srv, _ := nativeFront(t, up.URL, payer)
	for _, c := range []struct{ method, path string }{
		{"POST", "/apps/free/app"},                // free: no work without a ticket
		{"POST", "/apps/dear/app"},                // not the deployment's price
		{"POST", "/apps/nobody/app"},              // not listed
		{"POST", "/apps/r_p1/app"},                // persistent, not single-shot
		{"POST", "/apps/r-a_2/session"},           // single-shot, not persistent
		{"DELETE", "/apps/r-a_2/app"},             // method
		{"POST", "/apps/r-a_2/app/../x"},          // dot segment
		{"POST", "/runners/heartbeat"},            // registration stays private
		{"POST", "/runners/r1/unregister"},        //
		{"POST", "/runner/r_p1/session/s1/stop"},  // runner callbacks
		{"POST", "/apps/r_p1/session/s1/payment"}, // fixed sessions take none
		{"POST", "/refresh-payment"},              //
		{"GET", "/run/p1"},                        // generated proxies
		{"POST", "/apps/r_p1/session?x=1"},        // query on a reservation
		{"POST", "/apps/r_p1/session/s.1/app"},    // session ID
		{"GET", "/ai/trickle/c1"},                 //
	} {
		if code, _ := send(t, c.method, srv.URL+c.path, "", nil); code != 404 {
			t.Errorf("%s %s: %d, want 404", c.method, c.path, code)
		}
	}
	if s := sent(got); len(s) != 0 {
		t.Fatalf("the node was sent %+v", s)
	}
	// What does pass: a single-shot job's subpath, a reservation, a
	// session's requests and its stop.
	for _, c := range []struct{ method, path string }{
		{"POST", "/apps/r-a_2/app"},
		{"GET", "/apps/r-a_2/app/status/x1"},
		{"POST", "/apps/r_p1/session"},
		{"POST", "/apps/r_p1/session/s1/app/ffmpeg-trim"},
		{"GET", "/apps/r_p1/session/s1/app/result"},
		{"GET", "/apps/r_p1/session/s1/app/artifacts/0123abcd"},
		{"POST", "/apps/r_p1/session/s1/stop"},
	} {
		if code, _ := send(t, c.method, srv.URL+c.path, "", nil); code != 402 {
			t.Errorf("%s %s: %d, want the node's 402", c.method, c.path, code)
		}
	}
}

func TestANativeSessionIsReservedPaidAndServed(t *testing.T) {
	key, _ := crypto.GenerateKey()
	payer := crypto.PubkeyToAddress(key.PublicKey)
	download := strings.Repeat("v", 8<<20)
	up, _ := fakeNode(t, func(w http.ResponseWriter, r *http.Request) {
		switch {
		case r.URL.Path == "/discovery":
			w.Write([]byte(nativeDiscovery))
		case r.URL.Path == "/apps/r_p1/session" && r.Header.Get("Livepeer-Payment") == "":
			// A node that would reserve without payment: not passed on.
			w.Write([]byte(`{"session_id":"free1"}`))
		case r.URL.Path == "/apps/r_p1/session":
			w.Write([]byte(`{"session_id":"m1","app_url":"https://node.example/apps/r_p1/session/m1/app"}`))
		case r.URL.Path == "/apps/r_p1/session/m1/app/artifacts/0a":
			w.Header().Set("Content-Type", "video/mp4")
			w.Write([]byte(download))
		default:
			w.WriteHeader(202)
		}
	})
	srv, l := nativeFront(t, up.URL, payer)
	if code, body := send(t, "POST", srv.URL+"/apps/r_p1/session", "", map[string]string{"Livepeer-Payer-Address": payer.Hex()}); code != 502 || strings.Contains(body, "free1") {
		t.Fatalf("a free reservation was passed on: %d %s", code, body)
	}
	pay, _ := payment(t, key, node, 1)
	if code, body := send(t, "POST", srv.URL+"/apps/r_p1/session", "", paidHeaders(pay, payer)); code != 200 || !strings.Contains(body, `"m1"`) {
		t.Fatalf("reservation: %d %s", code, body)
	}
	if code, _ := send(t, "POST", srv.URL+"/apps/r_p1/session/m1/app/ffmpeg-trim", strings.Repeat("x", 64<<10), nil); code != 202 {
		t.Fatalf("a 64 KiB request: %d", code)
	}
	if code, body := send(t, "GET", srv.URL+"/apps/r_p1/session/m1/app/artifacts/0a", "", nil); code != 200 || len(body) != len(download) {
		t.Fatalf("an 8 MiB download: %d %d bytes", code, len(body))
	}
	ls := l.all()
	if len(ls) != 1 || ls[0].Worker != "ffmpeg-trim" || ls[0].AppID != "r_p1" || ls[0].Status != 200 {
		t.Fatalf("lines %+v", ls)
	}
}

func TestNativeSettings(t *testing.T) {
	u, _ := loopback("http://127.0.0.1:18935")
	for _, c := range []struct{ payers, price string }{
		{"", "0.999999"}, {"0x12", "0.999999"}, {"0x" + strings.Repeat("0", 40), "0.999999"},
		{"0x" + strings.Repeat("a", 40) + ",0x" + strings.Repeat("A", 40), "0.999999"},
		{"0x" + strings.Repeat("a", 40), ""}, {"0x" + strings.Repeat("a", 40), "0"}, {"0x" + strings.Repeat("a", 40), "1/3"},
	} {
		if err := newObserver(u, node, &lines{}, nil).enableNative(c.payers, c.price); err == nil {
			t.Errorf("%q at %q was taken", c.payers, c.price)
		}
	}
	if err := newObserver(u, node, &lines{}, nil).enableNative("0x"+strings.Repeat("a", 40)+",0x"+strings.Repeat("b", 40), "0.999999"); err != nil {
		t.Fatal(err)
	}
	if title("r1", nativeApp{name: "a b"}) != "r1" || title("r1", nativeApp{name: "blueclaw/chat/qwen3.8-27b"}) != "blueclaw/chat/qwen3.8-27b" {
		t.Fatal("title")
	}
}

// With the relay off, the node is given no built-in light app, and the
// operator's native runners.toml may give that ID to an app of its own.
// The node routes /apps/light/app to it, so it is a native app here,
// paid for by the native payers only.
func TestADisabledBuiltInIDIsServedAsANativeApp(t *testing.T) {
	allowed, _ := crypto.GenerateKey()
	other, _ := crypto.GenerateKey()
	allowedAddr, otherAddr := crypto.PubkeyToAddress(allowed.PublicKey), crypto.PubkeyToAddress(other.PublicKey)
	up, got := fakeNode(t, func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/discovery" {
			w.Write([]byte(`[{"runners":[{"url":"https://node.example/apps/light/app","app":"mine","mode":"single-shot",
			 "price_info":{"price_usd":0.999999,"unit":"fixed"}}]}]`))
			return
		}
		w.Write([]byte(`{"ok":true}`))
	})
	u, _ := loopback(up.URL)
	for _, c := range []struct {
		builtin   string
		otherCode int
	}{{"light,media", 200}, {"media", 403}, {"", 403}} {
		l := &lines{}
		o := newObserver(u, node, l, nil)
		if err := o.keepBuiltin(c.builtin); err != nil {
			t.Fatal(err)
		}
		if err := o.enableNative(allowedAddr.Hex(), "0.999999"); err != nil {
			t.Fatal(err)
		}
		srv := httptest.NewServer(o)
		before := len(sent(got))
		pay, _ := payment(t, other, node, 1)
		if code, _ := send(t, "POST", srv.URL+"/apps/light/app", `{}`, paidHeaders(pay, otherAddr)); code != c.otherCode {
			t.Errorf("--builtin %q: another payer's ticket: HTTP %d, want %d", c.builtin, code, c.otherCode)
		}
		if c.otherCode == 403 && len(sent(got)) != before {
			t.Errorf("--builtin %q: a refused payment reached the node", c.builtin)
		}
		pay, _ = payment(t, allowed, node, 2)
		if code, _ := send(t, "POST", srv.URL+"/apps/light/app", `{}`, paidHeaders(pay, allowedAddr)); code != 200 {
			t.Errorf("--builtin %q: the native payer's ticket: HTTP %d", c.builtin, code)
		}
		if ls := l.all(); c.builtin == "" && (len(ls) != 1 || ls[0].Kind != "runner" || ls[0].AppID != "light" || ls[0].Worker != "mine") {
			t.Errorf("--builtin %q: lines %+v", c.builtin, ls)
		}
		srv.Close()
	}
	for _, bad := range []string{"chat", "light,light", "light,", ",media", " light"} {
		if err := newObserver(u, node, &lines{}, nil).keepBuiltin(bad); err == nil {
			t.Errorf("--builtin %q was taken", bad)
		}
	}
}

// With the node's standard Proxy option, a single-shot app is listed at
// /run/<id>, and a persistent app's paid reservation answers with an
// app_url at /run/<proxy>. Both are served, and nothing else under /run/.
func TestTheNodesProxyOptionIsServed(t *testing.T) {
	key, _ := crypto.GenerateKey()
	other, _ := crypto.GenerateKey()
	payer, otherAddr := crypto.PubkeyToAddress(key.PublicKey), crypto.PubkeyToAddress(other.PublicKey)
	const proxyID = "abcdefgh234567qr" // as the node makes one: 16 of base32's lowercase alphabet
	up, got := fakeNode(t, func(w http.ResponseWriter, r *http.Request) {
		switch {
		case r.URL.Path == "/discovery":
			w.Write([]byte(`[{"runners":[
			 {"url":"https://node.example/run/r-px","app":"hello","mode":"single-shot","price_info":{"price_usd":0.999999,"unit":"fixed"}},
			 {"url":"https://node.example/run/dear","app":"dear","mode":"single-shot","price_info":{"price_usd":2,"unit":"fixed"}},
			 {"url":"https://node.example/apps/r_p1/session","app":"trim","mode":"persistent","price_info":{"price_usd":0.999999,"unit":"fixed"}}]}]`))
		case r.Header.Get("Livepeer-Payment") == "" && (r.URL.Path == "/run/r-px/hello" || r.URL.Path == "/apps/r_p1/session"):
			nodeError(w, 402, "payment required")
		case r.URL.Path == "/apps/r_p1/session":
			w.Write([]byte(`{"session_id":"m1","app_url":"https://node.example/run/` + proxyID + `","control_url":"https://node.example/apps/r_p1/session/m1"}`))
		default:
			w.Write([]byte("from-runner"))
		}
	})
	srv, l := nativeFront(t, up.URL, payer)

	// The single-shot app at /run/<id>: its 402 for anyone, its work for
	// the native payers' tickets only.
	if code, _ := send(t, "GET", srv.URL+"/run/r-px/hello", "", map[string]string{"Livepeer-Payer-Address": otherAddr.Hex()}); code != 402 {
		t.Fatalf("the proxied single-shot app's 402: HTTP %d", code)
	}
	pay, _ := payment(t, other, node, 1)
	if code, _ := send(t, "GET", srv.URL+"/run/r-px/hello", "", paidHeaders(pay, otherAddr)); code != 403 {
		t.Fatalf("another payer's ticket: HTTP %d", code)
	}
	pay, _ = payment(t, key, node, 2)
	if code, body := send(t, "GET", srv.URL+"/run/r-px/hello", "", paidHeaders(pay, payer)); code != 200 || body != "from-runner" {
		t.Fatalf("a paid job at /run/r-px: HTTP %d %s", code, body)
	}

	// A proxy no paid reservation named is not served, nor an app's ID the
	// observer does not serve.
	for _, path := range []string{"/run/" + proxyID + "/hello", "/run/dear", "/run/r_p1", "/run/" + proxyID + "/../x"} {
		if code, _ := send(t, "GET", srv.URL+path, "", nil); code != 404 {
			t.Errorf("GET %s before the reservation: HTTP %d, want 404", path, code)
		}
	}
	// The paid reservation's answer goes back whole, and its app_url works.
	pay, _ = payment(t, key, node, 3)
	if code, body := send(t, "POST", srv.URL+"/apps/r_p1/session", "", paidHeaders(pay, payer)); code != 200 || !strings.Contains(body, "/run/"+proxyID) {
		t.Fatalf("reservation: HTTP %d %s", code, body)
	}
	for _, m := range []string{"GET", "POST"} {
		if code, body := send(t, m, srv.URL+"/run/"+proxyID+"/hello", "x", nil); code != 200 || body != "from-runner" {
			t.Fatalf("%s at the reservation's app_url: HTTP %d %s", m, code, body)
		}
	}
	if code, _ := send(t, "DELETE", srv.URL+"/run/"+proxyID, "", nil); code != 404 {
		t.Fatalf("DELETE at the app_url: HTTP %d", code)
	}
	ls := l.all()
	if len(ls) != 2 || ls[0].AppID != "r-px" || ls[0].Worker != "hello" || ls[1].AppID != "r_p1" {
		t.Fatalf("lines %+v", ls)
	}
	for _, s := range sent(got) {
		if strings.HasPrefix(s.uri, "/run/dear") || strings.Contains(s.uri, "..") {
			t.Fatalf("the node was sent %+v", s)
		}
	}
}

func TestPerAppFixedPrices(t *testing.T) {
	up, _ := fakeNode(t, func(w http.ResponseWriter, r *http.Request) {
		w.Write([]byte(nativeDiscovery))
	})
	u, err := loopback(up.URL)
	if err != nil {
		t.Fatal(err)
	}
	o := newObserver(u, node, &lines{}, nil)
	if err := o.enableNative(node.Hex(), "per-app"); err != nil {
		t.Fatal(err)
	}
	apps, _, err := o.native.fetch()
	if err != nil || apps["r_p1"].mode != "persistent" || apps["dear"].mode != "single-shot" || apps["free"].name != "" {
		t.Fatalf("fixed apps: %v, %v", apps, err)
	}
	for usd, want := range map[string]bool{"": false, "0": false, "0.000001": false, "1.0000001": false,
		"0.000002": true, "2.75": true, "10": true, "11": true, "1e8": false, "-2": false} {
		if o.native.servesPrice(usd) != want {
			t.Errorf("servesPrice(%q) should be %v", usd, want)
		}
	}
}
