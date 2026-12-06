package main

// Studies, in the app: each study kept in a folder of studies, listed by
// its question and standing, its page, and Run again. A study is a folder
// holding study.toml (studies/formats/README.md); the app reads no study
// file but the body of its page.html, which it shows as a run's page shows
// its report.html, and computes no figure. It runs STUDIES/study, the
// studies/ folder beside the simulator's, and shows what it prints:
//
//	/studies                  every study, by its question and standing as `study check <folder>` gives them
//	/studies/<name>           `study check`'s standing, facts and candidate mark, then the body of
//	                          page.html, then the notes check prints
//	POST /studies/<name>/run  Run again: `study run <folder>`; the page then says what it printed
//
// The folders of studies, in order: those that ship, STUDIES; the person's,
// DATA/studies, which may be absent; and each --studies folder, in the
// order given. A name found in more than one is opened from the first, and
// the later one is listed with a line saying its name is taken. Nothing a
// request sends names a path: a study is one entry of those folders that
// holds study.toml, or the answer is 404.
//
// One study runs at a time, of any study: its cells run in parallel on
// every core, so two at once only slow each other. A second press while one
// goes is answered 409 and starts nothing. The app keeps the last result of
// each study until it stops, and closing the app sends a study run going
// one SIGTERM, to its process group so that its workers stop with it.

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"html/template"
	"io"
	"net/http"
	"net/url"
	"os"
	"os/exec"
	"path/filepath"
	"slices"
	"strings"
	"sync"
	"syscall"
)

// studyFile is the file that makes a folder a study.
const studyFile = "study.toml"

// notRun is the standing `study check` gives a study with no current
// scorecard: its page.html, if any, is not of its inputs and is not shown.
const notRun = "not run"

// studyRun is a run of `study run <folder>` the app started, while it
// goes. Once it has ended the app keeps only what its page shows of it.
type studyRun struct {
	name    string // the study's page name
	folder  string
	proc    *os.Process
	out     bytes.Buffer // its standard output, read once it has ended
	said    lines        // its standard error, lines for a person
	done    chan struct{}
	stopped bool // it was sent its SIGTERM; under the app's lock
}

// lines is a writer whose text can be read while it is written.
type lines struct {
	mu sync.Mutex
	b  bytes.Buffer
}

func (l *lines) Write(p []byte) (int, error) {
	l.mu.Lock()
	defer l.mu.Unlock()
	return l.b.Write(p)
}

// last is the last n lines written.
func (l *lines) last(n int) []string {
	l.mu.Lock()
	defer l.mu.Unlock()
	all := strings.Split(strings.TrimRight(l.b.String(), "\n"), "\n")
	if len(all) == 1 && all[0] == "" {
		return nil
	}
	return all[max(0, len(all)-n):]
}

// --- what study prints --------------------------------------------------------------

// keyed is one key of an object study prints, with its value.
type keyed struct {
	Key   string
	Value any
}

// object is a JSON object as study prints it, its keys in their order. A
// value is a string, a json.Number as printed, a bool, nil, a []any or an
// object.
type object []keyed

func (o object) get(key string) (any, bool) {
	for _, f := range o {
		if f.Key == key {
			return f.Value, true
		}
	}
	return nil, false
}

// text is the string at key, or "".
func (o object) text(key string) string {
	v, _ := o.get(key)
	s, _ := v.(string)
	return s
}

// without is o less the keys named.
func (o object) without(keys ...string) object {
	out := object{}
	for _, f := range o {
		if !slices.Contains(keys, f.Key) {
			out = append(out, f)
		}
	}
	return out
}

// decodeOrdered reads one JSON value, its objects' keys kept in order and
// its numbers as printed.
func decodeOrdered(raw []byte) (any, error) {
	d := json.NewDecoder(bytes.NewReader(raw))
	d.UseNumber()
	v, err := decodeValue(d)
	if err != nil {
		return nil, err
	}
	if _, err := d.Token(); err != io.EOF {
		return nil, errors.New("more than one JSON value")
	}
	return v, nil
}

func decodeValue(d *json.Decoder) (any, error) {
	t, err := d.Token()
	if err != nil {
		return nil, err
	}
	switch t {
	case json.Delim('{'):
		o := object{}
		for d.More() {
			k, err := d.Token()
			if err != nil {
				return nil, err
			}
			v, err := decodeValue(d)
			if err != nil {
				return nil, err
			}
			o = append(o, keyed{Key: k.(string), Value: v})
		}
		_, err := d.Token()
		return o, err
	case json.Delim('['):
		l := []any{}
		for d.More() {
			v, err := decodeValue(d)
			if err != nil {
				return nil, err
			}
			l = append(l, v)
		}
		_, err := d.Token()
		return l, err
	}
	return t, nil
}

