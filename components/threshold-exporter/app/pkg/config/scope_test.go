package config

// scope_test.go — exercises ScopeEffective against fabricated conf.d
// trees. We don't reuse tests/golden/fixtures here because those are
// pinned to ResolveEffective's hash output and we don't want
// scope-loop changes to be coupled to the merged_hash contract.
//
// Determinism, containment safety, and the duplicate-tenant guard
// are the three behaviours worth pinning — everything else is
// inherited from ResolveEffective and tested there.

import (
	"errors"
	"os"
	"path/filepath"
	"reflect"
	"runtime"
	"strings"
	"testing"

	"github.com/vencil/threshold-exporter/internal/testutil"
)

// A file the decode rejects is still err == nil (the walker skips it,
// as the exporter does) but is listed in ParseFailed — relative, sorted, and
// only when it lies at-or-below the scope.
func TestScopeEffective_ListsParseFailedFilesInScope(t *testing.T) {
	tmp := t.TempDir()
	testutil.WriteTree(t, tmp, map[string]string{
		"conf.d/_defaults.yaml":    "defaults:\n  cpu: 70\n",
		"conf.d/a/tenant-a.yaml":   "tenants:\n  tenant-a:\n    cpu: 80\n",
		"conf.d/a/z-dup-key.yaml":  "tenants:\n  tenant-z:\n    cpu: 1\n    cpu: 2\n",
		"conf.d/a/b-syntax.yaml":   "tenants: [unclosed\n",
		"conf.d/other/broken.yaml": "tenants:\ntenants:\n",
	})
	root := filepath.Join(tmp, "conf.d")

	got, err := ScopeEffective(root, filepath.Join(root, "a"), ScanOptions{}, fixedNow)
	if err != nil {
		t.Fatalf("ScopeEffective err = %v, want nil (a broken file is skipped, not fatal)", err)
	}
	want := []string{"a/b-syntax.yaml", "a/z-dup-key.yaml"}
	if strings.Join(got.ParseFailed, ",") != strings.Join(want, ",") {
		t.Errorf("ParseFailed = %v, want %v", got.ParseFailed, want)
	}
	if len(got.Tenants) != 1 || got.Tenants[0].TenantID != "tenant-a" {
		t.Errorf("Tenants = %v, want only tenant-a", got.Tenants)
	}

	whole, err := ScopeEffective(root, "", ScanOptions{}, fixedNow)
	if err != nil {
		t.Fatalf("whole tree err = %v", err)
	}
	if len(whole.ParseFailed) != 3 {
		t.Errorf("whole-tree ParseFailed = %v, want 3 files", whole.ParseFailed)
	}
}

// ParseFailed is the exporter's own build's parse-failure list, so a
// root `_` platform file the decode rejects is listed even when the scope is
// a subdirectory (it shapes every tenant there), while a nested
// `_defaults.yaml` with a wrong-typed value is not (the exporter skips that
// key, not the file). A duplicate tenant outside the scope still does not
// fail it — the exporter's build runs on a scan with no inheritance graph.
func TestScopeEffective_ParseFailedIsTheExportersVerdict(t *testing.T) {
	tmp := t.TempDir()
	testutil.WriteTree(t, tmp, map[string]string{
		"conf.d/_defaults.yaml":   "defaults:\n  cpu: [1]\n",
		"conf.d/_profiles.yaml":   "profiles:\n  gold:\n    mem: 1\n    mem: 2\n",
		"conf.d/a/_defaults.yaml": "defaults:\n  mem: abc\n",
		"conf.d/a/tenant-a.yaml":  "tenants:\n  tenant-a:\n    cpu: 80\n",
		"conf.d/b/_defaults.yaml": "defaults: [unclosed\n",
		"conf.d/x/one.yaml":       "tenants:\n  tenant-x: {}\n",
		"conf.d/x/two.yaml":       "tenants:\n  tenant-x: {}\n",
	})
	root := filepath.Join(tmp, "conf.d")

	got, err := ScopeEffective(root, filepath.Join(root, "a"), ScanOptions{}, fixedNow)
	if err != nil {
		t.Fatalf("ScopeEffective err = %v", err)
	}
	want := []string{"_defaults.yaml", "_profiles.yaml"}
	if strings.Join(got.ParseFailed, ",") != strings.Join(want, ",") {
		t.Errorf("ParseFailed = %v, want %v (b/_defaults.yaml is outside the scope; "+
			"a/_defaults.yaml's type error is not a dropped file)", got.ParseFailed, want)
	}
}

