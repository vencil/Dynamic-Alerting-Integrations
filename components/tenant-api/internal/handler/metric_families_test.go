package handler

import (
	"regexp"
	"strings"
	"testing"
)

// TestMetricFamilies_Registry: every family is listed once in
// metricFamilies, by a "# TYPE" line pkg/metricdecl reads, with a one-line
// HELP; writeHeader writes the two lines a scrape reads.
func TestMetricFamilies_Registry(t *testing.T) {
	t.Parallel()
	typeLine := regexp.MustCompile(`^# TYPE (tenant_api_[a-z0-9_]+) (counter|gauge)\n$`)
	seen := map[string]bool{}
	for _, f := range metricFamilies {
		m := typeLine.FindStringSubmatch(f.typeLine)
		if m == nil {
			t.Errorf("%q: not a TYPE line metricdecl reads", f.typeLine)
			continue
		}
		if seen[m[1]] {
			t.Errorf("%s listed twice", m[1])
		}
		seen[m[1]] = true
		if f.help == "" || strings.ContainsAny(f.help, "\n\\") {
			t.Errorf("%s: HELP %q is not one line of text", m[1], f.help)
		}
		var b strings.Builder
		f.writeHeader(&b)
		if want := "# HELP " + m[1] + " " + f.help + "\n" + f.typeLine; b.String() != want {
			t.Errorf("%s: header %q, want %q", m[1], b.String(), want)
		}
	}
}
