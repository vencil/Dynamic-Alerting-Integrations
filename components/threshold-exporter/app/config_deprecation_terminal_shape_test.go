package main

// Where the exporter's own loader meets `deprecate_rule --execute` (#1787).
//
// A string under a root `defaults:` does not disable one metric. Before #3250
// it failed the decode and `parsePartialConfig` dropped the WHOLE carrier,
// `state_filters:` and all; since, the value is refused alone (readRootDefaults:
// no default row for the key, da-guard's root_default_refused error) and the
// rest of the carrier loads. Either way it is not the tool's output: the tool
// deletes keys, and two fixtures under
// tests/golden/fixtures link the two sides byte for byte:
//
//   - deprecate-rule/{before,after}.yaml — one `_defaults.yaml` carrier before
//     and after the tool. The Python side copies before.yaml in as
//     conf.d/_defaults.yaml, runs the tool and asserts the bytes equal
//     after.yaml (tests/ops/test_deprecate_rule_carriers.py::
//     test_the_tool_output_is_the_golden_after_file); this file loads
//     after.yaml through the real loader. ⚠️ Deliberately NOT named
//     `_defaults.yaml`: check_threshold_reachability counts every tracked
//     `_defaults.yaml` as a shipped conf.d artifact, and these are byte samples
//     of tool I/O, not a conf.d tree.
//   - defaults-carrier-oracle.json — the truth table for the tool's carrier
//     health check. TestDefaultsCarrierOracle is the AUTHORITY on the
//     `exporter` column; the Python side (…::test_carrier_health_matches_the_exporter)
//     must reach the same verdict from the same bytes. A verdict in that file
//     changes only when this test proves it.
//
// ⚠️ The `disable-sentinel` arm of each terminal-shape test is a CONTROL. Since
// #3250 it loads with `cpu_usage` refused: the same series as the delete-key
// arm, the deprecated key still written and reported. If `cpu_usage` ever
// resolves to a row, or the carrier is dropped again, the root `defaults:`
// reading moved — ADR-017's defaults/tenants type boundary, not this test, is
// the thing to revisit.

import (
	"bytes"
	"encoding/json"
	"io"
	"log"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/vencil/threshold-exporter/pkg/config"
)

// goldenFixture reads one file under tests/golden/fixtures. Missing is a
// failure, not a skip: the fixture IS the link between the two sides.
func goldenFixture(t *testing.T, parts ...string) []byte {
	t.Helper()
	path := filepath.Join(append([]string{"..", "..", "..", "tests", "golden",
		"fixtures"}, parts...)...)
	data, err := os.ReadFile(path)
	if err != nil {
		t.Fatalf("golden fixture unreadable: %v", err)
	}
	return data
}

// Control arm: a `disable` sentinel under a root `defaults:`.
const deprecatedDisableCarrier = `# _defaults.yaml — Platform global defaults
defaults:
  cpu_usage: disable
  mem_usage: 90
  disk_usage: 85
state_filters:
  container_crashloop:
    reasons: ["CrashLoopBackOff"]
    severity: "critical"
`

// What the platform still owes every tenant AFTER cpu_usage is deprecated —
// the values in deprecate-rule/before.yaml that are not cpu_usage's.
var deprecationSurvivors = map[string]float64{
	"mem_usage":  90,
	"disk_usage": 85,
}

