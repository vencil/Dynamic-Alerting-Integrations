package main

// cardinality_rows_test.go — #3380: the cardinality check counts the
// user_threshold rows the exporter's resolver produces for a tenant (before
// its own max_metrics_per_tenant cut, at the busiest minute of the day), not
// the keys of the tenant's effective config.
//
// The oracle is /metrics: the user_threshold series of the tenant, gathered
// through the exporter's own collector (internal/scrape) over the same tree,
// with the cap lifted so no series is cut. The prediction is what
// buildCheckInput hands the guard (CheckInput.PredictedRowCounts).

import (
	"encoding/json"
	"fmt"
	"io"
	"log"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/vencil/threshold-exporter/internal/scrape"
	"github.com/vencil/threshold-exporter/pkg/config"
)

// metricsRows is the number of tenant's user_threshold series /metrics
// serves at at, gathered from cfg through the exporter's collector. With
// uncut the cap is lifted first (cfg itself is not modified).
func metricsRows(t *testing.T, cfg *config.ThresholdConfig, at time.Time, tenant string, uncut bool) int {
	t.Helper()
	if uncut {
		c := *cfg
		c.MaxMetricsPerTenant = -1
		cfg = &c
	}
	reg := prometheus.NewRegistry()
	scrape.Register(reg, scrape.NewCollectorWithHooks(staticSource{cfg, at}, scrape.Hooks{}), scrape.NewConfigMetrics())
	mfs, err := reg.Gather()
	if err != nil {
		t.Fatal(err)
	}
	n := 0
	for _, mf := range mfs {
		if mf.GetName() != "user_threshold" {
			continue
		}
		for _, m := range mf.GetMetric() {
			for _, lp := range m.GetLabel() {
				if lp.GetName() == "tenant" && lp.GetValue() == tenant {
					n++
				}
			}
		}
	}
	return n
}

// peakMetricsRows is the most user_threshold series of tenant /metrics
// serves (cap lifted) at any minute of fixedNow's UTC day.
func peakMetricsRows(t *testing.T, cfg *config.ThresholdConfig, tenant string) int {
	t.Helper()
	day := time.Date(fixedNow.Year(), fixedNow.Month(), fixedNow.Day(), 0, 0, 0, 0, time.UTC)
	peak := 0
	for _, m := range cfg.ScheduleCuts() {
		// Between two cuts no value changes (config.ScheduleCuts), so one
		// gather per cut is a gather of every minute.
		if n := metricsRows(t, cfg, day.Add(time.Duration(m)*time.Minute), tenant, true); n > peak {
			peak = n
		}
	}
	return peak
}

// predictedRows is what da-guard hands the cardinality check for tenant
// over the tree at dir, resolved at fixedNow.
func predictedRows(t *testing.T, dir, tenant string) int {
	t.Helper()
	scoped, err := config.ScopeEffective(dir, "", config.ScanOptions{}, fixedNow)
	if err != nil {
		t.Fatal(err)
	}
	in := checkInputOf(t, scoped, &flags{cardinalityLimit: 1}, fixedNow)
	n, ok := in.PredictedRowCounts[tenant]
	if !ok {
		t.Fatalf("no prediction for %s: %v", tenant, in.PredictedRowCounts)
	}
	return n
}

// builtinRows is the rows the built-in layer (#3832) adds to every tenant of
// a fixture whose root writes none of its keys: one per default-armed key.
// The counts below are the fixture's own plus these; the limits move with
// them, so "at the limit" and "over it" stay what each test says.
func builtinRows() int { return len(config.BuiltinDefaults()) }

func loadTree(t *testing.T, dir string) *config.ThresholdConfig {
	t.Helper()
	// #4263: the config answers for the instant the tests resolve at.
	cfg, pf, err := config.LoadDirAt(dir, log.New(io.Discard, "", 0), fixedNow)
	if err != nil || len(pf) > 0 {
		t.Fatalf("LoadDirAt: err=%v parseFailed=%v", err, pf)
	}
	return cfg
}

