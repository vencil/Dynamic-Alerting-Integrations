package main

// The HELP of every family on /metrics is a contract for the operator who
// reads it: what the series measures, when it is observed, how to read the
// value and which alert fires on it. What it must not carry is the history of
// how it got there, or names only this source tree knows:
//
//   - a version or delivery label (a release number, a planning label such as
//     a wave letter and number, deliveryMarker);
//   - an issue or tracking reference (issueRef); ADR-NNN stays, it is a
//     published document the operator can open;
//   - an unexported Go identifier this module declares: a lowerCamel word the
//     operator cannot look up anywhere (snake_case config keys are fine);
//   - CJK text: the exposition is English.
//
// The HELPs are read off the descriptors the exporter really builds, not off
// the source: some are composed at run time (the blast-radius labels, the
// not-served reasons). The config metrics answer Describe; the collector is
// unchecked (its Describe sends nothing), so it is collected over fixtures
// that make every one of its families emit. pkg/metricdecl's list of the
// families this module constructs is the completeness check: a family the
// fixtures stop reaching fails here instead of going unread.

import (
	"io"
	"log"
	"path/filepath"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"testing"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/vencil/threshold-exporter/internal/scrape"
	"github.com/vencil/threshold-exporter/pkg/config"
)

// helpVersionMarker matches a release number (v2.8.0, 1.2.0+, v2.3) or a
// planning label (A-8d, B-3, D-A, Phase 2, S3a).
var helpVersionMarker = regexp.MustCompile(
	`\bv?[0-9]+\.[0-9]+\.[0-9]+\+?|\bv[0-9]+\.[0-9]+\b|\b[A-Z]-(?:[0-9]+[a-z]?|[A-Z])\b|\bPhase [0-9]+\b|\bS[0-9]+[a-z]\b`)

// helpCJK matches Han, kana, Hangul and CJK / full-width punctuation.
var helpCJK = regexp.MustCompile(`[\p{Han}\p{Hiragana}\p{Katakana}\p{Hangul}\x{3000}-\x{303F}\x{FF00}-\x{FFEF}]`)

// descFields reads the family name and help out of Desc.String(), which
// writes both as Go-quoted strings, name first.
var descFields = regexp.MustCompile(`^Desc\{fqName: ("(?:[^"\\]|\\.)*"), help: ("(?:[^"\\]|\\.)*"),`)

func descNameHelp(t *testing.T, d *prometheus.Desc) (string, string) {
	t.Helper()
	m := descFields.FindStringSubmatch(d.String())
	if m == nil {
		t.Fatalf("harness: cannot read name/help from %s; Desc.String's format changed, fix descFields", d)
	}
	name, err := strconv.Unquote(m[1])
	if err != nil {
		t.Fatalf("harness: name of %s: %v", d, err)
	}
	help, err := strconv.Unquote(m[2])
	if err != nil {
		t.Fatalf("harness: help of %s: %v", d, err)
	}
	return name, help
}

// helpFixtures are configs that, between them, make every family of the
// collector emit at least one series.
func helpFixtures(t *testing.T) []*ThresholdConfig {
	t.Helper()
	return []*ThresholdConfig{
		{
			// user_threshold, da_tenant_metrics_over_limit (3 rows against a cap of 2)
			Defaults:            map[string]float64{"metric_a": 1, "metric_b": 2, "metric_c": 3},
			Tenants:             map[string]map[string]ScheduledValue{"tenant-a": {}},
			MaxMetricsPerTenant: 2,
		},
		{
			// user_state_filter, user_silent_mode, user_severity_dedup,
			// tenant_metadata_info, da_custom_alert_parse_errors,
			// user_slo_objective, tenant_expected_exporter, da_partition_owner,
			// da_tenant_namespace, da_expected_cluster
			Defaults: map[string]float64{"mysql_connections": 80},
			Clusters: config.Clusters{"edge-1"},
			Tenants: map[string]map[string]ScheduledValue{
				"tenant-a": {
					"mysql_connections":   SV("90"),
					"_silent_mode":        SV("critical"),
					"_severity_dedup":     SV("enable"),
					"_metadata":           SVYAML("owner: team-a\ntier: gold"),
					"_custom_alerts":      SVYAML("- {recipe: slo_burn_rate, name: avail, metric: err_total, denominator_metric: req_total, objective: \"99.9\"}\n"),
					"_expected_exporters": SVYAML("[kafka]\n"),
					"_partition_owners":   SVYAML("- {db_name: ORCL, label: tablespace, value: APP_B, tenant: tenant-b}\n"),
				},
				"tenant-b": {"mysql_connections": SV("70")},
			},
			StateFilters: map[string]StateFilter{
				"container_crashloop": {Reasons: []string{"CrashLoopBackOff"}, Severity: "critical"},
			},
		},
		{
			// da_config_event (an expired silence)
			Defaults: map[string]float64{},
			Tenants: map[string]map[string]ScheduledValue{
				"tenant-a": {"_silent_mode": SVYAML("target: warning\nexpires: \"2020-01-01T00:00:00Z\"\n")},
			},
		},
		// da_config_deprecated_keys
		decodedYAML(t, "defaults:\n  mysql_threads_running: 80\n"+
			"tenants:\n  tenant-a:\n    "+retiredBase+": \"60\"\n"),
		{
			// user_threshold_unset
			Defaults:          map[string]float64{"container_cpu": 80},
			OptionalOverrides: []string{"oracle_wait_time_rate"},
			StateFilters:      map[string]StateFilter{config.UnsetThresholdsFilter: {DefaultState: "disable"}},
			Tenants: map[string]map[string]ScheduledValue{
				"tenant-a": {"_state_unset_thresholds": SVYAML("enable")},
			},
		},
	}
}

