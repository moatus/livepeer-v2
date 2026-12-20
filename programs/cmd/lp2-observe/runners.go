package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"regexp"
	"strconv"
	"strings"

	"github.com/ethereum/go-ethereum/common"
)

// runner is one extra app an operator lists in the runners file:
//
//	{"runners":[{"app":"word-count","port":19120,"capacity":1,"payers":["0x…"]}]}
//
// The observer passes a listed app's paid jobs on only when the ticket is
// signed by one of its payers. Port and capacity are the kit's: the observer
// sends every job to the node, and checks them so that both refuse the same
// files.
type runner struct {
	app      string
	port     int
	capacity int
	payers   []common.Address
}

const (
	maxRunners     = 8
	maxRunnersFile = 64 << 10
	minRunnerPort  = 19100
	maxRunnerPort  = 29999
	maxCapacity    = 8
	maxDepth       = 8
)

var (
	appName = regexp.MustCompile(`^[a-z][a-z0-9-]{0,31}$`)
	hexAddr = regexp.MustCompile(`^0x[0-9a-fA-F]{40}$`)
	integer = regexp.MustCompile(`^(0|[1-9][0-9]{0,9})$`)
	// reserved are names an extra app may not take: the built-in apps and
	// names a reader could mistake for the node's own routes or apps.
	reserved = map[string]bool{"light": true, "media": true, "chat": true, "hello-world": true, "relay": true,
		"runner": true, "frame": true, "metadata": true, "classification": true, "hello": true, "discovery": true}
)

// readRunners reads and checks the runners file at path. taken are ports
// already in use, which no runner may name. Any fault refuses the whole file.
func readRunners(path string, taken ...int) ([]runner, error) {
	f, err := os.Open(path)
	if err != nil {
		return nil, fmt.Errorf("runners file: %w", err)
	}
	defer f.Close()
	b, err := io.ReadAll(io.LimitReader(f, maxRunnersFile+1))
	if err != nil {
		return nil, fmt.Errorf("runners file: %w", err)
	}
	if len(b) > maxRunnersFile {
		return nil, fmt.Errorf("runners file: longer than %d bytes", maxRunnersFile)
	}
	rs, err := parseRunners(b, taken)
	if err != nil {
		return nil, fmt.Errorf("runners file: %w", err)
	}
	return rs, nil
}

