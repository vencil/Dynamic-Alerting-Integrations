package main

// #2115: `da-guard served-values` exits 2 when its private Gather of the
// collector's series fails, on the premise that the real /metrics then fails
// the whole scrape. This pins that premise against the real handler, and
// (#2031) which shapes no longer reach it.

import (
	"io"
	"net/http"
	"net/http/httptest"
	"path/filepath"
	"strings"
	"testing"

	"github.com/vencil/threshold-exporter/internal/testutil"
	"github.com/vencil/threshold-exporter/pkg/config"
)

func scrapeTree(t *testing.T, tenantYAML string) (int, string) {
	t.Helper()
	return scrapeTreeWith(t, "dimensions:\n  redis_queue_length: [q, q_re]\ndefaults:\n  mysql_connections: 80\noptional_overrides:\n  - redis_queue_length\n", tenantYAML)
}

func scrapeTreeWith(t *testing.T, defaultsYAML, tenantYAML string) (int, string) {
	t.Helper()
	tmp := t.TempDir()
	testutil.WriteTree(t, tmp, map[string]string{
		"conf.d/_defaults.yaml": defaultsYAML,
		"conf.d/tenant-a.yaml":  tenantYAML,
	})
	cfg, _, err := config.LoadDirAt(filepath.Join(tmp, "conf.d"), nil, fixedNow)
	if err != nil {
		t.Fatal(err)
	}
	collector := NewThresholdCollector(newTestManager(cfg))
	srv := httptest.NewServer(collector.MetricsHandler())
	defer srv.Close()
	resp, err := http.Get(srv.URL)
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	body, _ := io.ReadAll(resp.Body)
	return resp.StatusCode, string(body)
}

func TestMetrics_TwoKeysOneSeries_FailsTheScrape(t *testing.T) {
	t.Parallel()
	// `X: "n:critical"` and `X_critical` both emit severity="critical" for X.
	code, body := scrapeTree(t, "tenants:\n  tenant-a:\n"+
		"    mysql_connections: \"70:critical\"\n    mysql_connections_critical: 95\n")
	if code != http.StatusInternalServerError {
		t.Fatalf("status = %d, want 500 (the premise of served-values' duplicate check); body:\n%s", code, body)
	}
	if !strings.Contains(body, "was collected before with the same name and label values") {
		t.Errorf("500 for another reason than a duplicate series:\n%s", body)
	}
}

func TestMetrics_RegexAndExactLabelOfTheSameName_FailsTheScrape(t *testing.T) {
	t.Parallel()
	// A regex label `q` is exported as `q_re`, so it collides with an exact
	// label spelled `q_re`.
	code, body := scrapeTree(t, "tenants:\n  tenant-a:\n"+
		"    redis_queue_length{q=~\"a\"}: 2\n    redis_queue_length{q_re=\"a\"}: 3\n")
	if code != http.StatusInternalServerError {
		t.Fatalf("status = %d, want 500; body:\n%s", code, body)
	}
}

func TestMetrics_Control_NoDuplicate_Serves(t *testing.T) {
	t.Parallel()
	code, body := scrapeTree(t, "tenants:\n  tenant-a:\n"+
		"    mysql_connections: \"70:critical\"\n    redis_queue_length{q=~\"a\"}: 2\n")
	if code != http.StatusOK {
		t.Fatalf("status = %d, want 200; body:\n%s", code, body)
	}
}

// #2031: two expired overrides whose da_config_event reasons render alike
// (`container_cpu` with reason `a: b`, `container_cpu: a` with reason `b`)
// used to be one series and failed the scrape; the metric_key label tells
// them apart.
func TestMetrics_ConfigEventSameReasonText_TwoSeries(t *testing.T) {
	t.Parallel()
	code, body := scrapeTreeWith(t,
		"defaults:\n  mysql_connections: 80\n  container_cpu: 75\n  \"container_cpu: a\": 50\n",
		"tenants:\n  tenant-a:\n    container_cpu:\n      default: \"95\"\n      expires: \"2026-06-01T00:00:00Z\"\n      reason: \"a: b\"\n"+
			"    \"container_cpu: a\":\n      default: \"96\"\n      expires: \"2026-06-01T00:00:00Z\"\n      reason: \"b\"\n")
	if code != http.StatusOK {
		t.Fatalf("status = %d, want 200; body:\n%s", code, body)
	}
	for _, want := range []string{
		`da_config_event{event="threshold_expired",metric_key="container_cpu",reason="container_cpu: a: b",target_severity="",tenant="tenant-a"} 1`,
		`da_config_event{event="threshold_expired",metric_key="container_cpu: a",reason="container_cpu: a: b",target_severity="",tenant="tenant-a"} 1`,
	} {
		if !strings.Contains(body, want) {
			t.Errorf("missing %s; body:\n%s", want, body)
		}
	}
}

