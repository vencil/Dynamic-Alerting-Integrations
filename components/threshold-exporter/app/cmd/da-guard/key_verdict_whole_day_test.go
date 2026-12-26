package main

// The key verdict is judged over each tenant's whole UTC day; --at
// decides what has expired and nothing else. Every tree here is run at a
// minute inside its window (01:15) and one outside it (12:00) of the same
// day: the documents must be byte-for-byte the same but for `at`, and
// exit 0. Tenant ids are fixture names (docs/internal/dev-rules.md §2).

import (
	"bytes"
	"encoding/json"
	"fmt"
	"reflect"
	"regexp"
	"slices"
	"strings"
	"testing"
)

const (
	kvInWindow  = "2026-11-13T01:15:00Z"
	kvOutWindow = "2026-11-13T12:00:00Z"
)

// wholeDayRoot declares cpu_pct (not a retired key) at the root.
const wholeDayRoot = "defaults:\n  cpu_pct: 80\n"

// kvAtLine is the document's `at` line, the one field --at writes as given.
var kvAtLine = regexp.MustCompile(`(?m)^  "at": "[^"]*",$`)

// keyVerdictAt is `da-guard key-verdict` over files at at: its exit code,
// its stdout with the `at` line blanked, and the document.
func keyVerdictAt(t *testing.T, files map[string]string, at string) (int, string, map[string]any) {
	t.Helper()
	root := writeTree(t, files)
	var out, errOut bytes.Buffer
	code := run([]string{keyVerdictCmd, "--config-dir", root, "--at", at}, &out, &errOut)
	var doc map[string]any
	if err := json.Unmarshal(out.Bytes(), &doc); err != nil {
		t.Fatalf("at %s: exit %d, not JSON: %v\nstderr: %s", at, code, err, errOut.String())
	}
	if n := len(kvAtLine.FindAllString(out.String(), -1)); n != 1 {
		t.Fatalf("at %s: %d `at` lines in\n%s", at, n, out.String())
	}
	return code, kvAtLine.ReplaceAllString(out.String(), `  "at": "",`), doc
}

// kvRow is tenant ta's row for key in doc.
func kvRow(t *testing.T, doc map[string]any, key string) map[string]any {
	t.Helper()
	for _, r := range doc["tenants"].(map[string]any)["ta"].([]any) {
		if row := r.(map[string]any); row["key"] == key {
			return row
		}
	}
	t.Fatalf("no row for %s in %v", key, doc["tenants"])
	return nil
}

func kvFindings(doc map[string]any) []string {
	var out []string
	for _, f := range doc["findings"].([]any) {
		m := f.(map[string]any)
		out = append(out, m["severity"].(string)+" "+m["kind"].(string)+" "+m["key"].(string))
	}
	return out
}

