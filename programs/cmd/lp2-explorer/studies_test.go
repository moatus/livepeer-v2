package main

import (
	"encoding/json"
	"html/template"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"strings"
	"sync/atomic"
	"testing"
	"time"
)

// studyRuns counts the study runs the app starts, while a test lasts.
func studyRuns(t *testing.T) *atomic.Int64 {
	var n atomic.Int64
	was := command
	command = func(name string, args ...string) *exec.Cmd {
		if filepath.Base(name) == "study" && len(args) > 0 && args[0] == "run" {
			n.Add(1)
		}
		return was(name, args...)
	}
	t.Cleanup(func() { command = was })
	return &n
}

// runStudyForm is Run again on a study's page.
func runStudyForm(name string) *http.Request {
	r := httptest.NewRequest("POST", "/studies/"+name+"/run", nil)
	r.Header.Set("Content-Type", "application/x-www-form-urlencoded")
	return r
}

func fetch(h http.Handler, path string) *httptest.ResponseRecorder {
	return serveOne(h, httptest.NewRequest("GET", path, nil))
}

// pageBody is what lies between <body> and </body> in a study's
// page.html, read here with no help from the app's cutter: page.html
// carries no script, so the whole body is the study's page.
func pageBody(t *testing.T, folder string) string {
	t.Helper()
	raw, err := os.ReadFile(filepath.Join(folder, "page.html"))
	if err != nil {
		t.Fatal(err)
	}
	page := string(raw)
	open, end := strings.Index(page, "<body>"), strings.Index(page, "</body>")
	if open < 0 || end < open || !strings.Contains(page[:open], "<style>") || strings.Contains(page, "<script") {
		t.Fatalf("page.html of %s is not a head with a style block and a body with no script", folder)
	}
	return page[open+len("<body>") : end]
}

// The shipped study, read by the real studies/study: /studies lists it by
// its question with the standing study check prints; its page shows that
// standing, then the body of its page.html, unchanged, in one element,
// with the scorecard's figures; Run again runs study run and the page then
// says same. Every page passes the page test.
func TestTheShippedStudyInTheApp(t *testing.T) {
	dir := simulatorCopy(t)
	runs := studyRuns(t)
	a := newApp(dir)
	h := a.handler()
	shipped := filepath.Join(filepath.Dir(dir), "studies", "node-cut")
	out, err := exec.Command(filepath.Join(filepath.Dir(dir), "studies", "study"), "check", shipped).Output()
	if err != nil {
		t.Fatalf("study check: %v %s", err, out)
	}
	var printed struct{ Question, Standing string }
	if err := json.Unmarshal(out, &printed); err != nil || printed.Question == "" || printed.Standing != "draft" {
		t.Fatalf("study check printed %s", out)
	}
	w := fetch(h, "/studies")
	list := w.Body.String()
	if w.Code != http.StatusOK || !strings.Contains(list, `<a href="/studies/node-cut">node-cut</a></td><td class="wrap">`+
		template.HTMLEscapeString(printed.Question)+`</td><td class="wrap"><span class="badge">`+printed.Standing+`</span>`) {
		t.Errorf("/studies does not list node-cut by its question and standing: %d %s", w.Code, list)
	}
	w = fetch(h, "/studies/node-cut")
	page := w.Body.String()
	body := pageBody(t, shipped)
	if w.Code != http.StatusOK || !strings.Contains(page, `<div class="study-page">`+body+`</div>`) ||
		strings.Count(page, `class="study-page"`) != 1 {
		t.Errorf("the study's page does not hold page.html's body, unchanged, in one element: %d", w.Code)
	}
	if i := strings.Index(page, `<span class="badge">draft</span>`); i < 0 || i > strings.Index(page, `class="study-page"`) {
		t.Error("the study's page does not show its standing before its page")
	}
	for _, figure := range []string{"no_stake.jobs", "no_stake.kept_micro_usdc", "minted_wei", "burned_wei", "buy.usdc_micro_usdc", "kinds.operators.usdc_micro_usdc"} {
		if !strings.Contains(page, `<td class="t">`+figure+`</td>`) {
			t.Errorf("the study's page does not show %s", figure)
		}
	}
	w = serveOne(h, runStudyForm("node-cut"))
	if w.Code != http.StatusSeeOther || w.Header().Get("Location") != "/studies/node-cut" || runs.Load() != 1 {
		t.Fatalf("Run again: %d to %q, %d study run(s)", w.Code, w.Header().Get("Location"), runs.Load())
	}
	waitFor(t, "the study run ends", func() bool {
		return !strings.Contains(fetch(h, "/studies/node-cut").Body.String(), `<span class="badge sim">running</span>`)
	})
	page = fetch(h, "/studies/node-cut").Body.String()
	if !strings.Contains(page, `<span class="badge ok">same</span>`) || !strings.Contains(page, "<tr><th>same</th><td>true</td></tr>") {
		t.Errorf("after Run again the page does not say same: %s", page)
	}
	for _, path := range []string{"/studies", "/studies/node-cut"} {
		w := fetch(h, path)
		if w.Header().Get("Content-Security-Policy") != policy {
			t.Errorf("%s: policy %q", path, w.Header().Get("Content-Security-Policy"))
		}
		for _, fault := range pageFaults(w.Body.String()) {
			t.Errorf("%s %s", path, fault)
		}
	}
}