// #2031: two spellings of one dimensional key — labels in another order,
// or quoted differently — are one threshold, in one file or across layers:
// one series, the winning layer's value, 200.
func TestMetrics_DimensionalKeySpellings_OneSeries(t *testing.T) {
	t.Parallel()
	for name, tc := range map[string]struct {
		defaults, tenant string
		want             string
	}{
		"label order, one file": {"dimensions:\n  pg_connections: [env, r]\n  redis_queue_length: [priority, queue]\ndefaults:\n  redis_queue_length: 10\n",
			"tenants:\n  tenant-a:\n    'redis_queue_length{queue=\"a\", priority=\"high\"}': 5\n" +
				"    'redis_queue_length{priority=\"high\", queue=\"a\"}': 6\n",
			`user_threshold{component="redis",metric="queue_length",priority="high",queue="a",severity="warning",tenant="tenant-a"} 6`},
		"quotes, one file": {"dimensions:\n  pg_connections: [env, r]\n  redis_queue_length: [priority, queue]\ndefaults:\n  redis_queue_length: 10\n",
			"tenants:\n  tenant-a:\n    'redis_queue_length{queue=\"a\"}': 5\n    \"redis_queue_length{queue='a'}\": 6\n",
			`user_threshold{component="redis",metric="queue_length",queue="a",severity="warning",tenant="tenant-a"} 5`},
		"label order, profile and tenant": {"dimensions:\n  pg_connections: [env, r]\n  redis_queue_length: [priority, queue]\ndefaults:\n  pg_connections: 100\nprofiles:\n  std:\n    'pg_connections{r=\"x\",env=\"prod\"}': 30\n",
			"tenants:\n  tenant-a:\n    _profile: std\n    'pg_connections{env=\"prod\",r=\"x\"}': 31\n",
			`user_threshold{component="pg",env="prod",metric="connections",r="x",severity="warning",tenant="tenant-a"} 31`},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			code, body := scrapeTreeWith(t, tc.defaults, tc.tenant)
			if code != http.StatusOK {
				t.Fatalf("status = %d, want 200; body:\n%s", code, body)
			}
			if !strings.Contains(body, tc.want) {
				t.Errorf("want %s; body:\n%s", tc.want, body)
			}
		})
	}
}

// platformSeries is the samples of the series the platform serves for
// tenants (`user_*`), one per line: a scrape body without the Go runtime and
// process collectors, whose values no test controls.
func platformSeries(body string) string {
	var out []string
	for _, line := range strings.Split(body, "\n") {
		if strings.HasPrefix(line, "user_") {
			out = append(out, line)
		}
	}
	return strings.Join(out, "\n")
}

// A runtime sample that happens to carry a test's value is not the
// platform's series (#3302: `go_goroutines 200` read as a served `} 200`).
func TestPlatformSeries_KeepsOnlyTheTenantSeries(t *testing.T) {
	t.Parallel()
	body := "# TYPE go_goroutines gauge\ngo_goroutines 200\nprocess_open_fds 200\n" +
		`user_threshold{severity="warning",tenant="tenant-a"} 100` + "\n" +
		`da_custom_alert_parse_errors{tenant="tenant-a"} 1` + "\n"
	got := platformSeries(body)
	if want := `user_threshold{severity="warning",tenant="tenant-a"} 100`; got != want {
		t.Fatalf("platformSeries = %q, want %q", got, want)
	}
}