// A decode failure met while resolving a chain defaults file
// is still an error of ScopeEffective, with its historical text, but
// errors.As finds a *DecodeError naming the file.
//
// A tenant file can no longer get there: the walker's
// ParseTenantFile now runs the merge's generic decode too, so a tenant file
// the merge would refuse — a repeated key under a top-level field the typed
// decode skips — is refused by the walker and is a ParseFailed file instead
// (TestScopeEffective_TenantFileOnlyTheMergeRefusedIsParseFailed).
func TestScopeEffective_ResolveDecodeFailureIsADecodeError(t *testing.T) {
	for _, tc := range []struct {
		name, want, text string
		tree             map[string]string
	}{
		{"defaults", "sub/_defaults.yaml", "parse defaults[1]:", map[string]string{
			"conf.d/_defaults.yaml":     "defaults:\n  cpu: 70\n",
			"conf.d/sub/_defaults.yaml": "defaults:\n  cpu: 1\n  cpu: 2\n",
			"conf.d/sub/tenant-a.yaml":  "tenants:\n  tenant-a:\n    cpu: 80\n",
		}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			tmp := t.TempDir()
			testutil.WriteTree(t, tmp, tc.tree)
			_, err := ScopeEffective(filepath.Join(tmp, "conf.d"), "", ScanOptions{}, fixedNow)
			if err == nil {
				t.Fatal("want an error")
			}
			var de *DecodeError
			if !errors.As(err, &de) || de.Path != tc.want {
				t.Fatalf("errors.As DecodeError = %v (path %q), want path %q; err=%v", de != nil, pathOf(de), tc.want, err)
			}
			if !strings.Contains(err.Error(), "resolve tenant") || !strings.Contains(err.Error(), tc.text) {
				t.Errorf("error text changed: %v", err)
			}
		})
	}
}

// The same two trees through EffectiveTree (the per-tenant /effective
// answer). A chain file the exporter's build drops — the duplicate key makes
// the nested carrier unparseable to it too — is read as empty: the tenant is
// answered and the file named in ChainParseFailed. A tenant file the walker
// accepted but the merge rejects still stops the call with a *DecodeError.
func TestEffectiveTree_ResolveDecodeFailure(t *testing.T) {
	tmp := t.TempDir()
	testutil.WriteTree(t, tmp, map[string]string{
		"conf.d/_defaults.yaml":     "defaults:\n  cpu: 70\n",
		"conf.d/sub/_defaults.yaml": "defaults:\n  cpu: 1\n  cpu: 2\n",
		"conf.d/sub/tenant-a.yaml":  "tenants:\n  tenant-a: {}\n",
	})
	got, err := EffectiveTree(filepath.Join(tmp, "conf.d"), nil, ScanOptions{}, fixedNow)
	if err != nil {
		t.Fatalf("EffectiveTree err = %v, want the tenant answered", err)
	}
	if len(got.Tenants) != 1 || got.Tenants[0].TenantID != "tenant-a" {
		t.Fatalf("tenants = %v, want [tenant-a]", got.Tenants)
	}
	ec := got.Tenants[0]
	if !reflect.DeepEqual(ec.ChainParseFailed, []string{"sub/_defaults.yaml"}) {
		t.Errorf("ChainParseFailed = %v, want [sub/_defaults.yaml]", ec.ChainParseFailed)
	}
	if v := ec.EffectiveConfig["cpu"]; v != 70 {
		t.Errorf("cpu = %v, want the root's 70 (the exporter serves the rest of the chain)", v)
	}
	if !reflect.DeepEqual(got.ParseFailed, []string{"sub/_defaults.yaml"}) {
		t.Errorf("ParseFailed = %v, want [sub/_defaults.yaml]", got.ParseFailed)
	}

	// A tenant file only the merge used to refuse is refused by the
	// walker as well, so it is a ParseFailed file, not a resolve error.
	tmp = t.TempDir()
	testutil.WriteTree(t, tmp, map[string]string{
		"conf.d/tenant-b.yaml": "extra:\n  k: 1\n  k: 2\ntenants:\n  tenant-b:\n    cpu: 80\n",
	})
	got, err = EffectiveTree(filepath.Join(tmp, "conf.d"), nil, ScanOptions{}, fixedNow)
	if err != nil {
		t.Fatalf("EffectiveTree err = %v, want the file reported as ParseFailed", err)
	}
	if len(got.Tenants) != 0 || !reflect.DeepEqual(got.ParseFailed, []string{"tenant-b.yaml"}) {
		t.Errorf("tenants = %v, ParseFailed = %v; want none and [tenant-b.yaml]", got.Tenants, got.ParseFailed)
	}
}

