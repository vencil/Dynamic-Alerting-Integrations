package config

// effective_view_test.go — F1 / F4: the effective config the walker
// reports (/effective, `da-guard effective`) is what /metrics serves, per
// threshold. Every row is checked on BOTH planes: the walker's
// effective_config (+ key_sources) and the row LoadDirAt → ResolveAt serves at
// 23:00 UTC (inside the 22:00-06:00 window the F4 rows write), so a row
// cannot pin a walker answer /metrics disagrees with.
//
// Measured on main fc5438c4 (before effectiveView): every row marked
// `diverged` below gave a different walker answer — both spellings
// ({mysql_cpu: 40, mysql_threads_running: 30} etc.) for F1, the subtree's
// window merged into the tenant's schedule for F4. The rows not marked are
// controls that held on main too.

import (
	"encoding/json"
	"fmt"
	"io"
	"log"
	"sort"
	"testing"
	"time"
)

// effectiveViewAt is inside the F4 rows' 22:00-06:00 window.
var effectiveViewAt = time.Date(2026, 7, 1, 23, 0, 0, 0, time.UTC)

func TestEffectiveView_MatchesMetricsPerThreshold(t *testing.T) {
	t.Parallel()
	const subtreeSchedule = "defaults:\n  redis_connected_clients:\n    default: \"150\"\n" +
		"    overrides:\n      - window: \"22:00-06:00\"\n        value: \"300\"\n"
	cases := []struct {
		name     string
		files    map[string]string
		diverged bool // main fc5438c4 reported something else
		// effective is the walker's threshold keys (no `_` key), as JSON.
		effective string
		// key / source: the one threshold key and the layer it is credited to.
		key, layer, file string
		level            int // -1: not the defaults layer
		// rows is what /metrics serves for tx at effectiveViewAt (a
		// mysql_threads_running value is served with its legacy twin,
		// metric "cpu", at the same number).
		row []string
	}{
		// ── F1: one threshold, two spellings, across layers ──
		{
			name: "f1-subtree-legacy-over-root-canonical", diverged: true,
			files: map[string]string{
				"_defaults.yaml":     "defaults:\n  mysql_threads_running: 30\n",
				"sub/_defaults.yaml": "defaults:\n  mysql_cpu: 40\n",
				"sub/tx.yaml":        "tenants:\n  tx:\n    _silent_mode: disable\n",
			},
			effective: `{"mysql_cpu":40}`, key: "mysql_cpu",
			layer: KeyLayerDefaults, file: "sub/_defaults.yaml", level: 1,
			row: twin("40"),
		},
		{
			name: "f1-control-subtree-canonical-over-root-canonical",
			files: map[string]string{
				"_defaults.yaml":     "defaults:\n  mysql_threads_running: 30\n",
				"sub/_defaults.yaml": "defaults:\n  mysql_threads_running: 40\n",
				"sub/tx.yaml":        "tenants:\n  tx:\n    _silent_mode: disable\n",
			},
			effective: `{"mysql_threads_running":40}`, key: "mysql_threads_running",
			layer: KeyLayerDefaults, file: "sub/_defaults.yaml", level: 1,
			row: twin("40"),
		},
		{
			name: "f1-tenant-legacy-over-root-canonical", diverged: true,
			files: map[string]string{
				"_defaults.yaml": "defaults:\n  mysql_threads_running: 80\n",
				"tx.yaml":        "tenants:\n  tx:\n    mysql_cpu: \"60\"\n",
			},
			effective: `{"mysql_cpu":"60"}`, key: "mysql_cpu",
			layer: KeyLayerTenant, file: "tx.yaml", level: -1,
			row: twin("60"),
		},
		{
			name: "f1-control-tenant-canonical-over-root-canonical",
			files: map[string]string{
				"_defaults.yaml": "defaults:\n  mysql_threads_running: 80\n",
				"tx.yaml":        "tenants:\n  tx:\n    mysql_threads_running: \"60\"\n",
			},
			effective: `{"mysql_threads_running":"60"}`, key: "mysql_threads_running",
			layer: KeyLayerTenant, file: "tx.yaml", level: -1,
			row: twin("60"),
		},
		{
			name: "f1-tenant-canonical-over-subtree-legacy", diverged: true,
			files: map[string]string{
				"_defaults.yaml":     "defaults:\n  mysql_threads_running: 30\n",
				"sub/_defaults.yaml": "defaults:\n  mysql_cpu: 40\n",
				"sub/tx.yaml":        "tenants:\n  tx:\n    mysql_threads_running: \"50\"\n",
			},
			effective: `{"mysql_threads_running":"50"}`, key: "mysql_threads_running",
			layer: KeyLayerTenant, file: "sub/tx.yaml", level: -1,
			row: twin("50"),
		},
		// One layer writing both spellings: the canonical one wins there.
		{
			name: "f1-subtree-writes-both-spellings", diverged: true,
			files: map[string]string{
				"_defaults.yaml":     "defaults:\n  mysql_threads_running: 30\n",
				"sub/_defaults.yaml": "defaults:\n  mysql_cpu: 40\n  mysql_threads_running: 45\n",
				"sub/tx.yaml":        "tenants:\n  tx:\n    _silent_mode: disable\n",
			},
			effective: `{"mysql_threads_running":45}`, key: "mysql_threads_running",
			layer: KeyLayerDefaults, file: "sub/_defaults.yaml", level: 1,
			row: twin("45"),
		},
		{
			name: "f1-tenant-writes-both-spellings", diverged: true,
			files: map[string]string{
				"_defaults.yaml": "defaults:\n  mysql_threads_running: 80\n",
				"tx.yaml":        "tenants:\n  tx:\n    mysql_cpu: \"60\"\n    mysql_threads_running: \"65\"\n",
			},
			effective: `{"mysql_threads_running":"65"}`, key: "mysql_threads_running",
			layer: KeyLayerTenant, file: "tx.yaml", level: -1,
			row: twin("65"),
		},
		// A canonical spelling written as null shadows nothing: the
		// level's legacy value is what it hands down.
		{
			name: "f1-subtree-canonical-null-beside-legacy", diverged: true,
			files: map[string]string{
				"_defaults.yaml":     "defaults:\n  mysql_threads_running: 30\n",
				"sub/_defaults.yaml": "defaults:\n  mysql_cpu: 40\n  mysql_threads_running: null\n",
				"sub/tx.yaml":        "tenants:\n  tx:\n    _silent_mode: disable\n",
			},
			effective: `{"mysql_cpu":40}`, key: "mysql_cpu",
			layer: KeyLayerDefaults, file: "sub/_defaults.yaml", level: 1,
			row: twin("40"),
		},
		// ── F4: a schedule is one value, laid whole ──
		{
			name: "f4-tenant-default-over-subtree-schedule", diverged: true,
			files: map[string]string{
				"_defaults.yaml":     "defaults:\n  redis_connected_clients: 100\n",
				"sub/_defaults.yaml": subtreeSchedule,
				"sub/tx.yaml":        "tenants:\n  tx:\n    redis_connected_clients:\n      default: \"160\"\n",
			},
			effective: `{"redis_connected_clients":{"default":"160"}}`, key: "redis_connected_clients",
			layer: KeyLayerTenant, file: "sub/tx.yaml", level: -1,
			row: []string{"redis_connected_clients{}=160/warning"},
		},
		{
			name: "f4-control-tenant-default-over-platform-schedule",
			files: map[string]string{
				"_defaults.yaml": "defaults:\n  redis_connected_clients: 100\ntenants:\n  tx:\n" +
					"    redis_connected_clients:\n      default: \"150\"\n" +
					"      overrides:\n        - window: \"22:00-06:00\"\n          value: \"300\"\n",
				"sub/tx.yaml": "tenants:\n  tx:\n    redis_connected_clients:\n      default: \"160\"\n",
			},
			effective: `{"redis_connected_clients":{"default":"160"}}`, key: "redis_connected_clients",
			layer: KeyLayerTenant, file: "sub/tx.yaml", level: -1,
			row: []string{"redis_connected_clients{}=160/warning"},
		},
		{
			name: "f4-deeper-subtree-default-over-shallower-schedule", diverged: true,
			files: map[string]string{
				"_defaults.yaml":          "defaults:\n  redis_connected_clients: 100\n",
				"sub/_defaults.yaml":      subtreeSchedule,
				"sub/deep/_defaults.yaml": "defaults:\n  redis_connected_clients:\n    default: \"170\"\n",
				"sub/deep/tx.yaml":        "tenants:\n  tx:\n    _silent_mode: disable\n",
			},
			effective: `{"redis_connected_clients":{"default":"170"}}`, key: "redis_connected_clients",
			layer: KeyLayerDefaults, file: "sub/deep/_defaults.yaml", level: 2,
			row: []string{"redis_connected_clients{}=170/warning"},
		},
		// The winning layer's own windows stay: the view drops what a layer
		// below wrote, never what the winner wrote.
		{
			name: "f4-control-subtree-schedule-inherited-whole",
			files: map[string]string{
				"_defaults.yaml":     "defaults:\n  redis_connected_clients: 100\n",
				"sub/_defaults.yaml": subtreeSchedule,
				"sub/tx.yaml":        "tenants:\n  tx:\n    _silent_mode: disable\n",
			},
			effective: `{"redis_connected_clients":{"default":"150","overrides":[{"value":"300","window":"22:00-06:00"}]}}`,
			key:       "redis_connected_clients",
			layer:     KeyLayerDefaults, file: "sub/_defaults.yaml", level: 1,
			row: []string{"redis_connected_clients{}=300/warning"},
		},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			dir := t.TempDir()
			writeMergeTree(t, dir, tc.files)

			flat, _, err := LoadDirAt(dir, log.New(io.Discard, "", 0), fixedNow)
			if err != nil {
				t.Fatal(err)
			}
			if rows := servedRowsAt(flat, "tx", effectiveViewAt); fmt.Sprint(rows) != fmt.Sprint(tc.row) {
				t.Errorf("/metrics serves %v, want %v", rows, tc.row)
			}

			scoped, err := EffectiveTree(dir, nil, ScanOptions{}, fixedNow)
			if err != nil {
				t.Fatal(err)
			}
			if len(scoped.Tenants) != 1 {
				t.Fatalf("tenants %d, want 1", len(scoped.Tenants))
			}
			ec := scoped.Tenants[0]
			if got := thresholdKeysJSON(t, ec.EffectiveConfig); got != tc.effective {
				t.Errorf("walker effective_config = %s, want %s", got, tc.effective)
			}
			src, ok := ec.KeySources[tc.key]
			switch {
			case !ok:
				t.Errorf("key_sources has no %s: %+v", tc.key, ec.KeySources)
			case src.Layer != tc.layer || src.File != tc.file:
				t.Errorf("key_sources[%s] = %s %s, want %s %s", tc.key, src.Layer, src.File, tc.layer, tc.file)
			case tc.level >= 0 && (src.Level == nil || *src.Level != tc.level):
				t.Errorf("key_sources[%s].level = %v, want %d", tc.key, src.Level, tc.level)
			}

			// /effective (ResolveEffective) is the same answer.
			one, err := ResolveEffective(dir, "tx", fixedNow)
			if err != nil {
				t.Fatal(err)
			}
			if got := thresholdKeysJSON(t, one.EffectiveConfig); got != tc.effective {
				t.Errorf("ResolveEffective effective_config = %s, want %s", got, tc.effective)
			}
		})
	}
}