func TestKeyVerdict_TheTimeOfDayChangesNothing(t *testing.T) {
	t.Parallel()
	ta := func(body string) map[string]string {
		return map[string]string{"_defaults.yaml": wholeDayRoot, "ta.yaml": "tenants:\n  ta:\n" + body}
	}
	cases := []struct {
		name  string
		files map[string]string
		// check: what the (one) document says.
		check func(t *testing.T, doc map[string]any)
	}{
		{
			// In the window cpu_pct ("70:critical")
			// and cpu_pct_critical give one series, so /metrics cannot be
			// gathered there. Both keys are read (the rows built before the
			// Gather), and the collision is a finding at any --at.
			"two keys colliding inside a window",
			ta("    cpu_pct: \"70:critical\"\n    cpu_pct_critical:\n      default: disable\n" +
				"      overrides:\n        - window: \"01:00-01:59\"\n          value: \"95\"\n"),
			func(t *testing.T, doc map[string]any) {
				t.Helper()

				for _, k := range []string{"cpu_pct", "cpu_pct_critical"} {
					if r := kvRow(t, doc, k); r["verdict"] != "read" {
						t.Errorf("%s: %v", k, r)
					}
				}
				if fs := kvFindings(doc); strings.Join(fs, ";") != "error series_collision cpu_pct" {
					t.Errorf("findings %v", fs)
				}
			},
		},
		{
			// A: a key the root does not declare, `disable` outside its
			// windows, a dead window. No part of the day has a row for it;
			// the window's no_row is the reason, not the noop disable, and
			// its dead entry is not judged on top of the unread error.
			"an undeclared key, disabled outside its windows, with a dead entry",
			ta("    nodecl_pct:\n      default: disable\n      overrides:\n" +
				"        - window: \"01:00-01:59\"\n          value: \"5\"\n" +
				"        - window: \"01:10-01:20\"\n          value: \"6\"\n"),
			func(t *testing.T, doc map[string]any) {
				t.Helper()

				r := kvRow(t, doc, "nodecl_pct")
				if r["verdict"] != "unread" || r["reason"] != "no_row" || r["severity"] != "error" ||
					len(r["dead_entries"].([]any)) != 1 {
					t.Errorf("nodecl_pct: %v", r)
				}
				if fs := kvFindings(doc); strings.Join(fs, ";") != "error unread nodecl_pct" {
					t.Errorf("findings %v", fs)
				}
			},
		},
		{
			// C2: a window value the resolver refuses ("abc") and a dead
			// window. The key is read (its value is the main gate's), and
			// its dead entry is an error all day.
			"a refused window value and a dead entry",
			ta("    cpu_pct_critical:\n      default: \"95\"\n      overrides:\n" +
				"        - window: \"01:00-01:59\"\n          value: \"abc\"\n" +
				"        - window: \"01:10-01:20\"\n          value: \"96\"\n"),
			func(t *testing.T, doc map[string]any) {
				t.Helper()

				if r := kvRow(t, doc, "cpu_pct_critical"); r["verdict"] != "read" {
					t.Errorf("cpu_pct_critical: %v", r)
				}
				if fs := kvFindings(doc); strings.Join(fs, ";") != "error dead_entry cpu_pct_critical" {
					t.Errorf("findings %v", fs)
				}
			},
		},
		{
			// E: the root switches cpu_pct off; the tenant serves 70 and
			// switches it off in a window — read, the window's `disable` a
			// noop, and no finding.
			"a noop disable in a window of a read key",
			map[string]string{"_defaults.yaml": "defaults:\n  cpu_pct: disable\n",
				"ta.yaml": "tenants:\n  ta:\n    cpu_pct:\n      default: \"70\"\n      overrides:\n" +
					"        - window: \"01:00-01:59\"\n          value: disable\n"},
			func(t *testing.T, doc map[string]any) {
				t.Helper()

				if r := kvRow(t, doc, "cpu_pct"); r["verdict"] != "read" || r["disable"] != "noop" {
					t.Errorf("cpu_pct: %v", r)
				}
				if fs := kvFindings(doc); len(fs) != 0 {
					t.Errorf("findings %v", fs)
				}
			},
		},
		{
			// A base only `dimensions:` declares (no root value): no row in
			// any part of the day it reads a value (no_row), but inside the
			// window its `disable` switches its dimensional key off — an
			// effective `disable`, so the exporter read the base. Read, with
			// whatever reason the other parts give: the key's
			// day reason is no_row, not disabled.
			"an effective disable in a window, no row elsewhere",
			map[string]string{"_defaults.yaml": wholeDayRoot + "dimensions:\n  nodecl_pct: [db]\n",
				"ta.yaml": "tenants:\n  ta:\n    nodecl_pct:\n      default: \"7\"\n      overrides:\n" +
					"        - window: \"01:00-01:59\"\n          value: disable\n" +
					"    nodecl_pct{db=\"x\"}: \"5\"\n"},
			func(t *testing.T, doc map[string]any) {
				t.Helper()

				r := kvRow(t, doc, "nodecl_pct")
				if r["verdict"] != "read" || r["disable"] != "effective" || r["reason"] != nil {
					t.Errorf("nodecl_pct: %v", r)
				}
				if fs := kvFindings(doc); strings.Join(fs, ";") != `warning disable_cascade nodecl_pct{db="x"}` {
					t.Errorf("findings %v", fs)
				}
			},
		},
		{
			// H: a `_critical` served only in a window: read, no finding.
			"a critical tier served only in a window",
			ta("    cpu_pct_critical:\n      default: disable\n      overrides:\n" +
				"        - window: \"01:00-01:59\"\n          value: \"95\"\n"),
			func(t *testing.T, doc map[string]any) {
				t.Helper()

				if r := kvRow(t, doc, "cpu_pct_critical"); r["verdict"] != "read" {
					t.Errorf("cpu_pct_critical: %v", r)
				}
				if fs := kvFindings(doc); len(fs) != 0 {
					t.Errorf("findings %v", fs)
				}
			},
		},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			inCode, in, doc := keyVerdictAt(t, tc.files, kvInWindow)
			outCode, out, _ := keyVerdictAt(t, tc.files, kvOutWindow)
			if inCode != exitOK || outCode != exitOK {
				t.Fatalf("exit %d at %s, %d at %s", inCode, kvInWindow, outCode, kvOutWindow)
			}
			if in != out {
				t.Fatalf("the document differs between %s and %s:\n%s\n---\n%s", kvInWindow, kvOutWindow, in, out)
			}
			tc.check(t, doc)
		})
	}
}

// `expires:` is the one input --at still decides: a base switched off until
// an instant switches its `_critical` off with it before that instant
// (disable_cascade) and not after it.
func TestKeyVerdict_ExpiresStillDependsOnAt(t *testing.T) {
	t.Parallel()
	files := map[string]string{"_defaults.yaml": wholeDayRoot,
		"ta.yaml": "tenants:\n  ta:\n    cpu_pct:\n      default: disable\n      expires: \"2026-11-13T06:00:00Z\"\n" +
			"      reason: fixture\n    cpu_pct_critical: \"95\"\n"}
	_, before, bdoc := keyVerdictAt(t, files, kvInWindow)
	_, after, adoc := keyVerdictAt(t, files, kvOutWindow)
	if before == after {
		t.Fatal("the same document before and after the `expires:` instant")
	}
	if r := kvRow(t, bdoc, "cpu_pct"); r["disable"] != "effective" {
		t.Errorf("before: cpu_pct %v", r)
	}
	if fs := kvFindings(bdoc); strings.Join(fs, ";") != "warning disable_cascade cpu_pct_critical" {
		t.Errorf("before: findings %v", fs)
	}
	if r := kvRow(t, adoc, "cpu_pct"); r["disable"] != "noop" {
		t.Errorf("after: cpu_pct %v", r)
	}
	if fs := kvFindings(adoc); len(fs) != 0 {
		t.Errorf("after: findings %v", fs)
	}
}

// No row of the document carries what /metrics served at --at (v3
// has no `served`).
func TestKeyVerdict_NoFieldOfOneInstant(t *testing.T) {
	t.Parallel()
	_, _, doc := keyVerdictAt(t, map[string]string{"_defaults.yaml": wholeDayRoot,
		"ta.yaml": "tenants:\n  ta:\n    cpu_pct: \"70\"\n"}, kvOutWindow)
	if doc["schema"] != keyVerdictSchema || keyVerdictSchema != "da-guard.key-verdict/v7" {
		t.Errorf("schema %v", doc["schema"])
	}
	if r := kvRow(t, doc, "cpu_pct"); r["verdict"] != "read" {
		t.Errorf("row %v", r)
	}
	if _, has := kvRow(t, doc, "cpu_pct")["served"]; has {
		t.Error("a row carries `served`")
	}
}

