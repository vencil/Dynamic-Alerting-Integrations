package config

import (
	"fmt"
	"strings"
	"testing"
)

// retiredSpelling is the #1231 retired spelling of mysql_threads_running,
// built so no test line writes it as a live key.
const retiredSpelling = "mysql_" + "cpu"

// threadsRows is the mysql_threads_running rows tenant tx is served.
func threadsRows(cfg *ThresholdConfig) string {
	var out []string
	for _, r := range offRows(cfg, "tx", "mysql", fixedNow) {
		if strings.HasPrefix(r, "mysql_threads_running") {
			out = append(out, r)
		}
	}
	return strings.Join(out, "|")
}

// #4253: one root `_defaults.yaml` writing both spellings of a threshold.
// The line the root refuses is a line it does not take, whatever the value
// looks like — so the other spelling's value is served; with both taken (or
// neither) the canonical one wins.
func TestSpellingFold_RootTwinIsTheLineTheRootTakes(t *testing.T) {
	t.Parallel()
	for _, c := range []struct{ current, want string }{
		{"abc", "mysql_threads_running warning 7"},
		{".nan", "mysql_threads_running warning 7"},
		{".inf", "mysql_threads_running warning 7"},
		{`"off"`, "mysql_threads_running warning 7"},
		{"0x10", "mysql_threads_running warning 7"},
		{"9", "mysql_threads_running warning 9"},
	} {
		cfg := loadTree(t, map[string]string{
			"_defaults.yaml": "defaults:\n  mysql_threads_running: " + c.current + "\n  " + retiredSpelling + ": 7\n",
			"t.yaml":         "tenants:\n  tx:\n    _metadata: {owner: x}\n",
		})
		if got := threadsRows(cfg); got != c.want {
			t.Errorf("root %s beside %s: 7 served %q, want %q", c.current, retiredSpelling, got, c.want)
		}
	}
}

// #4253 A1: a refused line with no other spelling beside it stays refused —
// nothing is served for it, as before.
func TestSpellingFold_ARefusedRootLineAloneServesNothing(t *testing.T) {
	t.Parallel()
	cfg := loadTree(t, map[string]string{
		"_defaults.yaml": "defaults:\n  mysql_threads_running: abc\n",
		"t.yaml":         "tenants:\n  tx:\n    _metadata: {owner: x}\n",
	})
	if got := threadsRows(cfg); got != "" {
		t.Errorf("root abc alone: %q, want nothing served", got)
	}
}

// #4253: the root decode folds the retired spelling into the canonical key —
// no reader downstream sees it — and records the spelling it kept.
func TestSpellingFold_RootDecodeHoldsOnlyTheCanonicalKey(t *testing.T) {
	t.Parallel()
	for _, c := range []struct{ body, kept string }{
		{"defaults:\n  " + retiredSpelling + ": 7\n", retiredSpelling},
		{"defaults:\n  mysql_threads_running: \"off\"\n  " + retiredSpelling + ": 7\n", retiredSpelling},
		{"defaults:\n  mysql_threads_running: 9\n  " + retiredSpelling + ": 7\n", "mysql_threads_running"},
	} {
		cfg, err := ParseConfigFile([]byte(c.body))
		if err != nil {
			t.Fatal(err)
		}
		if _, held := cfg.Defaults[retiredSpelling]; held {
			t.Errorf("%q: Defaults still holds %s", c.body, retiredSpelling)
		}
		if _, held := cfg.Defaults["mysql_threads_running"]; !held {
			t.Errorf("%q: Defaults lacks the canonical key", c.body)
		}
		if got := RootSpellingKept([]byte(c.body), "mysql_threads_running"); got != c.kept {
			t.Errorf("%q: RootSpellingKept = %q, want %q", c.body, got, c.kept)
		}
	}
}

