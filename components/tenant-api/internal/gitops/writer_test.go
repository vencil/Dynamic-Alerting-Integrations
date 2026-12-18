package gitops

import (
	"context"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/vencil/tenant-api/internal/confd"
)

// tenantPathFor resolves a tenant's config file the way the writer does
// (#1673) so tests exercise validate() against the same path production does.
func tenantPathFor(t *testing.T, dir, tenantID string) string {
	t.Helper()
	p, err := confd.TenantFilePathForWrite(dir, tenantID)
	if err != nil {
		t.Fatalf("resolve tenant file: %v", err)
	}
	return p
}

func TestValidate(t *testing.T) {
	t.Parallel()
	tests := []struct {
		name     string
		tenantID string
		yaml     string
		wantErrs int // 0 = valid
	}{
		{
			name:     "valid tenant config",
			tenantID: "db-a",
			// ValidateTenantKeys warns on unknown keys not in defaults.
			// Keys starting with _ are reserved keys (silently accepted).
			yaml:     "tenants:\n  db-a:\n    _silent_mode: \"warning\"\n",
			wantErrs: 0,
		},
		{
			name:     "invalid YAML syntax",
			tenantID: "db-a",
			yaml:     "{{not yaml",
			wantErrs: 1,
		},
		{
			name:     "missing tenant section",
			tenantID: "db-a",
			yaml:     "tenants:\n  db-b:\n    cpu_threshold: \"80\"\n",
			wantErrs: 1,
		},
	}

	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			t.Parallel()
			errs, _ := validate("", tt.tenantID, "", tt.yaml)
			if (len(errs) > 0) != (tt.wantErrs > 0) {
				t.Errorf("validate(%q, ...) returned %d errors %v, want %d",
					tt.tenantID, len(errs), errs, tt.wantErrs)
			}
		})
	}
}

// pilotDefaultsDir creates a configDir containing a root _defaults.yaml with the
// ADR-024 pilot metrics, so validate()/Write resolve a *tenant-only* body's
// metric keys against the inherited platform defaults — the production shape
// (conf.d/{id}.yaml carries "Only 'tenants' block"; defaults live in
// _defaults.yaml). Returns the directory path.
func pilotDefaultsDir(t *testing.T) string {
	t.Helper()
	dir := t.TempDir()
	const defaults = "defaults:\n  container_cpu: 80\n  container_memory: 85\n  mysql_threads_running: 80\n"
	if err := os.WriteFile(filepath.Join(dir, "_defaults.yaml"), []byte(defaults), 0o644); err != nil {
		t.Fatalf("write _defaults.yaml: %v", err)
	}
	return dir
}

// TestValidateVersionThreshold locks in the tenant-api boundary enforcement of
// the ADR-024 version label rules (the validate() path that Writer.Put blocks
// on). The threshold-exporter owns validateVersionLabel's unit tests; this proves
// those rules actually flow through the tenant-api's validate() so a bad version
// threshold is rejected at write time even if CI's da-guard is bypassed.
//
// The body is a real tenant-only document; the metric base key is recognised by
// merging the on-disk _defaults.yaml (#704 closed the prior
// write-vs-read asymmetry that forced tests to inline a `defaults:` block here).
func TestValidateVersionThreshold(t *testing.T) {
	t.Parallel()
	dir := pilotDefaultsDir(t)
	tests := []struct {
		name    string
		key     string // the tenant threshold key under db-a
		wantOK  bool   // true = no validation errors
		wantMsg string // substring expected in the (single) error when !wantOK
	}{
		{"valid exact version", `container_cpu{version="v2"}`, true, ""},
		{"valid dotted version", `container_cpu{version="v2.1.0"}`, true, ""},
		{"valid memory pilot version", `container_memory{version="v2"}`, true, ""},
		{"uppercase violates charset", `container_cpu{version="V2"}`, false, "violates"},
		{"regex matcher rejected", `container_cpu{version=~"v.*"}`, false, "regex version matcher"},
		{"regex matcher rejected (memory)", `container_memory{version=~"v.*"}`, false, "regex version matcher"},
		// Which bases a version label is served on is `dimensions:`'s and the
		// shared key verdict's (#3475), not a value check: no error here.
		{"version on an undeclared base is no value error", `mysql_threads_running{version="v2"}`, true, ""},
		{"empty version rejected", `container_cpu{version=""}`, false, "empty version label"},
		{"literal default reserved", `container_cpu{version="default"}`, false, "reserved"},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			t.Parallel()
			y := "tenants:\n  db-a:\n    " + tt.key + ": \"60\"\n"
			errs, _ := validate(dir, "db-a", tenantPathFor(t, dir, "db-a"), y)
			if tt.wantOK {
				if len(errs) != 0 {
					t.Fatalf("validate(%q) = %v, want no errors", tt.key, errs)
				}
				return
			}
			if len(errs) == 0 {
				t.Fatalf("validate(%q) returned no errors, want a version-rule violation", tt.key)
			}
			joined := strings.Join(errs, "; ")
			if !strings.Contains(joined, tt.wantMsg) {
				t.Errorf("validate(%q) = %q, want substring %q", tt.key, joined, tt.wantMsg)
			}
		})
	}
}