// scriptedStudy is a study command that prints what each study folder
// holds: check.json for check, run.json and run.exit for run, which waits
// while the folder holds a file "hold". It stands in for studies/study.
const scriptedStudy = `#!/usr/bin/env python3
import json, pathlib, sys, time
command, folder = sys.argv[1], pathlib.Path(sys.argv[2])
if command == "check":
    if (folder / "study.toml").is_file():
        print((folder / "check.json").read_text())
        sys.exit(0)
    studies = sorted(p for p in folder.iterdir() if (p / "study.toml").is_file()) if folder.is_dir() else []
    if not studies:
        sys.exit(64)
    print(json.dumps({"studies": [{"study": p.name, **json.loads((p / "check.json").read_text())} for p in studies]}))
    sys.exit(0)
print("running " + folder.name, file=sys.stderr, flush=True)
while (folder / "hold").exists():
    time.sleep(0.02)
print((folder / "run.json").read_text())
sys.exit(int((folder / "run.exit").read_text()) if (folder / "run.exit").exists() else 0)
`

// scripted is an app whose studies/study is scriptedStudy, with a folder
// of studies given as --studies besides those that ship.
type scripted struct {
	a              *app
	h              http.Handler
	shipped, given string
}

func newScripted(t *testing.T) scripted {
	t.Helper()
	root := t.TempDir()
	for _, d := range []string{"simulator", "studies", "given"} {
		os.MkdirAll(filepath.Join(root, d), 0o755)
	}
	os.WriteFile(filepath.Join(root, "studies", "study"), []byte(scriptedStudy), 0o755)
	a := newApp(filepath.Join(root, "simulator"))
	a.others = []string{filepath.Join(root, "given")}
	return scripted{a: a, h: a.handler(), shipped: filepath.Join(root, "studies"), given: filepath.Join(root, "given")}
}

const checked = `{"question": "Q %s?", "standing": "draft", "facts": {"cells": 4, "digest": "d1"}, "candidate": null, "refused": null%s}`

// study makes a study in folder in, whose check prints check.
func (s scripted) study(t *testing.T, in, name, check string) string {
	t.Helper()
	at := filepath.Join(in, name)
	os.MkdirAll(at, 0o755)
	os.WriteFile(filepath.Join(at, "study.toml"), nil, 0o644)
	os.WriteFile(filepath.Join(at, "check.json"), []byte(check), 0o644)
	os.WriteFile(filepath.Join(at, "page.html"), []byte("<!doctype html><html><head><style>td{}</style></head><body><h1>Q</h1><table><tr><td class=\"t\">no_stake.jobs</td><td>51</td></tr></table></body></html>"), 0o644)
	return at
}

