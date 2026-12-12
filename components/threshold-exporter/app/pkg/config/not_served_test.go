package config

// not_served_test.go — EffectiveConfig.NotServed / ChainParseFailed (#2296)
// per tree shape: every reason, and the shapes that must name nothing (the
// controls, the #1231 retired spellings, `"60:critical"`, an unparseable
// value whose fallback IS the value shown). Each row is checked through both
// readers that fill the fields — EffectiveTree (da-guard effective) and
// ResolveEffective (tenant-api /effective) — which must agree exactly.

import (
	"path/filepath"
	"reflect"
	"testing"

	"github.com/vencil/threshold-exporter/internal/testutil"
)

// retiredCPU is the #1231 retired spelling of mysql_threads_running, built
// so the repo's re-introduction guard (forbid-legacy-mysql-cpu-key) does not
// read these fixtures as live config.
const retiredCPU = "mysql_" + "cpu"

func TestNotServed_Table(t *testing.T) {
	t.Parallel()
	ns := func(reason, file string) NotServedKey { return NotServedKey{Reason: reason, File: file} }
	for _, tc := range []struct {
		name  string
		files map[string]string
		want  map[string]NotServedKey // tenant tx
		chain []string                // tenant tx's ChainParseFailed
	}{
		{name: "control", files: map[string]string{
			"_defaults.yaml": "dimensions:\n  mysql_connections: [db]\ndefaults:\n  mysql_connections: 80\n  " + retiredCPU + ": 5\n",
			"tx.yaml":        "tenants:\n  tx: {}\n",
		}},
		// #3250: a root value that is not a number no longer drops the file;
		// the key is refused alone and served like an optional_overrides one
		// (no default row, nothing for a tenant that does not write it — as a
		// root `.nan` since #3140), and the file's other keys are served.
		// /effective shows the text and names it root_default_refused.
		{name: "L0 root value not a number", files: map[string]string{
			"_defaults.yaml": "dimensions:\n  mysql_connections: [db]\ndefaults:\n  mysql_connections: abc\n  " + retiredCPU + ": 5\n",
			"tx.yaml":        "tenants:\n  tx: {}\n",
		}, want: map[string]NotServedKey{"mysql_connections": ns(NotServedRootDefaultRefused, "_defaults.yaml")}},
		// #3250: a registered `_` key under the root `defaults:` reaches no
		// tenant; an unregistered one is `unregistered` in every layer.
		{name: "L0 root reserved key", files: map[string]string{
			"_defaults.yaml": "dimensions:\n  mysql_connections: [db]\ndefaults:\n  mysql_connections: 80\n  _silent_mode: warning\n  _myth: 1\n",
			"tx.yaml":        "tenants:\n  tx: {}\n",
		}, want: map[string]NotServedKey{"_silent_mode": ns(NotServedRootDefaultsReserved, "_defaults.yaml"),
			"_myth": ns(NotServedUnregistered, "_defaults.yaml")}},
		{name: "root defaults a list", files: map[string]string{
			"_defaults.yaml": "defaults: [1, 2]\n",
			"tx.yaml":        "tenants:\n  tx: {}\n",
		}, want: map[string]NotServedKey{"defaults": ns(NotServedParseFailed, "_defaults.yaml")}},
		{name: "L1 subtree value rejected", files: map[string]string{
			"_defaults.yaml":     "dimensions:\n  mysql_connections: [db]\ndefaults:\n  mysql_connections: 80\n",
			"sub/_defaults.yaml": "defaults: {mysql_connections: abc}\n",
			"sub/tx.yaml":        "tenants:\n  tx: {}\n",
		}, want: map[string]NotServedKey{"mysql_connections": ns(NotServedValueRejected, "sub/_defaults.yaml")}},
		{name: "L1 syntax error", files: map[string]string{
			"_defaults.yaml":     "dimensions:\n  mysql_connections: [db]\ndefaults:\n  mysql_connections: 80\n",
			"sub/_defaults.yaml": "defaults: [\n",
			"sub/tx.yaml":        "tenants:\n  tx: {}\n",
		}, chain: []string{"sub/_defaults.yaml"}},
		{name: "root syntax error", files: map[string]string{
			"_defaults.yaml":     "defaults: [\n",
			"sub/_defaults.yaml": "dimensions:\n  mysql_connections: [db]\ndefaults:\n  mysql_connections: 40\n",
			"sub/tx.yaml":        "tenants:\n  tx: {}\n",
		}, chain: []string{"_defaults.yaml"}, want: map[string]NotServedKey{
			// The root no longer declares it, so the subtree value is the
			// build's undeliverable verdict.
			"mysql_connections": ns(NotServedUndeliverable, "sub/_defaults.yaml"),
		}},
		{name: "inline merge string", files: map[string]string{
			"_defaults.yaml":     "dimensions:\n  mysql_connections: [db]\ndefaults:\n  mysql_connections: 30\n",
			"sub/_defaults.yaml": "dimensions:\n  mysql_connections: [db]\ndefaults:\n  mysql_connections: 40\n",
			"sub/tx.yaml":        "tenants:\n  tx:\n    mysql_connections:\n      <<: {default: \"55\"}\n",
		}, want: map[string]NotServedKey{"mysql_connections": ns(NotServedValueUnparsed, "sub/tx.yaml")}},
		{name: "inline merge null", files: map[string]string{
			"_defaults.yaml":     "dimensions:\n  mysql_connections: [db]\ndefaults:\n  mysql_connections: 30\n",
			"sub/_defaults.yaml": "dimensions:\n  mysql_connections: [db]\ndefaults:\n  mysql_connections: 40\n",
			"sub/tx.yaml":        "tenants:\n  tx:\n    mysql_connections:\n      <<: {default: null}\n",
		}, want: map[string]NotServedKey{"mysql_connections": ns(NotServedValueUnparsed, "sub/_defaults.yaml")}},
		{name: "inline merge null, no subtree level", files: map[string]string{
			// /metrics falls back to the root's 30, which is the value shown.
			"_defaults.yaml": "dimensions:\n  mysql_connections: [db]\ndefaults:\n  mysql_connections: 30\n",
			"tx.yaml":        "tenants:\n  tx:\n    mysql_connections:\n      <<: {default: null}\n",
		}},
		{name: "unparseable in one window only", files: map[string]string{
			"_defaults.yaml": "dimensions:\n  mysql_connections: [db]\ndefaults:\n  mysql_connections: 30\n",
			"tx.yaml": "tenants:\n  tx:\n    mysql_connections:\n      default: \"60\"\n" +
				"      overrides:\n        - window: \"00:00-00:01\"\n          value: \"abc\"\n",
		}, want: map[string]NotServedKey{"mysql_connections": ns(NotServedValueUnparsed, "tx.yaml")}},
		// #2065: a window parseTimeWindow refuses never applies.
		{name: "window separator not a dash", files: map[string]string{
			"_defaults.yaml": "dimensions:\n  mysql_connections: [db]\ndefaults:\n  mysql_connections: 30\n",
			"tx.yaml": "tenants:\n  tx:\n    mysql_connections:\n      default: \"60\"\n" +
				"      overrides:\n        - window: \"01:00~09:00\"\n          value: \"1000\"\n",
		}, want: map[string]NotServedKey{"mysql_connections": ns(NotServedWindowInvalid, "tx.yaml")}},
		{name: "window hour 24", files: map[string]string{
			"_defaults.yaml": "dimensions:\n  mysql_connections: [db]\ndefaults:\n  mysql_connections: 30\n",
			"tx.yaml": "tenants:\n  tx:\n    mysql_connections:\n      default: \"60\"\n" +
				"      overrides:\n        - window: \"01:00-24:00\"\n          value: \"1000\"\n",
		}, want: map[string]NotServedKey{"mysql_connections": ns(NotServedWindowInvalid, "tx.yaml")}},
		{name: "window missing", files: map[string]string{
			"_defaults.yaml": "dimensions:\n  mysql_connections: [db]\ndefaults:\n  mysql_connections: 30\n",
			"tx.yaml": "tenants:\n  tx:\n    mysql_connections:\n      default: \"60\"\n" +
				"      overrides:\n        - value: \"1000\"\n",
		}, want: map[string]NotServedKey{"mysql_connections": ns(NotServedWindowInvalid, "tx.yaml")}},
		{name: "window start equals end", files: map[string]string{
			"_defaults.yaml": "dimensions:\n  mysql_connections: [db]\ndefaults:\n  mysql_connections: 30\n",
			"tx.yaml": "tenants:\n  tx:\n    mysql_connections:\n      default: \"60\"\n" +
				"      overrides:\n        - window: \"05:00-05:00\"\n          value: \"1000\"\n",
		}, want: map[string]NotServedKey{"mysql_connections": ns(NotServedWindowInvalid, "tx.yaml")}},
		{name: "window valid", files: map[string]string{
			"_defaults.yaml": "dimensions:\n  mysql_connections: [db]\ndefaults:\n  mysql_connections: 30\n",
			"tx.yaml": "tenants:\n  tx:\n    mysql_connections:\n      default: \"60\"\n" +
				"      overrides:\n        - window: \"22:00-06:00\"\n          value: \"1000\"\n",
		}},
		{name: "bad window in a subtree schedule", files: map[string]string{
			"_defaults.yaml": "dimensions:\n  mysql_connections: [db]\ndefaults:\n  mysql_connections: 30\n",
			"sub/_defaults.yaml": "dimensions:\n  mysql_connections: [db]\ndefaults:\n  mysql_connections:\n    default: \"60\"\n" +
				"    overrides:\n      - window: \"01:00~09:00\"\n        value: \"1000\"\n",
			"sub/tx.yaml": "tenants:\n  tx: {}\n",
		}, want: map[string]NotServedKey{"mysql_connections": ns(NotServedWindowInvalid, "sub/_defaults.yaml")}},
		{name: "bad window and an unparseable value", files: map[string]string{
			"_defaults.yaml": "dimensions:\n  mysql_connections: [db]\ndefaults:\n  mysql_connections: 30\n",
			"tx.yaml": "tenants:\n  tx:\n    mysql_connections:\n      default: \"abc\"\n" +
				"      overrides:\n        - window: \"05:00-05:00\"\n          value: \"1000\"\n",
		}, want: map[string]NotServedKey{"mysql_connections": ns(NotServedValueUnparsed, "tx.yaml")}},
		{name: "critical row dropped", files: map[string]string{
			"_defaults.yaml": "dimensions:\n  mysql_connections: [db]\ndefaults:\n  mysql_connections: 30\n",
			"tx.yaml":        "tenants:\n  tx:\n    mysql_connections_critical: \"abc\"\n",
		}, want: map[string]NotServedKey{"mysql_connections_critical": ns(NotServedValueUnparsedDropped, "tx.yaml")}},
		{name: "dimensional row dropped", files: map[string]string{
			"_defaults.yaml": "dimensions:\n  mysql_connections: [db]\ndefaults:\n  mysql_connections: 30\n",
			"tx.yaml":        "tenants:\n  tx:\n    'mysql_connections{db=\"x\"}': \"abc\"\n",
		}, want: map[string]NotServedKey{`mysql_connections{db="x"}`: ns(NotServedValueUnparsedDropped, "tx.yaml")}},
		{name: "declared row dropped", files: map[string]string{
			"_defaults.yaml": "dimensions:\n  mysql_connections: [db]\ndefaults:\n  mysql_connections: 30\noptional_overrides:\n  - redis_memory\n",
			"tx.yaml":        "tenants:\n  tx:\n    redis_memory: \"abc\"\n",
		}, want: map[string]NotServedKey{"redis_memory": ns(NotServedValueUnparsedDropped, "tx.yaml")}},
		{name: "value with severity", files: map[string]string{
			"_defaults.yaml": "dimensions:\n  mysql_connections: [db]\ndefaults:\n  mysql_connections: 30\n",
			"tx.yaml":        "tenants:\n  tx:\n    mysql_connections: \"60:critical\"\n",
		}},
		{name: "subtree key undeliverable", files: map[string]string{
			"_defaults.yaml":     "dimensions:\n  mysql_connections: [db]\ndefaults:\n  mysql_connections: 30\n",
			"sub/_defaults.yaml": "dimensions:\n  mysql_connections: [db]\ndefaults:\n  redis_memory: 50\n",
			"sub/tx.yaml":        "tenants:\n  tx: {}\n",
		}, want: map[string]NotServedKey{"redis_memory": ns(NotServedUndeliverable, "sub/_defaults.yaml")}},
		{name: "root null undeclared", files: map[string]string{
			"_defaults.yaml": "dimensions:\n  mysql_connections: [db]\ndefaults:\n  mysql_connections: 30\n  redis_memory: null\n",
			"tx.yaml":        "tenants:\n  tx:\n    redis_memory: 60\n",
		}, want: map[string]NotServedKey{"redis_memory": ns(NotServedRootNullUndeclared, "tx.yaml")}},
		{name: "A0 canonical spelling deeper", files: map[string]string{
			"_defaults.yaml":      "dimensions:\n  mysql_connections: [db]\ndefaults:\n  mysql_threads_running: 80\n",
			"team/_defaults.yaml": "dimensions:\n  mysql_connections: [db]\ndefaults:\n  mysql_threads_running: 50\n",
			"team/tx.yaml":        "tenants:\n  tx: {}\n",
		}},
		{name: "A1 retired spelling deeper", files: map[string]string{
			"_defaults.yaml":      "dimensions:\n  mysql_connections: [db]\ndefaults:\n  mysql_threads_running: 80\n",
			"team/_defaults.yaml": "dimensions:\n  mysql_connections: [db]\ndefaults:\n  " + retiredCPU + ": 50\n",
			"team/tx.yaml":        "tenants:\n  tx: {}\n",
		}},
		// #2065: tx sets the threshold under the other spelling (platform
		// layer), so the build refuses the subtree value for tw only; tw's
		// file must not make tx's verdict value_rejected.
		{name: "subtree value rejected for a neighbour, tenant sets the alias", files: map[string]string{
			"_defaults.yaml":     "dimensions:\n  mysql_connections: [db]\ndefaults:\n  mysql_connections: 80\n",
			"_platform.yaml":     "tenants:\n  tx:\n    mysql_threads_running: {default: \"abc\", expires: \"2099-07-01T06:00:00Z\", reason: r}\n",
			"sub/_defaults.yaml": "dimensions:\n  mysql_connections: [db]\ndefaults:\n  " + retiredCPU + ":\n    default: \"33\"\n    overrides: \"01:00-09:00\"\n",
			"sub/tx.yaml":        "tenants:\n  tx:\n    mysql_connections: \"70\"\n",
			"sub/tw.yaml":        "tenants:\n  tw:\n    mysql_connections: \"70\"\n",
			// #4163: the root writes no spelling of mysql_threads_running, but
			// the built-in layer values it off, so the base phase reads tx's
			// value and drops it as unreadable (no default to fall back to) —
			// under both spellings the effective config shows; still no
			// value_rejected.
		}, want: map[string]NotServedKey{
			"mysql_threads_running": ns(NotServedValueUnparsedDropped, "_platform.yaml"),
			retiredCPU:              ns(NotServedValueUnparsedDropped, "sub/_defaults.yaml"),
		}},
		{name: "F3 retired spelling in the tenant", files: map[string]string{
			"_defaults.yaml": "dimensions:\n  mysql_connections: [db]\ndefaults:\n  mysql_threads_running: 80\n",
			"tx.yaml":        "tenants:\n  tx:\n    " + retiredCPU + ": \"60\"\n",
		}},
		{name: "F2c root wrapped", files: map[string]string{
			"_defaults.yaml": "dimensions:\n  mysql_connections: [db]\ndefaults:\n  pg_connections: 100\n",
			"tx.yaml":        "tenants:\n  tx: {}\n",
		}},
		{name: "F2 root unwrapped", files: map[string]string{
			"_defaults.yaml": "pg_connections: 100\n",
			"tx.yaml":        "tenants:\n  tx: {}\n",
		}, want: map[string]NotServedKey{"pg_connections": ns(NotServedRootDefaultsUnwrapped, "_defaults.yaml")}},
		{name: "root unwrapped, key read elsewhere", files: map[string]string{
			// `_routing_defaults` is the route generator's, read from the top
			// level: da-guard's root_defaults_unwrapped does not name it, and
			// neither does the build (one predicate, ActsWhenMerged).
			"_defaults.yaml": "pg_connections: 100\n_routing_defaults:\n  receiver: {type: webhook, url: \"https://example.invalid/h\"}\n",
			"tx.yaml":        "tenants:\n  tx: {}\n",
		}, want: map[string]NotServedKey{"pg_connections": ns(NotServedRootDefaultsUnwrapped, "_defaults.yaml")}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			tmp := t.TempDir()
			files := map[string]string{}
			for k, v := range tc.files {
				files[filepath.Join("conf.d", k)] = v
			}
			// A second tenant with nothing of its own: the tables are per
			// tenant, and it must not borrow tx's.
			files[filepath.Join("conf.d", "zz", "ty.yaml")] = "tenants:\n  ty: {}\n"
			testutil.WriteTree(t, tmp, files)
			root := filepath.Join(tmp, "conf.d")

			tree, err := EffectiveTree(root, nil, ScanOptions{}, fixedNow)
			if err != nil {
				t.Fatalf("EffectiveTree: %v", err)
			}
			byID := map[string]*EffectiveConfig{}
			for _, ec := range tree.Tenants {
				byID[ec.TenantID] = ec
			}
			tx := byID["tx"]
			if tx == nil {
				t.Fatalf("tenant tx missing from EffectiveTree (tenants %d)", len(tree.Tenants))
			}
			if !reflect.DeepEqual(tx.NotServed, tc.want) {
				t.Errorf("EffectiveTree NotServed = %v, want %v (effective_config %v)", tx.NotServed, tc.want, tx.EffectiveConfig)
			}
			if !reflect.DeepEqual(tx.ChainParseFailed, tc.chain) {
				t.Errorf("EffectiveTree ChainParseFailed = %v, want %v", tx.ChainParseFailed, tc.chain)
			}
			for id, ec := range byID {
				one, err := ResolveEffective(root, id, fixedNow)
				if err != nil {
					t.Fatalf("ResolveEffective(%s): %v", id, err)
				}
				if !reflect.DeepEqual(one.NotServed, ec.NotServed) || !reflect.DeepEqual(one.ChainParseFailed, ec.ChainParseFailed) {
					t.Errorf("%s: ResolveEffective NotServed %v ChainParseFailed %v, EffectiveTree %v %v",
						id, one.NotServed, one.ChainParseFailed, ec.NotServed, ec.ChainParseFailed)
				}
				if one.MergedHash != ec.MergedHash {
					t.Errorf("%s: merged_hash %s vs %s", id, one.MergedHash, ec.MergedHash)
				}
			}
			if ty := byID["ty"]; ty == nil {
				t.Error("tenant ty missing")
			} else if tc.name == "control" && (ty.NotServed != nil || ty.ChainParseFailed != nil) {
				t.Errorf("ty: NotServed %v ChainParseFailed %v, want none", ty.NotServed, ty.ChainParseFailed)
			}
		})
	}
}