// TestValidateMultiVersionCoexistence covers the core ADR-024 rolling scenario:
// a tenant declares DIFFERENT thresholds for two coexisting versions of the same
// metric (v1 baseline + v2 tightened). Both must validate cleanly from a
// tenant-only body — the per-version dimension is the whole point of the feature.
func TestValidateMultiVersionCoexistence(t *testing.T) {
	t.Parallel()
	dir := pilotDefaultsDir(t)
	y := "tenants:\n  db-a:\n" +
		"    container_cpu{version=\"v1\"}: \"80\"\n" +
		"    container_cpu{version=\"v2\"}: \"60\"\n"
	if errs, _ := validate(dir, "db-a", tenantPathFor(t, dir, "db-a"), y); len(errs) != 0 {
		t.Fatalf("coexisting v1+v2 thresholds should validate, got: %v", errs)
	}
}

// TestValidate_TenantOnlyMetricBody is the regression guard for the #704
// write-vs-read defaults asymmetry. A tenant-only PUT body (the real
// conf.d/{id}.yaml shape) carrying plain metric thresholds must validate clean
// once the _defaults.yaml chain is merged — the same body POST /validate already
// blesses. Before the fix, validate() saw an empty Defaults map and flagged every
// metric key as "unknown key not in defaults", blocking the write.
func TestValidate_TenantOnlyMetricBody(t *testing.T) {
	t.Parallel()
	dir := pilotDefaultsDir(t)

	// Mirrors conf.d/db-a.yaml: tenants block only, plain metric keys.
	ok := "tenants:\n  db-a:\n    mysql_threads_running: \"70\"\n    container_cpu: \"70\"\n"
	if errs, _ := validate(dir, "db-a", tenantPathFor(t, dir, "db-a"), ok); len(errs) != 0 {
		t.Fatalf("tenant-only metric body should validate against merged defaults, got: %v", errs)
	}

	// Negative: validation is NOT neutered — a key the merged defaults
	// declare, with an `expires:` that is no time, still warns. (An unknown
	// key is the shared key verdict's since ADR-038 §11, not validate's.)
	bad := "tenants:\n  db-a:\n    mysql_threads_running:\n      default: \"70\"\n      expires: \"not_a_real_time\"\n"
	errs, _ := validate(dir, "db-a", tenantPathFor(t, dir, "db-a"), bad)
	if len(errs) == 0 {
		t.Fatal("a bad expires must still warn after the defaults merge")
	}
	if !strings.Contains(strings.Join(errs, "; "), "not_a_real_time") {
		t.Errorf("warning should name the unknown key, got: %v", errs)
	}
}

// TestValidate_RefusesExpiresOnAKeyValuedOffByTheBuiltinLayer (#4163): a key
// the platform ships no value for is in the built-in layer, valued off, so a
// tenant writes it with no listing at the root — but its `expires:` would
// lapse to off and take the alert away in silence, so the write check that
// Writer.Put blocks on refuses it, as it refuses one on a declared key. The
// same key without `expires:` is a clean write.
func TestValidate_RefusesExpiresOnAKeyValuedOffByTheBuiltinLayer(t *testing.T) {
	t.Parallel()
	dir := pilotDefaultsDir(t) // the root writes no redis key
	ok := "tenants:\n  db-a:\n    redis_connected_clients: \"200\"\n"
	if errs, _ := validate(dir, "db-a", tenantPathFor(t, dir, "db-a"), ok); len(errs) != 0 {
		t.Fatalf("a value for a key the built-in layer values off should validate, got: %v", errs)
	}
	bad := "tenants:\n  db-a:\n    redis_connected_clients:\n      default: \"200\"\n      expires: \"2099-01-01T00:00:00Z\"\n"
	errs, _ := validate(dir, "db-a", tenantPathFor(t, dir, "db-a"), bad)
	if joined := strings.Join(errs, "; "); !strings.Contains(joined, "`expires:` on \"redis_connected_clients\" is refused") {
		t.Fatalf("expires on an off key: errors %v, want the refusal naming the key", errs)
	}
}