func (s scripted) said(t *testing.T, at, printed string, exit int) {
	os.WriteFile(filepath.Join(at, "run.json"), []byte(printed), 0o644)
	os.WriteFile(filepath.Join(at, "run.exit"), []byte(string(rune('0'+exit))), 0o644)
}

// A study's page shows each note study check prints, each key with its
// value; with no notes key it says this version reports none, and "No
// notes" only of an empty list. A study check refuses is listed with its
// refusal and its page shows it. A name found twice opens the first, and
// the later is listed as taken, with no link. Every page passes the page test.
func TestAStudysPageShowsWhatCheckPrints(t *testing.T) {
	s := newScripted(t)
	s.study(t, s.shipped, "absent", strings.Replace(checked, "%s", "", 2))
	s.study(t, s.shipped, "empty", strings.Replace(strings.Replace(checked, "%s", "", 1), "%s", `, "notes": []`, 1))
	s.study(t, s.shipped, "noted", strings.Replace(strings.Replace(checked, "%s", "noted", 1), "%s",
		`, "notes": [{"note": "1-finding-sol.toml", "kind": "finding", "by": "Sol", "text": "It holds."}, {"note": "2-review-terra.toml", "kind": "review", "verdict": "holds-if"}]`, 1))
	s.study(t, s.shipped, "wrong", `{"question": null, "standing": null, "facts": null, "candidate": null, "refused": "STUDY_UNREADABLE: study.toml: seed 41 is given twice"}`)
	s.study(t, s.given, "noted", strings.Replace(strings.Replace(checked, "%s", "given twice", 1), "%s", "", 1))
	s.study(t, s.given, "fee-split", strings.Replace(strings.Replace(checked, "%s", "fee", 1), "%s", "", 1))

	list := fetch(s.h, "/studies").Body.String()
	for _, want := range []string{`<a href="/studies/fee-split">fee-split</a>`, `<td class="wrap">Q fee?</td>`,
		`<span class="badge bad">refused</span> STUDY_UNREADABLE: study.toml: seed 41 is given twice`,
		`<tr class="top"><td>noted<p class="small dim">Its name is taken`, `<h2>Yours</h2>`} {
		if !strings.Contains(list, want) {
			t.Errorf("/studies does not show %s", want)
		}
	}
	if strings.Count(list, `<a href="/studies/noted">`) != 1 {
		t.Error("a name found twice is linked twice")
	}
	for path, want := range map[string]string{
		"/studies/absent": "This version of study check does not report notes.",
		"/studies/empty":  `<p class="empty">No notes.</p>`,
		"/studies/noted": `<div class="card pad note"><table class="kv"><tr><th>note</th><td>1-finding-sol.toml</td></tr><tr><th>kind</th><td>finding</td></tr>` +
			`<tr><th>by</th><td>Sol</td></tr><tr><th>text</th><td>It holds.</td></tr></table></div>`,
		"/studies/wrong": `<span class="badge bad">refused</span>`,
	} {
		w := fetch(s.h, path)
		page := w.Body.String()
		if w.Code != http.StatusOK || !strings.Contains(page, want) {
			t.Errorf("%s: %d, does not show %s", path, w.Code, want)
		}
		if path != "/studies/wrong" && !strings.Contains(page, `<div class="study-page"><h1>Q</h1>`) {
			t.Errorf("%s does not show its page", path)
		}
		if path == "/studies/noted" && (strings.Contains(page, "given twice") || !strings.Contains(page, "<th>verdict</th><td>holds-if</td>") ||
			strings.Contains(page, "No notes")) {
			t.Errorf("%s: not the first folder's study, or not each note", path)
		}
		if path == "/studies/wrong" && (strings.Contains(page, "study-page") || !strings.Contains(page, "seed 41 is given twice")) {
			t.Errorf("%s: a refused study's page", path)
		}
	}
	for _, path := range []string{"/studies", "/studies/absent", "/studies/noted", "/studies/wrong", "/studies/nothing"} {
		for _, fault := range pageFaults(fetch(s.h, path).Body.String()) {
			t.Errorf("%s %s", path, fault)
		}
	}
}

