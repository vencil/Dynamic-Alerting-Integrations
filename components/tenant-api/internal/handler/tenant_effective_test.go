package handler

// ============================================================
// GET /api/v1/tenants/{id}/effective — v2.7.0 tests
// ============================================================
//
// Coverage:
//   * Success with flat conf.d (no hierarchy): defaults + tenant → merged
//   * Success with L0→L1 hierarchy (nested _defaults.yaml)
//   * 404 when tenant isn't found anywhere in the tree
//   * 400 when tenant ID fails sanitize (../, path sep, empty)
//   * Hash stability: two calls produce identical merged_hash
//   * DefaultsChain ordering: root first, leaf last
//
// Byte-for-byte parity with describe_tenant.py is covered at a lower layer by
// the exporter's config_golden_parity_test.go — we rely on the shared
// pkg/config/hierarchy.go implementation to stay in lockstep.
//
// ⛔ ROOT _defaults.yaml values are NUMBERS here (#2387). The exporter decodes
// the root `defaults:` block as numbers and drops the WHOLE file on any other
// value — a quoted "80" included (parse_failed; /metrics serves none of it).
// These tests used to write quoted strings there, so /effective was asserted
// over a root file /metrics never serves. Tenant values and subtree
// `_defaults.yaml` values stay quoted strings: the exporter accepts those.

import (
	"bytes"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"path/filepath"
	"reflect"
	"testing"

	"github.com/vencil/tenant-api/internal/testutil"
	cfg "github.com/vencil/threshold-exporter/pkg/config"
)

// writeFile is a thin wrapper kept for call-site brevity; delegates to the
// shared testutil.WriteFile (mkdir + write).
func writeFile(t *testing.T, path, content string) {
	t.Helper()
	testutil.WriteFile(t, path, content)
}

func TestGetTenantEffective_Success_Flat(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	writeFile(t, filepath.Join(dir, "_defaults.yaml"),
		"defaults:\n  mysql_connections: 80\n  mysql_threads_running: 90\n")
	writeFile(t, filepath.Join(dir, "db-a.yaml"),
		"tenants:\n  db-a:\n    mysql_connections: \"70\"\n")

	h := GetTenantEffective(&Deps{ConfigDir: dir})
	req := newRequestWithChiParam("GET", "/api/v1/tenants/db-a/effective", "id", "db-a", nil)
	w := httptest.NewRecorder()
	h(w, req)

	if w.Code != http.StatusOK {
		t.Fatalf("status = %d, want 200, body: %s", w.Code, w.Body.String())
	}

	var ec cfg.EffectiveConfig
	if err := json.Unmarshal(w.Body.Bytes(), &ec); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}

	if ec.TenantID != "db-a" {
		t.Errorf("TenantID = %q, want db-a", ec.TenantID)
	}
	if ec.SourceFile != "db-a.yaml" {
		t.Errorf("SourceFile = %q, want db-a.yaml", ec.SourceFile)
	}
	if len(ec.SourceHash) != 16 {
		t.Errorf("SourceHash length = %d, want 16", len(ec.SourceHash))
	}
	if len(ec.MergedHash) != 16 {
		t.Errorf("MergedHash length = %d, want 16", len(ec.MergedHash))
	}
	if len(ec.DefaultsChain) != 1 || ec.DefaultsChain[0] != "_defaults.yaml" {
		t.Errorf("DefaultsChain = %v, want [_defaults.yaml]", ec.DefaultsChain)
	}

	// Merged config: tenant override wins for mysql_connections, default for mysql_threads_running.
	if got := ec.EffectiveConfig["mysql_connections"]; got != "70" {
		t.Errorf("mysql_connections = %v, want \"70\"", got)
	}
	if got := ec.EffectiveConfig["mysql_threads_running"]; got != float64(90) {
		t.Errorf("mysql_threads_running = %v (%T), want 90", got, got)
	}
}

