package main

// README §3.3 Metrics is the one list of what this exporter serves on
// /metrics; docs/api/README*.md link to it instead of keeping a second copy
// (a second copy drifted: four of its six label sets were wrong). This test
// keeps that list honest against the source.
//
// Source side is pkg/metricdecl.ClientGolang (its doc says what counts and
// why it reads go/ast, not a scrape). A Dynamic family (a label set built at
// scrape time, user_threshold) is checked by name only.
//
// README side: rows of the §3.3 tables whose first cell starts with a
// backticked name. A row declares its labels either as `name{a,b}` in that
// cell or as a `label: a / b` (or `labels:`) clause in the row.
//
// NOT COVERED: metrics whose name is not a string literal at the call site;
// label VALUES; the prose in each row.

import (
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strings"
	"testing"

	"github.com/vencil/threshold-exporter/pkg/metricdecl"
)

// readmeOnlyMetrics are rows for series this module does not construct:
// promhttp registers its own error counter on the Registry (#2032).
var readmeOnlyMetrics = map[string]bool{
	"promhttp_metric_handler_errors_total": true,
}

// collectSourceMetrics: every family this module serves, read by
// pkg/metricdecl (the one reader of Go metric declarations, #4387). cmd/ is
// skipped: its binaries are CLIs that serve no /metrics.
func collectSourceMetrics(t *testing.T) map[string]metricdecl.Metric {
	t.Helper()
	out, err := metricdecl.ClientGolang(".", "cmd")
	if err != nil {
		t.Fatal(err)
	}
	return out
}

type readmeRow struct {
	labels   []string // sorted; nil when the row declares none
	declared bool
	line     int
}

var (
	rowNameRe     = regexp.MustCompile("^\\|\\s*`([a-z_][a-z0-9_]*)(\\{([a-z0-9_,\\s]*)\\})?`\\s*\\|")
	labelClauseRe = regexp.MustCompile(`labels?:\s*([^；;）)|]+)`)
	labelTokenRe  = regexp.MustCompile(`^[a-z_][a-z0-9_]*$`)
)

func readmeMetrics(t *testing.T) map[string]readmeRow {
	t.Helper()
	b, err := os.ReadFile(filepath.Join("..", "README.md"))
	if err != nil {
		t.Fatal(err)
	}
	out := map[string]readmeRow{}
	in := false
	for i, line := range strings.Split(string(b), "\n") {
		switch {
		case strings.HasPrefix(line, "### 3.3 "):
			in = true
			continue
		case in && (strings.HasPrefix(line, "### ") || strings.HasPrefix(line, "## ")):
			in = false
		}
		if !in {
			continue
		}
		m := rowNameRe.FindStringSubmatch(line)
		if m == nil {
			continue
		}
		row := readmeRow{line: i + 1}
		var raw []string
		if m[2] != "" {
			raw = strings.Split(m[3], ",")
		} else if c := labelClauseRe.FindStringSubmatch(line); c != nil {
			raw = strings.Split(c[1], "/")
		}
		for _, tok := range raw {
			tok = strings.Trim(strings.TrimSpace(tok), "`")
			if labelTokenRe.MatchString(tok) {
				row.labels = append(row.labels, tok)
			}
		}
		if row.labels != nil {
			row.declared = true
			sort.Strings(row.labels)
		}
		if _, dup := out[m[1]]; dup {
			t.Errorf("README.md:%d: %s listed twice in §3.3", i+1, m[1])
		}
		out[m[1]] = row
	}
	if len(out) == 0 {
		t.Fatal("no metric rows found under README.md `### 3.3 ` — heading or table shape changed; fix this parser, do not skip")
	}
	return out
}

func TestMetricsREADMEMatchesSource(t *testing.T) {
	t.Parallel()
	src := collectSourceMetrics(t)
	doc := readmeMetrics(t)

	if len(src) == 0 {
		t.Fatal("no metric constructions found in source — walker broke; fix it, do not skip")
	}
	for name, m := range src {
		row, ok := doc[name]
		if !ok {
			t.Errorf("%s (%s) is served but missing from README.md §3.3", name, m.Pos)
			continue
		}
		if m.Dynamic {
			continue
		}
		switch {
		case len(m.Labels) == 0 && row.declared:
			t.Errorf("README.md:%d: %s declares labels %v; the source has none", row.line, name, row.labels)
		case len(m.Labels) > 0 && strings.Join(m.Labels, ",") != strings.Join(row.labels, ","):
			t.Errorf("README.md:%d: %s labels %v; source (%s) has %v — write them as `%s{...}` or a `labels: a / b` clause",
				row.line, name, row.labels, m.Pos, m.Labels, name)
		}
	}
	for name, row := range doc {
		if _, ok := src[name]; !ok && !readmeOnlyMetrics[name] {
			t.Errorf("README.md:%d: %s is listed in §3.3 but nothing in this module constructs it", row.line, name)
		}
	}
}
