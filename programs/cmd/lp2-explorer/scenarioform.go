package main

// The scenario form, on a scenario's page in the app: copy a scenario
// under a new name, and change a person's scenario in a form, a value at a
// time, or as its whole text.
//
//	POST /scenarios/<name>  do=copy  as=<new name>   a copy, DATA/scenarios/<new name>.toml
//	POST /scenarios/<name>  do=save  path, was, value  each value of the form, as describe gave it and as sent
//	POST /scenarios/<name>  do=text  text=<the file's whole text>
//
// The app reads no scenario key: the form's fields are simulator/describe's
// `form`, and simulator/edit makes and writes the file, changing only the
// values the person changed, and writes it only when the scenario reader
// reads it. Otherwise the file is as it was, and the page shows the form
// as sent with the reader's refusal on the entry it names. A scenario that
// ships is never written; a copy may not take its name.

import (
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"strings"
	"unicode/utf8"
)

// formEntry is one participant or table of a scenario file, as describe's
// `form` gives it.
type formEntry struct {
	Title   string      `json:"title"`
	Refused *refusal    `json:"refused"`
	Fields  []formField `json:"fields"`
}

// formField is one value of a scenario file: its place in the file, its
// keys as the file writes them (label), what it is in words with its unit,
// and its text as written. Was, when set, is the file's text for a field
// shown as the person sent it.
type formField struct {
	Path  json.RawMessage `json:"path"`
	Label string          `json:"label"`
	Words string          `json:"words"`
	Text  string          `json:"text"`
	Was   *string         `json:"-"`
}

// Place is the field's place in the file, as the form sends it back.
func (f formField) Place() string { return string(f.Path) }

// edited is what a scenario's page shows of a change it did not write.
type edited struct {
	Note string      // why nothing was written
	As   string      // the copy's name, as sent
	Form []formEntry // the form as sent, with the reader's refusal on its entry
	Text *string     // the file's text, as sent
}

// Text is the scenario file's text, as it is now.
func (s scenarioFile) Text() string {
	raw, _ := os.ReadFile(s.path)
	return string(raw)
}

// Where is the scenario file's path on this machine.
func (s scenarioFile) Where() string { return s.path }

// fileName says whether a copy may take name: one plain file's name, less
// .toml. What else a name may be is the scenario reader's to say.
func fileName(name string) bool {
	return name != "" && !strings.HasPrefix(name, ".") && !strings.ContainsAny(name, "/\x00") && utf8.ValidString(name)
}

// mostSent is the most a request to change a scenario may send.
const mostSent = 1 << 20

func (a *app) changeScenario(w http.ResponseWriter, r *http.Request) {
	r.Body = http.MaxBytesReader(w, r.Body, mostSent)
	if err := r.ParseForm(); err != nil {
		http.Error(w, "the form could not be read: "+err.Error(), http.StatusBadRequest)
		return
	}
	s, ok := a.scenario(r.PathValue("name"))
	if !ok {
		a.missing(w, "simulations", fmt.Sprintf("No scenario is named %q.", r.PathValue("name")))
		return
	}
	switch do := r.PostFormValue("do"); do {
	case "copy":
		a.copyScenario(w, r, s)
	case "save", "text":
		if !s.Yours {
			a.writeEdited(w, http.StatusForbidden, s, edited{Note: "A scenario that ships is not changed here: copy it, and change the copy."})
			return
		}
		if do == "save" {
			a.saveForm(w, r, s)
		} else {
			text := strings.ReplaceAll(r.PostFormValue("text"), "\r\n", "\n") // a browser sends a text area's lines ended \r\n
			a.saveText(w, r, s, text)
		}
	default:
		http.Error(w, fmt.Sprintf("do %q: a scenario is copied (copy) or changed (save, text)", do), http.StatusBadRequest)
	}
}

// copyScenario copies s as a person's scenario under the name sent, which
// no scenario has, and leads to the copy's page.
func (a *app) copyScenario(w http.ResponseWriter, r *http.Request, s scenarioFile) {
	as := strings.TrimSpace(r.PostFormValue("as"))
	e := edited{As: as}
	if !fileName(as) {
		e.Note = fmt.Sprintf("%q cannot name a scenario's file: a name is not empty, does not start with a dot and holds no /.", as)
		a.writeEdited(w, http.StatusUnprocessableEntity, s, e)
		return
	}
	if taken, ok := a.scenario(as); ok || fileExists(filepath.Join(a.dir, as+".toml")) {
		e.Note = fmt.Sprintf("%s is taken by one of yours: a copy takes a name of its own.", as)
		if !ok || !taken.Yours {
			e.Note = fmt.Sprintf("%s is the name of a scenario that ships: a copy takes a name of its own.", as)
		}
		a.writeEdited(w, http.StatusConflict, s, e)
		return
	}
	res, err := a.edit(filepath.Join(a.data, "scenarios", as+".toml"), nil, "--from", s.path, "--set", `["name"]`, as)
	if err != nil || !res.Written {
		e.Note = notWritten(res, err)
		a.writeEdited(w, http.StatusUnprocessableEntity, s, e)
		return
	}
	http.Redirect(w, r, "/scenarios/"+url.PathEscape(as), http.StatusSeeOther)
}