// One study runs at a time: while one goes, Run again of it or of any
// other answers 409 and starts nothing, and its page shows it running and
// loads again. Its page then says what study run printed: same, each figure
// that differed, or the refusal. Closing the app sends a study run going
// its SIGTERM and waits for it.
func TestOneStudyRunsAtATime(t *testing.T) {
	s := newScripted(t)
	runs := studyRuns(t)
	one := s.study(t, s.shipped, "one", strings.Replace(checked, "%s", "", 2))
	two := s.study(t, s.given, "two", strings.Replace(checked, "%s", "", 2))
	s.said(t, one, `{"study": "one", "digest": "d1", "cells": 4, "same": true, "differs": [], "standing": "draft", "refused": null}`, 0)
	s.said(t, two, `{"study": "two", "digest": "d1", "cells": 4, "same": false, "differs": [{"cell": "two-apps/baseline/7", "figure": "no_stake.jobs", "scorecard": "52", "rerun": "51"}], "standing": "draft", "refused": null}`, 1)
	os.WriteFile(filepath.Join(one, "hold"), nil, 0o644)
	if w := serveOne(s.h, runStudyForm("one")); w.Code != http.StatusSeeOther || runs.Load() != 1 {
		t.Fatalf("Run again: %d, %d study run(s)", w.Code, runs.Load())
	}
	waitFor(t, "the study run says it is running", func() bool {
		return strings.Contains(fetch(s.h, "/studies/one").Body.String(), "running one")
	})
	page := fetch(s.h, "/studies/one").Body.String()
	if !strings.Contains(page, `<span class="badge sim">running</span>`) || !strings.Contains(page, `<meta http-equiv="refresh" content="2">`) {
		t.Errorf("a study run going: %s", page)
	}
	for _, name := range []string{"one", "two"} {
		w := serveOne(s.h, runStudyForm(name))
		if w.Code != http.StatusConflict || !strings.Contains(w.Body.String(), "one study runs at a time, and one is running") {
			t.Errorf("a second Run again, of %s: %d", name, w.Code)
		}
		for _, fault := range pageFaults(w.Body.String()) {
			t.Errorf("the 409 page %s", fault)
		}
	}
	if runs.Load() != 1 {
		t.Errorf("a second press started a study run: %d", runs.Load())
	}
	os.Remove(filepath.Join(one, "hold"))
	waitFor(t, "the study run ends", func() bool {
		return strings.Contains(fetch(s.h, "/studies/one").Body.String(), `<span class="badge ok">same</span>`)
	})
	if w := serveOne(s.h, runStudyForm("two")); w.Code != http.StatusSeeOther {
		t.Fatalf("Run again once the first ended: %d", w.Code)
	}
	waitFor(t, "the second study run ends", func() bool {
		return strings.Contains(fetch(s.h, "/studies/two").Body.String(), `<span class="badge bad">differs</span>`)
	})
	page = fetch(s.h, "/studies/two").Body.String()
	if !strings.Contains(page, `<tr><th>cell</th><th>figure</th><th>scorecard</th><th>rerun</th></tr><tr><td>two-apps/baseline/7</td><td>no_stake.jobs</td><td>52</td><td>51</td></tr>`) {
		t.Errorf("the page does not name what differed: %s", page)
	}
	if !strings.Contains(fetch(s.h, "/studies/one").Body.String(), `<span class="badge ok">same</span>`) {
		t.Error("the first study's result was not kept")
	}
	s.said(t, two, `{"study": "two", "digest": null, "cells": null, "same": null, "differs": null, "standing": null, "refused": "SETTING_REFUSED: two-apps/node-65/7: NOT_SET: x"}`, 1)
	serveOne(s.h, runStudyForm("two"))
	waitFor(t, "the refused study run ends", func() bool {
		return strings.Contains(fetch(s.h, "/studies/two").Body.String(), `<span class="badge bad">refused</span> SETTING_REFUSED: two-apps/node-65/7: NOT_SET: x`)
	})
	// Closing the app stops a study run going with its SIGTERM.
	os.WriteFile(filepath.Join(one, "hold"), nil, 0o644)
	serveOne(s.h, runStudyForm("one"))
	waitFor(t, "the held study run starts", func() bool {
		return strings.Contains(fetch(s.h, "/studies/one").Body.String(), "running one")
	})
	closed := make(chan struct{})
	go func() { s.a.close(); close(closed) }()
	select {
	case <-closed:
	case <-time.After(10 * time.Second):
		t.Fatal("closing the app did not end the study run going")
	}
	if page := fetch(s.h, "/studies/one").Body.String(); !strings.Contains(page, `<span class="badge bad">ended</span> study run ended with exit -1`) {
		t.Errorf("a study run stopped by close: %s", regexp.MustCompile(`(?s)<h2>Run again</h2>.{0,300}`).FindString(page))
	}
	if w := serveOne(s.h, runStudyForm("one")); w.Code != http.StatusConflict || runs.Load() != 4 {
		t.Errorf("Run again while the app closes: %d, %d study run(s)", w.Code, runs.Load())
	}
}