func TestGetTenantEffective_Success_Hierarchy(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	// L0 root defaults
	writeFile(t, filepath.Join(dir, "_defaults.yaml"),
		"defaults:\n  mysql_connections: 80\n  mysql_threads_running: 90\n  mysql_slow_queries: 100\n")
	// L1 team-level defaults
	writeFile(t, filepath.Join(dir, "team-a", "_defaults.yaml"),
		"defaults:\n  mysql_threads_running: \"85\"\n") // L1 overrides L0 for mysql_threads_running
	// Tenant file at L1
	writeFile(t, filepath.Join(dir, "team-a", "tenant-a.yaml"),
		"tenants:\n  tenant-a:\n    mysql_connections: \"70\"\n") // tenant overrides mysql_connections

	h := GetTenantEffective(&Deps{ConfigDir: dir})
	req := newRequestWithChiParam("GET", "/api/v1/tenants/tenant-a/effective", "id", "tenant-a", nil)
	w := httptest.NewRecorder()
	h(w, req)

	if w.Code != http.StatusOK {
		t.Fatalf("status = %d, want 200, body: %s", w.Code, w.Body.String())
	}

	var ec cfg.EffectiveConfig
	if err := json.Unmarshal(w.Body.Bytes(), &ec); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}

	// DefaultsChain ordering: L0 (root) first, L1 (team-a) last.
	if len(ec.DefaultsChain) != 2 {
		t.Fatalf("DefaultsChain length = %d, want 2; got %v", len(ec.DefaultsChain), ec.DefaultsChain)
	}
	if ec.DefaultsChain[0] != "_defaults.yaml" {
		t.Errorf("DefaultsChain[0] = %q, want _defaults.yaml", ec.DefaultsChain[0])
	}
	if ec.DefaultsChain[1] != "team-a/_defaults.yaml" {
		t.Errorf("DefaultsChain[1] = %q, want team-a/_defaults.yaml", ec.DefaultsChain[1])
	}
	if ec.SourceFile != "team-a/tenant-a.yaml" {
		t.Errorf("SourceFile = %q, want team-a/tenant-a.yaml", ec.SourceFile)
	}

	// Merge resolution: tenant > L1 > L0
	if got := ec.EffectiveConfig["mysql_connections"]; got != "70" {
		t.Errorf("mysql_connections = %v (%T), want \"70\" (tenant override)", got, got)
	}
	if got := ec.EffectiveConfig["mysql_threads_running"]; got != "85" {
		t.Errorf("mysql_threads_running = %v, want \"85\" (L1 override of L0)", got)
	}
	if got := ec.EffectiveConfig["mysql_slow_queries"]; got != float64(100) {
		t.Errorf("mysql_slow_queries = %v (%T), want 100 (L0 inherited)", got, got)
	}
}

func TestGetTenantEffective_NotFound(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	writeFile(t, filepath.Join(dir, "_defaults.yaml"),
		"defaults:\n  mysql_connections: 80\n")
	writeFile(t, filepath.Join(dir, "db-a.yaml"),
		"tenants:\n  db-a:\n    mysql_connections: \"70\"\n")

	h := GetTenantEffective(&Deps{ConfigDir: dir})
	req := newRequestWithChiParam("GET", "/api/v1/tenants/nonexistent/effective", "id", "nonexistent", nil)
	w := httptest.NewRecorder()
	h(w, req)

	if w.Code != http.StatusNotFound {
		t.Errorf("status = %d, want 404, body: %s", w.Code, w.Body.String())
	}

	var resp map[string]string
	if err := json.Unmarshal(w.Body.Bytes(), &resp); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	if resp["error"] == "" {
		t.Error("expected non-empty error body")
	}
}

func TestGetTenantEffective_InvalidID(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()

	h := AcceptPathID(TenantRead)(GetTenantEffective(&Deps{ConfigDir: dir})).ServeHTTP
	req := newRequestWithChiParam("GET", "/api/v1/tenants/../etc/effective", "id", "../etc", nil)
	w := httptest.NewRecorder()
	h(w, req)

	if w.Code != http.StatusBadRequest {
		t.Errorf("status = %d, want 400", w.Code)
	}
}

