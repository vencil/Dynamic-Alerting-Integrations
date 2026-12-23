package config

// Unit tests for the leaf merge (mergeInto) + canonicalJSON + ComputeMergedHash isolated
// from the golden fixtures. The golden parity test (app/config_golden_parity_test.go)
// drives the full Python-parity path; these tests cover individual semantic
// rules from ADR-017 so that a regression can be localized quickly.

import (
	"reflect"
	"strings"
	"testing"
)

// leafMerge is mergeInto(base, over) returning base, which it writes.
func leafMerge(base, over map[string]any) map[string]any {
	mergeInto(base, over)
	return base
}

// TestMergeInto_ScalarOverride — child scalar overwrites parent scalar.
func TestMergeInto_ScalarOverride(t *testing.T) {
	t.Parallel()
	base := map[string]any{"cpu": 70, "memory": 75}
	over := map[string]any{"cpu": 85}
	got := leafMerge(base, over)

	if got["cpu"] != 85 {
		t.Errorf("cpu=%v, want 85", got["cpu"])
	}
	if got["memory"] != 75 {
		t.Errorf("memory=%v, want 75 (preserved)", got["memory"])
	}
	// over must not have been mutated
	if over["cpu"] != 85 || len(over) != 1 {
		t.Errorf("mergeInto mutated over: %v", over)
	}
}

// TestMergeInto_NestedDictRecurse — nested dicts merge field-by-field.
func TestMergeInto_NestedDictRecurse(t *testing.T) {
	t.Parallel()
	base := map[string]any{
		"threshold": map[string]any{"cpu": 70, "memory": 75},
	}
	over := map[string]any{
		"threshold": map[string]any{"cpu": 85, "disk": 90},
	}
	got := leafMerge(base, over)

	th := got["threshold"].(map[string]any)
	if th["cpu"] != 85 {
		t.Errorf("threshold.cpu=%v, want 85", th["cpu"])
	}
	if th["memory"] != 75 {
		t.Errorf("threshold.memory=%v, want 75", th["memory"])
	}
	if th["disk"] != 90 {
		t.Errorf("threshold.disk=%v, want 90", th["disk"])
	}
}

// TestMergeInto_ArrayReplaceNotConcat — KEY trap #7 from §8.11.2.
// Arrays are REPLACED by the override, not concatenated.
func TestMergeInto_ArrayReplaceNotConcat(t *testing.T) {
	t.Parallel()
	base := map[string]any{
		"receivers": []any{"email", "slack"},
	}
	over := map[string]any{
		"receivers": []any{"pagerduty"},
	}
	got := leafMerge(base, over)

	r := got["receivers"].([]any)
	if len(r) != 1 {
		t.Errorf("expected 1 receiver (replace), got %d: %v", len(r), r)
	}
	if r[0] != "pagerduty" {
		t.Errorf("expected ['pagerduty'], got %v", r)
	}
}

// TestMergeInto_NilOptOutIsReservedKeysOnly — KEY trap #6 from §8.11.2.
// YAML null (`~`) in an override removes the key only when
// the key is reserved (`_`-prefixed). On a threshold key it is a no-op,
// because the emitting path (collector.go → Resolve) ignores it and
// falls back to the platform default — deleting it here made /effective
// contradict /metrics. Renamed from TestDeepMerge_NilDeletesKey, whose name
// asserted the blanket rule that turned out to be the bug.
func TestMergeInto_NilOptOutIsReservedKeysOnly(t *testing.T) {
	t.Parallel()
	base := map[string]any{
		"_silent_mode": "warning",
		"alert_group":  "baseline",
		"threshold":    map[string]any{"cpu": 70, "memory": 75},
	}
	over := map[string]any{
		"_silent_mode": nil,
		"alert_group":  nil,
		"threshold":    map[string]any{"memory": nil, "connections": 50},
	}
	got := leafMerge(base, over)

	// Reserved (`_`-prefixed) key: the ADR-017 opt-out still applies.
	if _, has := got["_silent_mode"]; has {
		t.Errorf("_silent_mode should have been deleted, got %v", got["_silent_mode"])
	}
	// Non-reserved key: null is NOT an opt-out. Deleting it would make
	// GET /tenants/{id}/effective report a threshold as gone while
	// collector.go still emits the platform default for it. Use "disable" to stop alerting on a threshold key.
	if got["alert_group"] != "baseline" {
		t.Errorf("alert_group=%v, want baseline (null is not an opt-out on a non-reserved key)", got["alert_group"])
	}
	th := got["threshold"].(map[string]any)
	if th["memory"] != 75 {
		t.Errorf("threshold.memory=%v, want 75 (the rule applies at every depth)", th["memory"])
	}
	if th["cpu"] != 70 {
		t.Errorf("threshold.cpu=%v, want 70 (preserved)", th["cpu"])
	}
	if th["connections"] != 50 {
		t.Errorf("threshold.connections=%v, want 50 (added)", th["connections"])
	}
}

