package config

import (
	"os"
	"path/filepath"
	"reflect"
	"sort"
	"strings"
	"testing"

	"gopkg.in/yaml.v3"
)

// TestMergeTenantWithRootDefaults_PopulatesDefaults verifies the consolidation
// behind the GET / validate / write-boundary parity (#704): a
// tenant-only body merged against a root _defaults.yaml yields a config whose
// Defaults are populated, so ValidateTenantKeys recognises plain metric keys
// instead of flagging them "unknown key not in defaults".
func TestMergeTenantWithRootDefaults_PopulatesDefaults(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	if err := os.WriteFile(filepath.Join(dir, "_defaults.yaml"),
		[]byte("defaults:\n  container_cpu: 80\n  mysql_threads_running: 80\n"), 0o644); err != nil {
		t.Fatalf("write defaults: %v", err)
	}

	body := []byte("tenants:\n  db-a:\n    container_cpu: \"70\"\n")
	merged := MergeTenantWithRootDefaults(dir, "db-a", body, fixedNow)

	if merged.display.Defaults["container_cpu"] != 80 {
		t.Errorf("expected container_cpu default 80, got %v", merged.display.Defaults["container_cpu"])
	}
	if _, ok := merged.display.Tenants["db-a"]["container_cpu"]; !ok {
		t.Error("tenant override container_cpu should be present in merged.Tenants")
	}
	if warnings := merged.ValidateTenantKeys().Errors; len(warnings) != 0 { // #1231 c2 accessor
		t.Errorf("tenant-only metric body should validate clean against merged defaults, got: %v", warnings)
	}
}

// TestMergeTenantWithRootDefaults_NoDefaultsFile confirms a missing
// _defaults.yaml is tolerated: Defaults is the built-in layer alone (#3832,
// a tree with no root carrier is a legal tree and gets the platform's
// default-armed values), nothing else is fabricated. Whether a
// key with no platform value is read is the shared key verdict's (ADR-038
// §11), so ValidateTenantKeys says nothing about it.
func TestMergeTenantWithRootDefaults_NoDefaultsFile(t *testing.T) {
	t.Parallel()
	dir := t.TempDir() // no _defaults.yaml

	body := []byte("tenants:\n  db-a:\n    container_cpu: \"70\"\n")
	merged := MergeTenantWithRootDefaults(dir, "db-a", body, fixedNow)

	if !sameDefaults(merged.display.Defaults, builtinLayer()) {
		t.Errorf("Defaults without a _defaults.yaml = %v, want the built-in layer %v", merged.display.Defaults, builtinLayer())
	}
	if warnings := merged.ValidateTenantKeys().Errors; len(warnings) != 0 { // #1231 c2 accessor
		t.Errorf("a key name is judged here: %q", warnings)
	}
}

// TestCheckTenantRootKeys covers the root-key contract (#705): a tenant body may
// carry ONLY a top-level `tenants` block (tenant-config.schema.json
// additionalProperties:false). Shared by the PUT write boundary + POST /validate.
func TestCheckTenantRootKeys(t *testing.T) {
	t.Parallel()
	tests := []struct {
		name    string
		yaml    string
		wantBad bool
		wantSub string // substring expected in the warning when wantBad
	}{
		{"tenants only", "tenants:\n  db-a:\n    container_cpu: \"70\"\n", false, ""},
		{"stray defaults", "defaults:\n  container_cpu: 80\ntenants:\n  db-a:\n    container_cpu: \"70\"\n", true, "defaults"},
		{"stray state_filters", "state_filters:\n  x: {}\ntenants:\n  db-a: {}\n", true, "state_filters"},
		{"stray profiles", "profiles:\n  p: {}\ntenants:\n  db-a: {}\n", true, "profiles"},
		{"typo tenant", "tenant:\n  db-a:\n    container_cpu: \"70\"\n", true, "tenant"},
		{"scalar doc (not a map)", "just-a-string\n", false, ""}, // YAML-validity is the caller's gate
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			t.Parallel()
			got := CheckTenantRootKeys([]byte(tt.yaml))
			if tt.wantBad {
				if len(got) == 0 {
					t.Fatalf("CheckTenantRootKeys(%q) = no warning, want a root-key violation", tt.yaml)
				}
				if !strings.Contains(got[0], tt.wantSub) {
					t.Errorf("warning %q should name %q", got[0], tt.wantSub)
				}
				return
			}
			if len(got) != 0 {
				t.Errorf("CheckTenantRootKeys(%q) = %v, want no warning", tt.yaml, got)
			}
		})
	}
}