func TestGetTenantEffective_EmptyID(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()

	h := AcceptPathID(TenantRead)(GetTenantEffective(&Deps{ConfigDir: dir})).ServeHTTP
	req := newRequestWithChiParam("GET", "/api/v1/tenants//effective", "id", "", nil)
	w := httptest.NewRecorder()
	h(w, req)

	if w.Code != http.StatusBadRequest {
		t.Errorf("status = %d, want 400", w.Code)
	}
}

func TestGetTenantEffective_HashStable(t *testing.T) {
	t.Parallel()
	// Two calls on an unchanged tree must produce identical hashes — otherwise
	// Alertmanager would see spurious reload events on every scrape.
	dir := t.TempDir()
	writeFile(t, filepath.Join(dir, "_defaults.yaml"),
		"defaults:\n  mysql_connections: 80\n")
	writeFile(t, filepath.Join(dir, "db-a.yaml"),
		"tenants:\n  db-a:\n    mysql_connections: \"70\"\n")

	h := GetTenantEffective(&Deps{ConfigDir: dir})

	callOnce := func() cfg.EffectiveConfig {
		req := newRequestWithChiParam("GET", "/api/v1/tenants/db-a/effective", "id", "db-a", nil)
		w := httptest.NewRecorder()
		h(w, req)
		if w.Code != http.StatusOK {
			t.Fatalf("status = %d, want 200", w.Code)
		}
		var ec cfg.EffectiveConfig
		if err := json.Unmarshal(w.Body.Bytes(), &ec); err != nil {
			t.Fatalf("unmarshal: %v", err)
		}
		return ec
	}

	first := callOnce()
	second := callOnce()

	if first.MergedHash != second.MergedHash {
		t.Errorf("merged_hash unstable: first=%s second=%s", first.MergedHash, second.MergedHash)
	}
	if first.SourceHash != second.SourceHash {
		t.Errorf("source_hash unstable: first=%s second=%s", first.SourceHash, second.SourceHash)
	}
}

func TestGetTenantEffective_HashChangesOnContentEdit(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	writeFile(t, filepath.Join(dir, "_defaults.yaml"),
		"defaults:\n  mysql_connections: 80\n")
	writeFile(t, filepath.Join(dir, "db-a.yaml"),
		"tenants:\n  db-a:\n    mysql_connections: \"70\"\n")

	h := GetTenantEffective(&Deps{ConfigDir: dir})

	callOnce := func() cfg.EffectiveConfig {
		req := newRequestWithChiParam("GET", "/api/v1/tenants/db-a/effective", "id", "db-a", nil)
		w := httptest.NewRecorder()
		h(w, req)
		if w.Code != http.StatusOK {
			t.Fatalf("status = %d, want 200, body: %s", w.Code, w.Body.String())
		}
		var ec cfg.EffectiveConfig
		if err := json.Unmarshal(w.Body.Bytes(), &ec); err != nil {
			t.Fatalf("unmarshal: %v", err)
		}
		return ec
	}

	before := callOnce()

	// Edit tenant file — merged_hash must change.
	writeFile(t, filepath.Join(dir, "db-a.yaml"),
		"tenants:\n  db-a:\n    mysql_connections: \"99\"\n")

	after := callOnce()

	if before.MergedHash == after.MergedHash {
		t.Errorf("merged_hash unchanged after content edit: %s", before.MergedHash)
	}
	if before.SourceHash == after.SourceHash {
		t.Errorf("source_hash unchanged after content edit: %s", before.SourceHash)
	}
}