// #2031: a `_custom_alerts` entry repeating an earlier entry's series — a
// custom alert with the same name and shape, or a slo_burn_rate alert of the
// same shape (one user_slo_objective) — is dropped: 200, the first entry's
// series, and the drop counted on da_custom_alert_parse_errors.
func TestMetrics_CustomAlertDuplicateSeries_DropsTheLaterEntry(t *testing.T) {
	t.Parallel()
	const thr = "recipe: threshold, metric: qd, op: \">\", window: 5m"
	for name, tc := range map[string]struct {
		list, want, dropped string
	}{
		// #3112: another name or mode is still the shape and severity the
		// pack's one shared rule joins on — two of them fail that rule for
		// every tenant of the shape.
		"same shape and severity, another name": {
			"      - {" + thr + ", name: q_high, threshold: \"100:warning\"}\n" +
				"      - {" + thr + ", name: q_other, threshold: \"200:warning\"}\n",
			`name="q_high",recipe_id=`, `name="q_other"`},
		"same shape and severity, another mode": {
			"      - {" + thr + ", name: q_high, threshold: \"100:warning\"}\n" +
				"      - {" + thr + ", name: q_quiet, threshold: \"200:warning\", mode: silent}\n",
			`name="q_high",recipe_id=`, `name="q_quiet"`},
		"same name and shape": {
			"      - {recipe: threshold, name: q_high, metric: qd, op: \">\", window: 5m, threshold: \"100:warning\"}\n" +
				"      - {recipe: threshold, name: q_high, metric: qd, op: \">\", window: 5m, threshold: \"200:warning\"}\n",
			// The series' own labels, not a bare `} 200`: a process-global
			// histogram that the package's parallel tests fill can reach 200.
			`severity="warning",tenant="tenant-a"} 100`, `severity="warning",tenant="tenant-a"} 200`},
		"slo, same shape": {
			"      - {recipe: slo_burn_rate, name: avail1, metric: err_total, denominator_metric: req_total, objective: \"99.9\"}\n" +
				"      - {recipe: slo_burn_rate, name: avail2, metric: err_total, denominator_metric: req_total, objective: \"99.5\"}\n",
			`tenant="tenant-a"} 99.9`, `name="avail2"`},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			code, body := scrapeTree(t, "tenants:\n  tenant-a:\n    _custom_alerts:\n"+tc.list)
			if code != http.StatusOK {
				t.Fatalf("status = %d, want 200; body:\n%s", code, body)
			}
			// Matched against the platform's own series only: the body also
			// carries the Go runtime collector's, whose values move with the
			// process (`go_goroutines 200` under a parallel load), #3302.
			served := platformSeries(body)
			if !strings.Contains(served, tc.want) {
				t.Errorf("want %s (the first entry); body:\n%s", tc.want, body)
			}
			if strings.Contains(served, tc.dropped) {
				t.Errorf("the later entry is served (%s); body:\n%s", tc.dropped, body)
			}
			if !strings.Contains(body, `da_custom_alert_parse_errors{tenant="tenant-a"} 1`) {
				t.Errorf("the dropped entry is not counted; body:\n%s", body)
			}
		})
	}
}

// The shape and severity a tenant serves once: another severity of one
// shape, or another shape, is a series of its own and is served (#3112).
func TestMetrics_CustomAlertOtherSeverityOrShape_BothServed(t *testing.T) {
	t.Parallel()
	const thr = "recipe: threshold, op: \">\", window: 5m"
	for name, list := range map[string]string{
		"another severity": "      - {" + thr + ", metric: qd, name: q_warn, threshold: \"100:warning\"}\n" +
			"      - {" + thr + ", metric: qd, name: q_crit, threshold: \"200:critical\"}\n",
		"another shape": "      - {" + thr + ", metric: qd, name: q_warn, threshold: \"100:warning\"}\n" +
			"      - {" + thr + ", metric: qe, name: q_crit, threshold: \"200:warning\"}\n",
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			code, body := scrapeTree(t, "tenants:\n  tenant-a:\n    _custom_alerts:\n"+list)
			if code != http.StatusOK {
				t.Fatalf("status = %d, want 200; body:\n%s", code, body)
			}
			for _, n := range []string{`name="q_warn"`, `name="q_crit"`} {
				if !strings.Contains(body, n) {
					t.Errorf("%s is not served; body:\n%s", n, body)
				}
			}
			if !strings.Contains(body, `da_custom_alert_parse_errors{tenant="tenant-a"} 0`) {
				t.Errorf("an entry is counted as dropped; body:\n%s", body)
			}
		})
	}
}