// The tenant-file case the test above used to carry. Before, the
// walker's typed decode accepted the file (it skips `extra`) and the merge
// refused it, so ScopeEffective failed with a *DecodeError; the walker now
// refuses it too, so the file is in ParseFailed and declares no tenant.
func TestScopeEffective_TenantFileOnlyTheMergeRefusedIsParseFailed(t *testing.T) {
	tmp := t.TempDir()
	testutil.WriteTree(t, tmp, map[string]string{
		"conf.d/_defaults.yaml": "defaults:\n  cpu: 70\n",
		"conf.d/tenant-a.yaml":  "tenants:\n  tenant-a:\n    cpu: 80\n",
		"conf.d/tenant-b.yaml":  "extra:\n  k: 1\n  k: 2\ntenants:\n  tenant-b:\n    cpu: 80\n",
	})
	got, err := ScopeEffective(filepath.Join(tmp, "conf.d"), "", ScanOptions{}, fixedNow)
	if err != nil {
		t.Fatalf("ScopeEffective err = %v", err)
	}
	if !reflect.DeepEqual(got.ParseFailed, []string{"tenant-b.yaml"}) {
		t.Errorf("ParseFailed = %v, want [tenant-b.yaml]", got.ParseFailed)
	}
	var ids []string
	for _, ec := range got.Tenants {
		ids = append(ids, ec.TenantID)
	}
	if !reflect.DeepEqual(ids, []string{"tenant-a"}) {
		t.Errorf("tenants = %v, want [tenant-a]", ids)
	}
}

func pathOf(de *DecodeError) string {
	if de == nil {
		return ""
	}
	return de.Path
}

func TestScopeEffective_WholeTree(t *testing.T) {
	tmp := t.TempDir()
	testutil.WriteTree(t, tmp, map[string]string{
		"conf.d/_defaults.yaml":        "defaults:\n  cpu: 70\n",
		"conf.d/db/_defaults.yaml":     "defaults:\n  cpu: 80\n",
		"conf.d/db/tenant-a.yaml":      "tenants:\n  tenant-a:\n    cpu: 85\n",
		"conf.d/db/prod/tenant-b.yaml": "tenants:\n  tenant-b:\n    cpu: 90\n",
		"conf.d/web/tenant-c.yaml":     "tenants:\n  tenant-c:\n    cpu: 95\n",
	})
	root := filepath.Join(tmp, "conf.d")
	got, err := ScopeEffective(root, "", ScanOptions{}, fixedNow)
	if err != nil {
		t.Fatalf("ScopeEffective: %v", err)
	}
	if len(got.Tenants) != 3 {
		t.Fatalf("got %d tenants, want 3", len(got.Tenants))
	}
	want := []string{"tenant-a", "tenant-b", "tenant-c"}
	for i, ec := range got.Tenants {
		if ec.TenantID != want[i] {
			t.Errorf("tenant[%d] = %q, want %q (sort drift)", i, ec.TenantID, want[i])
		}
	}
	// Spot-check the chain made it through ResolveEffective: tenant-b
	// should have inherited L0 + L1 (db) defaults.
	for _, ec := range got.Tenants {
		if ec.TenantID != "tenant-b" {
			continue
		}
		if len(ec.DefaultsChain) != 2 {
			t.Errorf("tenant-b chain = %v, want length 2", ec.DefaultsChain)
		}
		// Effective cpu must be the tenant's 90, override winning over both defaults.
		if v, _ := ec.EffectiveConfig["cpu"].(int); v != 90 {
			t.Errorf("tenant-b cpu = %v (type %T), want 90", ec.EffectiveConfig["cpu"], ec.EffectiveConfig["cpu"])
		}
	}
}