// shown is a value study printed, for a page: an object as its keys and
// values, a list of objects with the same keys as a table, any other list
// in turn, and a value as printed; null is "none".
func shown(v any) template.HTML {
	var b strings.Builder
	writeValue(&b, v)
	return template.HTML(b.String())
}

func writeValue(b *strings.Builder, v any) {
	switch x := v.(type) {
	case nil:
		b.WriteString(`<span class="dim">none</span>`)
	case string:
		b.WriteString(template.HTMLEscapeString(x))
	case json.Number:
		b.WriteString(string(x))
	case bool:
		fmt.Fprint(b, x)
	case object:
		b.WriteString(`<table class="kv">`)
		for _, f := range x {
			fmt.Fprintf(b, `<tr><th>%s</th><td>`, template.HTMLEscapeString(f.Key))
			writeValue(b, f.Value)
			b.WriteString(`</td></tr>`)
		}
		b.WriteString(`</table>`)
	case []any:
		if len(x) == 0 {
			b.WriteString(`<span class="dim">none</span>`)
			return
		}
		if keys, ok := sameKeys(x); ok {
			b.WriteString(`<table class="kv rows"><tr>`)
			for _, k := range keys {
				fmt.Fprintf(b, `<th>%s</th>`, template.HTMLEscapeString(k))
			}
			b.WriteString(`</tr>`)
			for _, row := range x {
				b.WriteString(`<tr>`)
				for _, f := range row.(object) {
					b.WriteString(`<td>`)
					writeValue(b, f.Value)
					b.WriteString(`</td>`)
				}
				b.WriteString(`</tr>`)
			}
			b.WriteString(`</table>`)
			return
		}
		for i, item := range x {
			if i > 0 {
				b.WriteString(", ")
			}
			writeValue(b, item)
		}
	}
}

// sameKeys is the keys of a list whose every item is an object with the
// same keys in the same order.
func sameKeys(xs []any) ([]string, bool) {
	var keys []string
	for i, x := range xs {
		o, ok := x.(object)
		if !ok || len(o) == 0 {
			return nil, false
		}
		var ks []string
		for _, f := range o {
			ks = append(ks, f.Key)
		}
		if i == 0 {
			keys = ks
		} else if strings.Join(ks, "\x00") != strings.Join(keys, "\x00") {
			return nil, false
		}
	}
	return keys, true
}

// --- the folders of studies ----------------------------------------------------------

// studySource is a folder of studies the app lists.
type studySource struct {
	Folder string
	What   string
}

func (a *app) studySources() []studySource {
	out := []studySource{{a.studies, "The studies that ship"}, {filepath.Join(a.data, "studies"), "Yours"}}
	for _, d := range a.others {
		out = append(out, studySource{d, "Given with --studies"})
	}
	return out
}

// isStudy says whether folder holds study.toml. A folder of studies that
// is itself a study is one study to `study check`, which lists none of its
// folders; so the app lists none of them and opens none.
func isStudy(folder string) bool {
	fi, err := os.Stat(filepath.Join(folder, studyFile))
	return err == nil && fi.Mode().IsRegular()
}

// itselfAStudy is what the list says of a folder of studies that is a study.
func itselfAStudy(folder string) string {
	return folder + " holds study.toml itself: it is one study, not a folder of studies, so none of the studies in it is listed or opened. Keep each study in a folder of its own beside the others."
}

// study is the folder of the study a page or a request names: the first
// entry of that name, in the folders' order, that holds study.toml, in a
// folder of studies that does not.
func (a *app) study(name string) (string, bool) {
	for _, src := range a.studySources() {
		if isStudy(src.Folder) {
			continue
		}
		entries, _ := os.ReadDir(src.Folder)
		for _, e := range entries {
			if at := filepath.Join(src.Folder, name); e.Name() == name && isStudy(at) {
				return at, true
			}
		}
	}
	return "", false
}

// studyCommand is `STUDIES/study <args>`.
func (a *app) studyCommand(args ...string) *exec.Cmd {
	return command(filepath.Join(a.studies, "study"), args...)
}