// twin is the two rows /metrics serves for a mysql_threads_running value v:
// the canonical metric and its legacy twin (sorted, as servedRowsAt is).
func twin(v string) []string {
	return []string{"mysql_cpu{}=" + v + "/warning", "mysql_threads_running{}=" + v + "/warning"}
}

// servedRowsAt is every row /metrics serves for tenantID at `at`, rendered
// like resolvedRows.
//
// The built-in layer's rows are left out: no tree here writes a
// built-in key (the scalar/schedule cases use redis_connected_clients for
// that reason), and every tenant gets them whatever it writes.
func servedRowsAt(c *ThresholdConfig, tenantID string, at time.Time) []string {
	var out []string
	for _, r := range c.ResolveAt(at) {
		if _, builtin := builtinDefaults[r.Component+"_"+r.Metric]; r.Tenant != tenantID || builtin {
			continue
		}
		out = append(out, fmt.Sprintf("%s_%s{}=%g/%s", r.Component, r.Metric, r.Value, r.Severity))
	}
	sort.Strings(out)
	return out
}

// thresholdKeysJSON is m without its `_` keys and without the built-in
// layer's keys (see servedRowsAt), as JSON (sorted keys).
func thresholdKeysJSON(t *testing.T, m map[string]any) string {
	t.Helper()
	th := map[string]any{}
	for k, v := range m {
		if _, builtin := builtinDefaults[k]; len(k) > 0 && k[0] != '_' && !builtin {
			th[k] = v
		}
	}
	b, err := json.Marshal(th)
	if err != nil {
		t.Fatal(err)
	}
	return string(b)
}

