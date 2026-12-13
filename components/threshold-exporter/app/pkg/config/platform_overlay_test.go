package config

// The walker plane's platform per-tenant layer, below what the
// shared matrix (tests/shared/platform_tenant_overlay_matrix.json, asserted
// by app/config_platform_tenant_overlay_test.go and the Python half) pins:
// ScopeEffective (da-guard), the guard's inherited view, and the edges of
// the tenant side walk's attribution (walkTenantSide).

import (
	"os"
	"path/filepath"
	"reflect"
	"testing"
)

func writePlatformTree(t *testing.T, files map[string]string) string {
	t.Helper()
	dir := t.TempDir()
	for rel, body := range files {
		p := filepath.Join(dir, filepath.FromSlash(rel))
		if err := os.MkdirAll(filepath.Dir(p), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(p, []byte(body), 0o600); err != nil {
			t.Fatal(err)
		}
	}
	return dir
}

// ScopeEffective resolves through the same resolver as ResolveEffective, so
// da-guard sees the platform's per-tenant values; and MergedDefaults — what
// deleting a judged reserved key falls back to — holds the platform's value,
// and no threshold key.
func TestScopeEffective_AppliesPlatformOverlay(t *testing.T) {
	t.Parallel()
	dir := writePlatformTree(t, map[string]string{
		"_defaults.yaml": "defaults:\n  mysql_connections: 80\n  redis_x: 5\ntenants:\n  tx:\n    mysql_connections: \"60\"\n    _silent_mode: warning\n",
		"tx.yaml":        "tenants:\n  tx:\n    redis_x: \"7\"\n",
		"ty.yaml":        "tenants:\n  ty: {}\n",
	})
	scoped, err := ScopeEffective(dir, dir, ScanOptions{}, fixedNow)
	if err != nil {
		t.Fatal(err)
	}
	byID := map[string]*EffectiveConfig{}
	for _, ec := range scoped.Tenants {
		byID[ec.TenantID] = ec
	}
	tx := byID["tx"]
	if tx == nil {
		t.Fatalf("tx missing from scope: %+v", scoped.Tenants)
	}
	want := map[string]any{"mysql_connections": "60", "_silent_mode": "warning", "redis_x": "7"}
	for k, v := range builtinDefaults { // the built-in layer under it all
		want[k] = v
	}
	if !reflect.DeepEqual(tx.EffectiveConfig, want) {
		t.Errorf("tx effective = %v, want %v", tx.EffectiveConfig, want)
	}
	if want := map[string]any{"_silent_mode": "warning"}; !reflect.DeepEqual(tx.MergedDefaults, want) {
		t.Errorf("tx MergedDefaults = %v, want %v (the platform's reserved key, no threshold)", tx.MergedDefaults, want)
	}
	if !reflect.DeepEqual(tx.TenantOverridesRaw, map[string]any{"redis_x": "7"}) {
		t.Errorf("tx TenantOverridesRaw = %v, want the tenant file's block only", tx.TenantOverridesRaw)
	}
	one, err := ResolveEffective(dir, "tx", fixedNow)
	if err != nil {
		t.Fatal(err)
	}
	if one.MergedHash != tx.MergedHash || !reflect.DeepEqual(one.PlatformOverlay, tx.PlatformOverlay) {
		t.Errorf("ScopeEffective and ResolveEffective disagree: %s %+v vs %s %+v",
			tx.MergedHash, tx.PlatformOverlay, one.MergedHash, one.PlatformOverlay)
	}
	// Control: a tenant no platform file names is exactly the chain + file.
	if ty := byID["ty"]; ty == nil || ty.PlatformOverlay != nil || ty.EffectiveConfig["mysql_connections"] != 80 {
		t.Errorf("ty = %+v, want the chain's 80 and no platform_overlay", ty)
	}
}

// A reserved key the tenant writes as a mapping takes nothing from the
// platform side for MergedDefaults: the tenant's mapping replaces the key
// wholesale, so deleting a leaf of it falls back to the chain, not to the
// platform entry's value.
func TestScopeEffective_MergedDefaultsSkipsATenantMappingKey(t *testing.T) {
	t.Parallel()
	dir := writePlatformTree(t, map[string]string{
		"_defaults.yaml": "defaults:\n  mysql_connections: 80\ntenants:\n  tx:\n    _silent_mode: warning\n    _state_maintenance: enable\n",
		"tx.yaml":        "tenants:\n  tx:\n    _silent_mode:\n      target: warning\n      expires: \"2999-01-01T00:00:00Z\"\n",
	})
	scoped, err := ScopeEffective(dir, dir, ScanOptions{}, fixedNow)
	if err != nil {
		t.Fatal(err)
	}
	if len(scoped.Tenants) != 1 {
		t.Fatalf("got %d tenants, want 1", len(scoped.Tenants))
	}
	if want := map[string]any{"_state_maintenance": "enable"}; !reflect.DeepEqual(scoped.Tenants[0].MergedDefaults, want) {
		t.Errorf("tx MergedDefaults = %v, want %v (the tenant's mapping key takes no platform value)", scoped.Tenants[0].MergedDefaults, want)
	}
}

func TestWalkTenantSide_PlatformAttribution(t *testing.T) {
	t.Parallel()
	overlay := []PlatformBlock{
		{File: "_a.yaml", Block: map[string]any{"k1": "a", "k2": "a", "_metadata": map[string]any{"o": 1}, "_x": nil}},
		{File: "_b.yaml", Block: map[string]any{"k2": "b", "k3": "b"}},
	}
	tenant := map[string]any{"k3": "t", "_silent_mode": nil}
	w := walkTenantSide(tenant, overlay, nil)
	wantCombined := map[string]any{"k1": "a", "k2": "b", "k3": "t", "_metadata": map[string]any{"o": 1}, "_x": nil, "_silent_mode": nil}
	if !reflect.DeepEqual(w.side.own, wantCombined) {
		t.Errorf("combined = %v, want %v", w.side.own, wantCombined)
	}
	// k2: the later file; k3: the tenant's; _metadata never inherited; a
	// null supplies nothing.
	wantSources := []PlatformOverlaySource{{File: "_a.yaml", Keys: []string{"k1"}}, {File: "_b.yaml", Keys: []string{"k2"}}}
	if sources := w.platformSources(overlay, nil); !reflect.DeepEqual(sources, wantSources) {
		t.Errorf("sources = %+v, want %+v", sources, wantSources)
	}
	// The record names each key's layer as laid: the tenant's keys carry
	// none (sideSource: the tenant file), a platform key its file.
	for k, want := range map[string]KeySource{
		"k1": {Layer: KeyLayerPlatform, File: "_a.yaml"},
		"k2": {Layer: KeyLayerPlatform, File: "_b.yaml"},
		"k3": {Layer: KeyLayerTenant, File: "t.yaml"},
	} {
		if got, ok := sideSource(&w.side, k, "t.yaml"); !ok || got != want {
			t.Errorf("sideSource(%s) = %+v %v, want %+v", k, got, ok, want)
		}
	}
	if _, ok := sideSource(&w.side, "_x", "t.yaml"); ok {
		t.Error("a null is credited to a layer: it writes nothing")
	}
	// A null on a RESERVED key deletes what the chain has for it, so it is
	// supplied when the chain has one; a null on a threshold key never is.
	nulls := []PlatformBlock{{File: "_a.yaml", Block: map[string]any{"_x": nil, "k9": nil}}}
	sources := walkTenantSide(map[string]any{}, nulls, nil).platformSources(nulls, map[string]any{"_x": "warning", "k9": 5})
	if want := []PlatformOverlaySource{{File: "_a.yaml", Keys: []string{"_x"}}}; !reflect.DeepEqual(sources, want) {
		t.Errorf("null attribution = %+v, want %+v", sources, want)
	}
	// No overlay: the tenant block itself, no record, no attribution.
	if nw := walkTenantSide(tenant, nil, nil); !reflect.DeepEqual(nw.side.own, tenant) || nw.side.from != nil || nw.platformSources(nil, nil) != nil {
		t.Errorf("no overlay: %v %v", nw.side.own, nw.side.from)
	}
}

// A root platform file the flat plane's decode rejects contributes nothing
// on /metrics (parsePartialConfig drops it whole), so it contributes nothing
// here either — even its well-formed entries.
func TestPlatformOverlay_FileTheFlatDecodeRejectsSuppliesNothing(t *testing.T) {
	t.Parallel()
	dir := writePlatformTree(t, map[string]string{
		"_defaults.yaml": "defaults:\n  mysql_connections: 80\n",
		"_profiles.yaml": "tenants:\n  tx:\n    mysql_connections: \"60\"\n  ty: 5\n",
		"tx.yaml":        "tenants:\n  tx: {}\n",
	})
	if _, err := ParseConfigFile([]byte("tenants:\n  tx:\n    mysql_connections: \"60\"\n  ty: 5\n")); err == nil {
		t.Fatal("premise: the flat decode accepts the file")
	}
	ec, err := ResolveEffective(dir, "tx", fixedNow)
	if err != nil {
		t.Fatal(err)
	}
	if ec.EffectiveConfig["mysql_connections"] != 80 || ec.PlatformOverlay != nil {
		t.Errorf("tx = %v %+v, want the chain's 80 and no platform_overlay", ec.EffectiveConfig, ec.PlatformOverlay)
	}
}

// The profile fills only what the platform entries leave unset, and a null
// profile value fills nothing: MergedDefaults holds the platform's
// `_silent_mode` over the profile's, and the chain's `_state_maintenance`
// under the profile's null.
func TestScopeEffective_MergedDefaultsProfileUnderPlatform(t *testing.T) {
	t.Parallel()
	dir := writePlatformTree(t, map[string]string{
		"_defaults.yaml":     "defaults:\n  mysql_connections: 80\ntenants:\n  tx:\n    _silent_mode: warning\n    _profile: p1\n",
		"_profiles.yaml":     "profiles:\n  p1:\n    _silent_mode: critical\n    _state_maintenance: null\n",
		"sub/_defaults.yaml": "defaults:\n  _state_maintenance: 1\n",
		"sub/tx.yaml":        "tenants:\n  tx:\n    _silent_mode: warning\n",
	})
	scoped, err := ScopeEffective(dir, dir, ScanOptions{}, fixedNow)
	if err != nil {
		t.Fatal(err)
	}
	if len(scoped.Tenants) != 1 {
		t.Fatalf("got %d tenants, want 1", len(scoped.Tenants))
	}
	want := map[string]any{"_silent_mode": "warning", "_state_maintenance": 1}
	if got := scoped.Tenants[0].MergedDefaults; !reflect.DeepEqual(got, want) {
		t.Errorf("tx MergedDefaults = %v, want %v", got, want)
	}
}