// cardinalityFixtureA is the #3380 report: the root declares one threshold;
// a subtree default the root does not declare is not delivered (its own
// error, subtree_default_undeliverable), so /metrics serves t1 one series.
var cardinalityFixtureA = map[string]string{
	"_defaults.yaml":         "defaults:\n  mysql_connections: 80\n",
	"finance/_defaults.yaml": "defaults:\n  redis_evicted_keys: 100\n",
	"finance/t1.yaml":        "tenants:\n  t1: {}\n",
}

func TestCardinality_PredictionIsWhatMetricsServes(t *testing.T) {
	t.Parallel()
	retired := "mysql_" + "cpu" // #1231 retired spelling (forbid-legacy-mysql-cpu-key)
	for _, tc := range []struct {
		name   string
		files  map[string]string
		tenant string
		want   int
	}{
		{name: "fixture A", files: cardinalityFixtureA, tenant: "t1", want: 1},
		{name: "critical key", files: map[string]string{
			"_defaults.yaml": "dimensions:\n  redis_keys: [db, db_re]\ndefaults:\n  mysql_connections: 80\n",
			"tx.yaml":        "tenants:\n  tx:\n    mysql_connections_critical: \"90\"\n",
		}, tenant: "tx", want: 2},
		{name: "dimensional keys, exact and regex", files: map[string]string{
			"_defaults.yaml": "dimensions:\n  redis_keys: [db, db_re]\ndefaults:\n  redis_keys: 5\n",
			"tx.yaml": "tenants:\n  tx:\n    redis_keys{db=\"db0\"}: \"10\"\n" +
				"    redis_keys{db=~\"db[0-9]+\"}: \"20\"\n",
		}, tenant: "tx", want: 3},
		// #1231: the twin is a series of its own on /metrics, so it counts.
		{name: "legacy twin", files: map[string]string{
			"_defaults.yaml": "dimensions:\n  redis_keys: [db, db_re]\ndefaults:\n  mysql_threads_running: 30\n",
			"tx.yaml":        "tenants:\n  tx:\n    " + retired + "_critical: \"90\"\n",
		}, tenant: "tx", want: 4},
		{name: "custom alerts", files: map[string]string{
			"_defaults.yaml": "dimensions:\n  redis_keys: [db, db_re]\ndefaults:\n  mysql_connections: 80\n",
			"tx.yaml": "tenants:\n  tx:\n    _custom_alerts:\n" +
				"      - {recipe: threshold, name: a, metric: m1, op: \">\", window: 5m, threshold: \"80\"}\n" +
				"      - {recipe: threshold, name: b, metric: m2, op: \">\", window: 5m, threshold: disable}\n" +
				"      - {recipe: threshold, name: c, metric: m3, op: \">\", window: 5m, threshold: \"1\"}\n",
		}, tenant: "tx", want: 3},
		{name: "disable", files: map[string]string{
			"_defaults.yaml": "dimensions:\n  redis_keys: [db, db_re]\ndefaults:\n  mysql_connections: 80\n  redis_keys: 5\n",
			"tx.yaml":        "tenants:\n  tx:\n    redis_keys: disable\n",
		}, tenant: "tx", want: 1},
		// fixedNow is 10:00, outside the window: the row the window adds
		// is still counted (the cut truncates at the busiest minute).
		{name: "schedule adds a row 02:00-04:00", files: map[string]string{
			"_defaults.yaml": "dimensions:\n  redis_keys: [db, db_re]\ndefaults:\n  mysql_connections: 80\n  redis_keys: 5\n",
			"tx.yaml": "tenants:\n  tx:\n    redis_keys:\n      default: disable\n" +
				"      overrides:\n        - window: \"02:00-04:00\"\n          value: \"7\"\n",
		}, tenant: "tx", want: 2},
		// Over the exporter's own cap: predicted before the cut.
		{name: "over max_metrics_per_tenant", files: map[string]string{
			"_defaults.yaml": "max_metrics_per_tenant: 2\ndimensions:\n  redis_keys: [db, db_re]\ndefaults:\n  m1: 1\n  m2: 2\n  m3: 3\n  m4: 4\n",
			"tx.yaml":        "tenants:\n  tx:\n    m1_critical: \"9\"\n",
		}, tenant: "tx", want: 5},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			dir := writeTree(t, tc.files)
			cfg := loadTree(t, dir)
			got := predictedRows(t, dir, tc.tenant)
			if served := peakMetricsRows(t, cfg, tc.tenant); got != served {
				t.Errorf("predicted %d rows, /metrics serves %d series (cap lifted, busiest minute)", got, served)
			}
			if want := tc.want + builtinRows(); got != want {
				t.Errorf("predicted %d rows, want %d", got, want)
			}
		})
	}
}