// TestMergeTenantWithRootDefaults_BodyShapes characterizes how the body shapes
// (tenants-block, a flat body with no `tenants:` wrapper, and
// unparseable/empty) shape the resulting Tenants map. It pins two non-obvious
// behaviors: a tenant comes only from a `tenants:` block, so a flat body
// merges nothing (#3504: no flat key-value re-read under tenantID); and a
// multi-tenant body merges EVERY tenant in the block, not just tenantID.
func TestMergeTenantWithRootDefaults_BodyShapes(t *testing.T) {
	t.Parallel()
	// shape flattens Tenants to tenant -> sorted metric keys, so each case can
	// assert the EXACT merged shape without depending on ScheduledValue internals.
	shape := func(c ThresholdConfig) map[string][]string {
		out := make(map[string][]string, len(c.Tenants))
		for tenant, metrics := range c.Tenants {
			keys := make([]string, 0, len(metrics))
			for k := range metrics {
				keys = append(keys, k)
			}
			sort.Strings(keys)
			out[tenant] = keys
		}
		return out
	}
	tests := []struct {
		name     string
		tenantID string
		body     string
		want     map[string][]string
	}{
		{
			name:     "tenants block, requested id present",
			tenantID: "db-a",
			body:     "tenants:\n  db-a:\n    container_cpu: \"70\"\n",
			want:     map[string][]string{"db-a": {"container_cpu"}},
		},
		{
			name:     "multi-tenant block merges all tenants",
			tenantID: "db-a",
			body:     "tenants:\n  db-a:\n    container_cpu: \"70\"\n  db-b:\n    mysql_threads_running: \"60\"\n",
			want:     map[string][]string{"db-a": {"container_cpu"}, "db-b": {"mysql_threads_running"}},
		},
		{
			name:     "flat body (no tenants: wrapper) merges nothing",
			tenantID: "db-a",
			body:     "container_cpu: \"70\"\nmysql_threads_running: \"60\"\n",
			want:     map[string][]string{},
		},
		{
			name:     "empty body merges nothing",
			tenantID: "db-a",
			body:     "",
			want:     map[string][]string{},
		},
		{
			name:     "scalar (non-mapping) body merges nothing",
			tenantID: "db-a",
			body:     "just-a-string\n",
			want:     map[string][]string{},
		},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			t.Parallel()
			merged := MergeTenantWithRootDefaults(t.TempDir(), tt.tenantID, []byte(tt.body), fixedNow)
			if got := shape(merged.display); !reflect.DeepEqual(got, tt.want) {
				t.Errorf("tenant shape = %v, want %v", got, tt.want)
			}
		})
	}
}

// TestMergeTenantWithRootDefaults_PropagatesStateFilters pins that state_filters
// from the root _defaults.yaml are carried into the merged config (alongside
// Defaults). The original suite asserted only Defaults propagation, leaving
// StateFilters — a second thing the defaults overlay copies — unpinned.
func TestMergeTenantWithRootDefaults_PropagatesStateFilters(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	defaults := "state_filters:\n" +
		"  container_crashloop:\n" +
		"    reasons: [\"CrashLoopBackOff\"]\n" +
		"    severity: critical\n"
	if err := os.WriteFile(filepath.Join(dir, "_defaults.yaml"), []byte(defaults), 0o644); err != nil {
		t.Fatalf("write defaults: %v", err)
	}

	body := []byte("tenants:\n  db-a:\n    container_cpu: \"70\"\n")
	merged := MergeTenantWithRootDefaults(dir, "db-a", body, fixedNow)

	sf, ok := merged.display.StateFilters["container_crashloop"]
	if !ok {
		t.Fatalf("state_filters from _defaults.yaml should propagate, got: %v", merged.display.StateFilters)
	}
	if sf.Severity != "critical" {
		t.Errorf("severity = %q, want \"critical\"", sf.Severity)
	}
	if len(sf.Reasons) != 1 || sf.Reasons[0] != "CrashLoopBackOff" {
		t.Errorf("reasons = %v, want [CrashLoopBackOff]", sf.Reasons)
	}
}

// TestMergeTenantWithRootDefaults_MalformedDefaultsTolerated pins the CURRENT
// tolerance of a corrupt _defaults.yaml in THIS helper: a syntactically invalid
// file is skipped (empty Defaults, no panic, no fabricated values) and does NOT
// block the tenant merge. corrupt != missing, and this helper (the lightweight
// tenant-api GET/validate/PUT boundary) tolerates it silently — but the platform
// is NOT blind to it: the production scanner emits
// da_config_parse_failure_total{file_basename="_defaults.yaml"} and pages via the
// ConfigDefaultsParseFailure critical alert (
// k8s/03-monitoring/configmap-rules-platform.yaml, issue #643). Pinned as this helper's current behavior.
func TestMergeTenantWithRootDefaults_MalformedDefaultsTolerated(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	// Unclosed flow mapping → yaml.Unmarshal returns an error.
	if err := os.WriteFile(filepath.Join(dir, "_defaults.yaml"),
		[]byte("{ this is: not valid yaml\n"), 0o644); err != nil {
		t.Fatalf("write defaults: %v", err)
	}

	body := []byte("tenants:\n  db-a:\n    container_cpu: \"70\"\n")
	merged := MergeTenantWithRootDefaults(dir, "db-a", body, fixedNow)

	if len(merged.display.Defaults) != 0 {
		t.Errorf("malformed _defaults.yaml should yield empty Defaults, got: %v", merged.display.Defaults)
	}
	if _, ok := merged.display.Tenants["db-a"]["container_cpu"]; !ok {
		t.Error("tenant body should still merge despite a malformed _defaults.yaml")
	}
}

