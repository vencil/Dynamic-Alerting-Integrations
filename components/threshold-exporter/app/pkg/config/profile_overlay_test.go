package config

// The walker plane's profile expansion picks the keys ApplyProfiles
// picks — the two edge rules the shared matrix does not carry: a key the
// tenant writes blocks the fill-in, and
// the declared-key exemption (a key declared in `optional_overrides`
// is never filled in, except the `_critical` shape). Each case checks the
// walker (ResolveEffective) against /metrics (LoadDirAt + Resolve).

import (
	"io"
	"log"
	"reflect"
	"testing"
)

// servedRows is every (component_metric/severity → value) /metrics serves for tx.
func servedRows(t *testing.T, dir string) map[string]float64 {
	t.Helper()
	cfg, _, err := LoadDirAt(dir, log.New(io.Discard, "", 0), fixedNow)
	if err != nil {
		t.Fatal(err)
	}
	out := map[string]float64{}
	for _, r := range cfg.ResolveAt(fixedNow) {
		if r.Tenant == "tx" {
			out[r.Component+"_"+r.Metric+"/"+r.Severity] = r.Value
		}
	}
	return out
}

func TestProfileExpansion_EdgeRulesMatchApplyProfiles(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name        string
		files       map[string]string
		wantServed  map[string]float64 // /metrics rows the premise pins
		wantPresent map[string]any     // walker keys and values
		wantAbsent  []string           // walker keys the profile must NOT fill
		wantSources []ProfileOverlaySource
	}{
		{
			name: "a-tenant-key-blocks-the-fill",
			files: map[string]string{
				"_defaults.yaml": "defaults:\n  mysql_threads_running: 50\n",
				"_profiles.yaml": "profiles:\n  std:\n    mysql_threads_running: 40\n",
				"tx.yaml":        "tenants:\n  tx:\n    _profile: std\n    mysql_threads_running: 45\n",
			},
			wantServed:  map[string]float64{"mysql_threads_running/warning": 45},
			wantPresent: map[string]any{"mysql_threads_running": 45},
		},
		{
			name: "a-profile-key-fills-over-the-chain",
			files: map[string]string{
				"_defaults.yaml": "defaults:\n  mysql_threads_running: 50\n",
				"_profiles.yaml": "profiles:\n  std:\n    mysql_threads_running: 40\n",
				"tx.yaml":        "tenants:\n  tx:\n    _profile: std\n",
			},
			wantServed:  map[string]float64{"mysql_threads_running/warning": 40},
			wantPresent: map[string]any{"mysql_threads_running": 40},
			wantSources: []ProfileOverlaySource{{Profile: "std", File: "_profiles.yaml", Keys: []string{"mysql_threads_running"}}},
		},
		{
			name: "declared-key-is-not-filled-but-its-critical-tier-is",
			files: map[string]string{
				"_defaults.yaml": "defaults:\n  mysql_connections: 80\noptional_overrides:\n  - redis_x\n",
				"_profiles.yaml": "profiles:\n  std:\n    redis_x: 5\n    redis_x_critical: 9\n    mysql_connections: 60\n",
				"tx.yaml":        "tenants:\n  tx:\n    _profile: std\n",
			},
			wantServed:  map[string]float64{"mysql_connections/warning": 60},
			wantPresent: map[string]any{"mysql_connections": 60, "redis_x_critical": 9},
			wantAbsent:  []string{"redis_x"},
			wantSources: []ProfileOverlaySource{{Profile: "std", File: "_profiles.yaml", Keys: []string{"mysql_connections", "redis_x_critical"}}},
		},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			dir := writeSimProfileTree(t, tc.files)
			served := servedRows(t, dir)
			for k, v := range tc.wantServed {
				if served[k] != v {
					t.Fatalf("premise: /metrics %s = %v, want %v (all rows %v)", k, served[k], v, served)
				}
			}
			ec, err := ResolveEffective(dir, "tx", fixedNow)
			if err != nil {
				t.Fatal(err)
			}
			for k, v := range tc.wantPresent {
				if got := ec.EffectiveConfig[k]; got != v {
					t.Errorf("walker %s = %v, want %v (%v)", k, got, v, ec.EffectiveConfig)
				}
			}
			for _, k := range tc.wantAbsent {
				if got, ok := ec.EffectiveConfig[k]; ok {
					t.Errorf("walker carries %s = %v, which /metrics does not fill in", k, got)
				}
			}
			if !reflect.DeepEqual(ec.ProfileOverlay, tc.wantSources) {
				t.Errorf("profile_overlay = %+v, want %+v", ec.ProfileOverlay, tc.wantSources)
			}
		})
	}
}