// The prediction ignores the exporter's own cut: /metrics keeps the cap's
// series of tx, the prediction is the 5 (plus the built-in rows) the tenant
// asks for.
func TestCardinality_OverTheExportersCapIsPredictedUncut(t *testing.T) {
	t.Parallel()
	limit, rows := 2+builtinRows(), 5+builtinRows()
	dir := writeTree(t, map[string]string{
		"_defaults.yaml": fmt.Sprintf("max_metrics_per_tenant: %d\ndefaults:\n  m1: 1\n  m2: 2\n  m3: 3\n  m4: 4\n", limit),
		"tx.yaml":        "tenants:\n  tx:\n    m1_critical: \"9\"\n",
	})
	if served := metricsRows(t, loadTree(t, dir), fixedNow, "tx", false); served != limit {
		t.Fatalf("control: /metrics serves %d series of tx, want %d (the exporter's cap)", served, limit)
	}
	code, stdout, stderr := runOnce(t, "--config-dir", dir, "--format", "md")
	if code != exitFindings || !strings.Contains(stdout, fmt.Sprintf("would produce %d user_threshold rows", rows)) ||
		!strings.Contains(stdout, "cardinality_exceeded") ||
		!strings.Contains(stdout, fmt.Sprintf("truncate them to its max_metrics_per_tenant of %d", limit)) {
		t.Errorf("exit = %d, want %d with %d rows over the cap of %d. stdout=%q stderr=%q", code, exitFindings, rows, limit, stdout, stderr)
	}
}

// End to end on fixture A: the one series t1 is served is not over a limit
// of 1 (before #3380: cardinality_exceeded, the subtree key counted as a
// row) and is no finding at a limit of 2 (before: cardinality_warning) —
// since #3832 each count and limit plus the built-in rows. The
// run's only error is the subtree key's own subtree_default_undeliverable,
// so the cardinality check adds no error and changes no exit code.
func TestCardinality_FixtureA_EndToEnd(t *testing.T) {
	t.Parallel()
	dir := writeTree(t, cardinalityFixtureA)
	type finding struct {
		Severity string `json:"severity"`
		Kind     string `json:"kind"`
		TenantID string `json:"tenant_id"`
		Message  string `json:"message"`
	}
	kinds := func(limit string) (int, map[string]string) {
		t.Helper()
		code, stdout, stderr := runOnce(t, "--config-dir", dir, "--cardinality-limit", limit, "--format", "json")
		var doc struct {
			Report struct {
				Findings []finding `json:"findings"`
			} `json:"report"`
		}
		if err := json.Unmarshal([]byte(stdout), &doc); err != nil {
			t.Fatalf("limit %s: %v\nstdout=%s\nstderr=%s", limit, err, stdout, stderr)
		}
		out := map[string]string{}
		for _, f := range doc.Report.Findings {
			out[f.Kind] = f.Severity
		}
		return code, out
	}
	at := func(n int) string { return strconv.Itoa(n + builtinRows()) } // #3832: plus the built-in rows
	baseCode, base := kinds("0")                                        // 0 = no cardinality check
	if base["subtree_default_undeliverable"] != "error" || len(base) != 1 || baseCode != exitFindings {
		t.Fatalf("control (limit 0): exit %d, findings %v; want exit %d with subtree_default_undeliverable only",
			baseCode, base, exitFindings)
	}
	code, got := kinds(at(1))
	if code != baseCode || got["cardinality_exceeded"] != "" || got["cardinality_warning"] != "warn" || len(got) != 2 {
		t.Errorf("limit 1: exit %d, findings %v; want exit %d, the control's findings plus a cardinality_warning (1 row = 100%% of 1)",
			code, got, baseCode)
	}
	// Twice t1's rows: below the warn tier (0.8), as 1 row at a limit of 2
	// was before the built-in rows.
	code, got = kinds(strconv.Itoa(2 * (1 + builtinRows())))
	if code != baseCode || len(got) != 1 {
		t.Errorf("limit of twice the rows: exit %d, findings %v; want the control's (no cardinality finding)", code, got)
	}
}