// Confirm the EffectiveConfig.MergedDefaults + TenantOverridesRaw
// pre-merge snapshots are populated and reflect the chain at each
// tenant's level. This is the contract the redundant-override check depends
// on (different tenants under cascading _defaults.yaml fall back to
// different values): MergedDefaults holds the reserved keys the check judges
// by value, never a threshold, and not a reserved key only the root level
// writes (the root hands no tenant one).
func TestScopeEffective_ExposesPreMergeSnapshots(t *testing.T) {
	tmp := t.TempDir()
	testutil.WriteTree(t, tmp, map[string]string{
		"conf.d/_defaults.yaml": "defaults:\n  cpu: 70\n  _silent_mode: warning\n" +
			"tenants:\n  tenant-a:\n    _state_maintenance: enable\n    _namespaces: [ns-a]\n",
		"conf.d/db/_defaults.yaml": "defaults:\n  cpu: 80\n  _state_maintenance: 1\n",
		"conf.d/db/tenant-a.yaml":  "tenants:\n  tenant-a:\n    cpu: 80\n    _state_maintenance: enable\n", // same as its platform entry
		"conf.d/db/tenant-b.yaml":  "tenants:\n  tenant-b:\n    _state_maintenance: 1\n",                   // same as L1 db defaults
		"conf.d/web/tenant-c.yaml": "tenants:\n  tenant-c:\n    cpu: 80\n    _silent_mode: warning\n",      // web inherits no reserved key
	})
	root := filepath.Join(tmp, "conf.d")
	got, err := ScopeEffective(root, "", ScanOptions{}, fixedNow)
	if err != nil {
		t.Fatalf("ScopeEffective: %v", err)
	}
	for _, ec := range got.Tenants {
		// Both new fields must be non-nil for any tenant the resolver
		// returns successfully; the guard caller keys off nilness as
		// "skip this tenant".
		if ec.TenantOverridesRaw == nil {
			t.Errorf("tenant %q: TenantOverridesRaw nil; expected raw override map", ec.TenantID)
		}
		if ec.MergedDefaults == nil {
			t.Errorf("tenant %q: MergedDefaults nil; expected pre-merge defaults snapshot", ec.TenantID)
		}
		switch ec.TenantID {
		case "tenant-a":
			// Its platform entry's judged reserved key over L1's; not L0's
			// root-only one, not `_namespaces` (retired: read by nothing), no
			// threshold.
			if want := map[string]any{"_state_maintenance": "enable"}; !reflect.DeepEqual(ec.MergedDefaults, want) {
				t.Errorf("tenant-a MergedDefaults = %v, want %v", ec.MergedDefaults, want)
			}
			if v, _ := ec.TenantOverridesRaw["_state_maintenance"].(string); v != "enable" {
				t.Errorf("tenant-a TenantOverridesRaw._state_maintenance = %v, want enable", ec.TenantOverridesRaw["_state_maintenance"])
			}
		case "tenant-b":
			// L1's value: a subtree level hands its reserved key down.
			if want := map[string]any{"_state_maintenance": 1}; !reflect.DeepEqual(ec.MergedDefaults, want) {
				t.Errorf("tenant-b MergedDefaults = %v, want %v", ec.MergedDefaults, want)
			}
		case "tenant-c":
			// L0 only: its `_silent_mode` reaches no tenant, so nothing
			// to fall back to.
			if len(ec.MergedDefaults) != 0 {
				t.Errorf("tenant-c MergedDefaults = %v, want empty (a root-only reserved key is no fallback)", ec.MergedDefaults)
			}
		}
	}
}