// What a request names is a study among the folders' entries that holds
// study.toml, or nothing: no path, no other folder, and no study run starts.
func TestAStudyRequestNamesNoPath(t *testing.T) {
	s := newScripted(t)
	runs := studyRuns(t)
	s.study(t, s.given, "one", strings.Replace(checked, "%s", "", 2))
	os.MkdirAll(filepath.Join(s.given, "bare"), 0o755)
	for _, name := range []string{"%2E%2E", "..%2Fgiven%2Fone", "study", "bare", "nothing", "%2Fetc"} {
		if w := fetch(s.h, "/studies/"+name); w.Code != http.StatusNotFound {
			t.Errorf("GET /studies/%s: %d", name, w.Code)
		}
		if w := serveOne(s.h, runStudyForm(name)); w.Code != http.StatusNotFound {
			t.Errorf("POST /studies/%s/run: %d", name, w.Code)
		}
	}
	if runs.Load() != 0 {
		t.Errorf("%d study run(s) started", runs.Load())
	}
}

// A folder of studies that holds study.toml itself is one study to study
// check, not a folder of studies: the list says so and lists none of its
// folders, and none of them opens, so the list and what opens agree. A
// --studies folder that is a study is refused at start.
func TestAFolderThatIsAStudyListsAndOpensNone(t *testing.T) {
	s := newScripted(t)
	runs := studyRuns(t)
	yours := filepath.Join(s.a.data, "studies")
	s.study(t, filepath.Dir(yours), "studies", strings.Replace(checked, "%s", "", 2))
	s.study(t, yours, "nested", strings.Replace(strings.Replace(checked, "%s", "nested", 1), "%s", "", 1))
	s.study(t, s.given, "other", strings.Replace(strings.Replace(checked, "%s", "other", 1), "%s", "", 1))
	list := fetch(s.h, "/studies").Body.String()
	if strings.Contains(list, "nested") || !strings.Contains(list, yours+" holds study.toml itself") ||
		!strings.Contains(list, `<a href="/studies/other">other</a>`) {
		t.Errorf("/studies with a folder that is a study: %s", regexp.MustCompile(`(?s)<main.*</main>`).FindString(list))
	}
	if w := fetch(s.h, "/studies/nested"); w.Code != http.StatusNotFound {
		t.Errorf("a study in a folder that is a study opens: %d", w.Code)
	}
	if w := serveOne(s.h, runStudyForm("nested")); w.Code != http.StatusNotFound || runs.Load() != 0 {
		t.Errorf("Run again of a study in a folder that is a study: %d, %d study run(s)", w.Code, runs.Load())
	}
	for _, fault := range pageFaults(list) {
		t.Errorf("/studies %s", fault)
	}
}