// Exit 0 end to end: the same shape with the subtree key declared at the
// root, so nothing else is reported. Two rows at a limit of 2 is the warn
// tier (100%), which does not change the exit code.
func TestCardinality_DeclaredSubtreeKey_ExitsZero(t *testing.T) {
	t.Parallel()
	dir := writeTree(t, map[string]string{
		"_defaults.yaml":         "defaults:\n  mysql_connections: 80\n  redis_evicted_keys: 50\n",
		"finance/_defaults.yaml": "defaults:\n  redis_evicted_keys: 100\n",
		"finance/t1.yaml":        "tenants:\n  t1: {}\n",
	})
	rows := 2 + builtinRows() // #3832: plus the built-in rows
	if served := metricsRows(t, loadTree(t, dir), fixedNow, "t1", true); served != rows {
		t.Fatalf("control: /metrics serves %d series of t1, want %d", served, rows)
	}
	code, stdout, stderr := runOnce(t, "--config-dir", dir, "--cardinality-limit", strconv.Itoa(rows), "--format", "md")
	if code != exitOK || strings.Contains(stdout, "cardinality_exceeded") {
		t.Errorf("exit = %d, want %d. stdout=%q stderr=%q", code, exitOK, stdout, stderr)
	}
	code, stdout, _ = runOnce(t, "--config-dir", dir, "--cardinality-limit", strconv.Itoa(rows-1), "--format", "md")
	if code != exitFindings || !strings.Contains(stdout, fmt.Sprintf("would produce %d user_threshold rows", rows)) {
		t.Errorf("must-trigger: limit %d exit = %d, want %d with %d rows: %q", rows-1, code, exitFindings, rows, stdout)
	}
}

// A scoped run predicts its in-scope tenants only, each at the count the
// whole tree's table gives it (config.PeakTenantRowCounts) and /metrics
// serves; a tenant outside --scope has no entry.
func TestCardinality_ScopedRunPredictsInScopeTenantsAsTheWholeTree(t *testing.T) {
	t.Parallel()
	dir := writeTree(t, map[string]string{
		"_defaults.yaml": "dimensions:\n  redis_keys: [db, db_re]\ndefaults:\n  mysql_connections: 80\n  redis_keys: 5\n",
		"a/ta.yaml": "tenants:\n  ta:\n    redis_keys:\n      default: disable\n" +
			"      overrides:\n        - window: \"02:00-04:00\"\n          value: \"7\"\n",
		"a/tb.yaml": "tenants:\n  tb:\n    mysql_connections_critical: \"90\"\n",
		"b/tc.yaml": "tenants:\n  tc:\n    redis_keys{db=\"db0\"}: \"10\"\n",
	})
	cfg := loadTree(t, dir)
	whole := cfg.PeakTenantRowCounts(fixedNow)
	scoped, err := config.ScopeEffective(dir, "a", config.ScanOptions{}, fixedNow)
	if err != nil {
		t.Fatal(err)
	}
	got := checkInputOf(t, scoped, &flags{cardinalityLimit: 1}, fixedNow).PredictedRowCounts
	if len(got) != 2 {
		t.Fatalf("predicted %v, want exactly ta and tb (tc is outside --scope a)", got)
	}
	for _, id := range []string{"ta", "tb"} {
		if got[id] != whole[id] {
			t.Errorf("%s: scoped %d, whole tree %d", id, got[id], whole[id])
		}
		if served := peakMetricsRows(t, cfg, id); got[id] != served {
			t.Errorf("%s: predicted %d, /metrics serves %d", id, got[id], served)
		}
	}
	// tb: mysql_connections, its critical, redis_keys — each plus the
	// built-in rows (#3832).
	if b := builtinRows(); got["ta"] != 2+b || got["tb"] != 3+b {
		t.Errorf("predicted %v, want ta %d, tb %d", got, 2+b, 3+b)
	}
}