// TestValidate_RejectsNonTenantRootKeys is the #705 fold-in guard: a body that
// carries any top-level key other than `tenants` (a stray defaults/state_filters/
// profiles block, or a typo) must be rejected at the write boundary, so the API
// never persists a conf.d/{id}.yaml that violates its "Only 'tenants' block"
// invariant. Pairs with the same check in POST /{id}/validate (dry-run parity).
func TestValidate_RejectsNonTenantRootKeys(t *testing.T) {
	t.Parallel()
	dir := pilotDefaultsDir(t)
	tests := []struct {
		name string
		yaml string
	}{
		{"full config with defaults", "defaults:\n  container_cpu: 80\ntenants:\n  db-a:\n    container_cpu: \"70\"\n"},
		{"stray state_filters", "state_filters:\n  x:\n    reasons: []\ntenants:\n  db-a:\n    container_cpu: \"70\"\n"},
		{"typo'd tenants key", "tenant:\n  db-a:\n    container_cpu: \"70\"\n"},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			t.Parallel()
			errs, _ := validate(dir, "db-a", tenantPathFor(t, dir, "db-a"), tt.yaml)
			if len(errs) == 0 {
				t.Fatalf("validate(%q) returned no errors, want a root-key rejection", tt.yaml)
			}
			joined := strings.Join(errs, "; ")
			if !strings.Contains(joined, "only") || !strings.Contains(joined, "tenants") {
				t.Errorf("validate(%q) = %q, want a 'only tenants' root-key message", tt.yaml, joined)
			}
		})
	}
}

// TestValidate_RejectsFlatKV codifies a long-standing invariant that surfaced in
// adversarial review: the write path has NEVER accepted a flat key-value body
// (metric keys at the document root, no `tenants:` wrapper). Before the #705
// root-key guard it was rejected by the structural "must contain tenants.{id}"
// check; now it is rejected one step earlier by CheckTenantRootKeys. Either way
// the OUTCOME is unchanged — a flat body is rejected, never silently wrapped on
// write. (No read path wraps one either since #3504: on disk such a file is
// git-managed, not_tenant_document.) This locks the contract so a future
// refactor cannot quietly start accepting flat bodies on write.
func TestValidate_RejectsFlatKV(t *testing.T) {
	t.Parallel()
	dir := pilotDefaultsDir(t)
	flat := "container_cpu: \"80\"\nmysql_threads_running: \"70\"\n" // no tenants: wrapper
	errs, _ := validate(dir, "db-a", tenantPathFor(t, dir, "db-a"), flat)
	if len(errs) == 0 {
		t.Fatal("flat key-value body must be rejected on the write path, got no errors")
	}
	joined := strings.Join(errs, "; ")
	if !strings.Contains(joined, "container_cpu") && !strings.Contains(joined, "tenants") {
		t.Errorf("rejection should name the offending root key or the tenants requirement, got: %q", joined)
	}
}

// TestWrite_RejectsFullConfigBody drives the real Writer.Put path: a body that
// smuggles a top-level defaults block must be rejected (not committed verbatim
// as a dirty file). Mutation-resistant: removing the root-key guard fails here.
func TestWrite_RejectsFullConfigBody(t *testing.T) {
	t.Parallel()
	dir := pilotDefaultsDir(t)
	initGitRepo(t, dir)

	w := newTestWriter(dir, dir)
	full := "defaults:\n  container_cpu: 80\ntenants:\n  db-a:\n    container_cpu: \"70\"\n"
	if _, err := w.Put(context.Background(), PutRequest{TenantID: "db-a", Author: "op@example.com", Body: full}); err == nil {
		t.Fatal("Write must reject a body with a non-tenants root key, but returned nil")
	}
	if _, statErr := os.Stat(filepath.Join(dir, "db-a.yaml")); statErr == nil {
		t.Error("db-a.yaml must not exist after a rejected full-config write")
	}
}