// TestEffectiveView_SimulateIsTheEffectiveAnswer (E2): the
// /simulate contract is "the config and hashes /effective would produce for
// the same tree", so its effective_config is the per-threshold view too.
// Measured on 26229806 (simulate still returned the merge): the alias tree
// carried mysql_threads_running: 30 beside the subtree's retired spelling,
// the schedule tree the subtree's window inside the tenant's schedule.
func TestEffectiveView_SimulateIsTheEffectiveAnswer(t *testing.T) {
	t.Parallel()
	const subtreeSchedule = "defaults:\n  redis_connected_clients:\n    default: \"150\"\n" +
		"    overrides:\n      - window: \"22:00-06:00\"\n        value: \"300\"\n"
	cases := []struct {
		name   string
		chain  []string // L0 first; on disk L0 at the root, Li under lvl1/…/lvli
		tenant string
		want   string // threshold keys of effective_config, JSON
	}{
		{
			name:   "alias-subtree-legacy-tenant-legacy-critical",
			chain:  []string{"defaults:\n  mysql_threads_running: 30\n", "defaults:\n  mysql_cpu: 40\n"},
			tenant: "tenants:\n  tx:\n    mysql_cpu_critical: \"90\"\n",
			want:   `{"mysql_cpu":40,"mysql_cpu_critical":"90"}`,
		},
		{
			name:   "schedule-tenant-default-over-subtree-schedule",
			chain:  []string{"defaults:\n  redis_connected_clients: 100\n", subtreeSchedule},
			tenant: "tenants:\n  tx:\n    redis_connected_clients:\n      default: \"160\"\n",
			want:   `{"redis_connected_clients":{"default":"160"}}`,
		},
		{
			name:   "control-same-spelling-scalar",
			chain:  []string{"defaults:\n  redis_connected_clients: 100\n", "defaults:\n  redis_connected_clients: 120\n"},
			tenant: "tenants:\n  tx:\n    _silent_mode: disable\n",
			want:   `{"redis_connected_clients":120}`,
		},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			files := map[string]string{}
			chainBytes := make([][]byte, len(tc.chain))
			dir := ""
			for i, c := range tc.chain {
				if i > 0 {
					dir += fmt.Sprintf("lvl%d/", i)
				}
				files[dir+"_defaults.yaml"] = c
				chainBytes[i] = []byte(c)
			}
			files[dir+"tx.yaml"] = tc.tenant
			root := t.TempDir()
			writeMergeTree(t, root, files)

			sim, err := SimulateEffective(SimulateRequest{TenantID: "tx", TenantYAML: []byte(tc.tenant), DefaultsChainYAML: chainBytes})
			if err != nil {
				t.Fatal(err)
			}
			ec, err := ResolveEffective(root, "tx", fixedNow)
			if err != nil {
				t.Fatal(err)
			}
			if got := thresholdKeysJSON(t, sim.Config); got != tc.want {
				t.Errorf("simulate effective_config = %s, want %s", got, tc.want)
			}
			simJSON, _ := json.Marshal(sim.Config)
			effJSON, _ := json.Marshal(ec.EffectiveConfig)
			if string(simJSON) != string(effJSON) {
				t.Errorf("simulate vs /effective effective_config:\nsim=%s\neff=%s", simJSON, effJSON)
			}
			if sim.MergedHash != ec.MergedHash {
				t.Errorf("simulate merged_hash %s, /effective %s", sim.MergedHash, ec.MergedHash)
			}
		})
	}
}

