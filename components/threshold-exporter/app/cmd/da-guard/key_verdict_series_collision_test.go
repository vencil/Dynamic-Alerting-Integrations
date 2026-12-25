package main

// key_verdict_series_collision_test.go — two keys of a tenant that give one
// /metrics series fail the exporter's scrape for every tenant. The main gate
// refuses such a tree (metrics_not_gatherable), but tenant-api's writes and
// the route generator read only the key verdict: it must refuse it too.

import (
	"reflect"
	"strings"
	"testing"
)

// collisionsOf is a key-verdict document's series_collision findings, each as
// "file key tenants: other keys", after checking that each blocks and names the
// main gate's kind.
func collisionsOf(t *testing.T, doc map[string]any) []string {
	t.Helper()
	out := []string{}
	for _, f := range doc["findings"].([]any) {
		m := f.(map[string]any)
		if m["kind"] != "series_collision" {
			continue
		}
		if m["severity"] != "error" || m["blocks"] != true || m["gate_kind"] != "metrics_not_gatherable" ||
			m["reason"] != "same_series" {
			t.Errorf("finding %v: want a blocking error with gate_kind metrics_not_gatherable", m)
		}
		var who []string
		for _, x := range m["tenants"].([]any) {
			who = append(who, x.(string))
		}
		var others []string
		for _, x := range m["same_series_as"].([]any) {
			others = append(others, x.(string))
		}
		out = append(out, m["file"].(string)+" "+m["key"].(string)+" "+strings.Join(who, ",")+": "+strings.Join(others, ","))
	}
	return out
}

func TestKeyVerdict_KeysOfOneSeriesAreAnError(t *testing.T) {
	t.Parallel()
	const root = "dimensions:\n  redis_queue_length: [q, q_re]\ndefaults:\n  mysql_connection_usage_percent: 80\n  redis_queue_length: 10\n"
	tenant := func(id, body string) string { return "tenants:\n  " + id + ":\n" + body }
	const base, crit = "    mysql_connection_usage_percent: \"70:critical\"\n", "    mysql_connection_usage_percent_critical: 95\n"
	for name, tc := range map[string]struct {
		files map[string]string
		want  []string
	}{
		"both keys the tenant's own": {
			map[string]string{"_defaults.yaml": root, "tx.yaml": tenant("tx", base+crit), "ty.yaml": tenant("ty", crit)},
			[]string{`tx.yaml mysql_connection_usage_percent tx: mysql_connection_usage_percent_critical`}},
		// Only in a window of the day: a scrape at noon shows nothing.
		"in a window": {
			map[string]string{"_defaults.yaml": root, "tx.yaml": tenant("tx", crit+"    mysql_connection_usage_percent:\n"+
				"      default: \"70\"\n      overrides:\n        - window: \"01:00-02:00\"\n          value: \"70:critical\"\n")},
			[]string{`tx.yaml mysql_connection_usage_percent tx: mysql_connection_usage_percent_critical`}},
		"exact label beside a regex label exported alike": {
			map[string]string{"_defaults.yaml": root, "tx.yaml": tenant("tx",
				"    'redis_queue_length{q=~\"a\"}': 2\n    'redis_queue_length{q_re=\"a\"}': 3\n")},
			[]string{`tx.yaml redis_queue_length{q=~"a"} tx: redis_queue_length{q_re="a"}`}},
		// The tenant's own key against one it inherits: on the tenant's file.
		"the other key from a profile": {
			map[string]string{"_defaults.yaml": root,
				"_profiles.yaml": "profiles:\n  gold:\n    mysql_connection_usage_percent_critical: \"95\"\n",
				"tx.yaml":        tenant("tx", "    _profile: gold\n"+base), "ty.yaml": tenant("ty", "    _profile: gold\n")},
			[]string{`tx.yaml mysql_connection_usage_percent tx: mysql_connection_usage_percent_critical`}},
		// Both inherited: one finding on the profile, naming every tenant.
		"both keys from a profile": {
			map[string]string{"_defaults.yaml": root, "_profiles.yaml": "profiles:\n  gold:\n" + base + crit,
				"tx.yaml": tenant("tx", "    _profile: gold\n"), "ty.yaml": tenant("ty", "    _profile: gold\n")},
			[]string{`_profiles.yaml mysql_connection_usage_percent tx,ty: mysql_connection_usage_percent_critical`}},
		// Named as written: a retired spelling and a dimensional key
		// in another label order.
		"a retired spelling": {
			map[string]string{"_defaults.yaml": root, "tx.yaml": tenant("tx", "    mysql_cpu: \"70:critical\"\n    mysql_cpu_critical: 80\n"),
				"ty.yaml": tenant("ty", "    mysql_cpu: \"70:critical\"\n    mysql_threads_running_critical: 80\n")},
			[]string{"tx.yaml mysql_cpu tx: mysql_cpu_critical", "ty.yaml mysql_cpu ty: mysql_threads_running_critical"}},
		"a dimensional key not in canonical spelling": {
			map[string]string{"_defaults.yaml": root, "tx.yaml": tenant("tx",
				"    \"redis_queue_length{q=~'a'}\": 2\n    \"redis_queue_length{q_re='a'}\": 3\n")},
			[]string{"tx.yaml redis_queue_length{q=~'a'} tx: redis_queue_length{q_re='a'}"}},
		"control: a warning base and its critical": {
			map[string]string{"_defaults.yaml": root, "tx.yaml": tenant("tx", "    mysql_connection_usage_percent: \"70\"\n"+crit)}, []string{}},
		"control: the critical switched off": {
			map[string]string{"_defaults.yaml": root, "tx.yaml": tenant("tx",
				base+"    mysql_connection_usage_percent_critical: disable\n")}, []string{}},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			doc := runDoc(t, keyVerdictCmd, "--config-dir", writeConfD(t, tc.files), "--at", "2026-07-01T12:00:00Z")
			if got := collisionsOf(t, doc); !reflect.DeepEqual(got, tc.want) {
				t.Errorf("series_collision findings\n got %q\nwant %q", got, tc.want)
			}
			if doc["blocks"] != (len(tc.want) > 0) {
				t.Errorf("blocks %v with %d finding(s)", doc["blocks"], len(tc.want))
			}
		})
	}
}