// Several tenants, each with its own schedule: each is predicted at its own
// busiest minute, and each prediction is the most series /metrics serves it
// at any minute of the day.
func TestCardinality_EachTenantAtItsOwnBusiestMinute(t *testing.T) {
	t.Parallel()
	dir := writeTree(t, map[string]string{
		"_defaults.yaml": "defaults:\n  mysql_connections: 80\n  redis_keys: 5\n",
		// 02:00-04:00: redis_keys on (2 rows), else off (1).
		"ta.yaml": "tenants:\n  ta:\n    redis_keys:\n      default: disable\n" +
			"      overrides:\n        - window: \"02:00-04:00\"\n          value: \"7\"\n",
		// 22:00-06:00: a critical row (3 rows), else 2.
		"tb.yaml": "tenants:\n  tb:\n    mysql_connections_critical:\n      default: disable\n" +
			"      overrides:\n        - window: \"22:00-06:00\"\n          value: \"95\"\n",
		// 09:00-17:00: both thresholds off (0 rows), else 2 — the peak is
		// outside the window.
		"tc.yaml": "tenants:\n  tc:\n    mysql_connections:\n      default: \"70\"\n" +
			"      overrides:\n        - window: \"09:00-17:00\"\n          value: disable\n" +
			"    redis_keys:\n      default: \"6\"\n" +
			"      overrides:\n        - window: \"09:00-17:00\"\n          value: disable\n",
	})
	cfg := loadTree(t, dir)
	b := builtinRows() // #3832: every count plus the built-in rows
	for id, want := range map[string]int{"ta": 2 + b, "tb": 3 + b, "tc": 2 + b} {
		got := predictedRows(t, dir, id)
		if served := peakMetricsRows(t, cfg, id); got != served {
			t.Errorf("%s: predicted %d, /metrics serves at most %d", id, got, served)
		}
		if got != want {
			t.Errorf("%s: predicted %d, want %d", id, got, want)
		}
	}
	// fixedNow (10:00) is inside tc's window: /metrics serves it none of
	// its own series then (only the built-in ones), and the prediction still
	// counts its busiest minute.
	if n := metricsRows(t, cfg, fixedNow, "tc", true); n != b {
		t.Errorf("control: /metrics serves tc %d series at 10:00, want %d (the built-in rows)", n, b)
	}
}

// `expires:` is read at the run's instant: a time-boxed "disable" keeps the
// default's row off until it expires. Before and after, the prediction is
// what /metrics serves at that instant.
func TestCardinality_ExpiresIsReadAtTheRunsInstant(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name    string
		expires time.Time
		want    int
	}{
		{"before expiry", fixedNow.Add(48 * time.Hour), 1},
		{"after expiry", fixedNow.Add(-48 * time.Hour), 2},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			dir := writeTree(t, map[string]string{
				"_defaults.yaml": "defaults:\n  mysql_connections: 80\n  redis_keys: 5\n",
				"tx.yaml": "tenants:\n  tx:\n    redis_keys:\n      default: disable\n" +
					"      expires: \"" + tc.expires.Format(time.RFC3339) + "\"\n      reason: drill\n",
			})
			got := predictedRows(t, dir, "tx")
			if served := metricsRows(t, loadTree(t, dir), fixedNow, "tx", true); got != served {
				t.Errorf("predicted %d, /metrics serves %d at the same instant", got, served)
			}
			if want := tc.want + builtinRows(); got != want {
				t.Errorf("predicted %d, want %d", got, want)
			}
		})
	}
}