func parseRunners(b []byte, taken []int) ([]runner, error) {
	dec := json.NewDecoder(bytes.NewReader(b))
	dec.UseNumber()
	v, err := strict(dec, 0)
	if err != nil {
		return nil, err
	}
	if _, err := dec.Token(); err != io.EOF {
		return nil, errors.New("data after the JSON object")
	}
	top, ok := v.(map[string]any)
	if !ok {
		return nil, errors.New("not a JSON object")
	}
	if err := only(top, "", "runners"); err != nil {
		return nil, err
	}
	list, ok := top["runners"].([]any)
	if !ok {
		return nil, errors.New(`"runners" is missing or not an array`)
	}
	if len(list) > maxRunners {
		return nil, fmt.Errorf("%d runners; at most %d", len(list), maxRunners)
	}
	busy := map[int]string{}
	for _, p := range taken {
		busy[p] = "a port the node's services use"
	}
	names := map[string]bool{}
	var out []runner
	for i, item := range list {
		where := fmt.Sprintf("runners[%d]", i)
		m, ok := item.(map[string]any)
		if !ok {
			return nil, fmt.Errorf("%s is not an object", where)
		}
		if err := only(m, where, "app", "port", "capacity", "payers"); err != nil {
			return nil, err
		}
		var r runner
		if r.app, ok = m["app"].(string); !ok {
			return nil, fmt.Errorf(`%s: "app" is missing or not a string`, where)
		}
		if !appName.MatchString(r.app) || strings.HasSuffix(r.app, "-") {
			return nil, fmt.Errorf(`%s: "app" must be a lowercase letter then up to 31 of a-z, 0-9 and "-", not ending in "-"`, where)
		}
		if reserved[r.app] {
			return nil, fmt.Errorf("%s: app %q is reserved", where, r.app)
		}
		if names[r.app] {
			return nil, fmt.Errorf("%s: app %q is listed twice", where, r.app)
		}
		names[r.app] = true
		if r.port, err = whole(m, "port"); err != nil {
			return nil, fmt.Errorf("%s: %w", where, err)
		}
		if r.port < minRunnerPort || r.port > maxRunnerPort {
			return nil, fmt.Errorf(`%s: "port" must be from %d to %d`, where, minRunnerPort, maxRunnerPort)
		}
		if who, ok := busy[r.port]; ok {
			return nil, fmt.Errorf("%s: port %d is already %s", where, r.port, who)
		}
		busy[r.port] = "app " + strconv.Quote(r.app) + "'s"
		if r.capacity, err = whole(m, "capacity"); err != nil {
			return nil, fmt.Errorf("%s: %w", where, err)
		}
		if r.capacity < 1 || r.capacity > maxCapacity {
			return nil, fmt.Errorf(`%s: "capacity" must be from 1 to %d`, where, maxCapacity)
		}
		payers, ok := m["payers"].([]any)
		if !ok || len(payers) == 0 {
			return nil, fmt.Errorf(`%s: "payers" must be a non-empty array of addresses`, where)
		}
		seen := map[common.Address]bool{}
		for j, p := range payers {
			s, ok := p.(string)
			if !ok || !hexAddr.MatchString(s) {
				return nil, fmt.Errorf(`%s: payers[%d] is not 0x and 40 hex digits`, where, j)
			}
			a := common.HexToAddress(s)
			if a == (common.Address{}) {
				return nil, fmt.Errorf(`%s: payers[%d] is the zero address`, where, j)
			}
			if seen[a] {
				return nil, fmt.Errorf(`%s: payers[%d] is listed twice`, where, j)
			}
			seen[a] = true
			r.payers = append(r.payers, a)
		}
		out = append(out, r)
	}
	return out, nil
}

// only refuses an object with a field other than those named.
func only(m map[string]any, where string, fields ...string) error {
	for k := range m {
		known := false
		for _, f := range fields {
			known = known || k == f
		}
		if !known {
			if where == "" {
				return fmt.Errorf("unexpected field %q", k)
			}
			return fmt.Errorf("%s: unexpected field %q", where, k)
		}
	}
	return nil
}

// whole is a field that must be a plain non-negative integer.
func whole(m map[string]any, field string) (int, error) {
	n, ok := m[field].(json.Number)
	if !ok || !integer.MatchString(n.String()) {
		return 0, fmt.Errorf("%q is missing or not a whole number", field)
	}
	v, err := strconv.Atoi(n.String())
	if err != nil {
		return 0, fmt.Errorf("%q is not a whole number", field)
	}
	return v, nil
}

// strict reads one JSON value, refusing a key repeated in an object and
// nesting deeper than maxDepth. Numbers stay json.Number.
func strict(dec *json.Decoder, depth int) (any, error) {
	if depth > maxDepth {
		return nil, errors.New("nested too deeply")
	}
	tok, err := dec.Token()
	if err != nil {
		return nil, errors.New("not valid JSON")
	}
	switch d := tok.(type) {
	case json.Delim:
		switch d {
		case '{':
			m := map[string]any{}
			for dec.More() {
				kt, err := dec.Token()
				if err != nil {
					return nil, errors.New("not valid JSON")
				}
				k := kt.(string)
				if _, dup := m[k]; dup {
					return nil, fmt.Errorf("key %q appears twice in one object", k)
				}
				if m[k], err = strict(dec, depth+1); err != nil {
					return nil, err
				}
			}
			if _, err := dec.Token(); err != nil {
				return nil, errors.New("not valid JSON")
			}
			return m, nil
		case '[':
			var a []any
			for dec.More() {
				v, err := strict(dec, depth+1)
				if err != nil {
					return nil, err
				}
				a = append(a, v)
			}
			if _, err := dec.Token(); err != nil {
				return nil, errors.New("not valid JSON")
			}
			if a == nil {
				a = []any{}
			}
			return a, nil
		}
		return nil, errors.New("not valid JSON")
	default:
		return tok, nil
	}
}