// TestMergeParsedTenantWithRootDefaults_MatchesByteVariant pins the #708
// parse-once consolidation: for a tenants-block body (the tenant-api write-path
// shape), the parsed-input MergeParsedTenantWithRootDefaults returns a config
// deep-equal to the byte-input MergeTenantWithRootDefaults on the same body — so
// the write boundary's switch from re-Unmarshalling raw bytes a third time to
// threading the already-decoded ThresholdConfig is behavior-preserving.
//
// The DeepEqual is a PARITY/DRIFT guard between the two entry points, NOT an
// absolute check of the shared mergeTenantConfig core: both arms route through
// that core, so a regression INSIDE it breaks both identically and DeepEqual
// still holds. It catches one entry point drifting from its sibling (e.g. the
// parsed arm stops loading defaults, drops ApplyProfiles, or reorders steps).
// The explicit assertions on `parsed` below add absolute coverage so a shared-
// core regression (lost defaults overlay / state_filters / tenant merge) also
// fails here, not only via the byte-path tests above (#708 adversarial review).
func TestMergeParsedTenantWithRootDefaults_MatchesByteVariant(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	defaults := "defaults:\n  container_cpu: 80\n  mysql_threads_running: 80\n" +
		"state_filters:\n" +
		"  container_crashloop:\n" +
		"    reasons: [\"CrashLoopBackOff\"]\n" +
		"    severity: critical\n"
	if err := os.WriteFile(filepath.Join(dir, "_defaults.yaml"), []byte(defaults), 0o644); err != nil {
		t.Fatalf("write defaults: %v", err)
	}

	tests := []struct {
		name     string
		tenantID string
		body     string
	}{
		{"single tenant", "db-a", "tenants:\n  db-a:\n    container_cpu: \"70\"\n"},
		{"multi tenant block", "db-a", "tenants:\n  db-a:\n    container_cpu: \"70\"\n  db-b:\n    mysql_threads_running: \"60\"\n"},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			t.Parallel()
			var tcfg ThresholdConfig
			if err := yaml.Unmarshal([]byte(tt.body), &tcfg); err != nil {
				t.Fatalf("decode body: %v", err)
			}
			parsed := MergeParsedTenantWithRootDefaults(dir, tcfg, fixedNow)
			bytewise := MergeTenantWithRootDefaults(dir, tt.tenantID, []byte(tt.body), fixedNow)
			// The config by sameConfig: the built-in layer's off value
			// (#4163) is a NaN, never == itself; the rest by DeepEqual.
			p, b := parsed, bytewise
			p.display, b.display = ThresholdConfig{}, ThresholdConfig{}
			if !sameConfig(parsed.display, bytewise.display) || !reflect.DeepEqual(p, b) {
				t.Errorf("parsed variant diverged from byte variant:\n parsed = %+v\n bytes  = %+v", parsed, bytewise)
			}
			// Absolute pins on the parsed result itself (independent of the byte
			// arm) so a shared-core regression — which the parity check above
			// cannot catch, since it would break both arms identically — still
			// fails here. Both table bodies carry db-a.container_cpu and share the
			// _defaults.yaml above (container_cpu default + container_crashloop
			// state_filter), so these hold for every case.
			if parsed.display.Defaults["container_cpu"] != 80 {
				t.Errorf("parsed: defaults overlay lost — container_cpu = %v, want 80", parsed.display.Defaults["container_cpu"])
			}
			if sf, ok := parsed.display.StateFilters["container_crashloop"]; !ok || sf.Severity != "critical" {
				t.Errorf("parsed: state_filters not propagated from _defaults.yaml, got: %v", parsed.display.StateFilters)
			}
			if _, ok := parsed.display.Tenants[tt.tenantID]["container_cpu"]; !ok {
				t.Errorf("parsed: tenant override missing — Tenants[%q] = %v", tt.tenantID, parsed.display.Tenants[tt.tenantID])
			}
		})
	}
}
