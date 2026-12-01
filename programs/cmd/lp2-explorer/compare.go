package main

// The compare page, /compare?a=<id>&b=<id>: two kept runs, figure by
// figure, as simulator/compare prints them. The app runs DIR/compare on
// the two runs' folders and lays out what it prints, each table of its
// output as a table of the page, each other line as it is: every figure
// on the page is one the command printed, and the app computes none.
// A cell of words longer than 40 characters wraps, so an act line said in
// words stays on the page. Exit 2, the two runs' acts differing, is a
// result like exit 0; any other end shows the command's own last line.

import (
	"bytes"
	"errors"
	"fmt"
	"net/http"
	"os/exec"
	"path/filepath"
	"strings"
)

type comparePage struct {
	frame
	A, B   runRow
	Parts  []comparePart
	Failed string // why compare printed no comparison
}

// comparePart is one stretch of compare's output: lines of text, or a
// table, with the line before it as its heading.
type comparePart struct {
	Lines []string
	Table *compareTable
}

type compareTable struct {
	Heading string
	Head    []string
	Right   []bool // a column whose separator is ---:
	Rows    [][]string
}

func (a *app) comparePage(w http.ResponseWriter, r *http.Request) {
	var rows [2]runRow
	for i, key := range []string{"a", "b"} {
		row, ok := a.run(r.URL.Query().Get(key))
		if !ok {
			a.missing(w, "runs", fmt.Sprintf("No run is kept as %q.", r.URL.Query().Get(key)))
			return
		}
		rows[i] = row
	}
	p := comparePage{frame: a.frame("Compare", "runs", crumb{Label: "Runs", Href: "/runs"}, crumb{Label: "Compare"}), A: rows[0], B: rows[1]}
	var stdout, stderr bytes.Buffer
	cmd := command(filepath.Join(a.dir, "compare"), filepath.Join(a.data, "runs", rows[0].ID), filepath.Join(a.data, "runs", rows[1].ID))
	cmd.Stdout, cmd.Stderr = &stdout, &stderr
	err := cmd.Run()
	status := http.StatusOK
	var exit *exec.ExitError
	switch {
	case err == nil, errors.As(err, &exit) && exit.ExitCode() == 2:
		p.Parts = compareParts(stdout.String())
	case exit != nil:
		// The command's own last line: a record it refuses (exit 1) is a
		// sentence on stdout, anything else ends on stderr.
		said := []string{lastLine(stdout.String()), lastLine(stderr.String())}
		if exit.ExitCode() != 1 {
			said[0], said[1] = said[1], said[0]
		}
		line := said[0]
		if line == "" {
			line = said[1]
		}
		if line == "" {
			line = "it printed nothing"
		}
		p.Failed, status = fmt.Sprintf("simulator/compare ended with exit %d: %s", exit.ExitCode(), line), http.StatusInternalServerError
		if exit.ExitCode() == 1 {
			status = http.StatusUnprocessableEntity
		}
	default:
		p.Failed, status = "simulator/compare could not start: "+err.Error(), http.StatusInternalServerError
	}
	writePage(w, status, "compare", p)
}

// compareParts is compare's output in its parts, at its blank lines: a
// run of lines that start with "|" is a table, its first line the head
// and its second the separator, and a line alone just before a table is
// its heading. A row's cells are split as tableCells says; a table whose
// rows do not split into its head's cells is kept as its lines.
func compareParts(out string) []comparePart {
	var parts []comparePart
	lines := strings.Split(out, "\n")
	for i := 0; i < len(lines); {
		j := i + 1
		switch table := strings.HasPrefix(lines[i], "|"); {
		case lines[i] == "":
		case table:
			for j < len(lines) && strings.HasPrefix(lines[j], "|") {
				j++
			}
			parts = append(parts, tablePart(lines[i:j]))
		default:
			for j < len(lines) && lines[j] != "" && !strings.HasPrefix(lines[j], "|") {
				j++
			}
			parts = append(parts, comparePart{Lines: lines[i:j]})
		}
		i = j
	}
	var kept []comparePart
	for i, p := range parts {
		if p.Table == nil && len(p.Lines) == 1 && i+1 < len(parts) && parts[i+1].Table != nil {
			parts[i+1].Table.Heading = p.Lines[0]
			continue
		}
		kept = append(kept, p)
	}
	return kept
}

// tableCells is a printed table row's cells, each trimmed: split at each
// "|" no backslash escapes, the leading and trailing bars making none, and
// compare's escapes undone (\\ a backslash, \| a bar, \n and \r a line
// break), so a name holding any of them stays one cell.
func tableCells(line string) []string {
	line = strings.TrimPrefix(strings.TrimSpace(line), "|")
	var out []string
	var cell strings.Builder
	open := false // a cell has begun since the last bar
	for i := 0; i < len(line); i++ {
		switch c := line[i]; {
		case c == '\\' && i+1 < len(line):
			i++
			switch line[i] {
			case 'n':
				cell.WriteByte('\n')
			case 'r':
				cell.WriteByte('\r')
			default:
				cell.WriteByte(line[i])
			}
			open = true
		case c == '|':
			out = append(out, strings.TrimSpace(cell.String()))
			cell.Reset()
			open = false
		default:
			cell.WriteByte(c)
			open = open || c != ' '
		}
	}
	if open {
		out = append(out, strings.TrimSpace(cell.String()))
	}
	return out
}

func tablePart(lines []string) comparePart {
	if len(lines) < 2 {
		return comparePart{Lines: lines}
	}
	t := &compareTable{Head: tableCells(lines[0])}
	sep := tableCells(lines[1])
	if len(sep) != len(t.Head) {
		return comparePart{Lines: lines}
	}
	for _, s := range sep {
		t.Right = append(t.Right, strings.HasSuffix(s, ":"))
	}
	for _, line := range lines[2:] {
		row := tableCells(line)
		if len(row) != len(t.Head) {
			return comparePart{Lines: lines}
		}
		t.Rows = append(t.Rows, row)
	}
	return comparePart{Table: t}
}