// #4253: a tenant writing both spellings. The line the tenant layer takes is
// a threshold-shaped one: beside a value no reader takes (`abc`) the other
// spelling's value is the tenant's own — not the root's 30 — and a `disable`
// is a line it takes (canonical wins, the threshold is off).
func TestSpellingFold_TenantTwinIsTheLineTheTenantTakes(t *testing.T) {
	t.Parallel()
	for _, c := range []struct{ current, want string }{
		{`"abc"`, "mysql_threads_running warning 7"},
		{`"9"`, "mysql_threads_running warning 9"},
		{`"disable"`, ""},
	} {
		cfg := loadTree(t, map[string]string{
			"_defaults.yaml": "defaults:\n  mysql_threads_running: 30\n",
			"t.yaml":         "tenants:\n  tx:\n    mysql_threads_running: " + c.current + "\n    " + retiredSpelling + ": \"7\"\n",
		})
		if got := threadsRows(cfg); got != c.want {
			t.Errorf("tenant %s beside %s 7: %q, want %q", c.current, retiredSpelling, got, c.want)
		}
	}
}

// #4253 with #4263: the canonical line wins the fold but is time-boxed; once
// its `expires:` passes it is as deleted, and the retired spelling's line —
// which the tenant layer takes — is what the tenant then writes.
func TestSpellingFold_AnExpiredCanonicalLineGivesWayToTheOtherSpelling(t *testing.T) {
	t.Parallel()
	files := map[string]string{
		"_defaults.yaml": "defaults:\n  mysql_threads_running: 30\n",
		"t.yaml": "tenants:\n  tx:\n    mysql_threads_running:\n      default: \"9\"\n      expires: \"2026-06-01T00:00:00Z\"\n" +
			"    " + retiredSpelling + ": \"7\"\n",
	}
	before := loadTreeAt(t, files, fixedNow.AddDate(-1, 0, 0))
	var rows []string
	for _, r := range offRows(before, "tx", "mysql", fixedNow.AddDate(-1, 0, 0)) {
		if strings.HasPrefix(r, "mysql_threads_running") {
			rows = append(rows, r)
		}
	}
	if got := strings.Join(rows, "|"); got != "mysql_threads_running warning 9" {
		t.Errorf("before expires: %q, want the canonical line's 9", got)
	}
	if got := threadsRows(loadTreeAt(t, files, fixedNow)); got != "mysql_threads_running warning 7" {
		t.Errorf("after expires: %q, want the other spelling's 7", got)
	}
	// The tenant-api merge reads the wall clock — past the June expires:.
	m := MergeTenantWithRootDefaults(writeUndeliverableTree(t, files), "tx", []byte(files["t.yaml"]), fixedNow)
	if got := threadsRows(&m.display); got != "mysql_threads_running warning 7" {
		t.Errorf("tenant-api after expires: %q, want /metrics' 7", got)
	}
}

// #4253: the decode folds the retired spelling, and what was written is
// still told — the deprecated-keys count and the rename notices.
func TestSpellingFold_WhatWasWrittenIsStillTold(t *testing.T) {
	t.Parallel()
	cfg := loadTree(t, map[string]string{
		"_defaults.yaml": "defaults:\n  mysql_threads_running: 30\n",
		"t.yaml": "tenants:\n  tx:\n    " + retiredSpelling + ": \"7\"\n" +
			"  ty:\n    mysql_threads_running: \"abc\"\n    " + retiredSpelling + ": \"7\"\n",
	})
	if _, st := rowsAndStats(cfg.Resolve(fixedNow, ResolveOptions{})); st.PerTenantDeprecatedKeys["tx"] != 1 || st.PerTenantDeprecatedKeys["ty"] != 1 {
		got := st.PerTenantDeprecatedKeys
		t.Errorf("deprecated keys %v, want 1 for tx and ty", got)
	}
	notices := strings.Join(cfg.ValidateTenantKeys().Notices, "\n")
	for _, want := range []string{
		`tenant=tx: key "` + retiredSpelling + `" was renamed to "mysql_threads_running"`,
		`tenant=ty: "mysql_threads_running" has no value this layer takes, so the deprecated "` + retiredSpelling + `" beside it is served`,
	} {
		if !strings.Contains(notices, want) {
			t.Errorf("notices lack %q:\n%s", want, notices)
		}
	}
}