// A schedule under a retired spelling is judged as the same
// schedule under the current one is: one row, named as the file writes it,
// with the file it comes from. The whole day is read off trees fixed to one
// minute each (AtMinuteOfDay), which have to keep how the line was spelt.
func TestKeyVerdict_AScheduleUnderARetiredSpelling(t *testing.T) {
	t.Parallel()
	const retired, current = "mysql_cpu", "mysql_threads_running"
	const night = "\n      default: \"70\"\n      overrides:\n        - window: \"01:00-02:00\"\n          value: "
	const allOff = "\n      default: disable\n      overrides:\n        - window: \"01:00-02:00\"\n          value: disable\n"
	cases := map[string]struct {
		suffix, value string
		disable       any
	}{
		"another value in the window": {"", night + "\"90\"\n", nil},
		"disable in the window":       {"", night + "disable\n", "effective"},
		"disable all day":             {"", allOff, "effective"},
		// No row without the line either: its disable switches nothing off.
		"disable in the critical window": {"_critical", night + "disable\n", "noop"},
	}
	for name, tc := range cases {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			// rows is ta's rows of the metric, under either name.
			rows := func(head, at string) []map[string]any {
				_, _, doc := keyVerdictAt(t, map[string]string{
					"_defaults.yaml": "defaults:\n  " + current + ": 80\n",
					"ta.yaml":        "tenants:\n  ta:\n    " + head + tc.suffix + ":" + tc.value,
				}, at)
				if fs := kvFindings(doc); len(fs) != 0 {
					t.Errorf("%s: findings %v", head, fs)
				}
				var out []map[string]any
				for _, r := range doc["tenants"].(map[string]any)["ta"].([]any) {
					row := r.(map[string]any)
					if k := row["key"].(string); strings.HasPrefix(k, retired) || strings.HasPrefix(k, current) {
						row["key"] = strings.Replace(k, head, "KEY", 1)
						out = append(out, row)
					}
				}
				return out
			}
			for _, at := range []string{kvInWindow, kvOutWindow} {
				got, want := rows(retired, at), rows(current, at)
				own := got[slices.IndexFunc(got, func(r map[string]any) bool { return r["file"] == "ta.yaml" })]
				if own["key"] != "KEY"+tc.suffix || own["disable"] != tc.disable {
					t.Errorf("at %s: the tenant's row is %v, want disable %v", at, own, tc.disable)
				}
				if tc.suffix != "" { // the base row is the platform's: its name is the current one either way
					got[slices.IndexFunc(got, func(r map[string]any) bool { return r["key"] == current })]["key"] = "KEY"
				}
				byKey := func(a, b map[string]any) int { return strings.Compare(a["key"].(string), b["key"].(string)) }
				slices.SortFunc(got, byKey)
				slices.SortFunc(want, byKey)
				if !reflect.DeepEqual(got, want) {
					t.Errorf("at %s:\n%s: %v\n%s: %v", at, retired, got, current, want)
				}
			}
		})
	}
}

// Both spellings written, either line a schedule: the current one is served,
// and the retired one is the line no reader reads, as for two plain values.
func TestKeyVerdict_ARetiredSpellingBesideTheCurrentOne(t *testing.T) {
	t.Parallel()
	const plain, night = "\"60\"", "{default: \"70\", overrides: [{window: \"01:00-02:00\", value: \"90\"}]}"
	for name, lines := range map[string][2]string{
		"both plain": {plain, plain}, "current scheduled": {plain, night},
		"retired scheduled": {night, plain}, "both scheduled": {night, night},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			for _, at := range []string{kvInWindow, kvOutWindow} {
				_, _, doc := keyVerdictAt(t, map[string]string{
					"_defaults.yaml": "defaults:\n  mysql_threads_running: 80\n",
					"ta.yaml":        "tenants:\n  ta:\n    mysql_cpu: " + lines[0] + "\n    mysql_threads_running: " + lines[1] + "\n",
				}, at)
				if r := kvRow(t, doc, "mysql_cpu"); r["verdict"] != "unread" || r["reason"] != keyReasonShadowed {
					t.Errorf("at %s: mysql_cpu is %v, want unread, shadowed", at, r)
				}
				if r := kvRow(t, doc, "mysql_threads_running"); r["verdict"] != "read" || r["file"] != "ta.yaml" {
					t.Errorf("at %s: mysql_threads_running is %v, want read, from ta.yaml", at, r)
				}
			}
		})
	}
}

// Both spellings written: the row of the line that is not served is shadowed,
// with the file it is in, and the row of the served line is read — whichever
// of the two spellings the served line has, and whatever the lines hold.
func TestKeyVerdict_TheLineNotServedIsTheOneShadowed(t *testing.T) {
	t.Parallel()
	const retired, current = "mysql_cpu", "mysql_threads_running"
	const night = `{default: "70", overrides: [{window: "01:00-02:00", value: disable}]}`
	cases := map[string]struct {
		root, suffix     string
		retired, current string
		shadowed         string
		disable          any // the served line's
	}{
		"the current line is a list":         {"80", "", `"60"`, "[1, 2]", current, nil},
		"the current line is no number":      {"80", "", `"60"`, "abc", current, nil},
		"the same, the retired one a window": {"80", "", night, "[1, 2]", current, "effective"},
		"the same, a critical tier":          {"80", "_critical", `"95"`, "abc", current, nil},
		"both disable":                       {"80", "", "disable", "disable", retired, "effective"},
		"both disable in a window":           {"80", "", night, night, retired, "effective"},
		"the retired line alone disables":    {"disable", "", "disable", `"60"`, retired, nil},
	}
	for name, tc := range cases {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			files := map[string]string{
				"_defaults.yaml": "defaults:\n  " + current + ": " + tc.root + "\n",
				"ta.yaml": "tenants:\n  ta:\n    " + retired + tc.suffix + ": " + tc.retired +
					"\n    " + current + tc.suffix + ": " + tc.current + "\n",
			}
			served := map[string]string{retired: current, current: retired}[tc.shadowed]
			for _, at := range []string{kvInWindow, kvOutWindow} {
				_, _, doc := keyVerdictAt(t, files, at)
				if r := kvRow(t, doc, tc.shadowed+tc.suffix); r["verdict"] != "unread" || r["reason"] != "shadowed" ||
					r["severity"] != "error" || r["file"] != "ta.yaml" {
					t.Errorf("at %s: the line not served: %v", at, r)
				}
				if r := kvRow(t, doc, served+tc.suffix); r["verdict"] != "read" || r["disable"] != tc.disable ||
					r["file"] != "ta.yaml" {
					t.Errorf("at %s: the served line: %v", at, r)
				}
			}
		})
	}
}

