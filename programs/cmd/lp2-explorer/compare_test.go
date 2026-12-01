package main

import (
	"html"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"strings"
	"testing"
)

// pageRows is every row of a page's tables, each as compare prints a row:
// "| cell | cell |".
func pageRows(page string) []string {
	var out []string
	for _, row := range regexp.MustCompile(`(?s)<tr[^>]*>(.*?)</tr>`).FindAllStringSubmatch(page, -1) {
		var cells []string
		for _, c := range regexp.MustCompile(`(?s)<t[dh][^>]*>(.*?)</t[dh]>`).FindAllStringSubmatch(row[1], -1) {
			cells = append(cells, html.UnescapeString(regexp.MustCompile(`<[^>]+>`).ReplaceAllString(c[1], "")))
		}
		out = append(out, "| "+strings.Join(cells, " | ")+" |")
	}
	return out
}

// The compare page shows simulator/compare's figures for two kept runs,
// every row of its tables as the command prints it: two previews of
// two-apps; two-apps against a copy at a caption price of 500,000, whose
// acts differ (the command's exit 2, a result); and against a copy whose
// node is named zenith, a node each run lacks shown against 0 and its
// stake share as —. An id that is no kept run is 404.
func TestCompareShowsTheCommandsFigures(t *testing.T) {
	dir := simulatorCopy(t)
	a := newApp(dir)
	h := a.handler()
	text, err := os.ReadFile(filepath.Join(dir, "two-apps.toml"))
	if err != nil {
		t.Fatal(err)
	}
	yours := filepath.Join(a.data, "scenarios")
	os.MkdirAll(yours, 0o755)
	for name, from := range map[string][2]string{
		"two-apps-500000": {"price_micro_usdc = 250000", "price_micro_usdc = 500000"},
		"two-apps-zenith": {`name = "atlas"`, `name = "zenith"`},
	} {
		copied := strings.Replace(string(text), from[0], from[1], 1)
		copied = strings.Replace(copied, `name = "two-apps"`, `name = "`+name+`"`, 1)
		if copied == string(text) {
			t.Fatalf("two-apps.toml has no %s", from[0])
		}
		os.WriteFile(filepath.Join(yours, name+".toml"), []byte(copied), 0o644)
	}
	previewed := func(scenario string) string {
		t.Helper()
		w := serveOne(h, preview(scenario))
		if w.Code != http.StatusSeeOther {
			t.Fatalf("Preview of %s: %d %s", scenario, w.Code, w.Body.String())
		}
		return strings.TrimPrefix(w.Header().Get("Location"), "/runs/")
	}
	one, two, dear, zenith := previewed("two-apps"), previewed("two-apps"), previewed("two-apps-500000"), previewed("two-apps-zenith")

	compared := func(x, y string, said []string, rows []string) {
		t.Helper()
		w := serveOne(h, httptest.NewRequest("GET", "/compare?a="+x+"&b="+y, nil))
		page := w.Body.String()
		if w.Code != http.StatusOK {
			t.Fatalf("/compare %s %s: %d %s", x, y, w.Code, page)
		}
		for _, fault := range pageFaults(page) {
			t.Errorf("/compare %s %s %s", x, y, fault)
		}
		got := pageRows(page)
		out, _ := exec.Command(filepath.Join(dir, "compare"), filepath.Join(a.data, "runs", x), filepath.Join(a.data, "runs", y)).Output()
		for _, line := range strings.Split(string(out), "\n") {
			if strings.HasPrefix(line, "| ") && !containsRow(got, line) {
				t.Errorf("/compare %s %s does not show compare's row %s", x, y, line)
			}
		}
		for _, row := range rows {
			if !containsRow(got, row) {
				t.Errorf("/compare %s %s has no row %s", x, y, row)
			}
		}
		for _, s := range said {
			if !strings.Contains(html.UnescapeString(page), s) {
				t.Errorf("/compare %s %s does not say %q", x, y, s)
			}
		}
	}
	compared(one, two, []string{"scenario: one file", "acts: the same"},
		[]string{"| atlas fees | 3,250,000 | 3,250,000 | 0 |"})
	compared(one, dear, []string{"scenario: the files differ (two-apps and two-apps-500000)", "acts: they differ"},
		[]string{"| atlas fees | 3,250,000 | 6,500,000 | -3,250,000 |"})
	compared(one, zenith, []string{"scenario: the files differ (two-apps and two-apps-zenith)"},
		[]string{"| atlas fees | 3,250,000 | 0 |", "| zenith fees | 0 | 3,250,000 |",
			"| atlas | 1,000,000 | 1,000,000 | 1,000,000 | — | — | — |", "| zenith | — | — | — | 1,000,000 | 1,000,000 | 1,000,000 |"})

	for _, query := range []string{"a=" + one + "&b=nope", "a=nope&b=" + one, "a=" + one, "b=" + one, "a=..%2F..%2Fsimulator&b=" + one, ""} {
		if w := serveOne(h, httptest.NewRequest("GET", "/compare?"+query, nil)); w.Code != http.StatusNotFound {
			t.Errorf("/compare?%s: %d", query, w.Code)
		}
	}
}

// containsRow says whether rows holds one that starts as row does.
func containsRow(rows []string, row string) bool {
	for _, r := range rows {
		if strings.HasPrefix(r, strings.TrimSuffix(row, " |")+" |") {
			return true
		}
	}
	return false
}

// Runs offers two boxes on each run, A and B, which send the compare
// page's form: a plain GET, with no script.
func TestRunsPicksTwoToCompare(t *testing.T) {
	dir := simulatorCopy(t)
	a := newApp(dir)
	h := a.handler()
	if page := serveOne(h, httptest.NewRequest("GET", "/runs", nil)).Body.String(); !strings.Contains(page, `<td colspan="7" class="empty">No run yet</td>`) {
		t.Error("an empty Runs has no row across its seven columns")
	}
	out, err := exec.Command(filepath.Join(dir, "run"), filepath.Join(dir, "two-apps.toml"), "--fast").CombinedOutput()
	if err != nil {
		t.Fatalf("run --fast: %v %s", err, out)
	}
	id := a.runIDs()[0]
	page := serveOne(h, httptest.NewRequest("GET", "/runs", nil)).Body.String()
	for _, want := range []string{`<form id="compare" class="actions" method="get" action="/compare">`, `<th>A</th><th>B</th>`,
		`<input type="radio" name="a" value="` + id + `" form="compare"`, `<input type="radio" name="b" value="` + id + `" form="compare"`} {
		if !strings.Contains(page, want) {
			t.Errorf("/runs has no %s", want)
		}
	}
	for _, fault := range pageFaults(page) {
		t.Errorf("/runs %s", fault)
	}
}