func TestDeprecatedMetricTerminalShape_CarrierStillParses(t *testing.T) {
	arms := []struct {
		name    string
		doc     []byte
		wantOK  bool
		wantLog string // substring the loader must log when it rejects the file
		// refused: the root key the carrier still writes, refused alone (#3250).
		refused string
	}{
		{
			name:   "delete-key (deprecate-rule/after.yaml golden)",
			doc:    goldenFixture(t, "deprecate-rule", "after.yaml"),
			wantOK: true,
		},
		{
			name:    "disable-sentinel (pre-#1787 output — control)",
			doc:     []byte(deprecatedDisableCarrier),
			wantOK:  true,
			refused: "cpu_usage",
		},
	}

	for _, a := range arms {
		a := a
		t.Run(a.name, func(t *testing.T) {
			var logBuf bytes.Buffer
			cfg, ok := config.ParsePartialConfig(
				"_defaults.yaml", "/conf.d/_defaults.yaml", a.doc,
				newConfigMetrics(), log.New(&logBuf, "", 0))

			if ok != a.wantOK {
				t.Fatalf("parsePartialConfig ok = %v, want %v (log: %s)",
					ok, a.wantOK, logBuf.String())
			}

			if !a.wantOK {
				// Not asserting on the returned struct: `yaml.Unmarshal` leaves
				// it partially populated. `ok=false` IS the loss; what is pinned
				// here is that the rejection is not silent.
				if !strings.Contains(logBuf.String(), a.wantLog) {
					t.Errorf("expected the drop to be logged with %q, got: %s",
						a.wantLog, logBuf.String())
				}
				return
			}
			if a.refused != "" {
				_, refused := config.RefusedDefault(cfg.Defaults[a.refused])
				text := ""
				for _, r := range config.RootDefaultRefusals(a.doc) {
					if r.Key == a.refused {
						text = r.Text
					}
				}
				if !refused || text != "disable" {
					t.Errorf("%s = %v, want refused with its text \"disable\" (got %q, %v)",
						a.refused, cfg.Defaults[a.refused], text, refused)
				}
				for k, want := range deprecationSurvivors {
					if got := cfg.Defaults[k]; got != want {
						t.Errorf("defaults[%q] = %v, want %v", k, got, want)
					}
				}
				if _, present := cfg.StateFilters["container_crashloop"]; !present {
					t.Errorf("state_filters lost the carrier's own block: %v", cfg.StateFilters)
				}
				return
			}

			// The deprecated metric is gone from both planes …
			for _, k := range []string{"cpu_usage", "cpu_usage_critical",
				"custom_cpu_usage", "custom_cpu_usage_critical"} {
				if _, present := cfg.Defaults[k]; present {
					t.Errorf("deprecated key %q survived in defaults: %v",
						k, cfg.Defaults)
				}
				for _, o := range cfg.OptionalOverrides {
					if o == k {
						t.Errorf("deprecated key %q survived in optional_overrides: %v",
							k, cfg.OptionalOverrides)
					}
				}
			}
			// … and nothing else went with it.
			if len(cfg.Defaults) != len(deprecationSurvivors) {
				t.Errorf("defaults = %v, want exactly %v",
					cfg.Defaults, deprecationSurvivors)
			}
			for k, want := range deprecationSurvivors {
				got, present := cfg.Defaults[k]
				if !present {
					t.Errorf("defaults lost %q entirely: %v", k, cfg.Defaults)
					continue
				}
				if got != want {
					t.Errorf("defaults[%q] = %v, want %v", k, got, want)
				}
			}
			if len(cfg.OptionalOverrides) != 1 || cfg.OptionalOverrides[0] != "oracle_pga_usage_percent" {
				t.Errorf("optional_overrides = %v, want the one surviving name",
					cfg.OptionalOverrides)
			}
			// The sibling block riding in the same file — the part of the blast
			// radius nobody expects a "metric deprecation" to touch.
			sf, present := cfg.StateFilters["container_crashloop"]
			if !present {
				t.Fatalf("state_filters lost the carrier's own block: %v",
					cfg.StateFilters)
			}
			if sf.Severity != "critical" {
				t.Errorf("state_filters severity = %q, want %q",
					sf.Severity, "critical")
			}
			if logBuf.Len() != 0 {
				t.Errorf("a clean carrier must load silently, got: %s",
					logBuf.String())
			}
		})
	}
}

// TestDeprecatedMetricTerminalShape_WholeTreeReload measures the same two
// shapes where an operator would notice: the series the exporter resolves for
// a whole conf.d. Deleting the key costs exactly the deprecated metric's rows;
// since #3250 so does the `disable` sentinel (before, it cost the entire tree
// that carrier fed, state filters included).
func TestDeprecatedMetricTerminalShape_WholeTreeReload(t *testing.T) {
	arms := []struct {
		name             string
		carrier          []byte
		wantMetrics      []string // metric names that must resolve for the tenant
		wantStateFilters int
	}{
		{
			name:             "delete-key (deprecate-rule/after.yaml golden)",
			carrier:          goldenFixture(t, "deprecate-rule", "after.yaml"),
			wantMetrics:      []string{"mem_usage", "disk_usage"},
			wantStateFilters: 1,
		},
		{
			name:             "disable-sentinel (pre-#1787 output — control)",
			carrier:          []byte(deprecatedDisableCarrier),
			wantMetrics:      []string{"mem_usage", "disk_usage"},
			wantStateFilters: 1,
		},
	}

	for _, a := range arms {
		a := a
		t.Run(a.name, func(t *testing.T) {
			dir := t.TempDir()
			write := func(name string, body []byte) {
				t.Helper()
				if err := os.WriteFile(filepath.Join(dir, name), body, 0o600); err != nil {
					t.Fatal(err)
				}
			}
			write("_defaults.yaml", a.carrier)
			write("alpha.yaml", []byte("tenants:\n  alpha: {}\n"))

			var logBuf bytes.Buffer
			mgr := NewConfigManager(dir)
			mgr.SetLogger(log.New(&logBuf, "", 0))
			if err := mgr.Load(); err != nil {
				t.Fatalf("Load: %v (log: %s)", err, logBuf.String())
			}
			cfg := mgr.GetConfig()

			got := map[string]bool{}
			// The built-in layer's rows (#3832) are not this test's.
			for _, r := range dropBuiltinRows(cfg.ResolveAt(fixedNow)) {
				got[r.Component+"_"+r.Metric] = true
			}
			if len(got) != len(a.wantMetrics) {
				t.Errorf("resolved %d series %v, want %d %v",
					len(got), got, len(a.wantMetrics), a.wantMetrics)
			}
			for _, m := range a.wantMetrics {
				if !got[m] {
					t.Errorf("series for %q did not resolve; got %v", m, got)
				}
			}
			if _, present := got["cpu_usage"]; present {
				t.Errorf("the deprecated metric still resolves: %v", got)
			}
			if n := len(cfg.ResolveStateFiltersAt(fixedNow)); n != a.wantStateFilters {
				t.Errorf("state_filters resolved = %d, want %d",
					n, a.wantStateFilters)
			}
		})
	}
}