// A line no tree value holds — one past its `expires:`, one the build cannot
// deliver — is judged over the whole day like any other: --at's time of day
// changes nothing, under either spelling.
func TestKeyVerdict_ALineNotServedIsJudgedOverTheWholeDay(t *testing.T) {
	t.Parallel()
	const night = `{default: "70", overrides: [{window: "01:00-02:00", value: disable}]`
	expired := func(key string) map[string]string {
		return map[string]string{"_defaults.yaml": "defaults:\n  mysql_threads_running: disable\n",
			"ta.yaml": "tenants:\n  ta:\n    " + key + ": " + night + `, expires: "2026-01-01T00:00:00Z"}` + "\n"}
	}
	const noop = "warning disable_noop "
	const lapsed = "mysql_cpu" + `: {default: "63", expires: "2026-01-01T00:00:00Z"}` + "\n"
	for name, tc := range map[string]struct {
		files map[string]string
		want  string
	}{
		"expired, retired spelling": {expired("mysql_cpu"), noop + "mysql_cpu"},
		"expired, current spelling": {expired("mysql_threads_running"), noop + "mysql_threads_running"},
		"expired number, retired spelling": {map[string]string{"_defaults.yaml": "defaults:\n  mysql_threads_running: disable\n",
			"ta.yaml": "tenants:\n  ta:\n    " + lapsed},
			noop + "mysql_cpu"},
		"expired, beside a current line not served": {map[string]string{"_defaults.yaml": "defaults:\n  mysql_threads_running: disable\n",
			"ta.yaml": "tenants:\n  ta:\n    " + lapsed + "    mysql_threads_running: abc\n"},
			"error unread mysql_threads_running;" + noop + "mysql_cpu"},
		"not deliverable": {map[string]string{"_defaults.yaml": "defaults:\n  container_cpu: 80\n",
			"g/_defaults.yaml": "defaults:\n  'mysql_threads_running{db=\"a\"}': " + night + "}\n",
			"g/ta.yaml":        "tenants:\n  ta: {}\n"}, `error unread mysql_threads_running{db="a"}`},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			_, in, doc := keyVerdictAt(t, tc.files, kvInWindow)
			_, out, _ := keyVerdictAt(t, tc.files, kvOutWindow)
			if in != out {
				t.Errorf("the document differs between %s and %s:\n%s\n---\n%s", kvInWindow, kvOutWindow, in, out)
			}
			if got := strings.Join(kvFindings(doc), ";"); got != tc.want {
				t.Errorf("findings %q, want %q", got, tc.want)
			}
		})
	}
}

// Which hour such a line's `disable` window covers changes nothing either: the
// day is cut at the line's own windows, though no tree value holds the line.
func TestKeyVerdict_ALineNotServedIsCutAtItsOwnWindows(t *testing.T) {
	t.Parallel()
	const sched = `{default: "70", overrides: [{window: "WINDOW", value: disable}]`
	for name, tc := range map[string]struct {
		files       map[string]string
		key, reason string
	}{
		"expired": {map[string]string{"_defaults.yaml": "defaults:\n  container_cpu: 80\n",
			"ta.yaml": "tenants:\n  ta:\n    nodecl_pct: " + sched + `, expires: "2026-01-01T00:00:00Z"}` + "\n"},
			"nodecl_pct", "no_row"},
		"not deliverable": {map[string]string{"_defaults.yaml": "defaults:\n  container_cpu: 80\n",
			"g/_defaults.yaml": "defaults:\n  'mysql_threads_running{db=\"a\"}': " + sched + "}\n",
			"g/ta.yaml":        "tenants:\n  ta: {}\n"},
			`mysql_threads_running{db="a"}`, "undeliverable"},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			for _, window := range []string{"00:00-01:00", "01:00-02:00"} {
				tree := map[string]string{}
				for f, text := range tc.files {
					tree[f] = strings.Replace(text, "WINDOW", window, 1)
				}
				_, _, doc := keyVerdictAt(t, tree, kvOutWindow)
				if r := kvRow(t, doc, tc.key); r["reason"] != tc.reason || r["severity"] != "error" {
					t.Errorf("disable in %s: %v, want an error, %s", window, r, tc.reason)
				}
			}
		})
	}
}

// A shadowed line names the file it is in, or none: a subtree default the
// build cannot deliver is not a line of the tenant file that wins over it.
func TestKeyVerdict_AShadowedSubtreeDefaultIsNotInTheTenantFile(t *testing.T) {
	t.Parallel()
	_, _, doc := keyVerdictAt(t, map[string]string{
		"_defaults.yaml":   "defaults:\n  container_cpu: 80\n",
		"g/_defaults.yaml": "defaults:\n  'mysql_cpu{db=\"a\"}': 60\n",
		"g/ta.yaml": "tenants:\n  ta:\n    'mysql_threads_running{db=\"a\"}': " +
			`{default: "40", expires: "2026-01-01T00:00:00Z"}` + "\n",
	}, kvOutWindow)
	if r := kvRow(t, doc, `mysql_cpu{db="a"}`); r["reason"] != "shadowed" || r["file"] == "g/ta.yaml" || r["layer"] == "tenant" {
		t.Errorf("%v, want shadowed and not from g/ta.yaml", r)
	}
}