// TestGetTenantEffective_NullOnThresholdKeepsInherited — #1339 P0.
//
// This endpoint is what a customer calls to ask "why is this alert still
// firing?", so its answer has to be the one the exporter is acting on. YAML
// null on a THRESHOLD key does not opt out: collector.go →
// Resolve decodes it as an empty ScheduledValue.Default, warns,
// and falls back to the platform default. So the inherited 80 must still
// be reported here.
//
// This test previously asserted the opposite (named
// TestGetTenantEffective_NullDeletesInheritedKey, citing the blanket ADR-017
// rule). That is precisely how the contradiction shipped: /effective claimed
// the key was gone while /metrics carried it. To stop alerting on a
// threshold key the tenant writes "disable", not null — and null is rejected
// by tenant-config.schema.json anyway, because it is indistinguishable from
// a half-typed line.
func TestGetTenantEffective_NullOnThresholdKeepsInherited(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	writeFile(t, filepath.Join(dir, "_defaults.yaml"),
		"defaults:\n  mysql_connections: 80\n  mysql_threads_running: 90\n")
	writeFile(t, filepath.Join(dir, "db-a.yaml"),
		"tenants:\n  db-a:\n    mysql_connections: ~\n") // YAML null

	h := GetTenantEffective(&Deps{ConfigDir: dir})
	req := newRequestWithChiParam("GET", "/api/v1/tenants/db-a/effective", "id", "db-a", nil)
	w := httptest.NewRecorder()
	h(w, req)

	if w.Code != http.StatusOK {
		t.Fatalf("status = %d, want 200, body: %s", w.Code, w.Body.String())
	}

	var ec cfg.EffectiveConfig
	if err := json.Unmarshal(w.Body.Bytes(), &ec); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}

	if got := ec.EffectiveConfig["mysql_connections"]; got != float64(80) {
		t.Errorf("mysql_connections = %v (%T), want 80 — /effective must report what the exporter emits", got, got)
	}
	if got := ec.EffectiveConfig["mysql_threads_running"]; got != float64(90) {
		t.Errorf("mysql_threads_running = %v (%T), want 90 (unaffected)", got, got)
	}
}

// TestGetTenantEffective_MetadataSkipped verifies that _metadata in defaults
// is NEVER inherited — describe_tenant.py trap #4.
//
// `_metadata` sits in an L1 `_defaults.yaml`, not the root one: a map in the
// ROOT `defaults:` block makes the exporter drop that whole file (#2387).
func TestGetTenantEffective_MetadataSkipped(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	writeFile(t, filepath.Join(dir, "_defaults.yaml"),
		"defaults:\n  mysql_threads_running: 90\n")
	writeFile(t, filepath.Join(dir, "team-a", "_defaults.yaml"),
		"defaults:\n  _metadata:\n    owner: platform\n")
	writeFile(t, filepath.Join(dir, "team-a", "db-a.yaml"),
		"tenants:\n  db-a:\n    mysql_threads_running: \"85\"\n")

	h := GetTenantEffective(&Deps{ConfigDir: dir})
	req := newRequestWithChiParam("GET", "/api/v1/tenants/db-a/effective", "id", "db-a", nil)
	w := httptest.NewRecorder()
	h(w, req)

	if w.Code != http.StatusOK {
		t.Fatalf("status = %d, want 200", w.Code)
	}

	var ec cfg.EffectiveConfig
	if err := json.Unmarshal(w.Body.Bytes(), &ec); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}

	// Non-vacuity: the carrier holding `_metadata` is in the chain.
	if want := []string{"_defaults.yaml", "team-a/_defaults.yaml"}; !reflect.DeepEqual(ec.DefaultsChain, want) {
		t.Fatalf("DefaultsChain = %v, want %v", ec.DefaultsChain, want)
	}
	if _, present := ec.EffectiveConfig["_metadata"]; present {
		t.Errorf("_metadata should not be inherited; got %v", ec.EffectiveConfig["_metadata"])
	}
	if got := ec.EffectiveConfig["mysql_threads_running"]; got != "85" {
		t.Errorf("mysql_threads_running = %v, want \"85\"", got)
	}
}