// saveForm writes each value of the form the person changed, those whose
// value sent is not what the page showed, and no other.
func (a *app) saveForm(w http.ResponseWriter, r *http.Request, s scenarioFile) {
	paths, was, values := r.PostForm["path"], r.PostForm["was"], r.PostForm["value"]
	if len(paths) != len(was) || len(paths) != len(values) {
		http.Error(w, "the form sends a path, what it was and its value for each field", http.StatusBadRequest)
		return
	}
	var args []string
	for i := range paths {
		if values[i] != was[i] {
			args = append(args, "--set", paths[i], values[i])
		}
	}
	if len(args) == 0 {
		http.Redirect(w, r, "/scenarios/"+url.PathEscape(s.Key), http.StatusSeeOther)
		return
	}
	res, err := a.edit(s.path, nil, args...)
	a.saved(w, r, s, res, err, nil)
}

// saveText writes text as the whole of s.
func (a *app) saveText(w http.ResponseWriter, r *http.Request, s scenarioFile, text string) {
	res, err := a.edit(s.path, strings.NewReader(text), "--text")
	a.saved(w, r, s, res, err, &text)
}

// saved answers a save: the scenario's page once written, else that page
// with what was sent and why it was not written.
func (a *app) saved(w http.ResponseWriter, r *http.Request, s scenarioFile, res editResult, err error, text *string) {
	if err != nil || !res.Written {
		a.writeEdited(w, http.StatusUnprocessableEntity, s, a.sentBack(s, res, err, text))
		return
	}
	http.Redirect(w, r, "/scenarios/"+url.PathEscape(s.Key), http.StatusSeeOther)
}

// sentBack is what the page shows of a change not written: why, and the
// form as simulator/edit read what was sent, each field knowing what the
// file holds now, so a save sends only what the person changes from it.
func (a *app) sentBack(s scenarioFile, res editResult, err error, text *string) edited {
	e := edited{Note: notWritten(res, err), Text: text}
	if err != nil || res.Failed != nil {
		return e
	}
	now := map[string]string{}
	if infos, err := a.describe([]scenarioFile{s}); err == nil {
		for _, entry := range infos[0].Form {
			for _, f := range entry.Fields {
				now[string(f.Path)] = f.Text
			}
		}
	}
	e.Form = res.Form
	for i := range e.Form {
		for j := range e.Form[i].Fields {
			if t, ok := now[string(e.Form[i].Fields[j].Path)]; ok {
				e.Form[i].Fields[j].Was = &t
			}
		}
	}
	return e
}

// editResult is simulator/edit's answer: describe's line for the text it
// made, whether it wrote it, and why it could not make it.
type editResult struct {
	described
	Written bool    `json:"written"`
	Failed  *string `json:"failed"`
}

// edit runs simulator/edit on file with args, stdin its standard input.
func (a *app) edit(file string, stdin io.Reader, args ...string) (editResult, error) {
	var res editResult
	var stderr strings.Builder
	cmd := command(filepath.Join(a.dir, "edit"), append([]string{file}, args...)...)
	cmd.Stdin, cmd.Stderr = stdin, &stderr
	out, err := cmd.Output()
	if jerr := json.Unmarshal(out, &res); jerr != nil {
		return res, fmt.Errorf("simulator/edit did not answer: %v %s", err, lastLine(stderr.String()))
	}
	return res, nil
}

// notWritten says why a change was not written.
func notWritten(res editResult, err error) string {
	switch {
	case err != nil:
		return err.Error()
	case res.Failed != nil:
		return *res.Failed + "."
	case res.Refused != nil:
		return fmt.Sprintf("The simulator refuses it, %s: %s: %s. The file is as it was.", res.Refused.Code, res.Refused.Name, res.Refused.Detail)
	}
	return "simulator/edit wrote nothing."
}

// writeEdited is s's page, showing a change that was not written.
func (a *app) writeEdited(w http.ResponseWriter, status int, s scenarioFile, e edited) {
	p := scenarioPage{frame: a.frame(s.Key, "simulations", crumb{Label: "Simulations", Href: "/"}, crumb{Label: s.Key}),
		Scenario: scenarioInfo{scenarioFile: s, described: described{File: filepath.Base(s.path)}}, Edit: e}
	if infos, err := a.describe([]scenarioFile{s}); err != nil {
		p.Failed = err.Error()
	} else {
		p.Scenario = infos[0]
	}
	writePage(w, status, "scenario", p)
}

func fileExists(path string) bool {
	_, err := os.Stat(path)
	return err == nil
}