// MergedDefaults must NOT alias EffectiveConfig — they share
// inputs but a mutation to one must not be visible in the other.
// This guards the "snapshot before tenant merge" contract that
// computeEffectiveConfigChainAt promises.
func TestScopeEffective_MergedDefaultsIsIndependentSnapshot(t *testing.T) {
	tmp := t.TempDir()
	testutil.WriteTree(t, tmp, map[string]string{
		"conf.d/_defaults.yaml": "defaults:\n  cpu: 70\ntenants:\n  tenant-a:\n    _silent_mode:\n      target: warning\n      expires: \"2999-01-01T00:00:00Z\"\n",
		"conf.d/tenant-a.yaml":  "tenants:\n  tenant-a:\n    cpu: 99\n",
	})
	root := filepath.Join(tmp, "conf.d")
	got, err := ScopeEffective(root, "", ScanOptions{}, fixedNow)
	if err != nil {
		t.Fatalf("ScopeEffective: %v", err)
	}
	if len(got.Tenants) != 1 {
		t.Fatalf("got %d tenants, want 1", len(got.Tenants))
	}
	ec := got.Tenants[0]
	// Mutate MergedDefaults; EffectiveConfig must be untouched.
	m, ok := ec.MergedDefaults["_silent_mode"].(map[string]any)
	if !ok {
		t.Fatalf("MergedDefaults._silent_mode = %#v, want the platform's mapping", ec.MergedDefaults["_silent_mode"])
	}
	m["target"] = "critical"
	// Re-read effective._silent_mode.target; should still be warning
	// because effective is a separate map post-merge.
	if sm, ok := ec.EffectiveConfig["_silent_mode"].(map[string]any); ok {
		if v, _ := sm["target"].(string); v != "warning" {
			t.Errorf("EffectiveConfig._silent_mode.target = %v, want warning (snapshot aliasing leak)", sm["target"])
		}
	} else {
		t.Errorf("EffectiveConfig._silent_mode missing or wrong type: %T", ec.EffectiveConfig["_silent_mode"])
	}
}

func TestScopeEffective_SubScope(t *testing.T) {
	tmp := t.TempDir()
	testutil.WriteTree(t, tmp, map[string]string{
		"conf.d/_defaults.yaml":    "defaults:\n  cpu: 70\n",
		"conf.d/db/tenant-a.yaml":  "tenants:\n  tenant-a:\n    cpu: 85\n",
		"conf.d/web/tenant-c.yaml": "tenants:\n  tenant-c:\n    cpu: 95\n",
	})
	root := filepath.Join(tmp, "conf.d")
	scope := filepath.Join(root, "db")
	got, err := ScopeEffective(root, scope, ScanOptions{}, fixedNow)
	if err != nil {
		t.Fatalf("ScopeEffective: %v", err)
	}
	if len(got.Tenants) != 1 {
		t.Fatalf("got %d tenants, want 1 (only db/ subtree)", len(got.Tenants))
	}
	if got.Tenants[0].TenantID != "tenant-a" {
		t.Errorf("got %q, want tenant-a", got.Tenants[0].TenantID)
	}
	// Source files should be repo-relative under root, with forward
	// slashes regardless of OS (matches DefaultsChain shape).
	want := "db/tenant-a.yaml"
	if len(got.SourceFiles) != 1 || got.SourceFiles[0] != want {
		t.Errorf("SourceFiles = %v, want [%s]", got.SourceFiles, want)
	}
}