// #2019: a ROOT platform file's `tenants:` block is the platform's
// per-tenant default, and /effective serves it — the values /metrics
// serves — plus `platform_overlay` naming each file and the keys it
// supplied. The field is omitted for a tenant no platform file names.
func TestGetTenantEffective_PlatformOverlay(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	writeFile(t, filepath.Join(dir, "_defaults.yaml"),
		"defaults:\n  mysql_connections: 80\ntenants:\n  tx:\n    mysql_connections: \"60\"\n    _silent_mode: warning\n")
	writeFile(t, filepath.Join(dir, "_profiles.yaml"),
		"tenants:\n  tx:\n    mysql_connections: \"55\"\n")
	writeFile(t, filepath.Join(dir, "tx.yaml"), "tenants:\n  tx: {}\n")
	writeFile(t, filepath.Join(dir, "ty.yaml"), "tenants:\n  ty: {}\n")

	get := func(id string) []byte {
		t.Helper()
		h := GetTenantEffective(&Deps{ConfigDir: dir})
		w := httptest.NewRecorder()
		h(w, newRequestWithChiParam("GET", "/api/v1/tenants/"+id+"/effective", "id", id, nil))
		if w.Code != http.StatusOK {
			t.Fatalf("%s: status = %d, body: %s", id, w.Code, w.Body.String())
		}
		return w.Body.Bytes()
	}

	var ec cfg.EffectiveConfig
	if err := json.Unmarshal(get("tx"), &ec); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	if got := ec.EffectiveConfig["mysql_connections"]; got != "55" {
		t.Errorf("mysql_connections = %v, want \"55\" (the later platform file)", got)
	}
	if got := ec.EffectiveConfig["_silent_mode"]; got != "warning" {
		t.Errorf("_silent_mode = %v, want warning", got)
	}
	want := []cfg.PlatformOverlaySource{
		{File: "_defaults.yaml", Keys: []string{"_silent_mode"}},
		{File: "_profiles.yaml", Keys: []string{"mysql_connections"}},
	}
	if !reflect.DeepEqual(ec.PlatformOverlay, want) {
		t.Errorf("platform_overlay = %+v, want %+v", ec.PlatformOverlay, want)
	}

	if body := get("ty"); bytes.Contains(body, []byte(`"platform_overlay"`)) {
		t.Errorf("ty: no platform file names it, yet the response carries platform_overlay: %s", body)
	}
}

// #2117: a tenant's `_profile` is expanded exactly as /metrics expands it
// (fill-in, the tenant file winning), and `profile_overlay` names the
// profile, the file its values came from and the keys it supplied. The
// field is omitted for a tenant on no profile.
func TestGetTenantEffective_ProfileOverlay(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	writeFile(t, filepath.Join(dir, "_defaults.yaml"),
		"defaults:\n  mysql_connections: 80\n  pg_connections: 100\n")
	writeFile(t, filepath.Join(dir, "_profiles.yaml"),
		"profiles:\n  std:\n    mysql_connections: 60\n    pg_connections: 90\n")
	writeFile(t, filepath.Join(dir, "tx.yaml"), "tenants:\n  tx:\n    _profile: std\n    pg_connections: 95\n")
	writeFile(t, filepath.Join(dir, "ty.yaml"), "tenants:\n  ty: {}\n")

	get := func(id string) []byte {
		t.Helper()
		h := GetTenantEffective(&Deps{ConfigDir: dir})
		w := httptest.NewRecorder()
		h(w, newRequestWithChiParam("GET", "/api/v1/tenants/"+id+"/effective", "id", id, nil))
		if w.Code != http.StatusOK {
			t.Fatalf("%s: status = %d, body: %s", id, w.Code, w.Body.String())
		}
		return w.Body.Bytes()
	}

	var ec cfg.EffectiveConfig
	if err := json.Unmarshal(get("tx"), &ec); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	if got := ec.EffectiveConfig["mysql_connections"]; got != float64(60) {
		t.Errorf("mysql_connections = %v, want the profile's 60", got)
	}
	if got := ec.EffectiveConfig["pg_connections"]; got != float64(95) {
		t.Errorf("pg_connections = %v, want the tenant file's 95 (tenant beats profile)", got)
	}
	want := []cfg.ProfileOverlaySource{{Profile: "std", File: "_profiles.yaml", Keys: []string{"mysql_connections"}}}
	if !reflect.DeepEqual(ec.ProfileOverlay, want) {
		t.Errorf("profile_overlay = %+v, want %+v", ec.ProfileOverlay, want)
	}

	if body := get("ty"); bytes.Contains(body, []byte(`"profile_overlay"`)) {
		t.Errorf("ty: on no profile, yet the response carries profile_overlay: %s", body)
	}
}
