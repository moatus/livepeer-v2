package main

import (
	"html"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"slices"
	"strings"
	"testing"
)

// pageRows is every row of a page's tables, as its cells' text.
func pageRows(page string) [][]string {
	var out [][]string
	for _, row := range regexp.MustCompile(`(?s)<tr[^>]*>(.*?)</tr>`).FindAllStringSubmatch(page, -1) {
		var cells []string
		for _, c := range regexp.MustCompile(`(?s)<t[dh][^>]*>(.*?)</t[dh]>`).FindAllStringSubmatch(row[1], -1) {
			cells = append(cells, strings.TrimSpace(html.UnescapeString(regexp.MustCompile(`<[^>]+>`).ReplaceAllString(c[1], ""))))
		}
		out = append(out, cells)
	}
	return out
}

// The compare page shows simulator/compare's figures for two kept runs,
// every row of its tables as the command prints it: two previews of
// two-apps; two-apps against a copy at a caption price of 500,000, whose
// acts differ (the command's exit 2, a result) and are shown in words; and against a copy whose
// node is named zenith, a node each run lacks shown against 0 and its
// stake share as —; and two copies whose app is named with a bar, a
// backslash and a line break, that name one cell of each table. An id that
// is no kept run is 404.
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
	odd := `name = "stu|d\\i\no"` // stu|d\i, a line break, o: a name the reader accepts
	for name, from := range map[string][]string{
		"two-apps-500000":     {"price_micro_usdc = 250000", "price_micro_usdc = 500000"},
		"two-apps-zenith":     {`name = "atlas"`, `name = "zenith"`},
		"two-apps-odd":        {`name = "studio"`, odd},
		"two-apps-odd-500000": {`name = "studio"`, odd, "price_micro_usdc = 250000", "price_micro_usdc = 500000"},
	} {
		copied := string(text)
		for i := 0; i < len(from); i += 2 {
			if !strings.Contains(copied, from[i]) {
				t.Fatalf("two-apps.toml has no %s", from[i])
			}
			copied = strings.Replace(copied, from[i], from[i+1], 1)
		}
		copied = strings.Replace(copied, `name = "two-apps"`, `name = "`+name+`"`, 1)
		os.WriteFile(filepath.Join(yours, name+".toml"), []byte(copied), 0o644)
	}
	// Two casts that buy on schedule: the market's reconciliation reads each
	// run under its own file.
	market, err := os.ReadFile(filepath.Join(dir, "formats", "market-calendar.toml"))
	if err != nil || !strings.Contains(string(market), `"atlas"`) {
		t.Fatalf("market-calendar.toml names no atlas: %v", err)
	}
	os.WriteFile(filepath.Join(yours, "market-calendar.toml"), market, 0o644)
	os.WriteFile(filepath.Join(yours, "market-calendar-zenith.toml"), []byte(strings.Replace(strings.ReplaceAll(string(market),
		`"atlas"`, `"zenith"`), `name = "market-calendar"`, `name = "market-calendar-zenith"`, 1)), 0o644)
	previewed := func(scenario string) string {
		t.Helper()
		w := serveOne(h, preview(scenario))
		if w.Code != http.StatusSeeOther {
			t.Fatalf("Preview of %s: %d %s", scenario, w.Code, w.Body.String())
		}
		return strings.TrimPrefix(w.Header().Get("Location"), "/runs/")
	}
	one, two, dear, zenith := previewed("two-apps"), previewed("two-apps"), previewed("two-apps-500000"), previewed("two-apps-zenith")
	oddOne, oddDear := previewed("two-apps-odd"), previewed("two-apps-odd-500000")
	buys, buysZenith := previewed("market-calendar"), previewed("market-calendar-zenith")

	compared := func(x, y string, exit int, said []string, rows []string) [][]string {
		t.Helper()
		w := serveOne(h, httptest.NewRequest("GET", "/compare?a="+x+"&b="+y, nil))
		page := w.Body.String()
		if w.Code != http.StatusOK {
			t.Errorf("/compare %s %s: %d %s", x, y, w.Code, html.UnescapeString(regexp.MustCompile(`No comparison:</strong>[^<]*`).FindString(page)))
			return nil
		}
		for _, fault := range pageFaults(page) {
			t.Errorf("/compare %s %s %s", x, y, fault)
		}
		got := pageRows(page)
		cmd := exec.Command(filepath.Join(dir, "compare"), filepath.Join(a.data, "runs", x), filepath.Join(a.data, "runs", y))
		out, _ := cmd.Output()
		if cmd.ProcessState.ExitCode() != exit {
			t.Errorf("compare %s %s exits %d, not %d: %s", x, y, cmd.ProcessState.ExitCode(), exit, out)
		}
		printed := 0
		for _, line := range strings.Split(string(out), "\n") {
			if strings.HasPrefix(line, "| ") {
				printed++
				if !containsRow(got, tableCells(line)) {
					t.Errorf("/compare %s %s does not show compare's row %s", x, y, line)
				}
			}
		}
		if printed == 0 {
			t.Errorf("compare %s %s printed no table", x, y)
		}
		for _, row := range rows {
			if !containsRow(got, tableCells(row)) {
				t.Errorf("/compare %s %s has no row %s", x, y, row)
			}
		}
		for _, s := range said {
			if !strings.Contains(html.UnescapeString(page), s) {
				t.Errorf("/compare %s %s does not say %q", x, y, s)
			}
		}
		return got
	}
	compared(one, two, 0, []string{"scenario: one file", "acts: the same"},
		[]string{"| atlas fees | 3,250,000 | 3,250,000 | 0 |"})
	compared(one, dear, 2, []string{"scenario: the files differ (two-apps and two-apps-500000)", "acts: they differ",
		"The act lines that differ, the first 10 at most (A, B):", `<td class="wrap">caption on atlas, 500,000 micro-USDC booked</td>`},
		[]string{"| atlas fees | 3,250,000 | 6,500,000 | -3,250,000 |",
			"| 1 | 1 | studio | job | caption on atlas, 250,000 micro-USDC booked | caption on atlas, 500,000 micro-USDC booked |"})
	compared(one, zenith, 2, []string{"scenario: the files differ (two-apps and two-apps-zenith)"},
		[]string{"| atlas fees | 3,250,000 | 0 |", "| zenith fees | 0 | 3,250,000 |",
			"| atlas | 1,000,000 | 1,000,000 | 1,000,000 | — | — | — |", "| zenith | — | — | — | 1,000,000 | 1,000,000 | 1,000,000 |"})
	got := compared(oddOne, oddDear, 2, nil, nil)
	for _, want := range [][]string{
		{"1", "1", "stu|d\\i\no", "job", "caption on atlas, 250,000 micro-USDC booked", "caption on atlas, 500,000 micro-USDC booked"},
		{"stu|d\\i\no booked", "1,500,000", "3,000,000", "-1,500,000"},
	} {
		if !containsRow(got, want) {
			t.Errorf("/compare of the odd name has no row %q", want)
		}
	}
	for _, pair := range [][2]string{{buys, buysZenith}, {buysZenith, buys}} {
		compared(pair[0], pair[1], 2, []string{"The spend reconciled, micro-USDC (A − B):", "no reconciliation error."},
			[]string{"| zenith fees |", "| atlas fees |"})
	}

	for _, query := range []string{"a=" + one + "&b=nope", "a=nope&b=" + one, "a=" + one, "b=" + one, "a=..%2F..%2Fsimulator&b=" + one, ""} {
		if w := serveOne(h, httptest.NewRequest("GET", "/compare?"+query, nil)); w.Code != http.StatusNotFound {
			t.Errorf("/compare?%s: %d", query, w.Code)
		}
	}
}