// #4253: /effective folds the root `_defaults.yaml` by the root's own reading
// (rootTakesRaw), as /metrics does — `"off"` is a value the root refuses,
// though a subtree level would take it as its `disable`.
func TestSpellingFold_EffectiveReadsTheRootAsTheRootDecodeDoes(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	writeMergeTree(t, dir, map[string]string{
		"_defaults.yaml": "defaults:\n  mysql_threads_running: \"off\"\n  " + retiredSpelling + ": 7\n",
		"tx.yaml":        "tenants:\n  tx:\n    _metadata: {owner: x}\n",
	})
	ec, err := ResolveEffective(dir, "tx", fixedNow)
	if err != nil {
		t.Fatal(err)
	}
	// /effective names the line as the root wrote it (#2031).
	if got := ec.EffectiveConfig[retiredSpelling]; fmt.Sprint(got) != "7" {
		t.Errorf("/effective %s = %v, want the root's other line, 7 (as /metrics)", retiredSpelling, got)
	}
	if got, held := ec.EffectiveConfig["mysql_threads_running"]; held {
		t.Errorf("/effective also shows mysql_threads_running = %v, a line the root does not take", got)
	}
}

// #4253 review F1: merged_hash is the merge's, the same on every path that
// computes it — /effective's and the exporter's (ComputeMergedHash) — for a
// root writing a twin the root and a subtree level read differently.
func TestSpellingFold_MergedHashIsOneOnEveryPath(t *testing.T) {
	t.Parallel()
	root := "defaults:\n  mysql_threads_running: \"off\"\n  " + retiredSpelling + ": 7\n"
	tenant := "tenants:\n  tx:\n    _metadata: {owner: x}\n"
	dir := t.TempDir()
	writeMergeTree(t, dir, map[string]string{"_defaults.yaml": root, "tx.yaml": tenant})
	ec, err := ResolveEffective(dir, "tx", fixedNow)
	if err != nil {
		t.Fatal(err)
	}
	merge, err := effectiveMergedHash([]byte(tenant), "tx", [][]byte{[]byte(root)}, TenantLayers{})
	if err != nil {
		t.Fatal(err)
	}
	if ec.MergedHash != merge {
		t.Errorf("/effective merged_hash %s, ComputeMergedHash %s: one merge, one hash", ec.MergedHash, merge)
	}
}

// #4253 review F2: a tenant writing both spellings, the canonical line kept,
// still writes the retired one — it is counted, as the notice names it.
func TestSpellingFold_AFoldedRetiredLineIsStillCounted(t *testing.T) {
	t.Parallel()
	cfg := loadTree(t, map[string]string{
		"_defaults.yaml": "defaults:\n  mysql_threads_running: 30\n",
		"t.yaml":         "tenants:\n  tx:\n    " + retiredSpelling + ": \"7\"\n    mysql_threads_running: \"9\"\n",
	})
	if _, st := rowsAndStats(cfg.Resolve(fixedNow, ResolveOptions{})); st.PerTenantDeprecatedKeys["tx"] != 1 {
		t.Errorf("deprecated keys %v, want tx 1", st.PerTenantDeprecatedKeys)
	}
}

// #4253 review F3: a null is no line (#2418) — beside the other spelling it
// is no duplicate, and a redundant override beside it is still judged.
func TestSpellingFold_ANullOtherSpellingIsNoDuplicate(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	writeMergeTree(t, dir, map[string]string{
		"_defaults.yaml": "defaults:\n  mysql_threads_running: 30\n",
		"sub/tx.yaml":    "tenants:\n  tx:\n    mysql_threads_running: \"30\"\n    " + retiredSpelling + ": null\n",
	})
	ec, err := ResolveEffective(dir, "tx", fixedNow)
	if err != nil {
		t.Fatal(err)
	}
	if len(ec.NotServed) != 0 {
		t.Errorf("not_served %v, want none: a null writes nothing", ec.NotServed)
	}
	if _, judged := ec.JudgeableTenantOverrides()["mysql_threads_running"]; !judged {
		t.Errorf("judgeable overrides %v lack mysql_threads_running", ec.JudgeableTenantOverrides())
	}
}