// The entries of a line that is not served are not judged one by one.
func TestKeyVerdict_AShadowedLineHasNoDeadEntries(t *testing.T) {
	t.Parallel()
	const covered = `{default: "70", overrides: [{window: "01:00-02:00", value: "90"}, {window: "01:00-02:00", value: "95"}]}`
	for _, tc := range []struct{ retired, current, shadowed string }{
		{covered, `"60"`, "mysql_cpu"},
		{covered, "abc", ""}, // served: its dead entry is judged
	} {
		_, _, doc := keyVerdictAt(t, map[string]string{
			"_defaults.yaml": "defaults:\n  mysql_threads_running: 80\n",
			"ta.yaml":        "tenants:\n  ta:\n    mysql_cpu: " + tc.retired + "\n    mysql_threads_running: " + tc.current + "\n",
		}, kvOutWindow)
		r := kvRow(t, doc, "mysql_cpu")
		if dead := r["dead_entries"].([]any); (len(dead) == 0) != (tc.shadowed == "mysql_cpu") {
			t.Errorf("beside %s: %v", tc.current, r)
		}
	}
}

// Under a root `disable`, a line in the retired spelling is judged as the same
// line in the current one is: one row, the tenant's, and none under the name
// the tenant does not write.
func TestKeyVerdict_ARootDisableIsReadOnTheTenantsLine(t *testing.T) {
	t.Parallel()
	const retired, current = "mysql_cpu", "mysql_threads_running"
	for name, tc := range map[string]struct {
		line     string
		disable  any
		findings string
	}{
		"disable":             {"disable", "noop", "warning disable_noop KEY"},
		"expired":             {`{default: "60", expires: "2026-01-01T00:00:00Z"}`, "noop", "warning disable_noop KEY"},
		"no number":           {"abc", "noop", ""},
		"a number":            {`"60"`, nil, ""},
		"disable in a window": {`{default: "60", overrides: [{window: "01:00-02:00", value: disable}]}`, "effective", ""},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			for _, key := range []string{retired, current} {
				_, _, doc := keyVerdictAt(t, map[string]string{
					"_defaults.yaml": "defaults:\n  " + current + ": disable\n",
					"ta.yaml":        "tenants:\n  ta:\n    " + key + ": " + tc.line + "\n",
				}, kvOutWindow)
				r := kvRow(t, doc, key)
				if r["file"] != "ta.yaml" || r["disable"] != tc.disable {
					t.Errorf("%s: %v, want disable %v, from ta.yaml", key, r, tc.disable)
				}
				other := map[string]string{retired: current, current: retired}[key]
				for _, r := range doc["tenants"].(map[string]any)["ta"].([]any) {
					if r.(map[string]any)["key"] == other {
						t.Errorf("%s written: a row for %s: %v", key, other, r)
					}
				}
				want := strings.Replace(tc.findings, "KEY", key, 1)
				if got := strings.Join(kvFindings(doc), ";"); got != want {
					t.Errorf("%s: findings %q, want %q", key, got, want)
				}
			}
		})
	}
}

// A current line the effective config names keeps its row, though the retired one beside
// it is what the root's `disable` is read on: a warning, as before the row of
// an unwritten one was left out — not an error of a key nothing reads.
func TestKeyVerdict_ARootDisableKeepsTheRowOfAWrittenLine(t *testing.T) {
	t.Parallel()
	_, _, doc := keyVerdictAt(t, map[string]string{
		"_defaults.yaml": "defaults:\n  mysql_threads_running: disable\n",
		"ta.yaml": "tenants:\n  ta:\n    mysql_cpu" + ": disable\n" +
			`    mysql_threads_running: {default: "60", expires: "2026-01-01T00:00:00Z"}` + "\n",
	}, kvOutWindow)
	const want = "warning disable_noop mysql_cpu;warning disable_noop mysql_threads_running"
	fs := kvFindings(doc)
	slices.Sort(fs)
	if got := strings.Join(fs, ";"); got != want {
		t.Errorf("findings %q, want %q", got, want)
	}
	for _, k := range []string{"mysql_cpu", "mysql_threads_running"} {
		if r := kvRow(t, doc, k); r["file"] != "ta.yaml" {
			t.Errorf("%s: %v, want from ta.yaml", k, r)
		}
	}
}

// The line served once the current spelling's has expired names the file it
// is in, the tenant's, when that file writes both. (Another file's has no row:
// TestKeyVerdict_ALayersSpellingChangesNoVerdict.)
func TestKeyVerdict_TheLineServedPastTheOthersExpiryNamesItsFile(t *testing.T) {
	t.Parallel()
	const root = "defaults:\n  mysql_threads_running: 80\n"
	const lapsed = `    mysql_threads_running: {default: "70", expires: "2026-01-01T00:00:00Z"}` + "\n"
	_, _, doc := keyVerdictAt(t, map[string]string{"_defaults.yaml": root,
		"g/ta.yaml": "tenants:\n  ta:\n    mysql_cpu: \"60\"\n" + lapsed}, kvOutWindow)
	if r := kvRow(t, doc, "mysql_cpu"); r["verdict"] != "read" || r["file"] != "g/ta.yaml" {
		t.Errorf("%v, want read, from g/ta.yaml", r)
	}
}