func TestScopeEffective_ScopeOutsideRoot(t *testing.T) {
	tmp := t.TempDir()
	testutil.WriteTree(t, tmp, map[string]string{
		"conf.d/_defaults.yaml":  "defaults: {}\n",
		"other/tenant-evil.yaml": "tenants:\n  evil:\n    cpu: 1\n",
	})
	root := filepath.Join(tmp, "conf.d")
	scope := filepath.Join(tmp, "other")
	_, err := ScopeEffective(root, scope, ScanOptions{}, fixedNow)
	if err == nil {
		t.Fatal("expected containment error, got nil")
	}
	if !strings.Contains(err.Error(), "outside configDir") {
		t.Errorf("error %q should mention containment", err.Error())
	}
}

func TestScopeEffective_DuplicateTenant(t *testing.T) {
	tmp := t.TempDir()
	testutil.WriteTree(t, tmp, map[string]string{
		"conf.d/_defaults.yaml":       "defaults: {}\n",
		"conf.d/a/tenant-x.yaml":      "tenants:\n  tenant-x:\n    cpu: 1\n",
		"conf.d/b/tenant-x-copy.yaml": "tenants:\n  tenant-x:\n    cpu: 2\n",
	})
	root := filepath.Join(tmp, "conf.d")
	_, err := ScopeEffective(root, "", ScanOptions{}, fixedNow)
	if err == nil {
		t.Fatal("expected duplicate-tenant error, got nil")
	}
	if !strings.Contains(err.Error(), "duplicate tenant ID") {
		t.Errorf("error %q should call out duplicate", err.Error())
	}
	// C6-A: the walker now returns a typed *DuplicateTenantError so
	// library consumers can errors.As it instead of string-matching. Pin
	// that the type unwraps at the pkg/config layer AND that its fields
	// carry the offending tenant + both files (paths differ, non-empty).
	var dupErr *DuplicateTenantError
	if !errors.As(err, &dupErr) {
		t.Fatalf("error should unwrap to *DuplicateTenantError, got %T: %v", err, err)
	}
	if dupErr.TenantID != "tenant-x" {
		t.Errorf("DuplicateTenantError.TenantID = %q, want tenant-x", dupErr.TenantID)
	}
	if dupErr.PathA == "" || dupErr.PathB == "" || dupErr.PathA == dupErr.PathB {
		t.Errorf("DuplicateTenantError paths malformed: A=%q B=%q", dupErr.PathA, dupErr.PathB)
	}
}

func TestScopeEffective_EmptyScopeReturnsEmptySet(t *testing.T) {
	tmp := t.TempDir()
	testutil.WriteTree(t, tmp, map[string]string{
		"conf.d/_defaults.yaml": "defaults: {}\n",
		"conf.d/empty/":         "",
	})
	root := filepath.Join(tmp, "conf.d")
	scope := filepath.Join(root, "empty")
	got, err := ScopeEffective(root, scope, ScanOptions{}, fixedNow)
	if err != nil {
		t.Fatalf("ScopeEffective: %v", err)
	}
	if len(got.Tenants) != 0 {
		t.Errorf("expected zero tenants, got %d", len(got.Tenants))
	}
	if got.SourceFiles != nil {
		t.Errorf("expected nil SourceFiles, got %v", got.SourceFiles)
	}
}

func TestScopeEffective_ConfigDirMissing(t *testing.T) {
	_, err := ScopeEffective(filepath.Join(t.TempDir(), "nope"), "", ScanOptions{}, fixedNow)
	if err == nil {
		t.Fatal("expected stat error, got nil")
	}
	if !strings.Contains(err.Error(), "stat configDir") {
		t.Errorf("error %q should mention stat", err.Error())
	}
}