// servedHelps returns family name → HELP for every family the exporter's
// registry carries: the config metrics by Describe, the collector by Collect
// over helpFixtures. A family whose HELP differs between two descriptors is
// reported.
func servedHelps(t *testing.T) map[string]string {
	t.Helper()
	out := map[string]string{}
	add := func(d *prometheus.Desc) {
		name, help := descNameHelp(t, d)
		if prev, ok := out[name]; ok && prev != help {
			t.Errorf("%s: two descriptors carry different HELP:\n  %q\n  %q", name, prev, help)
			return
		}
		out[name] = help
	}
	dch := make(chan *prometheus.Desc, 64)
	go func() {
		for _, c := range scrape.NewConfigMetrics().Collectors() {
			c.Describe(dch)
		}
		// The runtime collector main adds with -shard-owner-status.
		newShardOwnerGauge(filepath.Join(t.TempDir(), "absent"), log.New(io.Discard, "", 0)).Describe(dch)
		close(dch)
	}()
	for d := range dch {
		add(d)
	}
	for _, cfg := range helpFixtures(t) {
		mch := make(chan prometheus.Metric, 64)
		go func() {
			NewThresholdCollector(newTestManager(cfg)).Collect(mch)
			close(mch)
		}()
		for m := range mch {
			add(m.Desc())
		}
	}
	return out
}

// lowerCamelWords are the words of camelWord that starts lower-case: the shape
// of an unexported Go identifier.
func lowerCamelWords(s string) []string {
	var out []string
	for _, w := range camelWord.FindAllString(s, -1) {
		if w[0] >= 'a' && w[0] <= 'z' {
			out = append(out, w)
		}
	}
	return out
}

// helpViolations returns, for one HELP, each rule it breaks with the text
// that broke it.
func helpViolations(help string, declared map[string]bool) []string {
	var out []string
	for _, m := range helpVersionMarker.FindAllString(help, -1) {
		out = append(out, "version or planning label "+strconv.Quote(m))
	}
	for _, m := range deliveryMarker.FindAllString(help, -1) {
		out = append(out, "delivery marker "+strconv.Quote(m))
	}
	for _, m := range issueRef.FindAllString(help, -1) {
		out = append(out, "issue reference "+strconv.Quote(m))
	}
	for _, w := range lowerCamelWords(help) {
		if declared[w] {
			out = append(out, "unexported Go identifier "+strconv.Quote(w))
		}
	}
	if m := helpCJK.FindAllString(help, -1); len(m) > 0 {
		out = append(out, "CJK text "+strconv.Quote(strings.Join(m, "")))
	}
	return out
}

func TestMetricHelpIsAnOperatorContract(t *testing.T) {
	t.Parallel()
	helps := servedHelps(t)

	t.Run("every constructed family is read", func(t *testing.T) {
		t.Parallel()

		src := collectSourceMetrics(t)
		if len(src) == 0 {
			t.Fatal("pkg/metricdecl found no family; its walk broke")
		}
		var missing []string
		for name := range src {
			if _, ok := helps[name]; !ok {
				missing = append(missing, name)
			}
		}
		sort.Strings(missing)
		for _, name := range missing {
			t.Errorf("%s is constructed in this module but no fixture made it emit, so its HELP "+
				"went unchecked: extend helpFixtures", name)
		}
		t.Logf("read %d families; pkg/metricdecl lists %d", len(helps), len(src))
		if len(helps) < len(src) {
			t.Errorf("read %d families, pkg/metricdecl lists %d", len(helps), len(src))
		}
	})

	t.Run("no history or internal names", func(t *testing.T) {
		t.Parallel()

		declared := scanModuleComments(t, exporterModuleRoot(t)).declared
		names := make([]string, 0, len(helps))
		for name := range helps {
			names = append(names, name)
		}
		sort.Strings(names)
		for _, name := range names {
			for _, v := range helpViolations(helps[name], declared) {
				t.Errorf("%s: HELP carries %s; write what the series means to the operator, "+
					"and keep history in the commit body", name, v)
			}
		}
	})
}

// The rules hit what they are for and leave a contract alone.
func TestMetricHelpViolations(t *testing.T) {
	t.Parallel()
	declared := map[string]bool{"diffAndReload": true}
	for _, tc := range []struct {
		help string
		want int
	}{
		{"Duration of one conf.d tree scan (ADR-200). Read max_metrics_per_tenant and merged_hash.", 0},
		{"Count of reloads (v2.8.0 A-8d).", 2},
		{"Flag. v1.2.0+", 1},
		{"Feeds the Phase 2 SLO sign-off (B-3).", 2},
		{"Count of failures (#1234, TRK-56).", 2},
		{"Duration of diffAndReload.", 1},
		{"Duration of tenantLookup.", 0}, // lowerCamel, but nothing here declares it
		{"Custom alerts (ADR-105 能力 B).", 1},
		{"Merged in PR-3.", 1},
	} {
		if got := helpViolations(tc.help, declared); len(got) != tc.want {
			t.Errorf("helpViolations(%q) = %v, want %d", tc.help, got, tc.want)
		}
	}
}