// One threshold written by the tenant and by a layer below it is judged the
// same whichever spelling each uses: when the tenant's line gives way to the
// layer's (expired, or null), its row reads what the layer's line is served as,
// and the name only the layer writes has no row.
func TestKeyVerdict_ALayersSpellingChangesNoVerdict(t *testing.T) {
	t.Parallel()
	const retired, current = "mysql_cpu", "mysql_threads_running"
	const expires = `, expires: "2026-01-01T00:00:00Z"}`
	layers := map[string]func(root, line string) map[string]string{
		"subtree": func(root, line string) map[string]string {
			return map[string]string{"_defaults.yaml": root, "g/_defaults.yaml": "defaults:\n  " + line}
		},
		"profile": func(root, line string) map[string]string {
			return map[string]string{"_defaults.yaml": root, "_profiles.yaml": "profiles:\n  p1:\n    " + line}
		},
		"root tenants": func(root, line string) map[string]string {
			return map[string]string{"_defaults.yaml": root + "tenants:\n  ta:\n    " + line}
		},
	}
	// The rows of the threshold and the findings, the spelling left out.
	judged := func(t *testing.T, files map[string]string) string {
		t.Helper()
		_, _, doc := keyVerdictAt(t, files, kvOutWindow)
		out := []string{fmt.Sprint("blocks ", doc["blocks"])}
		for _, row := range doc["tenants"].(map[string]any)["ta"].([]any) {
			r := row.(map[string]any)
			if key := strings.Replace(r["key"].(string), retired, current, 1); strings.HasPrefix(key, current) {
				out = append(out, fmt.Sprint(key, " ", r["verdict"], " ", r["severity"], " ", r["reason"], " ", r["disable"], " ", r["file"]))
			}
		}
		for _, f := range kvFindings(doc) {
			out = append(out, strings.Replace(f, retired, current, 1))
		}
		slices.Sort(out)
		return strings.Join(out, "\n")
	}
	for layer, files := range layers {
		for _, root := range []string{"80", "disable"} {
			for _, suffix := range []string{"", "_critical"} {
				for _, below := range []string{`"60"`, "disable", "abc", `{default: "60", overrides: [{window: "01:00-02:00", value: disable}]}`} {
					for _, own := range []string{`{default: "70"` + expires, "{default: disable" + expires, "null", "abc"} {
						t.Run(strings.Join([]string{layer, root, suffix, below, own}, "/"), func(t *testing.T) {
							t.Parallel()
							tree := func(belowKey, ownKey string) map[string]string {
								fs := files("defaults:\n  "+current+": "+root+"\n", belowKey+suffix+": "+below+"\n")
								fs["g/ta.yaml"] = "tenants:\n  ta:\n    _metadata: {owner: x}\n    " + ownKey + suffix + ": " + own + "\n"
								if layer == "profile" {
									fs["g/ta.yaml"] += "    _profile: p1\n"
								}
								return fs
							}
							want := judged(t, tree(current, current))
							for _, keys := range [][2]string{{current, retired}, {retired, current}} {
								if got := judged(t, tree(keys[0], keys[1])); got != want {
									t.Errorf("%s below, %s the tenant's:\n%s\nwant, both %s:\n%s", keys[0], keys[1], got, current, want)
								}
							}
						})
					}
				}
			}
		}
	}
}

// A tenant file writing both spellings writes no line in the other's place:
// each keeps its row, whatever the current one gives way to.
func TestKeyVerdict_BothSpellingsWrittenKeepTheirRows(t *testing.T) {
	t.Parallel()
	_, _, doc := keyVerdictAt(t, map[string]string{
		"_defaults.yaml":   "defaults:\n  mysql_threads_running: 80\n",
		"g/_defaults.yaml": "defaults:\n  mysql_threads_running: 60\n",
		"g/ta.yaml": "tenants:\n  ta:\n    mysql_cpu" + ": disable\n" +
			`    mysql_threads_running: {default: "70", expires: "2026-01-01T00:00:00Z"}` + "\n",
	}, kvOutWindow)
	if r := kvRow(t, doc, "mysql_cpu"); r["verdict"] != "read" || r["file"] != "g/ta.yaml" {
		t.Errorf("the line served: %v", r)
	}
	if r := kvRow(t, doc, "mysql_threads_running"); r["reason"] != "not_served" || r["file"] != "g/ta.yaml" {
		t.Errorf("the line past its expiry: %v, want not_served, from g/ta.yaml", r)
	}
}

// A root `tenants:` entry writing both spellings keeps the finding of the line
// it does not serve when the tenant's own line gives way to it, whichever
// spelling that one is in: the tree is refused, as without the tenant's line.
func TestKeyVerdict_BothSpellingsBelowAnExpiredLineAreStillRefused(t *testing.T) {
	t.Parallel()
	for _, key := range []string{"mysql_cpu", "mysql_threads_running"} {
		_, _, doc := keyVerdictAt(t, map[string]string{
			"_defaults.yaml": "defaults:\n  mysql_threads_running: 80\n" +
				"tenants:\n  ta:\n    mysql_threads_running: \"60\"\n    mysql_cpu" + ": \"65\"\n",
			"g/ta.yaml": "tenants:\n  ta:\n    " + key + `: {default: "70", expires: "2026-01-01T00:00:00Z"}` + "\n",
		}, kvOutWindow)
		if doc["blocks"] != true {
			t.Errorf("%s expired: not refused", key)
		}
		if r := kvRow(t, doc, "mysql_cpu"); r["reason"] != "shadowed" {
			t.Errorf("%s expired: the line not served: %v, want shadowed", key, r)
		}
		if r := kvRow(t, doc, "mysql_threads_running"); r["verdict"] != "read" {
			t.Errorf("%s expired: the line served: %v, want read", key, r)
		}
	}
}