// TestScheduleShapedFastMatchesTheRoundTrip pins scheduleShapedFast to the
// answer the YAML round-trip gives (scheduledValueFromRaw + isThresholdShaped)
// on every shape it decides, and checks it leaves the others undecided.
func TestScheduleShapedFastMatchesTheRoundTrip(t *testing.T) {
	t.Parallel()
	window := func(w, v any) map[string]any { return map[string]any{"window": w, "value": v} }
	decided := []map[string]any{
		{"default": "80"},
		{"default": 80},
		{"default": int64(80)},
		{"default": "80:critical"},
		{"default": "disable"},
		{"default": ""},
		{"default": "abc"},
		{"default": "yes"},
		{"default": "0x10"},
		{"default": "80", "expires": "2026-01-01T00:00:00Z", "reason": "migration"},
		{"default": "70", "overrides": []any{window("22:00-06:00", "95")}},
		{"default": "", "overrides": []any{window("22:00-06:00", "95")}},
		{"default": "", "overrides": []any{window("22:00-06:00", 95)}},
		{"default": "", "overrides": []any{window("22:00-06:00", "abc")}},
		{"default": "", "overrides": []any{map[string]any{"window": "22:00-06:00"}}},
		{"default": "", "overrides": []any{}},
	}
	for _, m := range decided {
		shaped, ok := scheduleShapedFast(m)
		if !ok {
			t.Errorf("%v: left undecided, want decided", m)
			continue
		}
		sv, rtOK := scheduledValueFromRaw(m)
		want := rtOK && isThresholdShaped(sv)
		if shaped != want {
			t.Errorf("%v: fast path says shaped=%v, the round-trip says %v", m, shaped, want)
		}
	}
	for _, m := range []map[string]any{
		{"cpu": 85},
		{"overrides": []any{window("22:00-06:00", "95")}},
		{"default": nil},
		{"default": 80.5},
		{"default": true},
		{"default": "80", "extra": 1},
		{"default": "80", "overrides": "22:00-06:00"},
		{"default": "80", "overrides": []any{window("22:00-06:00", nil)}},
		{"default": "80", "overrides": []any{map[string]any{"window": "x", "value": "1", "extra": 1}}},
	} {
		if _, ok := scheduleShapedFast(m); ok {
			t.Errorf("%v: decided, want left to the round-trip", m)
		}
	}
}