func TestScopeEffective_SkipsHiddenAndUnderscoredFiles(t *testing.T) {
	tmp := t.TempDir()
	testutil.WriteTree(t, tmp, map[string]string{
		"conf.d/_defaults.yaml":   "defaults: {}\n",
		"conf.d/_profiles.yaml":   "tenants:\n  not-a-tenant:\n    cpu: 1\n",
		"conf.d/.hidden.yaml":     "tenants:\n  hidden-tenant:\n    cpu: 1\n",
		"conf.d/tenant-real.yaml": "tenants:\n  real:\n    cpu: 1\n",
	})
	root := filepath.Join(tmp, "conf.d")
	got, err := ScopeEffective(root, "", ScanOptions{}, fixedNow)
	if err != nil {
		t.Fatalf("ScopeEffective: %v", err)
	}
	if len(got.Tenants) != 1 || got.Tenants[0].TenantID != "real" {
		t.Errorf("got tenants = %v, want only [real]", tenantIDsOf(got.Tenants))
	}
}

func TestScopeEffective_DeterministicAcrossRuns(t *testing.T) {
	// Three tenants in different subdirs; both runs should return
	// the same alphabetical order regardless of filesystem
	// enumeration whim.
	tmp := t.TempDir()
	testutil.WriteTree(t, tmp, map[string]string{
		"conf.d/_defaults.yaml":  "defaults: {}\n",
		"conf.d/z/tenant-z.yaml": "tenants:\n  z:\n    cpu: 1\n",
		"conf.d/m/tenant-m.yaml": "tenants:\n  m:\n    cpu: 1\n",
		"conf.d/a/tenant-a.yaml": "tenants:\n  a:\n    cpu: 1\n",
	})
	root := filepath.Join(tmp, "conf.d")
	for i := 0; i < 3; i++ {
		got, err := ScopeEffective(root, "", ScanOptions{}, fixedNow)
		if err != nil {
			t.Fatalf("ScopeEffective run %d: %v", i, err)
		}
		ids := tenantIDsOf(got.Tenants)
		want := []string{"a", "m", "z"}
		if !sliceEqual(ids, want) {
			t.Errorf("run %d order = %v, want %v", i, ids, want)
		}
	}
}

// Sanity: the symlink-tolerance behavior of WalkDir on POSIX
// matches what the exporter relies on at runtime (file-level
// symlinks ARE followed, dir-level symlinks are NOT). This is
// pinned in app/config_hierarchy_test.go::TestScanDirHierarchical_K8sSymlinkLayout
// — the scope walker uses the same WalkDir semantics, so we only
// add a small smoke test here.
func TestScopeEffective_FileSymlink(t *testing.T) {
	if runtime.GOOS == "windows" {
		t.Skip("symlinks need admin privileges on Windows; covered by Linux CI")
	}
	tmp := t.TempDir()
	testutil.WriteTree(t, tmp, map[string]string{
		"conf.d/_defaults.yaml": "defaults: {}\n",
		"actual/tenant-a.yaml":  "tenants:\n  tenant-a:\n    cpu: 1\n",
	})
	target := filepath.Join(tmp, "actual", "tenant-a.yaml")
	link := filepath.Join(tmp, "conf.d", "tenant-a-link.yaml")
	if err := os.Symlink(target, link); err != nil {
		t.Skipf("symlink unsupported on this filesystem: %v", err)
	}
	got, err := ScopeEffective(filepath.Join(tmp, "conf.d"), "", ScanOptions{}, fixedNow)
	if err != nil {
		t.Fatalf("ScopeEffective: %v", err)
	}
	if len(got.Tenants) != 1 {
		t.Errorf("expected 1 tenant via symlink, got %d", len(got.Tenants))
	}
}

// --- helpers ---

func tenantIDsOf(ts []*EffectiveConfig) []string {
	out := make([]string, 0, len(ts))
	for _, t := range ts {
		out = append(out, t.TenantID)
	}
	return out
}

func sliceEqual(a, b []string) bool {
	if len(a) != len(b) {
		return false
	}
	for i := range a {
		if a[i] != b[i] {
			return false
		}
	}
	return true
}