// check is what `study check <folder>` prints: one object for a study, or
// {"studies": [...]} for a folder of studies. A folder that holds no study
// (exit 64, nothing printed) gives nil.
func (a *app) check(folder string) (object, error) {
	var stdout, stderr bytes.Buffer
	cmd := a.studyCommand("check", folder)
	cmd.Stdout, cmd.Stderr = &stdout, &stderr
	err := cmd.Run()
	var exit *exec.ExitError
	switch {
	case err == nil, errors.As(err, &exit) && exit.ExitCode() == 1:
	case exit != nil && exit.ExitCode() == 64 && stdout.Len() == 0:
		return nil, nil
	case exit != nil:
		return nil, fmt.Errorf("study check ended with exit %d: %s", exit.ExitCode(), lastLine(stderr.String()+"\n"+stdout.String()))
	default:
		return nil, fmt.Errorf("study check did not start: %v", err)
	}
	v, err := decodeOrdered(stdout.Bytes())
	o, ok := v.(object)
	if err != nil || !ok {
		return nil, fmt.Errorf("study check printed no JSON object: %s", lastLine(stdout.String()))
	}
	return o, nil
}

// --- the pages and the action ---------------------------------------------------------

type studiesPage struct {
	frame
	Groups []studyGroup
}

// studyGroup is one folder of studies, as listed.
type studyGroup struct {
	studySource
	Rows   []studyRow
	Failed string // why study check gave no list
}

// studyRow is one study as `study check` gives it.
type studyRow struct {
	Name                        string
	Taken                       bool // a study of this name is listed from an earlier folder: it has no page here
	Question, Standing, Refused string
	Facts, Candidate            template.HTML
}

func (a *app) studiesPage(w http.ResponseWriter, r *http.Request) {
	sources := a.studySources()
	groups := make([]studyGroup, len(sources))
	var wg sync.WaitGroup
	for i, src := range sources {
		groups[i].studySource = src
		if _, err := os.Stat(src.Folder); err != nil {
			continue // the person's folder is made only by a study of theirs
		}
		if isStudy(src.Folder) {
			groups[i].Failed = itselfAStudy(src.Folder)
			continue
		}
		wg.Add(1)
		go func() {
			defer wg.Done()
			printed, err := a.check(src.Folder)
			if err != nil {
				groups[i].Failed = err.Error()
				return
			}
			list, _ := printed.get("studies")
			items, _ := list.([]any)
			for _, item := range items {
				o, _ := item.(object)
				facts, _ := o.get("facts")
				candidate, _ := o.get("candidate")
				groups[i].Rows = append(groups[i].Rows, studyRow{Name: o.text("study"), Question: o.text("question"),
					Standing: o.text("standing"), Refused: o.text("refused"), Facts: shown(facts), Candidate: shown(candidate)})
			}
		}()
	}
	wg.Wait()
	seen := map[string]bool{}
	for i := range groups {
		for j := range groups[i].Rows {
			row := &groups[i].Rows[j]
			row.Taken = seen[row.Name]
			seen[row.Name] = true
		}
	}
	writePage(w, http.StatusOK, "studies", studiesPage{frame: a.frame("Studies", "studies", crumb{Label: "Studies"}), Groups: groups})
}

type studyPage struct {
	frame
	Name, Folder                string
	Question, Standing, Refused string
	Checked                     template.HTML // what study check printed, but its notes
	Failed                      string        // why study check printed nothing
	Line                        string        // why Run again started nothing
	Page                        template.HTML // the body of page.html
	NoPage                      string        // why it is not shown
	Notes                       []template.HTML
	NotesSaid                   string // what is said where no note is shown
	Run                         *studyRunPart
}

// studyRunPart is Run again on a study's page: going, or what it printed.
type studyRunPart struct {
	Going   bool
	Lines   []string
	Word    string // same, differs, refused, written, or ended
	Bad     bool
	Said    string
	Printed template.HTML
}

func (a *app) studyPage(w http.ResponseWriter, r *http.Request) {
	name := r.PathValue("name")
	folder, ok := a.study(name)
	if !ok {
		a.missing(w, "studies", fmt.Sprintf("No study is named %q.", name))
		return
	}
	a.writeStudy(w, http.StatusOK, name, folder, "")
}