// Two layers writing one threshold, the upper with a value the exporter does
// not serve: the lower line stays served, and the verdict is the same whichever
// spelling each layer uses. The refused value is the main gate's to report, in
// either spelling.
func TestKeyVerdict_ARefusedUpperLinesSpellingChangesNoVerdict(t *testing.T) {
	t.Parallel()
	const retired, current = "mysql_cpu", "mysql_threads_running"
	for _, root := range []string{"80", "disable"} {
		for _, suffix := range []string{"", "_critical"} {
			for _, shallow := range []string{`"60"`, "disable", "null", "{default: abc}"} {
				for _, deep := range []string{"abc", "[1, 2]", `""`, "{default: abc}", `{default: abc, expires: "2026-01-01T00:00:00Z"}`,
					`subtree {default: abc, expires: "2026-01-01T00:00:00Z"}`, `tenant {default: abc, expires: "2026-01-01T00:00:00Z"}`} {
					t.Run(strings.Join([]string{root, suffix, shallow, deep}, "/"), func(t *testing.T) {
						t.Parallel()
						judged := func(shallowKey, deepKey string) string {
							files := map[string]string{
								"_defaults.yaml":   "defaults:\n  " + current + ": " + root + "\n",
								"g/_defaults.yaml": "defaults:\n  " + shallowKey + suffix + ": " + shallow + "\n",
								"g/h/k/ta.yaml":    "tenants:\n  ta:\n    _metadata: {owner: x}\n",
							}
							value, tenant := strings.CutPrefix(deep, "tenant ")
							value, between := strings.CutPrefix(value, "subtree ")
							if tenant {
								files["g/h/k/ta.yaml"] += "    " + deepKey + suffix + ": " + value + "\n"
							} else {
								files["g/h/_defaults.yaml"] = "defaults:\n  " + deepKey + suffix + ": " + value + "\n"
							}
							if between { // the served line is the deepest one
								files["g/h/k/_defaults.yaml"] = "defaults:\n  " + shallowKey + suffix + ": {default: abc}\n"
							}
							_, _, doc := keyVerdictAt(t, files, kvOutWindow)
							out := []string{fmt.Sprint("blocks ", doc["blocks"])}
							for _, row := range doc["tenants"].(map[string]any)["ta"].([]any) {
								r := row.(map[string]any)
								if key := strings.Replace(r["key"].(string), retired, current, 1); strings.HasPrefix(key, current) {
									out = append(out, fmt.Sprint(key, " ", r["verdict"], " ", r["reason"], " ", r["disable"], " ", r["file"]))
								}
							}
							slices.Sort(out)
							return strings.Join(out, "\n")
						}
						want := judged(current, current)
						for _, keys := range [][2]string{{current, retired}, {retired, current}} {
							if got := judged(keys[0], keys[1]); got != want {
								t.Errorf("%s above %s:\n%s\nwant, both %s:\n%s", keys[0], keys[1], got, current, want)
							}
						}
					})
				}
			}
		}
	}
}

// Only a subtree level's refused line reads the other spelling's entry: the
// tenant's own line past its expiry, beside the one served in the same file,
// stays not served, whatever a subtree writes below it.
func TestKeyVerdict_ATenantsUnservedLineIsNotReadOnTheOther(t *testing.T) {
	t.Parallel()
	_, _, doc := keyVerdictAt(t, map[string]string{
		"_defaults.yaml":   "defaults:\n  mysql_threads_running: 80\n",
		"g/_defaults.yaml": "defaults:\n  mysql_cpu" + ": abc\n",
		"g/ta.yaml": "tenants:\n  ta:\n    mysql_cpu" + ": disable\n" +
			`    mysql_threads_running: {default: "60", expires: "2026-01-01T00:00:00Z"}` + "\n",
	}, kvOutWindow)
	if r := kvRow(t, doc, "mysql_threads_running"); r["reason"] != "not_served" || doc["blocks"] != true {
		t.Errorf("%v, blocks %v, want not_served and refused", r, doc["blocks"])
	}
}

// A row judged on the other spelling's entry carries that line's gate kind, and
// a lower line whose reading the upper row does not take keeps its findings.
func TestKeyVerdict_ALowerLinesFindingsAreKept(t *testing.T) {
	t.Parallel()
	_, _, doc := keyVerdictAt(t, map[string]string{
		"_defaults.yaml":     "defaults:\n  mysql_threads_running: 70\n",
		"g/_defaults.yaml":   "defaults:\n  'mysql_threads_running{db=\"a\"}': 60\n",
		"g/h/_defaults.yaml": "defaults:\n  'mysql_cpu" + "{db=\"a\"}': abc\n",
		"g/h/ta.yaml":        "tenants:\n  ta:\n    _metadata: {owner: x}\n",
	}, kvOutWindow)
	if r := kvRow(t, doc, `mysql_cpu{db="a"}`); r["reason"] != "undeliverable" || r["gate_kind"] != "subtree_default_undeliverable" || r["file"] != "g/h/_defaults.yaml" {
		t.Errorf("the refused line over an undeliverable one: %v", r)
	}
	_, _, doc = keyVerdictAt(t, map[string]string{
		"_defaults.yaml": "defaults:\n  mysql_threads_running: 80\ntenants:\n  ta:\n    mysql_cpu" + ": 60\n" +
			`    mysql_threads_running: {default: "60", overrides: [{window: "01:00-05:00", value: "50"}, {window: "02:00-03:00", value: "40"}]}` + "\n",
		"g/ta.yaml": "tenants:\n  ta:\n    mysql_cpu" + `: {default: abc, expires: "2026-01-01T00:00:00Z"}` + "\n",
	}, kvOutWindow)
	if r := kvRow(t, doc, "mysql_threads_running"); len(r["dead_entries"].([]any)) != 1 || doc["blocks"] != true {
		t.Errorf("the served line's covered window: %v, blocks %v", r, doc["blocks"])
	}
}