// TestWrite_RejectsBadVersionThreshold proves the SECURITY property the PR
// claims — a bad version threshold cannot be committed via the API — by driving
// the real Writer.Put path (not just validate()). This is the mutation-
// resistant guard: if writer.go's `len(errs) > 0` block were removed or made to
// skip version warnings, THIS test fails (whereas a validate()-only test would
// still pass). The file must not be written on rejection (no partial commit).
func TestWrite_RejectsBadVersionThreshold(t *testing.T) {
	t.Parallel()
	// A repository: the write samples HEAD as its judged base before it reads
	// or validates anything (#1535 item 6), so a plain directory fails there.
	dir := initRepoWithDefaults(t)
	w := newTestWriter(dir, dir)

	// version="V2" violates the ^[a-z0-9]... charset → validate() warns →
	// Put must block before touching disk. Body is tenant-only.
	bad := "tenants:\n  db-a:\n    container_cpu{version=\"V2\"}: \"60\"\n"
	_, err := w.Put(context.Background(), PutRequest{TenantID: "db-a", Author: "op@example.com", Body: bad})
	if err == nil {
		t.Fatal("Write must reject an invalid version label, but returned nil")
	}
	if !strings.Contains(err.Error(), "validation failed") {
		t.Errorf("expected 'validation failed' in error, got: %v", err)
	}
	if !strings.Contains(err.Error(), "version") {
		t.Errorf("error should name the version violation, got: %v", err)
	}
	if _, statErr := os.Stat(filepath.Join(dir, "db-a.yaml")); statErr == nil {
		t.Error("db-a.yaml must not exist after a rejected version write")
	}
}

// TestWrite_TenantOnlyMetricBody_Commits proves the fix end-to-end through the
// real Writer.Put path: a tenant-only body with metric thresholds commits
// successfully (no validation block) AND is persisted verbatim — defaults are
// merged for VALIDATION only, never written into the tenant file (which would
// pollute conf.d's "Only 'tenants' block" invariant).
func TestWrite_TenantOnlyMetricBody_Commits(t *testing.T) {
	t.Parallel()
	dir := pilotDefaultsDir(t)
	initGitRepo(t, dir)
	commitRoot(t, dir) // #3685: a root file differing from HEAD refuses a direct write

	w := newTestWriter(dir, dir)
	body := "tenants:\n  db-a:\n    container_cpu: \"70\"\n"
	if _, err := w.Put(context.Background(), PutRequest{TenantID: "db-a", Author: "op@example.com", Body: body}); err != nil {
		t.Fatalf("tenant-only metric body must commit, got: %v", err)
	}
	got, err := os.ReadFile(filepath.Join(dir, "db-a.yaml"))
	if err != nil {
		t.Fatalf("read written file: %v", err)
	}
	if string(got) != body {
		t.Errorf("file must be written verbatim (tenant-only, no defaults pollution)\n got: %q\nwant: %q", string(got), body)
	}
}

func TestNewWriter(t *testing.T) {
	t.Parallel()
	w := newTestWriter("/conf.d", "")
	if w.gitDir != "/conf.d" {
		t.Errorf("gitDir should default to configDir, got %q", w.gitDir)
	}

	w2 := newTestWriter("/conf.d", "/repo")
	if w2.gitDir != "/repo" {
		t.Errorf("gitDir should be /repo, got %q", w2.gitDir)
	}
}

// previewDiff is the preview diff a handler renders for a proposed body:
// PreviewCurrent (no lock, the shared read walk) then DiffTexts.
func previewDiff(w *Writer, tenantID, proposed string) (string, error) {
	current, exists, err := w.PreviewCurrent(tenantID)
	if err != nil {
		return "", err
	}
	return w.DiffTexts(tenantID, string(current), exists, proposed)
}

func TestDiffNewFile(t *testing.T) {
	t.Parallel()
	// A preview diff against a non-existent file should show all lines as additions
	w := newTestWriter(t.TempDir(), "")
	diff, err := previewDiff(w, "new-tenant", "line1\nline2\n")
	if err != nil {
		t.Fatalf("previewDiff returned error: %v", err)
	}
	if !strings.Contains(diff, "+line1") {
		t.Errorf("Diff should show additions, got: %s", diff)
	}
}