func (a *app) writeStudy(w http.ResponseWriter, status int, name, folder, line string) {
	p := studyPage{frame: a.frame(name, "studies", crumb{Label: "Studies", Href: "/studies"}, crumb{Label: name}),
		Name: name, Folder: folder, Line: line}
	printed, err := a.check(folder)
	switch {
	case err != nil:
		p.Failed = err.Error()
	case printed == nil:
		p.Failed = "study check found no study in " + folder
	default:
		p.Question, p.Standing, p.Refused = printed.text("question"), printed.text("standing"), printed.text("refused")
		p.Checked = shown(printed.without("notes"))
		notes, said := printed.get("notes")
		list, isList := notes.([]any)
		switch {
		case !said:
			p.NotesSaid = "This version of study check does not report notes."
		case isList && len(list) == 0:
			p.NotesSaid = "No notes."
		case isList:
			for _, n := range list {
				p.Notes = append(p.Notes, shown(n))
			}
		default:
			p.Notes = []template.HTML{shown(notes)}
		}
	}
	switch {
	case p.Standing == "" || p.Standing == notRun:
		p.NoPage = "No current scorecard, so no page: Run again runs every cell and writes scorecard.json and page.html."
	default:
		raw, err := os.ReadFile(filepath.Join(folder, "page.html"))
		cut := false
		if err == nil {
			p.Page, cut = reportBody(raw)
		}
		if !cut {
			p.NoPage = "The study's page.html cannot be read."
		}
	}
	a.mu.Lock()
	p.Run = a.studied[folder]
	if s := a.studying; s != nil && s.folder == folder {
		p.Run = &studyRunPart{Going: true, Lines: s.said.last(consoleLines)}
	}
	a.mu.Unlock()
	if p.Run != nil && p.Run.Going {
		p.Still, p.Reload = false, 2
	}
	writePage(w, status, "study", p)
}

// runResult is what the page shows of a study run that has ended with exit,
// having printed out and said last.
func runResult(exit int, out []byte, last string) *studyRunPart {
	printed, _ := decodeOrdered(out)
	o, _ := printed.(object)
	if o == nil {
		return &studyRunPart{Word: "ended", Bad: true, Said: fmt.Sprintf("study run ended with exit %d and printed no result: %s", exit, last)}
	}
	p := &studyRunPart{Printed: shown(o)}
	same, _ := o.get("same")
	switch {
	case o.text("refused") != "":
		p.Word, p.Bad, p.Said = "refused", true, o.text("refused")
	case same == true:
		p.Word, p.Said = "same", "Every cell run again gave every figure the scorecard holds."
	case same == false:
		p.Word, p.Bad, p.Said = "differs", true, "Run again, these figures differed from the scorecard's, as study run names them."
	default:
		p.Word, p.Said = "written", "There was no current scorecard: every cell ran, and scorecard.json and page.html were written."
	}
	return p
}

// runStudy starts `study run <folder>` for the study a request names, if
// no study run is going, and leads to the study's page.
func (a *app) runStudy(w http.ResponseWriter, r *http.Request) {
	name := r.PathValue("name")
	folder, ok := a.study(name)
	if !ok {
		a.missing(w, "studies", fmt.Sprintf("No study is named %q.", name))
		return
	}
	// Made and started under the lock that closing the app takes: one at
	// a time, and none once closing has begun.
	a.mu.Lock()
	if going := a.studying; going != nil || a.closing {
		a.mu.Unlock()
		why := "the app is closing"
		if going != nil {
			why = "one study runs at a time, and " + going.name + " is running"
		}
		a.writeStudy(w, http.StatusConflict, name, folder, "Run again started nothing: "+why+".")
		return
	}
	s := &studyRun{name: name, folder: folder, done: make(chan struct{})}
	cmd := a.studyCommand("run", folder)
	cmd.Stdout, cmd.Stderr = &s.out, &s.said
	// Its own process group: the explorer's Ctrl-C reaches the explorer,
	// which stops it with one SIGTERM to that group.
	cmd.SysProcAttr = &syscall.SysProcAttr{Setpgid: true}
	if err := cmd.Start(); err != nil {
		a.mu.Unlock()
		a.writeStudy(w, http.StatusInternalServerError, name, folder, "Run again could not start study run: "+err.Error())
		return
	}
	s.proc = cmd.Process
	a.studying = s
	a.mu.Unlock()
	go func() {
		err := cmd.Wait()
		exit := 0
		var e *exec.ExitError
		if errors.As(err, &e) {
			exit = e.ExitCode()
		}
		result := runResult(exit, s.out.Bytes(), strings.Join(s.said.last(1), ""))
		a.mu.Lock()
		a.studying = nil
		a.studied[folder] = result
		close(s.done)
		a.mu.Unlock()
	}()
	http.Redirect(w, r, "/studies/"+url.PathEscape(name), http.StatusSeeOther)
}

// stopStudy sends the study run going one SIGTERM, to its process group,
// and is what to wait on for it to end; nil when none goes. Under the app's
// lock.
func (a *app) stopStudy() chan struct{} {
	s := a.studying
	if s == nil {
		return nil
	}
	if !s.stopped {
		s.stopped = true
		syscall.Kill(-s.proc.Pid, syscall.SIGTERM)
	}
	return s.done
}