// A `da-guard write` that makes a collision is refused, once: by
// metrics_not_gatherable on a tree whose /metrics was served, by
// series_collision on one that already failed for another tenant (the gate's
// finding is one per tree, so it was there before). One it leaves alone does
// not block it.
func TestWrite_ACollisionIsRefusedOnceWhenTheWriteMakesIt(t *testing.T) {
	const root = "dimensions:\n  redis_memory: [q, q_re]\ndefaults:\n  mysql_connection_usage_percent: 80\n  redis_memory: 70\n"
	const base, crit = "    mysql_connection_usage_percent: \"70:critical\"\n", "    mysql_connection_usage_percent_critical: 95\n"
	set := func(key string) string {
		return `{"files":[{"path":"ta.yaml","ops":[{"op":"set","path":["tenants","ta","` + key + `"],"value":{"str":"95"}}]}]}`
	}
	fine := "tenants:\n  tb:\n    redis_memory: \"60\"\n"
	three := "    'redis_memory{q=~\"A,B\"}': 1\n    'redis_memory{q=~\"A\"}': 2\n    'redis_memory{q_re=\"A\"}': 3\n"
	broken := "tenants:\n  tb:\n" + base + crit
	for _, tc := range []struct {
		name, ta, tb, in string
		want             []string
	}{
		{"served before", base, fine, set("mysql_connection_usage_percent_critical"), []string{"finding  "}},
		{"already failing for another tenant", base, broken, set("mysql_connection_usage_percent_critical"),
			[]string{"series_collision ta.yaml ta"}},
		{"in a retired spelling", "    mysql_cpu: \"70:critical\"\n", broken, set("mysql_cpu_critical"),
			[]string{"series_collision ta.yaml ta"}},
		{"by binding a profile that holds both keys", "    redis_memory: 1\n", broken, `{"files":[{"path":"ta.yaml","ops":[` +
			`{"op":"set","path":["tenants","ta","_profile"],"value":{"str":"gold"}}]}]}`, []string{"series_collision _profiles.yaml ta"}},
		{"one of three colliding keys removed", three, broken, `{"files":[{"path":"ta.yaml","ops":[` +
			`{"op":"unset","path":["tenants","ta","redis_memory{q=~\"A,B\"}"]}]}]}`, nil},
		{"a key that already collided from a profile, written in the tenant's file", "    _profile: gold\n", broken,
			set("mysql_connection_usage_percent_critical"), nil},
		{"the tenant's own, untouched", base + crit, fine, set("redis_memory"), nil},
	} {
		t.Run(tc.name, func(t *testing.T) {
			dir := writeTree(t, map[string]string{"_defaults.yaml": root, "ta.yaml": "tenants:\n  ta:\n" + tc.ta, "tb.yaml": tc.tb,
				"_profiles.yaml": "profiles:\n  gold:\n" + base + crit})
			code, res := runBatch(t, writeCmd, tc.in, "--config-dir", dir, "--dry-run")
			if tc.want == nil {
				if code != exitOK {
					t.Fatalf("exit %d %v (%v)", code, worsenedOf(res), res.Message)
				}
				return
			}
			if code != exitFindings || !reflect.DeepEqual(worsenedOf(res), tc.want) {
				t.Fatalf("exit %d worsened %q, want %q", code, worsenedOf(res), tc.want)
			}
			if m := res.Worsened[0].Message; !strings.Contains(m, "_critical") {
				t.Errorf("message %q does not name the other key", m)
			}
		})
	}
}
