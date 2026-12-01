package main

import (
	"html"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"testing"
)

// post is a form the scenario's page sends, from the app's own page.
func post(path string, form url.Values) *http.Request {
	r := httptest.NewRequest("POST", path, strings.NewReader(form.Encode()))
	r.Header.Set("Content-Type", "application/x-www-form-urlencoded")
	r.Header.Set("Sec-Fetch-Site", "same-origin")
	r.Host = "127.0.0.1:8080"
	return r
}

// field is one field of the scenario form, as its page shows it.
type field struct{ path, was, value string }

var fieldInput = regexp.MustCompile(`<input type="hidden" name="path" value="([^"]*)"><input type="hidden" name="was" value="([^"]*)"><input name="value" value="([^"]*)">`)

// fields is the form a scenario's page shows, in its order.
func fields(t *testing.T, page string) []field {
	t.Helper()
	var out []field
	for _, m := range fieldInput.FindAllStringSubmatch(page, -1) {
		out = append(out, field{html.UnescapeString(m[1]), html.UnescapeString(m[2]), html.UnescapeString(m[3])})
	}
	if len(out) == 0 {
		t.Fatalf("the page shows no form: %s", page)
	}
	return out
}

// saving is what a browser sends when the person sets the field at each
// path to its value and presses Save.
func saving(t *testing.T, form []field, set map[string]string) url.Values {
	t.Helper()
	v := url.Values{"do": {"save"}}
	for _, f := range form {
		value := f.value
		if s, ok := set[f.path]; ok {
			value = s
			delete(set, f.path)
		}
		v.Add("path", f.path)
		v.Add("was", f.was)
		v.Add("value", value)
	}
	if len(set) != 0 {
		t.Fatalf("the form has no field %v", set)
	}
	return v
}

const (
	captionPrice = `["orchestrators", 0, "offers", 0, "price_micro_usdc"]`
	studioRoute  = `["apps", 0, "route"]`
	studioBudget = `["apps", 0, "budget_micro_usdc"]`
)

// copied copies two-apps as name through the app and returns the copy's file.
func copied(t *testing.T, h http.Handler, a *app, name string) string {
	t.Helper()
	w := serveOne(h, post("/scenarios/two-apps", url.Values{"do": {"copy"}, "as": {name}}))
	if w.Code != http.StatusSeeOther || w.Header().Get("Location") != "/scenarios/"+name {
		t.Fatalf("copy as %s: %d %s %s", name, w.Code, w.Header().Get("Location"), w.Body.String())
	}
	return filepath.Join(a.data, "scenarios", name+".toml")
}

// A copy of two-apps with the caption price set to 500,000 in the form
// differs from two-apps.toml in that value and the name only, the shipped
// file is unchanged, and its preview's page says 6.50 USDC in fees.
func TestACopyDiffersInWhatTheFormChangedAlone(t *testing.T) {
	dir := simulatorCopy(t)
	a := newApp(dir)
	h := a.handler()
	shipped, err := os.ReadFile(filepath.Join(dir, "two-apps.toml"))
	if err != nil {
		t.Fatal(err)
	}
	file := copied(t, h, a, "dear-caption")
	page := serveOne(h, httptest.NewRequest("GET", "/scenarios/dear-caption", nil)).Body.String()
	w := serveOne(h, post("/scenarios/dear-caption", saving(t, fields(t, page), map[string]string{captionPrice: "500,000"})))
	if w.Code != http.StatusSeeOther {
		t.Fatalf("save: %d %s", w.Code, w.Body.String())
	}
	got, _ := os.ReadFile(file)
	want := string(shipped)
	for _, change := range [][2]string{{`name = "two-apps"`, `name = "dear-caption"`}, {"price_micro_usdc = 250000", "price_micro_usdc = 500000"}} {
		if strings.Count(want, change[0]) != 1 {
			t.Fatalf("two-apps.toml holds %q %d times", change[0], strings.Count(want, change[0]))
		}
		want = strings.Replace(want, change[0], change[1], 1)
	}
	if string(got) != want {
		t.Errorf("the copy is\n%s\nnot two-apps.toml with its name and caption price changed:\n%s", got, want)
	}
	if now, _ := os.ReadFile(filepath.Join(dir, "two-apps.toml")); string(now) != string(shipped) {
		t.Errorf("two-apps.toml changed:\n%s", now)
	}
	w = serveOne(h, preview("dear-caption"))
	if w.Code != http.StatusSeeOther {
		t.Fatalf("preview: %d %s", w.Code, w.Body.String())
	}
	run := serveOne(h, httptest.NewRequest("GET", w.Header().Get("Location"), nil)).Body.String()
	if !strings.Contains(run, "6.50 USDC in fees") || !strings.Contains(run, "RECONCILED") {
		t.Errorf("the copy's preview does not say 6.50 USDC in fees, RECONCILED: %s", run)
	}
	for _, fault := range pageFaults(page) {
		t.Errorf("the copy's page %s", fault)
	}
}