// carrierOracleCase is one row of defaults-carrier-oracle.json.
type carrierOracleCase struct {
	Name     string   `json:"name"`
	Doc      string   `json:"doc"`
	Exporter string   `json:"exporter"` // accepted | dropped | absent
	Key      *string  `json:"key"`      // nil for document-level rows
	Value    *float64 `json:"value"`    // only for finite accepted values
	// DefaultRow false: key decodes, but the resolver serves no default row
	// for it — a non-finite number (#3140). Absent = true.
	DefaultRow *bool `json:"default_row"`
}

func loadCarrierOracle(t *testing.T) []carrierOracleCase {
	t.Helper()
	var table struct {
		Cases []carrierOracleCase `json:"cases"`
	}
	if err := json.Unmarshal(goldenFixture(t, "defaults-carrier-oracle.json"), &table); err != nil {
		t.Fatalf("defaults-carrier-oracle.json: %v", err)
	}
	if len(table.Cases) == 0 {
		t.Fatal("defaults-carrier-oracle.json holds no cases")
	}
	return table.Cases
}

// assertCarrierVerdict is the meaning of the `exporter` column.
func assertCarrierVerdict(t *testing.T, name string, doc []byte, want string, key *string, value *float64) {
	t.Helper()
	var logBuf bytes.Buffer
	cfg, ok := config.ParsePartialConfig(
		"_defaults.yaml", "/conf.d/_defaults.yaml", doc,
		newConfigMetrics(), log.New(&logBuf, "", 0))
	switch want {
	case "dropped":
		if ok {
			t.Fatalf("%s: loaded (defaults=%v), want the carrier dropped", name, cfg.Defaults)
		}
	case "accepted", "absent":
		if !ok {
			t.Fatalf("%s: dropped, want %s (log: %s)", name, want, logBuf.String())
		}
		if key == nil {
			return
		}
		got, present := cfg.Defaults[*key]
		if want == "absent" {
			// #2518: a null is no write — not a 0 threshold.
			if present {
				t.Fatalf("%s: defaults[%q] = %v, want the key absent", name, *key, got)
			}
			return
		}
		if !present {
			t.Fatalf("%s: loaded but %q is not in defaults: %v", name, *key, cfg.Defaults)
		}
		if value != nil && got != *value {
			t.Fatalf("%s: defaults[%q] = %v, want %v", name, *key, got, *value)
		}
	default:
		t.Fatalf("%s: unknown exporter verdict %q", name, want)
	}
}

// assertDefaultRow is the meaning of the `default_row` column: whether the
// resolver serves key's default row to a tenant that writes nothing.
func assertDefaultRow(t *testing.T, name string, doc []byte, key string, want bool) {
	t.Helper()
	cfg, _ := config.ParsePartialConfig("_defaults.yaml", "/conf.d/_defaults.yaml", doc,
		newConfigMetrics(), log.New(io.Discard, "", 0))
	cfg.Tenants = map[string]map[string]ScheduledValue{"t": {}}
	res, err := cfg.Resolve(fixedNow, config.ResolveOptions{Keys: true, Silent: true})
	if err != nil {
		t.Fatalf("%s: resolve: %v", name, err)
	}
	keyed := res.Keyed
	got := false
	for _, k := range keyed {
		got = got || k.Key == key
	}
	if got != want {
		t.Fatalf("%s: a default row for %q served = %v, want %v (rows %+v)", name, key, got, want, keyed)
	}
}

func TestDefaultsCarrierOracle(t *testing.T) {
	seen := map[string]bool{}
	for _, tc := range loadCarrierOracle(t) {
		tc := tc
		if seen[tc.Name] {
			t.Fatalf("duplicate case name %q", tc.Name)
		}
		seen[tc.Name] = true
		t.Run(tc.Name, func(t *testing.T) {
			assertCarrierVerdict(t, tc.Name, []byte(tc.Doc), tc.Exporter, tc.Key, tc.Value)
			if tc.Exporter == "accepted" && tc.Key != nil {
				assertDefaultRow(t, tc.Name, []byte(tc.Doc), *tc.Key, tc.DefaultRow == nil || *tc.DefaultRow)
			}
		})
	}
}

// Bytes that are not UTF-8 cannot live in the JSON table, so this row is
// written out in both languages under the same name.
func TestDefaultsCarrierOracle_InvalidUTF8Bytes(t *testing.T) {
	doc := []byte("defaults:\n  k: 80\n  neighbour: \xe9\n")
	assertCarrierVerdict(t, "invalid-utf8-bytes", doc, "dropped", nil, nil)
}