// TestMergeInto_MetadataNeverInherited — KEY trap #4 from §8.11.2.
// `_metadata` in a parent is dropped when merging into a child.
func TestMergeInto_MetadataNeverInherited(t *testing.T) {
	t.Parallel()
	base := map[string]any{"threshold": map[string]any{"cpu": 70}}
	// _metadata in the "override" side (which is where describe_tenant.py
	// checks) should be ignored. But describe_tenant.py applies `merged =
	// deep_merge(merged, defaults_block)` — defaults IS the override relative
	// to the accumulating merged. So `_metadata` in a defaults block gets
	// dropped. Simulate that:
	defaultsAsOverride := map[string]any{
		"_metadata": map[string]any{"domain": "db"},
		"threshold": map[string]any{"memory": 75},
	}
	got := leafMerge(base, defaultsAsOverride)

	if _, has := got["_metadata"]; has {
		t.Errorf("_metadata should have been skipped, got %v", got["_metadata"])
	}
	th := got["threshold"].(map[string]any)
	if th["cpu"] != 70 || th["memory"] != 75 {
		t.Errorf("threshold merge wrong: %v", th)
	}
}

// TestMergeInto_DeepNesting exercises 4-level nesting (matches full-l0-l3's
// fixture depth). Confirms recursion terminates and copies don't share
// backing state.
func TestMergeInto_DeepNesting(t *testing.T) {
	t.Parallel()
	base := map[string]any{
		"a": map[string]any{
			"b": map[string]any{
				"c": map[string]any{
					"d": 1,
					"e": 2,
				},
			},
		},
	}
	over := map[string]any{
		"a": map[string]any{
			"b": map[string]any{
				"c": map[string]any{
					"d": 99,
				},
				"f": map[string]any{"g": 3},
			},
		},
	}
	got := leafMerge(base, over)

	leaf := got["a"].(map[string]any)["b"].(map[string]any)["c"].(map[string]any)
	if leaf["d"] != 99 {
		t.Errorf("a.b.c.d=%v, want 99", leaf["d"])
	}
	if leaf["e"] != 2 {
		t.Errorf("a.b.c.e=%v, want 2 (preserved from base)", leaf["e"])
	}
	// Mutate got deeply; over must be untouched: a value taken from over
	// is a copy, so merging a shared parsed level in never writes it.
	leaf["d"] = "MUTATED"
	got["a"].(map[string]any)["b"].(map[string]any)["f"].(map[string]any)["g"] = "MUTATED"
	overB := over["a"].(map[string]any)["b"].(map[string]any)
	if d := overB["c"].(map[string]any)["d"]; d != 99 {
		t.Errorf("deep mutation leaked to over: over.a.b.c.d=%v", d)
	}
	if g := overB["f"].(map[string]any)["g"]; g != 3 {
		t.Errorf("deep mutation leaked to over: over.a.b.f.g=%v", g)
	}
}

// TestMergeInto_TypeMismatchOverrides — when parent is a scalar and child is
// a dict (or vice versa), child wins wholesale. This prevents a "dict expected"
// panic and matches Python's `isinstance(... dict)` guard.
func TestMergeInto_TypeMismatchOverrides(t *testing.T) {
	t.Parallel()
	base := map[string]any{"x": "scalar"}
	over := map[string]any{"x": map[string]any{"y": 1}}
	got := leafMerge(base, over)
	if _, ok := got["x"].(map[string]any); !ok {
		t.Errorf("x should be a dict after type-mismatched override, got %T", got["x"])
	}

	// Reverse direction
	base2 := map[string]any{"x": map[string]any{"y": 1}}
	over2 := map[string]any{"x": "scalar"}
	got2 := leafMerge(base2, over2)
	if got2["x"] != "scalar" {
		t.Errorf("x should be scalar after type-mismatch, got %T (%v)", got2["x"], got2["x"])
	}
}

// TestCanonicalJSON_SortsKeysAndNoSpaces verifies byte-for-byte parity with
// Python's json.dumps(..., sort_keys=True, separators=(",", ":"), ensure_ascii=False).
func TestCanonicalJSON_SortsKeysAndNoSpaces(t *testing.T) {
	t.Parallel()
	data := map[string]any{
		"z": 1,
		"a": 2,
		"m": map[string]any{"y": "B", "x": "A"},
	}
	got, err := canonicalJSON(data)
	if err != nil {
		t.Fatalf("canonicalJSON: %v", err)
	}
	want := `{"a":2,"m":{"x":"A","y":"B"},"z":1}`
	if string(got) != want {
		t.Errorf("canonicalJSON = %q, want %q", got, want)
	}
}

// TestCanonicalJSON_NoHTMLEscape — `<`, `>`, `&` must remain literal to
// match Python's ensure_ascii=False (Go encoding/json's default SetEscapeHTML
// would emit \u003c \u003e \u0026).
func TestCanonicalJSON_NoHTMLEscape(t *testing.T) {
	t.Parallel()
	data := map[string]any{"s": "a<b>c&d"}
	got, err := canonicalJSON(data)
	if err != nil {
		t.Fatalf("canonicalJSON: %v", err)
	}
	if !strings.Contains(string(got), "<b>") {
		t.Errorf("canonicalJSON escaped HTML: %s", got)
	}
	if strings.Contains(string(got), `\u003c`) {
		t.Errorf("canonicalJSON emitted \\u003c: %s", got)
	}
}