// refusedOn says whether a page shows the reader's refusal on the entry
// titled entry, and on no other.
func refusedOn(page, entry, code, detail string) bool {
	return strings.Count(page, `<fieldset class="refused">`) == 1 && strings.Contains(page,
		`<fieldset class="refused"><legend>`+entry+`</legend>`+"\n"+`<p class="refusal" role="alert"><strong>`+code+`</strong> `+detail+`</p>`)
}

// A route named nearest, saved in the form or as the file's text, shows
// UNKNOWN_NAME on studio's entry and leaves the file as it was.
func TestARefusedSaveLeavesTheFile(t *testing.T) {
	dir := simulatorCopy(t)
	a := newApp(dir)
	h := a.handler()
	file := copied(t, h, a, "mine")
	before, _ := os.ReadFile(file)
	page := serveOne(h, httptest.NewRequest("GET", "/scenarios/mine", nil)).Body.String()
	w := serveOne(h, post("/scenarios/mine", saving(t, fields(t, page), map[string]string{studioRoute: "nearest", studioBudget: "9000000"})))
	if w.Code != http.StatusUnprocessableEntity || !refusedOn(w.Body.String(), "app studio", "UNKNOWN_NAME", "studio: no route is named nearest") {
		t.Errorf("a route named nearest, saved: %d %s", w.Code, w.Body.String())
	}
	if now, _ := os.ReadFile(file); string(now) != string(before) {
		t.Errorf("a refused save changed the file:\n%s", now)
	}
	// The form shows what was sent, and a save from it sends both changes again.
	sent := map[string]field{}
	for _, f := range fields(t, w.Body.String()) {
		sent[f.path] = f
	}
	if sent[studioRoute] != (field{studioRoute, "lowest_price", "nearest"}) || sent[studioBudget] != (field{studioBudget, "10000000", "9000000"}) {
		t.Errorf("the form sent back: %+v %+v", sent[studioRoute], sent[studioBudget])
	}
	text := strings.Replace(string(before), `route = "lowest_price"`, `route = "nearest"`, 1)
	w = serveOne(h, post("/scenarios/mine", url.Values{"do": {"text"}, "text": {strings.ReplaceAll(text, "\n", "\r\n")}}))
	if w.Code != http.StatusUnprocessableEntity || !refusedOn(w.Body.String(), "app studio", "UNKNOWN_NAME", "studio: no route is named nearest") ||
		!strings.Contains(w.Body.String(), html.EscapeString(`route = "nearest"`)) {
		t.Errorf("a route named nearest, saved as text: %d %s", w.Code, w.Body.String())
	}
	if now, _ := os.ReadFile(file); string(now) != string(before) {
		t.Errorf("a refused text changed the file:\n%s", now)
	}
	// Text the reader reads is written, as sent, its lines ended \n.
	text = strings.Replace(string(before), "seed = 7", "seed = 8", 1)
	if w := serveOne(h, post("/scenarios/mine", url.Values{"do": {"text"}, "text": {strings.ReplaceAll(text, "\n", "\r\n")}})); w.Code != http.StatusSeeOther {
		t.Errorf("a text the reader reads: %d %s", w.Code, w.Body.String())
	}
	if now, _ := os.ReadFile(file); string(now) != text {
		t.Errorf("the text written is\n%q\nnot\n%q", now, text)
	}
}

