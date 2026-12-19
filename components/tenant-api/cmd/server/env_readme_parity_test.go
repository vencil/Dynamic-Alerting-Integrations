package main

// components/tenant-api/README.md "### 環境變數" is the one list of the
// environment variables tenant-api reads, held to the settings table
// (settings.go): the same names both ways, and each row's default the table's.
//
// README side: every table row in the section whose first cell is backticked
// names separated by " / ". The default cell is " / "-separated tokens, each
// `value` or (空) for the empty string; one token applies to every name in the
// row. Anything else in that cell fails: explanations go in the 說明 column.
// A duration default is compared as a duration (`4h` is 4h0m0s).
//
// NOT COVERED: the 說明 prose; flags that have no environment variable.

import (
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"testing"
	"time"
)

type readmeEnv struct {
	def  string
	line int
}

var (
	readmeEnvNameRe = regexp.MustCompile("^`([A-Z0-9_]+)`$")
	readmeEnvDefRe  = regexp.MustCompile("^(?:`([^`]*)`|\\(空\\))$")
)

func readmeEnvTable(t *testing.T) map[string]readmeEnv {
	t.Helper()
	b, err := os.ReadFile(filepath.Join("..", "..", "README.md"))
	if err != nil {
		t.Fatal(err)
	}
	lines := strings.Split(string(b), "\n")
	start := -1
	for i, l := range lines {
		if l == "### 環境變數" {
			start = i + 1
			break
		}
	}
	if start < 0 {
		t.Fatal("README has no \"### 環境變數\" section")
	}
	out := map[string]readmeEnv{}
	for i := start; i < len(lines) && !strings.HasPrefix(lines[i], "#"); i++ {
		l := lines[i]
		if !strings.HasPrefix(l, "| `") {
			continue
		}
		cells := strings.Split(strings.Trim(l, "|"), " | ")
		if len(cells) < 3 {
			t.Fatalf("README line %d: expected 變數 | 預設 | 說明, got %q", i+1, l)
		}
		var names []string
		for _, tok := range strings.Split(strings.TrimSpace(cells[0]), " / ") {
			m := readmeEnvNameRe.FindStringSubmatch(tok)
			if m == nil {
				t.Fatalf("README line %d: name cell token %q is not a backticked variable", i+1, tok)
			}
			names = append(names, m[1])
		}
		var defs []string
		for _, tok := range strings.Split(strings.TrimSpace(cells[1]), " / ") {
			m := readmeEnvDefRe.FindStringSubmatch(tok)
			if m == nil {
				t.Fatalf("README line %d: default token %q must be `value` or (空); explanations belong in 說明", i+1, tok)
			}
			defs = append(defs, m[1])
		}
		if len(defs) != 1 && len(defs) != len(names) {
			t.Fatalf("README line %d: %d names but %d defaults", i+1, len(names), len(defs))
		}
		for j, n := range names {
			d := defs[0]
			if len(defs) > 1 {
				d = defs[j]
			}
			if _, dup := out[n]; dup {
				t.Fatalf("README lists %s twice", n)
			}
			out[n] = readmeEnv{def: d, line: i + 1}
		}
	}
	return out
}

func TestEnvReadmeParity(t *testing.T) {
	t.Parallel()
	doc := readmeEnvTable(t)
	// Guard against an empty-vs-empty pass if the matcher stops matching.
	if len(doc) < 20 {
		t.Fatalf("parsed too little: %d README rows", len(doc))
	}
	for _, s := range settings {
		if s.Env == "" {
			continue
		}
		d, ok := doc[s.Env]
		if !ok {
			t.Errorf("%s is in the settings table but missing from the README table", s.Env)
			continue
		}
		delete(doc, s.Env)
		if s.Type == typeDuration {
			got, err := time.ParseDuration(d.def)
			want, _ := time.ParseDuration(s.Default)
			if err != nil || got != want {
				t.Errorf("%s: README line %d default %q, settings table %q", s.Env, d.line, d.def, s.Default)
			}
			continue
		}
		if d.def != s.Default {
			t.Errorf("%s: README line %d default %q, settings table %q", s.Env, d.line, d.def, s.Default)
		}
	}
	for name, d := range doc {
		t.Errorf("README line %d lists %s but the settings table has no such variable", d.line, name)
	}
}