// When simulator/compare ends otherwise than 0 or 2, the page says so with
// the command's own last line: a refusal's sentence on stdout (exit 1), or
// the last line of what it wrote on stderr.
func TestCompareSaysWhyTheCommandFailed(t *testing.T) {
	dir := filepath.Join(t.TempDir(), "simulator")
	a := newApp(dir)
	for _, id := range []string{"one", "two"} {
		os.MkdirAll(filepath.Join(a.data, "runs", id), 0o755)
	}
	h := a.handler()
	for _, c := range []struct {
		script, says string
		code         int
	}{
		{"echo 'refused a record: one/run.json: no outcome'; exit 1", "simulator/compare ended with exit 1: refused a record: one/run.json: no outcome", http.StatusUnprocessableEntity},
		{"printf 'Traceback (most recent call last):\\n  File compare\\nKeyError: zenith\\n' >&2; exit 1", "simulator/compare ended with exit 1: KeyError: zenith", http.StatusUnprocessableEntity},
		{"echo 'A: half a table'; echo 'Killed' >&2; exit 137", "simulator/compare ended with exit 137: Killed", http.StatusInternalServerError},
		{"exit 3", "simulator/compare ended with exit 3: it printed nothing", http.StatusInternalServerError},
	} {
		was := command
		command = func(name string, args ...string) *exec.Cmd { return exec.Command("sh", "-c", c.script) }
		w := serveOne(h, httptest.NewRequest("GET", "/compare?a=one&b=two", nil))
		command = was
		if page := html.UnescapeString(w.Body.String()); w.Code != c.code || !strings.Contains(page, "<strong>No comparison:</strong> "+c.says) {
			t.Errorf("%s: %d, the page does not say %q", c.script, w.Code, c.says)
		}
	}
}

// containsRow says whether rows holds one whose first cells are want.
func containsRow(rows [][]string, want []string) bool {
	for _, got := range rows {
		if len(got) >= len(want) && slices.Equal(got[:len(want)], want) {
			return true
		}
	}
	return false
}

// Runs offers two boxes on each run, A and B, and a button that sends them
// in the compare page's form: a plain GET, with no script.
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
	if !regexp.MustCompile(`<form id="compare" class="actions" method="get" action="/compare"><button type="submit">Compare A with B</button>.*?</form>`).MatchString(page) {
		t.Error("/runs has no compare form with its submit button")
	}
	for _, want := range []string{`<th>A</th><th>B</th>`,
		`<input type="radio" name="a" value="` + id + `" form="compare"`, `<input type="radio" name="b" value="` + id + `" form="compare"`} {
		if !strings.Contains(page, want) {
			t.Errorf("/runs has no %s", want)
		}
	}
	for _, fault := range pageFaults(page) {
		t.Errorf("/runs %s", fault)
	}
}
