package config

// platform_tenants_layer_test.go — a root platform file's `tenants:`
// entry and the tenant's own file stack per threshold, on all three planes
// that apply that layer:
//
//   - /metrics (the flat merge: LoadDirAt → ResolveAt; mergePartialInto),
//   - the walker (ResolveEffective → /effective, da-guard, merged_hash;
//     walkTenantSide), with its platform_overlay attribution,
//   - the tenant-api merge core (RootPlatform.Merge; supplyFor).

import (
	"encoding/json"
	"reflect"
	"strings"
	"testing"
)

func TestPlatformTenantsLayerStacks(t *testing.T) {
	t.Parallel()
	const carrier = "defaults:\n  mysql_threads_running: 30\n"
	cases := []struct {
		name  string
		files map[string]string
		// rows is every mysql row /metrics must serve for tx.
		rows []string
		// effective is the walker's mysql_* keys; overlay its attribution.
		effective map[string]any
		overlay   []PlatformOverlaySource
	}{
		{
			name: "tenant-over-platform",
			files: map[string]string{
				"_defaults.yaml": carrier + "tenants:\n  tx:\n    mysql_threads_running: 70\n",
				"tx.yaml":        "tenants:\n  tx:\n    mysql_threads_running: \"90\"\n",
			},
			rows:      []string{"mysql_threads_running{}=90/warning"},
			effective: map[string]any{"mysql_threads_running": "90"},
		},
		{
			name: "platform-alone-is-served-and-attributed",
			files: map[string]string{
				"_defaults.yaml": carrier + "tenants:\n  tx:\n    mysql_threads_running: 70\n",
				"tx.yaml":        "tenants:\n  tx:\n    redis_x: \"1\"\n",
			},
			rows:      []string{"mysql_threads_running{}=70/warning"},
			effective: map[string]any{"mysql_threads_running": 70.0},
			overlay:   []PlatformOverlaySource{{File: "_defaults.yaml", Keys: []string{"mysql_threads_running"}}},
		},
		{
			// Two platform files: the later one (sort order) wins.
			name: "later-platform-file-over-earlier",
			files: map[string]string{
				"_defaults.yaml": carrier,
				"_a.yaml":        "tenants:\n  tx:\n    mysql_threads_running: 60\n",
				"_b.yaml":        "tenants:\n  tx:\n    mysql_threads_running: 70\n",
				"tx.yaml":        "tenants:\n  tx:\n    redis_x: \"1\"\n",
			},
			rows:      []string{"mysql_threads_running{}=70/warning"},
			effective: map[string]any{"mysql_threads_running": 70.0},
			overlay:   []PlatformOverlaySource{{File: "_b.yaml", Keys: []string{"mysql_threads_running"}}},
		},
		{
			name: "tenant-critical-over-platform-critical",
			files: map[string]string{
				"_defaults.yaml": carrier + "tenants:\n  tx:\n    mysql_threads_running_critical: 95\n",
				"tx.yaml":        "tenants:\n  tx:\n    mysql_threads_running_critical: \"99\"\n",
			},
			rows:      []string{"mysql_threads_running{}=30/warning", "mysql_threads_running{}=99/critical"},
			effective: map[string]any{"mysql_threads_running_critical": "99", "mysql_threads_running": 30.0},
		},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			dir := t.TempDir()
			writeMergeTree(t, dir, tc.files)

			flat, _, err := LoadDirAt(dir, nil, fixedNow)
			if err != nil {
				t.Fatal(err)
			}
			metrics := mysqlRows(resolvedRows(flat, "tx"))
			if !sameRowSet(metrics, tc.rows) {
				t.Errorf("/metrics serves %v, want %v", metrics, tc.rows)
			}

			m := mergeTenantBytes(dir, []byte(tc.files["tx.yaml"]), fixedNow)
			if api := mysqlRows(resolvedRows(&m, "tx")); !sameRowSet(api, tc.rows) {
				t.Errorf("tenant-api merge core serves %v, want %v", api, tc.rows)
			}

			ec, err := ResolveEffective(dir, "tx", fixedNow)
			if err != nil {
				t.Fatal(err)
			}
			raw, _ := json.Marshal(ec.EffectiveConfig)
			var eff map[string]any
			if err := json.Unmarshal(raw, &eff); err != nil {
				t.Fatal(err)
			}
			got := map[string]any{}
			for k, v := range eff {
				if _, builtin := builtinDefaults[k]; strings.HasPrefix(k, "mysql_") && !builtin {
					got[k] = v
				}
			}
			if !reflect.DeepEqual(got, tc.effective) {
				t.Errorf("walker effective mysql_* = %v, want %v", got, tc.effective)
			}
			if !reflect.DeepEqual(ec.PlatformOverlay, tc.overlay) {
				t.Errorf("walker platform_overlay = %+v, want %+v", ec.PlatformOverlay, tc.overlay)
			}
		})
	}
}

// mysqlRows is the rows of the mysql_* thresholds the trees write: the
// built-in layer's mysql_* keys are left out.
func mysqlRows(rows []string) []string {
	var out []string
	for _, r := range rows {
		key, _, _ := strings.Cut(r, "{")
		if _, builtin := builtinDefaults[key]; builtin {
			continue
		}
		if strings.HasPrefix(r, "mysql_") {
			out = append(out, r)
		}
	}
	return out
}

func sameRowSet(got, want []string) bool {
	if len(got) != len(want) {
		return false
	}
	for _, w := range want {
		if !containsRow(got, w) {
			return false
		}
	}
	return true
}