// An explicit --cardinality-limit below the exporter's own cap is a budget:
// the finding says the exporter truncates none of the rows (#3380).
func TestCardinality_ExplicitLimitBelowTheExportersCapSaysNoTruncation(t *testing.T) {
	t.Parallel()
	dir := writeTree(t, map[string]string{
		"_defaults.yaml": "defaults:\n  m1: 1\n  m2: 2\n  m3: 3\n",
		"tx.yaml":        "tenants:\n  tx: {}\n",
	})
	code, stdout, stderr := runOnce(t, "--config-dir", dir, "--cardinality-limit", "2", "--format", "md")
	if code != exitFindings || !strings.Contains(stdout, "exceeds the per-tenant cardinality limit of 2") ||
		!strings.Contains(stdout, "max_metrics_per_tenant (500) truncates none of them") ||
		strings.Contains(stdout, "truncate them") {
		t.Errorf("exit = %d, want %d: over the budget, not truncated by the cap of 500. stdout=%q stderr=%q",
			code, exitFindings, stdout, stderr)
	}
}

// A --cardinality-limit above the exporter's own cap does not hide the cut:
// rows over the root max_metrics_per_tenant are cardinality_exceeded whatever
// the budget, and rows within it follow the budget (#3380).
func TestCardinality_RaisedLimitStillReportsTheExportersCut(t *testing.T) {
	t.Parallel()
	// #3832: the cap moves with the built-in rows, so ty stays exactly at it
	// and tx one over.
	limit := 3 + builtinRows()
	dir := writeTree(t, map[string]string{
		"_defaults.yaml": fmt.Sprintf("max_metrics_per_tenant: %d\ndefaults:\n  m1: 1\n  m2: 2\n  m3: 3\n  m4: 4\n", limit),
		"tx.yaml":        "tenants:\n  tx: {}\n",
		"ty.yaml":        "tenants:\n  ty:\n    m4: disable\n",
	})
	code, stdout, stderr := runOnce(t, "--config-dir", dir, "--cardinality-limit", "100", "--format", "json")
	if code != exitFindings {
		t.Fatalf("exit = %d, want %d. stdout=%q stderr=%q", code, exitFindings, stdout, stderr)
	}
	var doc struct {
		Report struct {
			Findings []struct {
				Kind     string `json:"kind"`
				TenantID string `json:"tenant_id"`
				Message  string `json:"message"`
			} `json:"findings"`
		} `json:"report"`
	}
	if err := json.Unmarshal([]byte(stdout), &doc); err != nil {
		t.Fatal(err)
	}
	if len(doc.Report.Findings) != 1 {
		t.Fatalf("findings %+v, want one (tx; ty's %d rows are within the exporter's cap of %d)", doc.Report.Findings, limit, limit)
	}
	f := doc.Report.Findings[0]
	if f.TenantID != "tx" || f.Kind != "cardinality_exceeded" ||
		!strings.Contains(f.Message, fmt.Sprintf("within the per-tenant cardinality limit of 100 but over the exporter's own max_metrics_per_tenant of %d; the exporter would silently truncate them to %d", limit, limit)) {
		t.Errorf("finding %+v, want tx cardinality_exceeded naming the cut to %d and the budget of 100", f, limit)
	}
	if served := metricsRows(t, loadTree(t, dir), fixedNow, "tx", false); served != limit {
		t.Errorf("control: /metrics serves tx %d series, want %d (cut from %d)", served, limit, limit+1)
	}
}