// A family key written the retired way that both reads `disable` itself and
// goes off with its base keeps the two marks on its row, as under the current
// spelling. The two reach the row in map order, so each tree holds many
// tenants: one run meets both orders.
func TestKeyVerdict_ARetiredFamilyKeyKeepsBothDisableMarks(t *testing.T) {
	const tenants = 64
	window := `{default: %s, overrides: [{window: "01:00-02:00", value: %s}]}`
	for _, tc := range []struct {
		name, family string
		tree         func(base, family string) map[string]string
	}{
		{"critical", "%s_critical", func(base, family string) map[string]string {
			return map[string]string{
				"_defaults.yaml": "defaults:\n  mysql_threads_running: 80\n",
				"g/_defaults.yaml": fmt.Sprintf("defaults:\n  %s: disable\n  %s: "+window+"\n",
					base, family, `"60"`, "disable"),
			}
		}},
		{"dimensional", `%s{db="a"}`, func(base, family string) map[string]string {
			return map[string]string{
				"_defaults.yaml": fmt.Sprintf("defaults:\n  mysql_threads_running: 80\ndimensions: {%s: [db]}\n", base),
				"g/_defaults.yaml": fmt.Sprintf("defaults:\n  %s: disable\n  '%s': "+window+"\n",
					base, family, "disable", `"50"`),
			}
		}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			marks := func(base string) (string, int) {
				family := fmt.Sprintf(tc.family, base)
				files := tc.tree(base, family)
				var ids strings.Builder
				ids.WriteString("tenants:\n")
				for i := range tenants {
					fmt.Fprintf(&ids, "  t%02d: {redis_memory: \"70\"}\n", i)
				}
				files["g/ids.yaml"] = ids.String()
				_, _, doc := keyVerdictAt(t, files, kvOutWindow)
				seen, rows := map[string]bool{}, 0
				for _, rs := range doc["tenants"].(map[string]any) {
					for _, r := range rs.([]any) {
						if row := r.(map[string]any); row["key"] == family {
							rows++
							seen[fmt.Sprintf("disable=%v with_base=%v", row["disable"], row["switched_off_with"] == base)] = true
						}
					}
				}
				if len(seen) != 1 {
					t.Errorf("%s: one line in every tenant reads %d ways: %v", family, len(seen), seen)
				}
				for m := range seen {
					return m, rows
				}
				return "", rows
			}
			current, n := marks("mysql_threads_running")
			if n != tenants || !strings.HasSuffix(current, "with_base=true") || strings.Contains(current, "<nil>") {
				t.Fatalf("current spelling: %d rows, %q; want both marks on every tenant's row", n, current)
			}
			if retired, n := marks("mysql_cpu"); n != tenants || retired != current {
				t.Errorf("retired spelling: %d rows, %q; want %q", n, retired, current)
			}
		})
	}
}

// A tenant writes one family key under both spellings and its base is off:
// the base it goes off with is named on the line the exporter keeps, whichever
// spelling that is, and not on the shadowed one.
func TestKeyVerdict_SwitchedOffWithIsOnTheKeptLine(t *testing.T) {
	const canon, retired = "mysql_threads_running", "mysql_cpu"
	for _, family := range []string{"%s_critical", `%s{db="a"}`} {
		for name, tc := range map[string]struct{ canonLine, retiredLine, kept string }{
			"retired kept": {`"abc"`, `"60"`, retired},
			"current kept": {`"60"`, `"70"`, canon},
			// Kept over the canonical line, then past its `expires:`.
			"retired kept, expired": {`"abc"`, `{default: "60", expires: "2026-01-01T00:00:00Z"}`, retired},
		} {
			t.Run(fmt.Sprintf(family, name), func(t *testing.T) {
				files := map[string]string{
					"_defaults.yaml": "defaults:\n  mysql_threads_running: 80\n  mysql_threads_running_critical: 95\n" +
						"  'mysql_threads_running{db=\"a\"}': 75\ndimensions: {mysql_threads_running: [db]}\n",
					"g/_defaults.yaml": "defaults:\n  mysql_threads_running: disable\n",
					"g/t.yaml": fmt.Sprintf("tenants:\n  ta:\n    '"+family+"': %s\n    '"+family+"': %s\n",
						canon, tc.canonLine, retired, tc.retiredLine),
				}
				_, _, doc := keyVerdictAt(t, files, kvOutWindow)
				rows := 0
				for _, r := range doc["tenants"].(map[string]any)["ta"].([]any) {
					row := r.(map[string]any)
					for _, base := range []string{canon, retired} {
						if row["key"] != fmt.Sprintf(family, base) {
							continue
						}
						rows++
						if kept := base == tc.kept; (row["reason"] != "shadowed") != kept ||
							(row["switched_off_with"] == canon) != kept || (row["switched_off_with"] == nil) == kept {
							t.Errorf("%s: reason %v, switched_off_with %v; want the mark on the %s line alone",
								row["key"], row["reason"], row["switched_off_with"], tc.kept)
						}
					}
				}
				if rows != 2 {
					t.Errorf("%d rows of the family key, want both lines", rows)
				}
			})
		}
	}
}

// served-values names the base on the tenant's one line of a family key too
// when that line is spelt the retired way and is past its `expires:` (the root
// value is the one served).
func TestServedValues_SwitchedOffWithIsOnAnExpiredRetiredLine(t *testing.T) {
	for _, base := range []string{"mysql_threads_running", "mysql_cpu"} {
		code, doc, _, stderr := servedWith(t, map[string]string{
			"_defaults.yaml":   "defaults:\n  mysql_threads_running: 80\n  mysql_threads_running_critical: 95\n",
			"g/_defaults.yaml": "defaults:\n  mysql_threads_running: {default: \"70\", overrides: [{window: \"01:00-02:00\", value: disable}]}\n",
			"g/t.yaml":         "tenants:\n  ta:\n    " + base + "_critical: {default: \"60\", expires: \"2026-01-01T00:00:00Z\"}\n",
		}, kvOutWindow, "--disable-effects")
		mustOK(t, code, stderr)
		if got := doc.Tenants["ta"].Keys[base+"_critical"].SwitchedOffWith; got != "mysql_threads_running" {
			t.Errorf("%s_critical: switched_off_with %q, want the base", base, got)
		}
	}
}