// TestCanonicalJSON_NestedArraysSortInnerMaps — arrays whose elements are
// maps must still have each element's keys sorted. This is trap #9 from
// §8.11.2 (Python `sort_keys=True` recurses; we need Go to do the same).
func TestCanonicalJSON_NestedArraysSortInnerMaps(t *testing.T) {
	t.Parallel()
	data := map[string]any{
		"xs": []any{
			map[string]any{"z": 1, "a": 2},
			map[string]any{"b": 3, "a": 4},
		},
	}
	got, err := canonicalJSON(data)
	if err != nil {
		t.Fatalf("canonicalJSON: %v", err)
	}
	want := `{"xs":[{"a":2,"z":1},{"a":4,"b":3}]}`
	if string(got) != want {
		t.Errorf("canonicalJSON = %q, want %q", got, want)
	}
}

// TestComputeMergedHash_NoDefaults — tenant with empty chain produces a
// hash of just its own config. Mirrors the `flat` golden scenario.
func TestComputeMergedHash_NoDefaults(t *testing.T) {
	t.Parallel()
	tenantYAML := []byte(`tenants:
  tenant-a:
    threshold:
      cpu: 80
      memory: 75
    alert_group: default
`)
	got, err := ComputeMergedHashFromChain(tenantYAML, "tenant-a", nil, TenantLayers{})
	if err != nil {
		t.Fatalf("ComputeMergedHash: %v", err)
	}
	// Matches golden flat/tenant-a. The merge lays the built-in layer
	// under the tenant even with no chain, so the hash is that of the
	// tenant body plus the built-in table: Python's json.dumps(sort_keys=True,
	// separators=(",", ":"), ensure_ascii=False) of that dict, first 16 hex.
	want := "4c8522285238012a"
	if got != want {
		t.Errorf("got %q, want %q (flat scenario)", got, want)
	}
}

// TestComputeMergedHash_Deterministic — same input → same hash across calls.
// Protects against map-iteration-order leaking into output.
func TestComputeMergedHash_Deterministic(t *testing.T) {
	t.Parallel()
	tenantYAML := []byte(`tenants:
  t:
    a: 1
    b: 2
    c: 3
    d: 4
    e: 5
    f: 6
`)
	const runs = 50
	first, err := ComputeMergedHashFromChain(tenantYAML, "t", nil, TenantLayers{})
	if err != nil {
		t.Fatalf("ComputeMergedHash: %v", err)
	}
	for i := 0; i < runs; i++ {
		got, err := ComputeMergedHashFromChain(tenantYAML, "t", nil, TenantLayers{})
		if err != nil {
			t.Fatalf("run %d: %v", i, err)
		}
		if got != first {
			t.Fatalf("run %d produced %q, expected %q (non-deterministic!)", i, got, first)
		}
	}
}

// TestComputeMergedHash_MissingTenantErrors — unknown tenant ID returns a
// typed error rather than "" + silent success.
func TestComputeMergedHash_MissingTenantErrors(t *testing.T) {
	t.Parallel()
	tenantYAML := []byte(`tenants:
  tenant-a:
    x: 1
`)
	_, err := ComputeMergedHashFromChain(tenantYAML, "tenant-missing", nil, TenantLayers{})
	if err == nil {
		t.Fatal("expected error for missing tenant, got nil")
	}
	if !strings.Contains(err.Error(), "tenant-missing") {
		t.Errorf("error message should name the tenant: %v", err)
	}
}

// TestNormalizeYAMLToJSON_MapAnyAnyConversion — yaml.v3 can produce
// map[any]any when unmarshalling into `any`. We must convert so encoding/json
// can sort keys (encoding/json errors on map[any]any).
func TestNormalizeYAMLToJSON_MapAnyAnyConversion(t *testing.T) {
	t.Parallel()
	input := map[any]any{
		"a": 1,
		"b": map[any]any{"c": 2},
	}
	out := normalizeYAMLToJSON(input)
	m, ok := out.(map[string]any)
	if !ok {
		t.Fatalf("expected map[string]any, got %T", out)
	}
	nested, ok := m["b"].(map[string]any)
	if !ok {
		t.Fatalf("nested b should be map[string]any, got %T", m["b"])
	}
	if nested["c"] != 2 {
		t.Errorf("nested value = %v, want 2", nested["c"])
	}
}

// TestExtractDefaultsBlock_BothShapes — `defaults:` wrapper + naked dict
// both supported per trap #3.
func TestExtractDefaultsBlock_BothShapes(t *testing.T) {
	t.Parallel()
	wrapped := map[string]any{
		"defaults": map[string]any{"cpu": 70},
	}
	naked := map[string]any{"cpu": 70}

	w := extractDefaultsBlock(wrapped)
	n := extractDefaultsBlock(naked)

	if !reflect.DeepEqual(w, n) {
		t.Errorf("wrapped=%v naked=%v should yield identical blocks", w, n)
	}
	if w["cpu"] != 70 {
		t.Errorf("wrapped block missing cpu: %v", w)
	}
}