// #4253: the decode holds a retired spelling's line under the canonical key,
// but what names the line — here an expiry event — spells it as written.
func TestSpellingFold_AnExpiryEventNamesTheLineAsWritten(t *testing.T) {
	t.Parallel()
	cfg := loadTree(t, map[string]string{
		"_defaults.yaml": "defaults:\n  mysql_threads_running: 30\n",
		"t.yaml": "tenants:\n  tx:\n    " + retiredSpelling + ":\n      default: \"44\"\n" +
			"      expires: \"2099-01-01T00:00:00Z\"\n",
	})
	var got []string
	for _, e := range cfg.ResolveThresholdExpiriesAtLogf(fixedNow, nil) {
		got = append(got, e.Tenant+"/"+e.MetricKey)
	}
	if strings.Join(got, ",") != "tx/"+retiredSpelling {
		t.Errorf("expiry events %v, want tx/%s (the line as written)", got, retiredSpelling)
	}
}

// #4253 review (CodeRabbit): a version label check names the key as the
// tenant wrote it, as the rename notice beside it does.
func TestSpellingFold_AVersionCheckNamesTheKeyAsWritten(t *testing.T) {
	t.Parallel()
	written := retiredSpelling + `{version="BAD!"}`
	cfg := loadTree(t, map[string]string{
		"_defaults.yaml": "defaults:\n  mysql_threads_running: 30\n",
		"t.yaml":         "tenants:\n  tx:\n    '" + written + "': \"5\"\n",
	})
	var keys []string
	for _, c := range cfg.ValidateTenantKeys().KeyChecks {
		if !c.Kind.IsRenamed() {
			keys = append(keys, c.Key)
		}
	}
	if len(keys) == 0 {
		t.Fatal("premise: no version label check")
	}
	for _, k := range keys {
		if k != written {
			t.Errorf("version check names %q, want %q (as written)", k, written)
		}
	}
}

// #4253 review (CodeRabbit): an expired `_critical` line gives way to the
// other spelling only when the critical reader can read that one; else it
// keeps serving (#4263: an expired value whose absence leaves the key
// unserved is put back).
func TestSpellingFold_AnExpiredCriticalLineKeepsServingOverAnUnreadableOther(t *testing.T) {
	t.Parallel()
	for _, c := range []struct{ other, want string }{
		{`"7:critical"`, "mysql_threads_running critical 9"},
		{`"7"`, "mysql_threads_running critical 7"},
	} {
		cfg := loadTree(t, map[string]string{
			"_defaults.yaml": "defaults:\n  mysql_threads_running: 30\n",
			"t.yaml": "tenants:\n  tx:\n    mysql_threads_running_critical:\n      default: \"9\"\n" +
				"      expires: \"2026-06-01T00:00:00Z\"\n    " + retiredSpelling + "_critical: " + c.other + "\n",
		})
		var got []string
		for _, r := range strings.Split(threadsRows(cfg), "|") {
			if strings.Contains(r, "critical") {
				got = append(got, r)
			}
		}
		if strings.Join(got, "|") != c.want {
			t.Errorf("other %s: critical rows %v, want %q", c.other, got, c.want)
		}
	}
}

// #4253 review (CodeRabbit): two root platform files writing one profile's
// threshold in the two spellings — the later file's line is the profile's,
// on /effective as on /metrics.
func TestSpellingFold_ALaterProfileFileWinsAcrossSpellings(t *testing.T) {
	t.Parallel()
	files := map[string]string{
		"_defaults.yaml": "defaults:\n  mysql_threads_running: 30\n",
		"_a.yaml":        "profiles:\n  p:\n    mysql_threads_running: \"70\"\n",
		"_b.yaml":        "profiles:\n  p:\n    " + retiredSpelling + ": \"60\"\n",
		"tx.yaml":        "tenants:\n  tx:\n    _profile: p\n",
	}
	if got := threadsRows(loadTree(t, files)); got != "mysql_threads_running warning 60" {
		t.Fatalf("premise: /metrics %q, want the later file's 60", got)
	}
	dir := t.TempDir()
	writeMergeTree(t, dir, files)
	ec, err := ResolveEffective(dir, "tx", fixedNow)
	if err != nil {
		t.Fatal(err)
	}
	var vals []string
	for k, v := range ec.EffectiveConfig {
		if c, _ := canonicalKeyFor(k); c == "mysql_threads_running" {
			vals = append(vals, k+"="+fmt.Sprint(v))
		}
	}
	// The profile layer is laid canonically (canonicalView), as on /metrics.
	if strings.Join(vals, ",") != "mysql_threads_running=60" {
		t.Errorf("/effective %v, want mysql_threads_running=60 (as /metrics)", vals)
	}
}