// A person's file edited by hand shows in the form at the next load, a
// change the reader refuses included.
func TestAHandEditShowsAtTheNextLoad(t *testing.T) {
	dir := simulatorCopy(t)
	a := newApp(dir)
	h := a.handler()
	file := copied(t, h, a, "mine")
	serveOne(h, httptest.NewRequest("GET", "/scenarios/mine", nil))
	raw, _ := os.ReadFile(file)
	edited := strings.Replace(string(raw), "budget_micro_usdc = 10000000", "budget_micro_usdc = 12_345_678", 1)
	os.WriteFile(file, []byte(edited), 0o644)
	page := serveOne(h, httptest.NewRequest("GET", "/scenarios/mine", nil)).Body.String()
	var shown string
	for _, f := range fields(t, page) {
		if f.path == studioBudget {
			shown = f.value
		}
	}
	if shown != "12345678" || !strings.Contains(page, "budget_micro_usdc = 12_345_678") {
		t.Errorf("after a hand edit, studio's budget shows %q, and the file's text shown has it %v", shown,
			strings.Contains(page, "budget_micro_usdc = 12_345_678"))
	}
	os.WriteFile(file, []byte(strings.Replace(edited, `route = "lowest_price"`, `route = "nearest"`, 1)), 0o644)
	w := serveOne(h, httptest.NewRequest("GET", "/scenarios/mine", nil))
	if w.Code != http.StatusOK || !refusedOn(w.Body.String(), "app studio", "UNKNOWN_NAME", "studio: no route is named nearest") {
		t.Errorf("after a hand edit to a route named nearest: %d %s", w.Code, w.Body.String())
	}
}

// A copy may not take a scenario's name that ships, nor one of the
// person's, nor a name that is not a file's; a scenario that ships is not
// changed; a POST from another site changes nothing.
func TestAShippedNameIsRefused(t *testing.T) {
	dir := simulatorCopy(t)
	a := newApp(dir)
	h := a.handler()
	yours := filepath.Join(a.data, "scenarios")
	shipped, _ := filepath.Glob(filepath.Join(dir, "*.toml"))
	for _, f := range shipped {
		name := strings.TrimSuffix(filepath.Base(f), ".toml")
		w := serveOne(h, post("/scenarios/two-apps", url.Values{"do": {"copy"}, "as": {name}}))
		if w.Code != http.StatusConflict || !strings.Contains(w.Body.String(), name+" is the name of a scenario that ships") {
			t.Errorf("a copy as %s: %d %s", name, w.Code, w.Body.String())
		}
	}
	if entries, _ := os.ReadDir(yours); len(entries) != 0 {
		t.Errorf("copies under shipped names wrote %v", entries)
	}
	file := copied(t, h, a, "mine")
	before, _ := os.ReadFile(file)
	if w := serveOne(h, post("/scenarios/whole-cast", url.Values{"do": {"copy"}, "as": {"mine"}})); w.Code != http.StatusConflict {
		t.Errorf("a copy as one of yours: %d", w.Code)
	}
	if now, _ := os.ReadFile(file); string(now) != string(before) {
		t.Error("a copy as one of yours changed it")
	}
	for _, name := range []string{"", "../two-apps", "a/b", ".hidden", "two-apps.toml", strings.Repeat("x", 65)} {
		if w := serveOne(h, post("/scenarios/two-apps", url.Values{"do": {"copy"}, "as": {name}})); w.Code != http.StatusUnprocessableEntity {
			t.Errorf("a copy as %q: %d", name, w.Code)
		}
	}
	original, _ := os.ReadFile(filepath.Join(dir, "two-apps.toml"))
	page := serveOne(h, httptest.NewRequest("GET", "/scenarios/two-apps", nil)).Body.String()
	if strings.Contains(page, `name="do" value="save"`) || strings.Contains(page, `name="do" value="text"`) {
		t.Error("a scenario that ships offers a form that changes it")
	}
	for _, form := range []url.Values{{"do": {"save"}, "path": {`["seed"]`}, "was": {"7"}, "value": {"8"}}, {"do": {"text"}, "text": {"name = \"x\""}}} {
		if w := serveOne(h, post("/scenarios/two-apps", form)); w.Code != http.StatusForbidden {
			t.Errorf("%s on a scenario that ships: %d", form.Get("do"), w.Code)
		}
	}
	r := post("/scenarios/two-apps", url.Values{"do": {"copy"}, "as": {"theirs"}})
	r.Header.Set("Sec-Fetch-Site", "cross-site")
	if w := serveOne(h, r); w.Code != http.StatusForbidden {
		t.Errorf("a copy from another site: %d", w.Code)
	}
	if now, _ := os.ReadFile(filepath.Join(dir, "two-apps.toml")); string(now) != string(original) {
		t.Error("two-apps.toml changed")
	}
	if entries, _ := os.ReadDir(yours); len(entries) != 1 {
		t.Errorf("the person's scenarios are %v, not mine alone", entries)
	}
}