// TestNotServed_ScopeEffectiveFillsNotServed: the gate (ScopeEffective)
// names what /metrics does not serve, as EffectiveTree does (#2065: da-guard's
// value_not_served reads it), and keeps stopping on an undecodable chain
// file where EffectiveTree reads it as empty.
func TestNotServed_ScopeEffectiveFillsNotServed(t *testing.T) {
	t.Parallel()
	tmp := t.TempDir()
	testutil.WriteTree(t, tmp, map[string]string{
		"conf.d/_defaults.yaml":     "defaults:\n  mysql_connections: 80\n",
		"conf.d/sub/_defaults.yaml": "defaults: {mysql_connections: [1, 2]}\n",
		"conf.d/sub/tx.yaml":        "tenants:\n  tx: {}\n",
	})
	root := filepath.Join(tmp, "conf.d")
	got, err := ScopeEffective(root, "", ScanOptions{}, fixedNow)
	if err != nil {
		t.Fatal(err)
	}
	want := map[string]NotServedKey{"mysql_connections": {Reason: NotServedValueRejected, File: "sub/_defaults.yaml"}}
	if len(got.Tenants) != 1 || !reflect.DeepEqual(got.Tenants[0].NotServed, want) {
		t.Fatalf("ScopeEffective tenants %+v: want tx with NotServed %v", got.Tenants, want)
	}
	tree, err := EffectiveTree(root, nil, ScanOptions{}, fixedNow)
	if err != nil {
		t.Fatal(err)
	}
	if !reflect.DeepEqual(tree.Tenants[0].NotServed, got.Tenants[0].NotServed) {
		t.Errorf("EffectiveTree NotServed %v, gate %v: want the same", tree.Tenants[0].NotServed, got.Tenants[0].NotServed)
	}

	broken := t.TempDir()
	testutil.WriteTree(t, broken, map[string]string{
		"conf.d/_defaults.yaml":     "defaults:\n  mysql_connections: 80\n",
		"conf.d/sub/_defaults.yaml": "defaults: [unclosed\n",
		"conf.d/sub/tx.yaml":        "tenants:\n  tx: {}\n",
	})
	broot := filepath.Join(broken, "conf.d")
	if _, err := ScopeEffective(broot, "", ScanOptions{}, fixedNow); err == nil {
		t.Error("ScopeEffective over an undecodable chain file: nil error, want the gate to stop")
	}
	if tr, err := EffectiveTree(broot, nil, ScanOptions{}, fixedNow); err != nil || len(tr.Tenants) != 1 || len(tr.Tenants[0].ChainParseFailed) != 1 {
		t.Errorf("EffectiveTree over an undecodable chain file: %+v, %v; want tx with ChainParseFailed", tr, err)
	}
}

// TestRejectRecorder_ChangesNoRow: the scrape path passes a nil recorder;
// resolving with one changes no row and records each unparseable value once.
func TestRejectRecorder_ChangesNoRow(t *testing.T) {
	t.Parallel()
	cfg := &ThresholdConfig{
		Defaults: map[string]float64{"mysql_connections": 30},
		Tenants: map[string]map[string]ScheduledValue{
			"tx": {"mysql_connections": {Default: "abc"}, "mysql_connections_critical": {Default: "x"}},
		},
	}
	at := scheduleDay
	plain, _ := cfg.resolveAtWithStats(at, nil, nil, nil)
	rec := &rejectRecorder{}
	recorded, _ := cfg.resolveAtWithStats(at, nil, nil, rec)
	if !reflect.DeepEqual(plain, recorded) {
		t.Errorf("rows differ with a recorder:\n%v\n%v", plain, recorded)
	}
	want := map[string]map[string]string{"tx": {
		"mysql_connections":          NotServedValueUnparsed,
		"mysql_connections_critical": NotServedValueUnparsedDropped,
	}}
	if !reflect.DeepEqual(rec.byTenant, want) {
		t.Errorf("recorded %v, want %v", rec.byTenant, want)
	}
}
