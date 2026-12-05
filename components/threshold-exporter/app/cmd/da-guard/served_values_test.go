package main

// served_values_test.go — `da-guard served-values` (#2115).

import (
	"encoding/json"
	"fmt"
	"log"
	"os"
	"path/filepath"
	"reflect"
	"sort"
	"strings"
	"testing"
	"time"

	"github.com/vencil/threshold-exporter/internal/testutil"
	"github.com/vencil/threshold-exporter/pkg/config"
)

// servedOut is the JSON document as a reader decodes it.
type servedOut struct {
	Schema      string   `json:"schema"`
	At          string   `json:"at"`
	ParseFailed []string `json:"parse_failed"`
	Skipped     []struct {
		File   string `json:"file"`
		Reason string `json:"reason"`
	} `json:"skipped"`
	Unreadable []struct {
		File   string `json:"file"`
		Reason string `json:"reason"`
	} `json:"unreadable"`
	RootDefaultsRefused []rootDefaultRefused `json:"root_defaults_refused"`
	Tenants             map[string]struct {
		Values     map[string]any      `json:"values"`
		Severities map[string]string   `json:"severities"`
		Unserved   map[string]any      `json:"unserved"`
		Dropped    map[string][]string `json:"dropped"`
		Schedules  map[string]struct {
			Segments []struct {
				From     string `json:"from"`
				To       string `json:"to"`
				Value    any    `json:"value"`
				Severity string `json:"severity"`
				Error    string `json:"error"`
				Reason   string `json:"reason"`
			} `json:"segments"`
			Expires string `json:"expires"`
			Expired *bool  `json:"expired"`
		} `json:"schedules"`
		StateFilters map[string]struct {
			Severity string `json:"severity"`
		} `json:"state_filters"`
		TimeBoxes map[string][]struct {
			Target  string `json:"target"`
			Expires string `json:"expires"`
			Expired bool   `json:"expired"`
		} `json:"time_boxes"`
		Routing map[string]any `json:"routing"`
		Keys    map[string]struct {
			Exporter        bool                `json:"exporter"`
			Reason          string              `json:"reason"`
			Registered      *bool               `json:"registered"`
			Declared        map[string][]string `json:"declared"`
			Hint            string              `json:"hint"`
			Disable         string              `json:"disable"`
			SwitchedOffWith string              `json:"switched_off_with"`
			Refused         string              `json:"refused"`
		} `json:"keys"`
	} `json:"tenants"`
}

// served runs the subcommand over files (paths relative to conf.d) at `at`.
func served(t *testing.T, files map[string]string, at string) (int, servedOut, string, string) {
	t.Helper()
	return servedWith(t, files, at)
}

// servedWith is served with extra arguments (e.g. --schedules).
func servedWith(t *testing.T, files map[string]string, at string, extra ...string) (int, servedOut, string, string) {
	t.Helper()
	dir := filepath.Join(t.TempDir(), "conf.d")
	tree := make(map[string]string, len(files))
	for k, v := range files {
		tree["conf.d/"+k] = v
	}
	testutil.WriteTree(t, filepath.Dir(dir), tree)
	args := []string{servedValuesCmd, "--config-dir", dir}
	if at != "" {
		args = append(args, "--at", at)
	}
	args = append(args, extra...)
	code, stdout, stderr := runOnce(t, args...)
	var doc servedOut
	if stdout != "" {
		if err := json.Unmarshal([]byte(stdout), &doc); err != nil {
			t.Fatalf("stdout is not JSON: %v\n%s", err, stdout)
		}
	}
	return code, doc, dir, stderr
}

func mustOK(t *testing.T, code int, stderr string) {
	t.Helper()
	if code != exitOK {
		t.Fatalf("exit = %d, want %d; stderr=%q", code, exitOK, stderr)
	}
}

func wantValue(t *testing.T, doc servedOut, tenant, key string, want float64) {
	t.Helper()
	tv, ok := doc.Tenants[tenant]
	if !ok {
		t.Fatalf("tenant %q missing; tenants=%v", tenant, keysOf(doc.Tenants))
	}
	got, ok := tv.Values[key]
	if !ok {
		t.Fatalf("tenant %q: values[%q] missing; values=%v unserved=%v", tenant, key, tv.Values, tv.Unserved)
	}
	if got != want {
		t.Errorf("tenant %q: values[%q] = %v, want %v", tenant, key, got, want)
	}
}

func keysOf[V any](m map[string]V) []string {
	out := make([]string, 0, len(m))
	for k := range m {
		out = append(out, k)
	}
	sort.Strings(out)
	return out
}

const defaultsOnly = fixtureDims + "defaults:\n  mysql_connections: 80\n"

// --- where the value is written -------------------------------------------

func TestServedValues_ValueOnlyInDefaults(t *testing.T) {
	t.Parallel()
	code, doc, _, stderr := served(t, map[string]string{
		"_defaults.yaml": defaultsOnly,
		"tenant-a.yaml":  "tenants:\n  tenant-a:\n    _silent_mode: disable\n",
	}, "")
	mustOK(t, code, stderr)
	wantValue(t, doc, "tenant-a", "mysql_connections", 80)
}

func TestServedValues_ValueOnlyInPlatformTenants(t *testing.T) {
	t.Parallel()
	code, doc, _, stderr := served(t, map[string]string{
		"_defaults.yaml": defaultsOnly + "tenants:\n  tenant-a:\n    mysql_connections: 55\n",
		"tenant-a.yaml":  "tenants:\n  tenant-a:\n    _silent_mode: disable\n",
		"tenant-b.yaml":  "tenants:\n  tenant-b:\n    _silent_mode: disable\n",
	}, "")
	mustOK(t, code, stderr)
	wantValue(t, doc, "tenant-a", "mysql_connections", 55)
	wantValue(t, doc, "tenant-b", "mysql_connections", 80) // control
}

func TestServedValues_ValueInTenantFile(t *testing.T) {
	t.Parallel()
	code, doc, _, stderr := served(t, map[string]string{
		"_defaults.yaml":    defaultsOnly,
		"sub/tenant-a.yaml": "tenants:\n  tenant-a:\n    mysql_connections: 70\n",
	}, "")
	mustOK(t, code, stderr)
	wantValue(t, doc, "tenant-a", "mysql_connections", 70)
}

func TestServedValues_ProfileFillsIn(t *testing.T) {
	t.Parallel()
	code, doc, _, stderr := served(t, map[string]string{
		"_defaults.yaml": defaultsOnly + "  redis_memory: 70\n",
		"_profiles.yaml": "profiles:\n  gold:\n    redis_memory: 99\n    mysql_connections: 11\n",
		"tenant-a.yaml":  "tenants:\n  tenant-a:\n    _profile: gold\n    mysql_connections: 60\n",
	}, "")
	mustOK(t, code, stderr)
	wantValue(t, doc, "tenant-a", "redis_memory", 99)      // from the profile
	wantValue(t, doc, "tenant-a", "mysql_connections", 60) // the tenant's own beats the profile
}

func TestServedValues_DisabledGoesToUnserved(t *testing.T) {
	t.Parallel()
	code, doc, _, stderr := served(t, map[string]string{
		"_defaults.yaml": defaultsOnly + "  redis_memory: 70\n" +
			"tenants:\n  tenant-b:\n    redis_memory: disable\n",
		"tenant-a.yaml": "tenants:\n  tenant-a:\n    mysql_connections: disable\n",
		"tenant-b.yaml": "tenants:\n  tenant-b:\n    _silent_mode: disable\n",
	}, "")
	mustOK(t, code, stderr)
	for tenant, key := range map[string]string{"tenant-a": "mysql_connections", "tenant-b": "redis_memory"} {
		tv := doc.Tenants[tenant]
		if _, ok := tv.Values[key]; ok {
			t.Errorf("%s: disabled %q is in values: %v", tenant, key, tv.Values[key])
		}
		if got := tv.Unserved[key]; got != "disable" {
			t.Errorf("%s: unserved[%q] = %v, want \"disable\"", tenant, key, got)
		}
	}
	wantValue(t, doc, "tenant-a", "redis_memory", 70) // control
}

func TestServedValues_ScheduleFollowsAt(t *testing.T) {
	t.Parallel()
	files := map[string]string{
		"_defaults.yaml": defaultsOnly,
		"tenant-a.yaml": "tenants:\n  tenant-a:\n    mysql_connections:\n      default: \"70\"\n" +
			"      overrides:\n        - window: \"01:00-09:00\"\n          value: \"1000\"\n",
	}
	code, doc, _, stderr := served(t, files, "2026-07-01T03:00:00Z")
	mustOK(t, code, stderr)
	wantValue(t, doc, "tenant-a", "mysql_connections", 1000)
	if doc.At != "2026-07-01T03:00:00Z" {
		t.Errorf("at = %q", doc.At)
	}
	code, doc, _, stderr = served(t, files, "2026-07-01T12:00:00Z")
	mustOK(t, code, stderr)
	wantValue(t, doc, "tenant-a", "mysql_connections", 70)
}

func TestServedValues_ExpiredOverrideServesDefault(t *testing.T) {
	t.Parallel()
	files := map[string]string{
		"_defaults.yaml": defaultsOnly,
		"tenant-a.yaml": "tenants:\n  tenant-a:\n    mysql_connections:\n      default: \"95\"\n" +
			"      expires: \"2026-06-01T00:00:00Z\"\n      reason: incident\n",
	}
	code, doc, _, stderr := served(t, files, "2026-07-01T00:00:00Z")
	mustOK(t, code, stderr)
	wantValue(t, doc, "tenant-a", "mysql_connections", 80)
	code, doc, _, stderr = served(t, files, "2026-05-01T00:00:00Z")
	mustOK(t, code, stderr)
	wantValue(t, doc, "tenant-a", "mysql_connections", 95)
}

func TestServedValues_MetadataInherited(t *testing.T) {
	t.Parallel()
	code, doc, dir, stderr := served(t, map[string]string{
		"_defaults.yaml": defaultsOnly,
		"_profiles.yaml": "profiles:\n  gold:\n    _metadata:\n      owner: team-gold\n      tier: t1\n",
		"tenant-a.yaml":  "tenants:\n  tenant-a:\n    _profile: gold\n",
		"tenant-b.yaml":  "tenants:\n  tenant-b:\n    _metadata:\n      owner: team-b\n",
	}, "")
	mustOK(t, code, stderr)
	meta := doc.Tenants["tenant-a"].Values["_metadata"].(map[string]any)
	if meta["owner"] != "team-gold" || meta["tier"] != "t1" {
		t.Errorf("tenant-a _metadata = %v, want owner team-gold tier t1 (from the profile)", meta)
	}
	if got := doc.Tenants["tenant-b"].Values["_metadata"].(map[string]any)["owner"]; got != "team-b" {
		t.Errorf("tenant-b owner = %v, want team-b", got)
	}
	// And it is what the exporter's resolver reads.
	cfg, _, err := config.LoadDirAt(dir, nil, fixedNow)
	if err != nil {
		t.Fatal(err)
	}
	for _, m := range cfg.ResolveMetadata() {
		if got := doc.Tenants[m.Tenant].Values["_metadata"].(map[string]any)["owner"]; got != m.Owner {
			t.Errorf("%s: owner %v, ResolveMetadata says %q", m.Tenant, got, m.Owner)
		}
	}
}

// --- failures -------------------------------------------------------------

func TestServedValues_ParseFailedFile_ExitsThreeAndNamesIt(t *testing.T) {
	t.Parallel()
	for name, tc := range map[string]struct{ file, body string }{
		"tenant file": {"tenant-b.yaml", "tenants:\n  tenant-b: [1]\n"},
		// `dP8=` is "t\xff": the exporter skips the whole file (#2266).
		"tenant file, non-UTF-8 tenant id": {"tenant-b.yaml", "tenants:\n  ? !!binary dP8=\n  : {mysql_connections: 5}\n  tenant-b:\n    mysql_connections: 7\n"},
		// An explicit tag the text does not satisfy: the typed decode never
		// resolved it, the generic one refuses it (#3063).
		"tenant file, mismatched explicit tag": {"tenant-b.yaml", "tenants:\n  tenant-b:\n    mysql_connections: !!int abc\n"},
		"root defaults (typed decode)":         {"_defaults.yaml", "defaults:\n  mysql_connections: [1]\n"},
		"root profiles (typed decode)":         {"_profiles.yaml", "profiles: [1, 2]\n"},
		"nested defaults (syntax)":             {"sub/_defaults.yaml", "defaults: [oops\n"},
	} {
		t.Run(name, func(t *testing.T) {
			files := map[string]string{
				"_defaults.yaml": defaultsOnly,
				"tenant-a.yaml":  "tenants:\n  tenant-a:\n    mysql_connections: 70\n",
			}
			files[tc.file] = tc.body
			code, doc, _, stderr := served(t, files, "")
			if code != exitParseFailed {
				t.Fatalf("exit = %d, want %d; stderr=%q", code, exitParseFailed, stderr)
			}
			if !reflect.DeepEqual(doc.ParseFailed, []string{tc.file}) {
				t.Errorf("parse_failed = %v, want [%s]", doc.ParseFailed, tc.file)
			}
			if _, ok := doc.Tenants["tenant-a"]; !ok {
				t.Errorf("the JSON must still carry the tenants that loaded")
			}
		})
	}
}

func TestServedValues_CleanTree_ParseFailedIsEmptyList(t *testing.T) {
	t.Parallel()
	tmp := t.TempDir()
	testutil.WriteTree(t, tmp, map[string]string{
		"conf.d/_defaults.yaml": defaultsOnly,
		"conf.d/tenant-a.yaml":  "tenants:\n  tenant-a:\n    mysql_connections: 70\n",
	})
	code, stdout, stderr := runOnce(t, servedValuesCmd, "--config-dir", filepath.Join(tmp, "conf.d"))
	mustOK(t, code, stderr)
	// A reader tells "nothing failed" from "not reported" by the key being
	// there: [] and never null or absent.
	if !strings.Contains(stdout, `"parse_failed": []`) {
		t.Errorf("parse_failed must be an empty list on a clean tree:\n%s", stdout)
	}
}

// #2115 R3: a file that is not a `_` file but declares no tenant is one the
// exporter serves nothing from, silently. `skipped` names it with the load's
// reason so a reader can warn without judging the file's format itself.
func TestServedValues_NoTenantFiles_AreNamedInSkipped(t *testing.T) {
	t.Parallel()
	code, doc, _, stderr := served(t, map[string]string{
		"_defaults.yaml":      defaultsOnly,
		"_platform.yaml":      "tenants:\n  tenant-a:\n    mysql_connections: 60\n",
		"tenant-a.yaml":       "tenants:\n  tenant-a:\n    mysql_connections: 70\n",
		"flat-t.yaml":         "mysql_connections: 5\n",
		"empty.yaml":          "# comments only\n", // WriteTree reads "" as a directory
		"empty-wrapper.yaml":  "tenants: {}\n",
		"team/flat-u.yml":     "mysql_connections: 6\n",
		"team/_defaults.yaml": defaultsOnly,
	}, "")
	mustOK(t, code, stderr)
	var got []string
	for _, s := range doc.Skipped {
		got = append(got, s.File)
		if s.Reason != config.NoTenantReason {
			t.Errorf("%s: reason = %q, want %q", s.File, s.Reason, config.NoTenantReason)
		}
	}
	want := []string{"empty-wrapper.yaml", "empty.yaml", "flat-t.yaml", "team/flat-u.yml"}
	if !reflect.DeepEqual(got, want) {
		t.Errorf("skipped = %v, want %v", got, want)
	}
	// Nothing listed is served: the only tenant is the wrapped one.
	if ids := keysOf(doc.Tenants); !reflect.DeepEqual(ids, []string{"tenant-a"}) {
		t.Errorf("tenants = %v, want [tenant-a]", ids)
	}
}

// A file the load cannot decode is parse_failed, not skipped: the two lists
// never share a file.
func TestServedValues_ParseFailedFileIsNotSkipped(t *testing.T) {
	t.Parallel()
	code, doc, _, stderr := served(t, map[string]string{
		"_defaults.yaml": defaultsOnly,
		"tenant-a.yaml":  "tenants:\n  tenant-a:\n    mysql_connections: 70\n",
		"broken.yaml":    "tenants: [oops\n",
	}, "")
	if code != exitParseFailed {
		t.Fatalf("exit = %d, want %d; stderr=%q", code, exitParseFailed, stderr)
	}
	if !reflect.DeepEqual(doc.ParseFailed, []string{"broken.yaml"}) {
		t.Errorf("parse_failed = %v, want [broken.yaml]", doc.ParseFailed)
	}
	if len(doc.Skipped) != 0 {
		t.Errorf("skipped = %v, want none", doc.Skipped)
	}
}

func TestServedValues_CleanTree_SkippedIsEmptyList(t *testing.T) {
	t.Parallel()
	tmp := t.TempDir()
	testutil.WriteTree(t, tmp, map[string]string{
		"conf.d/_defaults.yaml": defaultsOnly,
		"conf.d/tenant-a.yaml":  "tenants:\n  tenant-a:\n    mysql_connections: 70\n",
	})
	code, stdout, stderr := runOnce(t, servedValuesCmd, "--config-dir", filepath.Join(tmp, "conf.d"))
	mustOK(t, code, stderr)
	if !strings.Contains(stdout, `"skipped": []`) {
		t.Errorf("skipped must be an empty list on a clean tree:\n%s", stdout)
	}
	if !strings.Contains(stdout, `"unreadable": []`) {
		t.Errorf("unreadable must be an empty list on a clean tree:\n%s", stdout)
	}
}

// #2115: a config file the exporter's load cannot stat or read is dropped
// with a WARN, and the tenants in it vanish from /metrics. served-values
// names it in `unreadable` (closed-set reason, not the OS error) and exits
// 3 like parse_failed, so a caller that ignores the field still fails.
func unreadableTree(t *testing.T) string {
	t.Helper()
	tmp := t.TempDir()
	testutil.WriteTree(t, tmp, map[string]string{
		"conf.d/_defaults.yaml": defaultsOnly,
		"conf.d/tenant-a.yaml":  "tenants:\n  tenant-a:\n    mysql_connections: 70\n",
	})
	return filepath.Join(tmp, "conf.d")
}

func servedDir(t *testing.T, dir string) (int, servedOut, string, string) {
	t.Helper()
	code, stdout, stderr := runOnce(t, servedValuesCmd, "--config-dir", dir)
	var doc servedOut
	if err := json.Unmarshal([]byte(stdout), &doc); err != nil {
		t.Fatalf("stdout is not JSON (%v): %q; stderr=%q", err, stdout, stderr)
	}
	return code, doc, stdout, stderr
}

func TestServedValues_DanglingSymlink_IsUnreadableExitThree(t *testing.T) {
	t.Parallel()
	dir := unreadableTree(t)
	if err := os.Symlink("missing.yaml", filepath.Join(dir, "tenant-b.yaml")); err != nil {
		t.Skipf("os.Symlink unavailable here (%v); CI measures this on ubuntu-latest", err)
	}
	code, doc, _, stderr := servedDir(t, dir)
	if code != exitParseFailed {
		t.Fatalf("exit = %d, want %d; stderr=%q", code, exitParseFailed, stderr)
	}
	if len(doc.Unreadable) != 1 || doc.Unreadable[0].File != "tenant-b.yaml" ||
		doc.Unreadable[0].Reason != config.UnreadableStatError {
		t.Errorf("unreadable = %+v, want [{tenant-b.yaml %s}]", doc.Unreadable, config.UnreadableStatError)
	}
	if len(doc.ParseFailed) != 0 || len(doc.Skipped) != 0 {
		t.Errorf("parse_failed = %v, skipped = %v, want none", doc.ParseFailed, doc.Skipped)
	}
	if ids := keysOf(doc.Tenants); !reflect.DeepEqual(ids, []string{"tenant-a"}) {
		t.Errorf("tenants = %v, want [tenant-a]", ids)
	}
	if !strings.Contains(stderr, "1 path(s) cannot be read: tenant-b.yaml (stat_error)") {
		t.Errorf("stderr does not name the file: %q", stderr)
	}
}

// chmod cannot stop root; the dangling-symlink test above always runs.
func TestServedValues_PermissionDenied_IsUnreadableExitThree(t *testing.T) {
	t.Parallel()
	if os.Geteuid() == 0 {
		t.Skip("running as root: chmod 000 does not stop a read")
	}
	dir := unreadableTree(t)
	p := filepath.Join(dir, "_defaults.yaml")
	if err := os.Chmod(p, 0); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = os.Chmod(p, 0o644) })
	code, doc, _, stderr := servedDir(t, dir)
	if code != exitParseFailed {
		t.Fatalf("exit = %d, want %d; stderr=%q", code, exitParseFailed, stderr)
	}
	if len(doc.Unreadable) != 1 || doc.Unreadable[0].File != "_defaults.yaml" ||
		doc.Unreadable[0].Reason != config.UnreadableReadError {
		t.Errorf("unreadable = %+v, want [{_defaults.yaml %s}]", doc.Unreadable, config.UnreadableReadError)
	}
}

// A sub-directory the process may not list: the tenants under it vanish from
// /metrics, so it is unreadable (walk_error, the directory's path) and exit 3.
// chmod cannot stop root (pkg/config has a Linux shape that runs as root).
func TestServedValues_UnlistableSubdir_IsUnreadableExitThree(t *testing.T) {
	t.Parallel()
	if os.Geteuid() == 0 {
		t.Skip("running as root: chmod 000 does not stop listing a directory")
	}
	dir := unreadableTree(t)
	sub := filepath.Join(dir, "team")
	testutil.WriteTree(t, dir, map[string]string{
		"team/tenant-c.yaml": "tenants:\n  tenant-c:\n    mysql_connections: 60\n",
	})
	if err := os.Chmod(sub, 0); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = os.Chmod(sub, 0o755) })
	code, doc, _, stderr := servedDir(t, dir)
	if code != exitParseFailed {
		t.Fatalf("exit = %d, want %d; stderr=%q", code, exitParseFailed, stderr)
	}
	if len(doc.Unreadable) != 1 || doc.Unreadable[0].File != "team" ||
		doc.Unreadable[0].Reason != config.UnreadableWalkError {
		t.Errorf("unreadable = %+v, want [{team %s}]", doc.Unreadable, config.UnreadableWalkError)
	}
	if ids := keysOf(doc.Tenants); !reflect.DeepEqual(ids, []string{"tenant-a"}) {
		t.Errorf("tenants = %v, want [tenant-a]", ids)
	}
}

// A sub-directory that lists but cannot be searched (0644): its file cannot
// be statted, so it is unreadable (stat_error) and exit 3. Root ignores the
// missing x bit.
func TestServedValues_UnsearchableSubdir_FileIsStatErrorExitThree(t *testing.T) {
	t.Parallel()
	if os.Geteuid() == 0 {
		t.Skip("running as root: a directory without x is still searched")
	}
	dir := unreadableTree(t)
	sub := filepath.Join(dir, "team")
	testutil.WriteTree(t, dir, map[string]string{
		"team/t.yaml": "tenants:\n  tenant-c:\n    mysql_connections: 60\n",
	})
	if err := os.Chmod(sub, 0o644); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = os.Chmod(sub, 0o755) })
	code, doc, _, stderr := servedDir(t, dir)
	if code != exitParseFailed {
		t.Fatalf("exit = %d, want %d; stderr=%q", code, exitParseFailed, stderr)
	}
	if len(doc.Unreadable) != 1 || doc.Unreadable[0].File != "team/t.yaml" ||
		doc.Unreadable[0].Reason != config.UnreadableStatError {
		t.Errorf("unreadable = %+v, want [{team/t.yaml %s}]", doc.Unreadable, config.UnreadableStatError)
	}
}

// A config-named symlink to a directory is never followed by the exporter
// (a ConfigMap volume can carry one): not unreadable, exit 0 as before.
func TestServedValues_DirectorySymlink_IsNotUnreadable(t *testing.T) {
	t.Parallel()
	dir := unreadableTree(t)
	if err := os.Mkdir(filepath.Join(dir, "realdir"), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink("realdir", filepath.Join(dir, "x.yaml")); err != nil {
		t.Skipf("os.Symlink unavailable here (%v); CI measures this on ubuntu-latest", err)
	}
	code, doc, stdout, stderr := servedDir(t, dir)
	mustOK(t, code, stderr)
	if !strings.Contains(stdout, `"unreadable": []`) {
		t.Errorf("unreadable must be an empty list:\n%s", stdout)
	}
	if ids := keysOf(doc.Tenants); !reflect.DeepEqual(ids, []string{"tenant-a"}) {
		t.Errorf("tenants = %v, want [tenant-a]", ids)
	}
}

func TestServedValues_DuplicateTenant_ExitsTwo(t *testing.T) {
	t.Parallel()
	code, _, _, stderr := served(t, map[string]string{
		"_defaults.yaml": defaultsOnly,
		"a.yaml":         "tenants:\n  tenant-a:\n    mysql_connections: 70\n",
		"b.yaml":         "tenants:\n  tenant-a:\n    mysql_connections: 71\n",
	}, "")
	if code != exitCallerErr {
		t.Fatalf("exit = %d, want %d; stderr=%q", code, exitCallerErr, stderr)
	}
	if !strings.Contains(stderr, "duplicate tenant") {
		t.Errorf("stderr should say why: %q", stderr)
	}
}

func TestServedValues_CallerErrors(t *testing.T) {
	t.Parallel()
	for name, args := range map[string][]string{
		"no config-dir": {servedValuesCmd},
		"bad at":        {servedValuesCmd, "--config-dir", t.TempDir(), "--at", "yesterday"},
		"stray arg":     {servedValuesCmd, "--config-dir", t.TempDir(), "extra"},
		"empty tree":    {servedValuesCmd, "--config-dir", t.TempDir()},
	} {
		if code, _, stderr := runOnce(t, args...); code != exitCallerErr {
			t.Errorf("%s: exit = %d, want %d; stderr=%q", name, code, exitCallerErr, stderr)
		}
	}
}

// --- the guard: values are ResolveAt's rows, nothing else --------------------

// consistencyTree exercises every row source ResolveAt has: defaults, the
// platform `tenants:` block, profiles, subtree defaults, schedules in and
// out of their window, expiry, `_critical`, `:severity`, dimensional keys,
// declared keys, a #1231 alias, custom alerts, and a disable.
var consistencyTree = map[string]string{
	"_defaults.yaml": `dimensions:
  redis_queue_length: [queue]
defaults:
  mysql_connections: 80
  mysql_threads_running: 30
  redis_memory: 70
  container_cpu: 75
  container_memory: 85
optional_overrides:
  - kafka_lag
  - redis_queue_length
state_filters:
  maintenance:
    reasons: []
    default_state: disable
    severity: info
  crashloop:
    reasons: ["CrashLoopBackOff"]
tenants:
  tenant-b:
    redis_memory: 55
`,
	"_profiles.yaml": `profiles:
  gold:
    redis_memory: 99
    container_cpu: disable
    _metadata:
      owner: team-gold
`,
	"tenant-a.yaml": `tenants:
  tenant-a:
    mysql_connections: "70:critical"
    mysql_cpu: 44
    redis_memory: disable
    kafka_lag: 1000
    _silent_mode: {target: warning, expires: "2026-06-01T00:00:00Z"}
    _severity_dedup: disable
    _state_crashloop: disable
    redis_queue_length{queue="tasks"}: "5"
    container_memory:
      default: "disable"
      overrides:
        - window: "01:00-09:00"
          value: "88"
    container_cpu:
      default: "95"
      expires: "2026-06-01T00:00:00Z"
    _custom_alerts:
      - {recipe: threshold, name: q_high, metric: qd, op: ">", window: 5m, threshold: "100:warning"}
    _routing:
      receiver:
        type: webhook
        url: https://example.invalid/hook
`,
	"tenant-b.yaml": `tenants:
  tenant-b:
    _profile: gold
    _state_maintenance: {target: enable, expires: "2027-01-01T00:00:00Z"}
    mysql_connections_critical: 95
`,
	"sub/_defaults.yaml": "dimensions:\n  redis_queue_length: [queue]\ndefaults:\n  mysql_connections: 60\n",
	"sub/tenant-c.yaml":  "tenants:\n  tenant-c:\n    container_memory: 50\n",
}

// TestServedValues_MatchesResolveAt is the guard against the subcommand
// growing semantics of its own: over one tree, at two instants, every
// threshold entry in `values` is a row ResolveAt produced (with its value and
// severity), every row ResolveAt produced is an entry, and every reserved
// entry is what the exporter's resolver for it reads.
func TestServedValues_MatchesResolveAt(t *testing.T) {
	t.Parallel()
	for _, at := range []string{"2026-07-01T03:00:00Z", "2026-07-01T12:00:00Z", "2026-05-01T12:00:00Z"} {
		t.Run(at, func(t *testing.T) {
			code, doc, dir, stderr := served(t, consistencyTree, at)
			mustOK(t, code, stderr)
			now, _ := time.Parse(time.RFC3339, at)
			cfg, _, err := config.LoadDirAt(dir, nil, now) // #4263: built for the instant it is read at
			if err != nil {
				t.Fatal(err)
			}
			if !reflect.DeepEqual(keysOf(doc.Tenants), keysOf(cfg.Tenants)) {
				t.Fatalf("tenants %v, LoadDirAt has %v", keysOf(doc.Tenants), keysOf(cfg.Tenants))
			}

			// Rows, per tenant: (value, severity) for thresholds, and the
			// custom-alert rows on their own.
			rowVS := map[string][]string{}
			rowCustom := map[string][]string{}
			for _, r := range cfg.ResolveAt(now) {
				vs := fmt.Sprintf("%v|%s", r.Value, r.Severity)
				if r.Component == "custom" {
					rowCustom[r.Tenant] = append(rowCustom[r.Tenant],
						fmt.Sprintf("%s|%s|%s|%s|%s", r.Metric, vs, r.CustomLabels["recipe_id"], r.CustomLabels["name"], r.CustomLabels["mode"]))
					continue
				}
				rowVS[r.Tenant] = append(rowVS[r.Tenant], vs)
			}

			for tenant, tv := range doc.Tenants {
				var gotVS []string
				for key, sev := range tv.Severities {
					v, ok := tv.Values[key].(float64)
					if !ok {
						t.Errorf("%s: severities has %q but values[%q] = %v", tenant, key, key, tv.Values[key])
						continue
					}
					vs := fmt.Sprintf("%v|%s", v, sev)
					gotVS = append(gotVS, vs)
					// A #1231 alias target is served twice: the row and its
					// legacy twin.
					if _, twin := config.LegacySpellingFor(key); twin {
						gotVS = append(gotVS, vs)
					}
				}
				sort.Strings(gotVS)
				want := append([]string(nil), rowVS[tenant]...)
				sort.Strings(want)
				if !reflect.DeepEqual(gotVS, want) {
					t.Errorf("%s: threshold values %v\n  ResolveAt rows  %v", tenant, gotVS, want)
				}

				var gotCustom []string
				if list, ok := tv.Values[customAlertsKey].([]any); ok {
					for _, e := range list {
						m := e.(map[string]any)
						l := m["labels"].(map[string]any)
						gotCustom = append(gotCustom, fmt.Sprintf("%s|%v|%s|%s|%s|%s",
							m["metric"], m["value"], m["severity"], l["recipe_id"], l["name"], l["mode"]))
					}
				}
				sort.Strings(gotCustom)
				wantCustom := append([]string(nil), rowCustom[tenant]...)
				sort.Strings(wantCustom)
				if !reflect.DeepEqual(gotCustom, wantCustom) {
					t.Errorf("%s: _custom_alerts %v\n  ResolveAt rows %v", tenant, gotCustom, wantCustom)
				}
			}

			// Reserved keys: the exporter's own resolvers.
			for _, m := range cfg.ResolveMetadata() {
				got := doc.Tenants[m.Tenant].Values["_metadata"].(map[string]any)
				if got["owner"] != m.Owner || got["tier"] != m.Tier || got["runbook_url"] != m.RunbookURL {
					t.Errorf("%s: _metadata %v, ResolveMetadata %+v", m.Tenant, got, m)
				}
			}
			dedup := map[string]string{}
			for _, d := range cfg.ResolveSeverityDedup() {
				dedup[d.Tenant] = d.Mode
			}
			ops := cfg.OperationalStatesAt(now)
			byTenant := ops.ByTenant(cfg)
			on := map[string]bool{}
			wantSF := map[string]map[string]string{}
			for _, sf := range ops.StateFilters {
				on[sf.Tenant+"/"+sf.FilterName] = true
				if wantSF[sf.Tenant] == nil {
					wantSF[sf.Tenant] = map[string]string{}
				}
				wantSF[sf.Tenant][sf.FilterName] = sf.Severity
			}
			wantTB := map[string]map[string]string{}
			addTB := func(tenant, key string, exp time.Time, expired bool) {
				if wantTB[tenant] == nil {
					wantTB[tenant] = map[string]string{}
				}
				wantTB[tenant][key] = fmt.Sprintf("%s|%v", exp.UTC().Format(time.RFC3339Nano), expired)
			}
			for _, sm := range append(append([]config.ResolvedSilentMode(nil), ops.Silences...), ops.ExpiredSilences...) {
				if !sm.Expires.IsZero() {
					addTB(sm.Tenant, "_silent_mode/"+sm.TargetSeverity, sm.Expires, sm.Expired)
				}
			}
			if _, declared := cfg.StateFilters["maintenance"]; declared {
				for _, me := range cfg.ResolveMaintenanceExpiriesAt(now) {
					addTB(me.Tenant, "_state_maintenance/", me.Expires, me.Expired)
				}
			}
			routed := map[string]bool{}
			for _, r := range cfg.ResolveRouting() {
				routed[r.Tenant] = true
			}
			for tenant, tv := range doc.Tenants {
				wantDedup := dedup[tenant]
				if wantDedup == "" {
					wantDedup = "disable"
				}
				if tv.Values["_severity_dedup"] != wantDedup {
					t.Errorf("%s: _severity_dedup %v, resolver %q", tenant, tv.Values["_severity_dedup"], wantDedup)
				}
				var silent []string
				for _, s := range tv.Values["_silent_mode"].([]any) {
					silent = append(silent, s.(string))
				}
				if want := byTenant[tenant].SilentTargets; !reflect.DeepEqual(nonNilStrings(silent), want) {
					t.Errorf("%s: _silent_mode %v, resolver %v", tenant, silent, want)
				}
				for name := range cfg.StateFilters {
					if tv.Values["_state_"+name] != on[tenant+"/"+name] {
						t.Errorf("%s: _state_%s %v, resolver %v", tenant, name, tv.Values["_state_"+name], on[tenant+"/"+name])
					}
				}
				gotSF := map[string]string{}
				for name, sf := range tv.StateFilters {
					gotSF[name] = sf.Severity
				}
				if want := wantSF[tenant]; !reflect.DeepEqual(gotSF, want) && (len(gotSF) > 0 || len(want) > 0) {
					t.Errorf("%s: state_filters %v, resolver %v", tenant, gotSF, want)
				}
				if tv.StateFilters == nil {
					t.Errorf("%s: state_filters is absent or null, want an object", tenant)
				}
				if tv.TimeBoxes == nil {
					t.Errorf("%s: time_boxes is absent or null, want an object", tenant)
				}
				gotTB := map[string]string{}
				for key, boxes := range tv.TimeBoxes {
					for _, b := range boxes {
						gotTB[key+"/"+b.Target] = fmt.Sprintf("%s|%v", b.Expires, b.Expired)
					}
				}
				if want := wantTB[tenant]; !reflect.DeepEqual(gotTB, want) && (len(gotTB) > 0 || len(want) > 0) {
					t.Errorf("%s: time_boxes %v, resolver %v", tenant, gotTB, want)
				}
				if ok := tv.Routing != nil; ok != routed[tenant] {
					t.Errorf("%s: routing present=%v, ResolveRouting has it=%v", tenant, ok, routed[tenant])
				}
				// The collector does not read `_routing`: not a /metrics value.
				if _, ok := tv.Values["_routing"]; ok {
					t.Errorf("%s: values carries _routing; the collector does not read it", tenant)
				}
			}
		})
	}
}

// TestServedValues_ConsistencyTreeIsNotVacuous pins that the tree above does
// reach the shapes the guard is meant to cover, so a later edit to it cannot
// quietly drop one.
func TestServedValues_ConsistencyTreeIsNotVacuous(t *testing.T) {
	t.Parallel()
	code, doc, _, stderr := served(t, consistencyTree, "2026-07-01T03:00:00Z")
	mustOK(t, code, stderr)
	a, b, c := doc.Tenants["tenant-a"], doc.Tenants["tenant-b"], doc.Tenants["tenant-c"]
	checks := []struct {
		what string
		ok   bool
	}{
		{":severity suffix", a.Severities["mysql_connections"] == "critical" && a.Values["mysql_connections"] == 70.0},
		{"alias served under the canonical name", a.Values["mysql_threads_running"] == 44.0},
		{"declared key", a.Values["kafka_lag"] == 1000.0},
		{"dimensional key", a.Values[`redis_queue_length{queue="tasks"}`] == 5.0},
		{"schedule in window", a.Values["container_memory"] == 88.0},
		{"expired override serves the default", a.Values["container_cpu"] == 75.0},
		{"custom alerts", a.Values[customAlertsKey] != nil},
		{"routing", a.Routing != nil},
		{"disabled → unserved", a.Unserved["redis_memory"] == "disable"},
		{"platform tenants: beats profile", b.Values["redis_memory"] == 55.0},
		{"profile disable → unserved", b.Unserved["container_cpu"] == "disable"},
		{"_critical", b.Values["mysql_connections_critical"] == 95.0 && b.Severities["mysql_connections_critical"] == "critical"},
		{"subtree defaults", c.Values["mysql_connections"] == 60.0},
		{"state filter severity as written", b.StateFilters["maintenance"].Severity == "info"},
		{"state filter severity defaulted", b.StateFilters["crashloop"].Severity == "warning"},
		{"state filter switched off has no entry", a.Values["_state_crashloop"] == false && len(a.StateFilters) == 0},
		{"silent mode time-box (expired at 07-01)", len(a.TimeBoxes["_silent_mode"]) == 1 && a.TimeBoxes["_silent_mode"][0].Expired},
		{"maintenance time-box", len(b.TimeBoxes["_state_maintenance"]) == 1 && !b.TimeBoxes["_state_maintenance"][0].Expired},
	}
	for _, ch := range checks {
		if !ch.ok {
			t.Errorf("consistency tree no longer reaches: %s\n a=%v\n b=%v\n c=%v", ch.what, a, b, c)
		}
	}
}

// --- trees /metrics cannot serve, and values JSON has no number for ---------

func TestServedValues_TwoKeysOneSeries_ExitsTwoNamingBothKeys(t *testing.T) {
	t.Parallel()
	for name, tenant := range map[string]string{
		// `X: "n:critical"` and `X_critical` both emit severity="critical" for X.
		"severity suffix vs _critical": "    mysql_connections: \"70:critical\"\n    mysql_connections_critical: 95\n",
		// A regex label `q` is exported as `q_re`.
		"regex label vs exact _re label": "    redis_queue_length{q=~\"a\"}: 2\n    redis_queue_length{q_re=\"a\"}: 3\n",
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			// The cap leaves room for the built-in rows (#3832): at 5 they
			// took it, the colliding rows were cut and nothing collided.
			code, doc, _, stderr := served(t, map[string]string{
				"_defaults.yaml": defaultsOnly + fmt.Sprintf("max_metrics_per_tenant: %d\n", 5+len(config.BuiltinDefaults())) +
					"optional_overrides:\n  - redis_queue_length\n",
				"tenant-a.yaml": "tenants:\n  tenant-a:\n" + tenant,
			}, "")
			if code != exitCallerErr {
				t.Fatalf("exit = %d, want %d; tenants=%v stderr=%q", code, exitCallerErr, doc.Tenants, stderr)
			}
			if !strings.Contains(stderr, "give one series user_threshold{") || !strings.Contains(stderr, "HTTP 500") {
				t.Errorf("stderr should name the collision: %q", stderr)
			}
		})
	}
	code, _, _, stderr := served(t, map[string]string{
		"_defaults.yaml": defaultsOnly,
		"tenant-a.yaml":  "tenants:\n  tenant-a:\n    mysql_connections: \"70:critical\"\n    mysql_connections_critical: 95\n",
	}, "")
	for _, key := range []string{`"mysql_connections"`, `"mysql_connections_critical"`} {
		if code != exitCallerErr || !strings.Contains(stderr, key) {
			t.Errorf("exit %d, stderr must name %s: %q", code, key, stderr)
		}
	}
}

// #3140: a non-finite tenant value (`NaN`, `+Inf`, `-inf:critical`) is a
// value the exporter cannot read — it serves the platform default, at
// severity warning (the `:critical` goes with the refused value, #2377) —
// and a non-finite root default serves no default row while a tenant's own
// value is served (the key is read like an `optional_overrides:` one).
// It used to pin all three served as written.
func TestServedValues_NonFiniteThresholds(t *testing.T) {
	t.Parallel()
	code, doc, _, stderr := served(t, map[string]string{
		"_defaults.yaml": defaultsOnly + "  redis_memory: 70\n  container_cpu: 75\n  pg_connections: .nan\n" +
			"  redis_keys: -.inf\n",
		"tenant-a.yaml": "tenants:\n  tenant-a:\n    mysql_connections: NaN\n    redis_memory: \"+Inf\"\n" +
			"    container_cpu: \"-inf:critical\"\n    pg_connections: \"60\"\n",
	}, "")
	mustOK(t, code, stderr)
	tv := doc.Tenants["tenant-a"]
	for key, want := range map[string]any{"mysql_connections": float64(80), "redis_memory": float64(70),
		"container_cpu": float64(75), "pg_connections": float64(60)} {
		if got := tv.Values[key]; got != want {
			t.Errorf("values[%q] = %#v, want %v", key, got, want)
		}
	}
	if _, served := tv.Values["redis_keys"]; served {
		t.Errorf("values[redis_keys] = %#v, want no row: the root writes it as -.inf", tv.Values["redis_keys"])
	}
	for _, key := range []string{"mysql_connections", "redis_memory", "container_cpu", "pg_connections"} {
		if tv.Severities[key] != "warning" {
			t.Errorf("severities[%q] = %q, want warning: %v", key, tv.Severities[key], tv.Severities)
		}
	}
}

// #3140, #3250: a threshold key whose root `defaults:` value the resolver
// refuses gives a tenant that does not write it no row, and keys[] says why —
// root_default_refused, with refused the tenant values' own reason — rather
// than leaving the key out (a reader then took the lost row for a removal or
// a switch-off). `NaN` is non_finite; YAML's `.nan` / `.inf` are text
// ParseFloat does not read, unparsed, as in a tenant's file. A dimensional one
// is not shown in unserved: its value is no number, and served-values failed
// to encode the document (exit 2). A tenant writing the key is read as any key
// it writes.
func TestServedValues_RootNonFiniteDefaultIsNamed(t *testing.T) {
	t.Parallel()
	code, doc, _, stderr := servedWith(t, map[string]string{
		"_defaults.yaml": defaultsOnly + "  redis_memory: NaN\n  mysql_connections_critical: .inf\n" +
			"  mysql_threads_running: .nan\n" +
			"  \"mysql_connections{db=\\\"a\\\"}\": -.inf\n",
		"tenant-a.yaml": "tenants:\n  tenant-a:\n    _silent_mode: \"false\"\n",
		"tenant-b.yaml": "tenants:\n  tenant-b:\n    redis_memory: \"60\"\n    mysql_connections_critical: \"NaN\"\n" +
			"    mysql_cpu: \"NaN\"\n", // the retired spelling of mysql_threads_running
	}, "", "--schedules")
	mustOK(t, code, stderr)
	a, b := doc.Tenants["tenant-a"], doc.Tenants["tenant-b"]
	for k, refused := range map[string]string{"redis_memory": "non_finite", "mysql_connections_critical": "unparsed",
		`mysql_connections{db="a"}`: "unparsed"} {
		if got, ok := a.Keys[k]; !ok || got.Exporter || got.Reason != keyReasonRootDefaultRefused || got.Refused != refused {
			t.Errorf("tenant-a keys[%q] = %+v (present=%v), want root_default_refused, refused %s", k, got, ok, refused)
		}
		if _, ok := a.Unserved[k]; ok {
			t.Errorf("tenant-a unserved[%q] = %#v, want none", k, a.Unserved[k])
		}
		if _, ok := a.Values[k]; ok {
			t.Errorf("tenant-a values[%q] = %#v, want no row", k, a.Values[k])
		}
	}
	if got := b.Keys["redis_memory"]; got.Exporter != true || got.Reason != "" || got.Refused != "" {
		t.Errorf("tenant-b keys[redis_memory] = %+v, want read: the tenant writes it", got)
	}
	// The tenant's own refused value: the resolver met it (value_non_finite).
	if got := b.Keys["mysql_connections_critical"]; got.Reason != keyReasonValueNonFinite || got.Refused != "non_finite" {
		t.Errorf("tenant-b keys[mysql_connections_critical] = %+v, want value_non_finite", got)
	}
	// Written under its retired spelling, the key is the tenant's: its entry
	// is that spelling's, not a root_default_refused one.
	if got, ok := b.Keys["mysql_threads_running"]; ok {
		t.Errorf("tenant-b keys[mysql_threads_running] = %+v: the tenant writes it as mysql_cpu", got)
	}
	if got, ok := a.Keys["mysql_connections"]; ok {
		t.Errorf("tenant-a keys[mysql_connections] = %+v: a finite root default it inherits is no key of its own", got)
	}
}

// The root still writes a retired alias (mysql_cpu) as a refused value: the entry
// is under the canonical key, the one values and every reader use (#3140).
func TestServedValues_RootNonFiniteAliasIsNamedCanonically(t *testing.T) {
	t.Parallel()
	code, doc, _, stderr := served(t, map[string]string{
		"_defaults.yaml": defaultsOnly + "  mysql_cpu: NaN\n",
		"tenant-a.yaml":  "tenants:\n  tenant-a:\n    _silent_mode: \"false\"\n",
	}, "")
	mustOK(t, code, stderr)
	tv := doc.Tenants["tenant-a"]
	if got, ok := tv.Keys["mysql_threads_running"]; !ok || got.Reason != keyReasonRootDefaultRefused || got.Refused != "non_finite" {
		t.Errorf("keys[mysql_threads_running] = %+v (present=%v), want root_default_refused under the canonical key", got, ok)
	}
	if got, ok := tv.Keys["mysql_cpu"]; ok {
		t.Errorf("keys[mysql_cpu] = %+v: the retired spelling is no key a reader joins on", got)
	}
}

// #3250: a root `defaults:` value the resolver refuses is named once for the
// tree (root_defaults_refused, with the text written), and one under an
// unregistered `_` key — no threshold, so no keys[] entry — is that tenant's
// unserved value as written. The `.nan` there failed the JSON encode (exit 2);
// `"70"` and `1.6e1` are read as the tenant path reads them; `abc` refuses
// that key alone, not the file.
func TestServedValues_RootRefusedDefaultsAreNamed(t *testing.T) {
	t.Parallel()
	code, doc, _, stderr := served(t, map[string]string{
		"_defaults.yaml": fixtureDims + "defaults:\n  mysql_connections: \"70\"\n  redis_memory: 1.6e1\n  pg_connections: abc\n" +
			"  container_cpu: 0x1F\n  _zz_unknown: .nan\n",
		"tenant-a.yaml": "tenants:\n  tenant-a:\n    _silent_mode: \"false\"\n",
	}, "")
	mustOK(t, code, stderr)
	want := []rootDefaultRefused{{Key: "container_cpu", Text: "0x1F", Refused: "unparsed"},
		{Key: "pg_connections", Text: "abc", Refused: "unparsed"}}
	if !reflect.DeepEqual(doc.RootDefaultsRefused, want) {
		t.Errorf("root_defaults_refused = %+v, want %+v", doc.RootDefaultsRefused, want)
	}
	tv := doc.Tenants["tenant-a"]
	if tv.Values["mysql_connections"] != float64(70) || tv.Values["redis_memory"] != float64(16) {
		t.Errorf("values = %v, want mysql_connections 70 and redis_memory 16", tv.Values)
	}
	if got := tv.Unserved["_zz_unknown"]; got != ".nan" {
		t.Errorf("unserved[_zz_unknown] = %#v, want the text written, \".nan\"", got)
	}
}

// --- unserved -----------------------------------------------------------------

func TestServedValues_AliasSpellingServedIsNotUnserved(t *testing.T) {
	t.Parallel()
	code, doc, _, stderr := served(t, map[string]string{
		"_defaults.yaml": defaultsOnly + "  mysql_threads_running: 30\n",
		"tenant-a.yaml":  "tenants:\n  tenant-a:\n    mysql_cpu: 44\n",
	}, "")
	mustOK(t, code, stderr)
	tv := doc.Tenants["tenant-a"]
	wantValue(t, doc, "tenant-a", "mysql_threads_running", 44)
	if len(tv.Unserved) != 0 {
		t.Errorf("the tenant's old spelling is served under the canonical key, yet unserved = %v", tv.Unserved)
	}
}

// Both spellings in one tenant: /metrics serves the canonical key's value, so
// the old spelling's own value is unserved — even though the canonical key it
// maps to is in values. Alone, the old spelling is what is served (above).
func TestServedValues_AliasShadowedByCanonicalIsUnserved(t *testing.T) {
	t.Parallel()
	code, doc, _, stderr := served(t, map[string]string{
		"_defaults.yaml": defaultsOnly + "  mysql_threads_running: 30\n",
		"tenant-a.yaml":  "tenants:\n  tenant-a:\n    mysql_cpu: \"44\"\n    mysql_threads_running: \"50\"\n",
	}, "")
	mustOK(t, code, stderr)
	tv := doc.Tenants["tenant-a"]
	wantValue(t, doc, "tenant-a", "mysql_threads_running", 50)
	if got, ok := tv.Unserved["mysql_cpu"]; !ok || got != "44" {
		t.Errorf(`unserved["mysql_cpu"] = %#v (present=%v), want "44"; unserved = %v`, got, ok, tv.Unserved)
	}
	if _, ok := tv.Unserved["mysql_threads_running"]; ok {
		t.Errorf("the canonical key is served, yet unserved = %v", tv.Unserved)
	}

	// Control: the old spelling alone is served under the canonical key.
	code, doc, _, stderr = served(t, map[string]string{
		"_defaults.yaml": defaultsOnly + "  mysql_threads_running: 30\n",
		"tenant-a.yaml":  "tenants:\n  tenant-a:\n    mysql_cpu: 44\n",
	}, "")
	mustOK(t, code, stderr)
	wantValue(t, doc, "tenant-a", "mysql_threads_running", 44)
	if _, ok := doc.Tenants["tenant-a"].Unserved["mysql_cpu"]; ok {
		t.Errorf("mysql_cpu alone is served, yet unserved = %v", doc.Tenants["tenant-a"].Unserved)
	}
}

func TestServedValues_UnservedScheduleKeepsItsWindows(t *testing.T) {
	t.Parallel()
	code, doc, _, stderr := served(t, map[string]string{
		"_defaults.yaml": defaultsOnly + "  container_memory: 85\n",
		"tenant-a.yaml": "tenants:\n  tenant-a:\n    container_memory:\n      default: \"disable\"\n" +
			"      overrides:\n        - window: \"01:00-09:00\"\n          value: \"88\"\n" +
			"    mysql_connections:\n      default: \"disable\"\n      expires: \"2027-01-01T00:00:00Z\"\n      reason: quiet\n",
	}, "2026-07-01T12:00:00Z")
	mustOK(t, code, stderr)
	u := doc.Tenants["tenant-a"].Unserved
	want := map[string]any{
		"container_memory": map[string]any{
			"default":   "disable",
			"overrides": []any{map[string]any{"window": "01:00-09:00", "value": "88"}},
		},
		"mysql_connections": map[string]any{"default": "disable", "expires": "2027-01-01T00:00:00Z", "reason": "quiet"},
	}
	if !reflect.DeepEqual(u, want) {
		t.Errorf("unserved = %#v\nwant %#v", u, want)
	}
}

// --- rows the exporter's collector drops, and collisions only Gather sees ------

func servedTree(t *testing.T, tenant string) (int, servedOut, string) {
	t.Helper()
	code, doc, _, stderr := served(t, map[string]string{
		"_defaults.yaml": defaultsOnly + "optional_overrides:\n  - redis_queue_length\n  - mysql_threads_running\n",
		"tenant-a.yaml":  "tenants:\n  tenant-a:\n" + tenant,
	}, "")
	return code, doc, stderr
}

// A label client_golang rejects makes the collector drop the row (WARN, not a
// failed scrape): /metrics serves the rest, so the key is dropped, never a
// value.
func TestServedValues_RowsTheCollectorDrops(t *testing.T) {
	t.Parallel()
	for name, tc := range map[string]struct {
		tenant string
		keys   []string
	}{
		"label named like a fixed one": {
			"    mysql_connections{tenant=\"x\"}: 5\n    mysql_connections{severity=\"y\"}: 6\n",
			[]string{`mysql_connections{tenant="x"}`, `mysql_connections{severity="y"}`}},
		// `__` is reserved for Prometheus-internal labels.
		"reserved label name": {
			"    mysql_connections{__x=\"x\"}: 5\n",
			[]string{`mysql_connections{__x="x"}`}},
		"one row with q_re twice": {
			"    redis_queue_length{q_re=\"a\", q=~\"b\"}: 5\n",
			[]string{`redis_queue_length{q_re="a", q=~"b"}`}},
		// Two spellings of one key are one threshold (#2031): one row.
		"two spellings of one dropped key": {
			"    mysql_connections{tenant=\"x\"}: 5\n    mysql_connections{ tenant = \"x\" }: 6\n",
			[]string{`mysql_connections{tenant="x"}`}},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			code, doc, stderr := servedTree(t, tc.tenant)
			mustOK(t, code, stderr)
			tv := doc.Tenants["tenant-a"]
			for _, key := range tc.keys {
				if _, ok := tv.Values[key]; ok {
					t.Errorf("dropped %q is in values: %v", key, tv.Values)
				}
				if _, ok := tv.Unserved[key]; !ok {
					t.Errorf("dropped %q is not in unserved: %v", key, tv.Unserved)
				}
				if len(tv.Dropped[key]) == 0 {
					t.Errorf("dropped %q is not in dropped: %v", key, tv.Dropped)
				}
			}
			wantValue(t, doc, "tenant-a", "mysql_connections", 80) // the base row is still served
		})
	}
}

// Label order is not identity: `{a_re="x", z="y"}` and `{a=~"x", z="y"}` are
// one series to Prometheus, whatever order the labels were written in.
func TestServedValues_SameSeriesInAnotherLabelOrder_ExitsTwo(t *testing.T) {
	t.Parallel()
	code, doc, stderr := servedTree(t, "    redis_queue_length{a_re=\"x\", z=\"y\"}: 1\n    redis_queue_length{a=~\"x\", z=\"y\"}: 2\n")
	if code != exitCallerErr {
		t.Fatalf("exit = %d, want %d; tenants=%v stderr=%q", code, exitCallerErr, doc.Tenants, stderr)
	}
}

// Same label VALUES under different label NAMES are two series.
func TestServedValues_SameValuesOtherLabelNames_Serves(t *testing.T) {
	t.Parallel()
	code, doc, stderr := servedTree(t, "    redis_queue_length{q=\"a\"}: 1\n    redis_queue_length{r=\"a\"}: 2\n")
	mustOK(t, code, stderr)
	wantValue(t, doc, "tenant-a", `redis_queue_length{q="a"}`, 1)
	wantValue(t, doc, "tenant-a", `redis_queue_length{r="a"}`, 2)
}

func TestServedValues_DroppedIsAnEmptyObjectWhenNothingIsDropped(t *testing.T) {
	t.Parallel()
	tmp := t.TempDir()
	testutil.WriteTree(t, tmp, map[string]string{
		"conf.d/_defaults.yaml": defaultsOnly,
		"conf.d/tenant-a.yaml":  "tenants:\n  tenant-a:\n    mysql_connections: 70\n",
	})
	code, stdout, stderr := runOnce(t, servedValuesCmd, "--config-dir", filepath.Join(tmp, "conf.d"))
	mustOK(t, code, stderr)
	if !strings.Contains(stdout, `"dropped": {}`) {
		t.Errorf("dropped must be {} when nothing is dropped:\n%s", stdout)
	}
}

// --- strings JSON cannot carry ----------------------------------------------------

// A tenant id or key that is not valid UTF-8 would reach JSON as U+FFFD, so
// two distinct keys could come out as one. Since ADR-036 step 6 (#3206) the
// only way to spell such a string inside a file is `!!binary`, which makes
// parse-tree refuse that file (tag_not_allowed): the exporter drops the file
// before any string of it is read, so it is exit 3 naming the file, not the
// exit 2 these shapes used to get. Only a file NAME can still carry the
// bytes into the output: TestServedValues_NonUTF8FileName_ExitsTwoNamingIt.
//
// NOT parallel, subtests included: these trees make the collector fail
// NewConstMetric and log.Printf through the process-global logger. run() no
// longer redirects it (#2444), so the reset below is only an idempotent guard
// that the lines go to the real stderr, never to some test's buffer.
func TestServedValues_NonUTF8_ExitsThreeNamingTheFile(t *testing.T) {
	log.SetOutput(os.Stderr)
	log.SetFlags(log.LstdFlags)
	const sf = "state_filters:\n  maintenance:\n    reasons: []\n    default_state: disable\n"
	for name, tc := range map[string]struct {
		files  map[string]string
		broken string // the one file parse-tree refuses
	}{
		// A tenant id that is not valid UTF-8 is not here: since #2266 the
		// tenant file declaring it fails the decode (exit 3, see
		// TestServedValues_ParseFailedFile_ExitsThreeAndNamesIt).
		// mysql_connections{q="\xff"} and mysql_connections{q="\xfe"}.
		"tenant key": {map[string]string{
			"_defaults.yaml": defaultsOnly,
			"tenant-a.yaml": "tenants:\n  tenant-a:\n    ? !!binary bXlzcWxfY29ubmVjdGlvbnN7cT0i/yJ9\n    : 5\n" +
				"    ? !!binary bXlzcWxfY29ubmVjdGlvbnN7cT0i/iJ9\n    : 6\n",
		}, "tenant-a.yaml"},
		"defaults key": {map[string]string{
			"_defaults.yaml": defaultsOnly + "  ? !!binary bXlzcWxfY29ubmVjdGlvbnN7cT0i/yJ9\n  : 5\n" +
				"  ? !!binary bXlzcWxfY29ubmVjdGlvbnN7cT0i/iJ9\n  : 6\n",
			"tenant-a.yaml": "tenants:\n  tenant-a:\n    mysql_connections: 3\n",
		}, "_defaults.yaml"},
		// `eP8=` / `eP4=` are "x\xff" / "x\xfe".
		"state filter name": {map[string]string{
			"_defaults.yaml": defaultsOnly + "state_filters:\n  ? !!binary eP8=\n  : {reasons: [\"a\"]}\n  ? !!binary eP4=\n  : {reasons: [\"b\"]}\n",
			"tenant-a.yaml":  "tenants:\n  tenant-a:\n    mysql_connections: 3\n",
		}, "_defaults.yaml"},
		// Values, not keys: the reserved readings would carry them out.
		"_metadata value": {map[string]string{
			"_defaults.yaml": defaultsOnly + sf,
			"tenant-a.yaml":  "tenants:\n  tenant-a:\n    _metadata:\n      runbook_url: !!binary /w==\n      owner: !!binary /w==\n",
		}, "tenant-a.yaml"},
		// A map KEY, not a value.
		"_routing receiver key": {map[string]string{
			"_defaults.yaml": defaultsOnly + sf,
			"tenant-a.yaml": "tenants:\n  tenant-a:\n    _routing:\n      receiver:\n        type: webhook\n        url: http://x\n" +
				"        ? !!binary eP8=\n        : a\n        ? !!binary eP4=\n        : b\n",
		}, "tenant-a.yaml"},
		"_routing value": {map[string]string{
			"_defaults.yaml": defaultsOnly + sf,
			"tenant-a.yaml":  "tenants:\n  tenant-a:\n    _routing:\n      receiver:\n        type: webhook\n        url: !!binary /w==\n",
		}, "tenant-a.yaml"},
	} {
		t.Run(name, func(t *testing.T) {
			code, doc, _, stderr := served(t, tc.files, "")
			if code != exitParseFailed || !reflect.DeepEqual(doc.ParseFailed, []string{tc.broken}) ||
				!strings.Contains(stderr, "(kind tag_not_allowed)") {
				t.Fatalf("exit = %d, parse_failed %v, want %d naming %s refused as tag_not_allowed; stderr=%q",
					code, doc.ParseFailed, exitParseFailed, tc.broken, stderr)
			}
		})
	}
	// Control: the same shapes spelled in UTF-8 serve.
	code, doc, _, stderr := served(t, map[string]string{
		"_defaults.yaml": defaultsOnly,
		"tenant-a.yaml": "tenants:\n  tenant-ü:\n    mysql_connections: 5\n  tenant-a:\n" +
			"    mysql_connections{q=\"é\"}: 5\n    mysql_connections{q=\"è\"}: 6\n",
	}, "")
	mustOK(t, code, stderr)
	wantValue(t, doc, "tenant-ü", "mysql_connections", 5)
	wantValue(t, doc, "tenant-a", `mysql_connections{q="é"}`, 5)
	wantValue(t, doc, "tenant-a", `mysql_connections{q="è"}`, 6)
}

// Two broken files whose names differ only in a non-UTF-8 byte: JSON would
// render both as "b\ufffd.yaml", so exit 2 names the first in byte order —
// since #3206 before the load, as every subcommand that walks conf.d refuses
// such a tree (utf8_names.go).
// Several runs: the one named must be the first every time, not whichever
// map iteration happens to reach first. Not parallel, for the reason given
// on TestServedValues_NonUTF8_ExitsThreeNamingTheFile.
func TestServedValues_NonUTF8FileName_ExitsTwoNamingIt(t *testing.T) {
	log.SetOutput(os.Stderr)
	log.SetFlags(log.LstdFlags)
	files := map[string]string{
		"_defaults.yaml": defaultsOnly,
		"tenant-a.yaml":  "tenants:\n  tenant-a:\n    mysql_connections: 3\n",
		"b\xfe.yaml":     "tenants: [\n",
		"b\xff.yaml":     "tenants: [\n",
	}
	const want = `the path "b\xfe.yaml" is not valid UTF-8`
	for run := 0; run < 8; run++ {
		code, _, _, stderr := served(t, files, "")
		if code != exitCallerErr {
			t.Fatalf("run %d: exit = %d, want %d; stderr=%q", run, code, exitCallerErr, stderr)
		}
		if !strings.Contains(stderr, want) || !strings.Contains(stderr, "not valid UTF-8") {
			t.Fatalf("run %d: stderr should name it (%s): %q", run, want, stderr)
		}
	}
}

// A key whose row AND its #1231 legacy twin are both dropped has two reasons,
// one per row.
func TestServedValues_DroppedKeepsEveryRowsReason(t *testing.T) {
	t.Parallel()
	code, doc, stderr := servedTree(t, "    mysql_cpu{__x=\"y\"}: 5\n    mysql_cpu: 9\n")
	mustOK(t, code, stderr)
	got := doc.Tenants["tenant-a"].Dropped[`mysql_threads_running{__x="y"}`]
	if len(got) != 2 {
		t.Errorf("dropped reasons = %q, want 2 (the row and its legacy twin)", got)
	}
}

// --- families other than user_threshold ----------------------------------------------

// Two expired overrides whose da_config_event reasons render alike
// ("container_cpu: a: b") are two series (metric_key, #2031): served.
func TestServedValues_SameEventReasonText_Serves(t *testing.T) {
	t.Parallel()
	code, doc, _, stderr := served(t, map[string]string{
		"_defaults.yaml": defaultsOnly + "  container_cpu: 75\n  \"container_cpu: a\": 50\n",
		"tenant-a.yaml": "tenants:\n  tenant-a:\n    container_cpu:\n      default: \"95\"\n      expires: \"2026-06-01T00:00:00Z\"\n      reason: \"a: b\"\n" +
			"    \"container_cpu: a\":\n      default: \"96\"\n      expires: \"2026-06-01T00:00:00Z\"\n      reason: \"b\"\n",
	}, "2026-07-01T00:00:00Z")
	mustOK(t, code, stderr)
	wantValue(t, doc, "tenant-a", "container_cpu", 75) // expired: the platform default
}

// A non-UTF-8 name in optional_overrides reached no output string while no
// tenant set it, and /metrics served the tree. Since ADR-036 step 6 (#3206)
// the `!!binary` that spells it makes parse-tree refuse `_defaults.yaml`, so
// the exporter drops the file (exit 3) — still with no U+FFFD in the output.
func TestServedValues_NonUTF8DeclaredKeyNobodySets_DropsTheFile(t *testing.T) {
	t.Parallel()
	tmp := t.TempDir()
	testutil.WriteTree(t, tmp, map[string]string{
		"conf.d/_defaults.yaml": defaultsOnly + "optional_overrides:\n  - !!binary eP8=\n",
		"conf.d/tenant-a.yaml":  "tenants:\n  tenant-a:\n    mysql_connections: 3\n",
	})
	code, stdout, stderr := runOnce(t, servedValuesCmd, "--config-dir", filepath.Join(tmp, "conf.d"))
	if code != exitParseFailed || !strings.Contains(stderr, "(kind tag_not_allowed)") {
		t.Fatalf("exit = %d, want %d with parse-tree's tag_not_allowed; stderr=%q", code, exitParseFailed, stderr)
	}
	if strings.Contains(stdout, "\ufffd") || strings.Contains(stdout, `\ufffd`) {
		t.Errorf("output carries U+FFFD:\n%s", stdout)
	}
}

// --- threshold expiry events follow --at ----------------------------------------------

// A time-boxed override is read at --at, not at the wall clock: the expiry
// is far in the future, so only --at can put the run after it, where the
// platform default is served.
func TestServedValues_ThresholdExpiryFollowsAt(t *testing.T) {
	t.Parallel()
	files := map[string]string{
		"_defaults.yaml": defaultsOnly + "  container_cpu: 75\n  \"container_cpu: a\": 50\n",
		"tenant-a.yaml": "tenants:\n  tenant-a:\n    container_cpu:\n      default: \"95\"\n      expires: \"2099-06-01T00:00:00Z\"\n      reason: \"a: b\"\n" +
			"    \"container_cpu: a\":\n      default: \"96\"\n      expires: \"2099-06-01T00:00:00Z\"\n      reason: \"b\"\n",
	}
	code, doc, _, stderr := served(t, files, "2026-07-01T00:00:00Z")
	mustOK(t, code, stderr)
	wantValue(t, doc, "tenant-a", "container_cpu", 95)
	code, doc, _, stderr = served(t, files, "2099-07-01T00:00:00Z")
	mustOK(t, code, stderr)
	wantValue(t, doc, "tenant-a", "container_cpu", 75)
}

// --config-dir is the caller's own argument and is not in the output, so a
// path that is not valid UTF-8 does not refuse the tree.
func TestServedValues_NonUTF8ConfigDir_Serves(t *testing.T) {
	t.Parallel()
	tmp := t.TempDir()
	dir := filepath.Join(tmp, "conf\xff.d")
	testutil.WriteTree(t, tmp, map[string]string{
		"conf\xff.d/_defaults.yaml": defaultsOnly,
		"conf\xff.d/tenant-a.yaml":  "tenants:\n  tenant-a:\n    mysql_connections: 3\n",
	})
	code, stdout, stderr := runOnce(t, servedValuesCmd, "--config-dir", dir)
	mustOK(t, code, stderr)
	if strings.Contains(stdout, `\ufffd`) || strings.Contains(stdout, "\ufffd") {
		t.Errorf("output carries U+FFFD:\n%s", stdout)
	}
}

// TestServedValues_SchemaIsNamed: the document names its shape, so a reader
// can refuse one it does not know (ADR-037).
func TestServedValues_SchemaIsNamed(t *testing.T) {
	t.Parallel()
	code, doc, _, stderr := served(t, map[string]string{"t.yaml": "tenants:\n  t:\n    x: 1\n"}, "")
	mustOK(t, code, stderr)
	if doc.Schema != servedValuesSchema || servedValuesSchema != "da-guard.served-values/v6" {
		t.Fatalf("schema = %q, want %q", doc.Schema, "da-guard.served-values/v6")
	}
}

// TestServedValues_StateFilterSeverityChangeIsVisible is ADR-037's case: a
// platform change of nothing but a state filter's severity changes what
// /metrics serves (user_state_filter{severity}), so it changes this document
// too — the `_state_<filter>` true/false reading alone stays the same.
func TestServedValues_StateFilterSeverityChangeIsVisible(t *testing.T) {
	t.Parallel()
	tree := func(sev string) map[string]string {
		return map[string]string{
			"_defaults.yaml": fixtureDims + "defaults:\n  x: 1\nstate_filters:\n  crashloop:\n    reasons: [\"CrashLoopBackOff\"]\n    severity: " + sev + "\n",
			"a.yaml":         "tenants:\n  a:\n    x: 2\n",
			"b.yaml":         "tenants:\n  b:\n    _state_crashloop: disable\n",
		}
	}
	const at = "2026-07-01T03:00:00Z"
	code, crit, _, stderr := served(t, tree("critical"), at)
	mustOK(t, code, stderr)
	code, warn, _, stderr := served(t, tree("warning"), at)
	mustOK(t, code, stderr)
	if crit.Tenants["a"].Values["_state_crashloop"] != true || warn.Tenants["a"].Values["_state_crashloop"] != true {
		t.Fatalf("_state_crashloop: critical tree %v, warning tree %v; want true in both",
			crit.Tenants["a"].Values["_state_crashloop"], warn.Tenants["a"].Values["_state_crashloop"])
	}
	if got := crit.Tenants["a"].StateFilters["crashloop"].Severity; got != "critical" {
		t.Errorf("critical tree: a's crashloop severity = %q, want critical", got)
	}
	if got := warn.Tenants["a"].StateFilters["crashloop"].Severity; got != "warning" {
		t.Errorf("warning tree: a's crashloop severity = %q, want warning", got)
	}
	if reflect.DeepEqual(crit.Tenants, warn.Tenants) {
		t.Errorf("a severity-only change leaves the tenants identical: %+v", crit.Tenants)
	}
	if n := len(crit.Tenants["b"].StateFilters); n != 0 {
		t.Errorf("b switched crashloop off but has %d state_filters entries: %+v", n, crit.Tenants["b"].StateFilters)
	}
}

// TestServedValues_TimeBoxChangeIsVisible: extending a silence or a
// maintenance window, or making a silence open-ended, changes nothing that is
// in force at `at` — the mode's own reading stays the same — but it changes
// time_boxes, so a comparison of two trees sees it.
func TestServedValues_TimeBoxChangeIsVisible(t *testing.T) {
	t.Parallel()
	const at = "2026-07-01T03:00:00Z"
	const defaults = "defaults:\n  x: 1\nstate_filters:\n  maintenance:\n    reasons: []\n    default_state: disable\n"
	read := func(tenant string) servedOut {
		code, doc, _, stderr := served(t, map[string]string{"_defaults.yaml": defaults, "t.yaml": "tenants:\n  t:\n" + tenant}, at)
		mustOK(t, code, stderr)
		return doc
	}
	cases := []struct{ name, a, b, key string }{
		{"silence extended",
			"    _silent_mode: {target: all, expires: \"2027-01-01T00:00:00Z\"}\n",
			"    _silent_mode: {target: all, expires: \"2028-01-01T00:00:00Z\"}\n", "_silent_mode"},
		{"silence made open-ended",
			"    _silent_mode: {target: all, expires: \"2027-01-01T00:00:00Z\"}\n",
			"    _silent_mode: all\n", "_silent_mode"},
		{"maintenance extended",
			"    _state_maintenance: {target: enable, expires: \"2027-01-01T00:00:00Z\"}\n",
			"    _state_maintenance: {target: enable, expires: \"2028-01-01T00:00:00Z\"}\n", "_state_maintenance"},
	}
	for _, c := range cases {
		a, b := read(c.a), read(c.b)
		ta, tb := a.Tenants["t"], b.Tenants["t"]
		if !reflect.DeepEqual(ta.Values[c.key], tb.Values[c.key]) {
			t.Errorf("%s: %s reading differs (%v vs %v); the case is meant to change only the time-box", c.name, c.key, ta.Values[c.key], tb.Values[c.key])
		}
		if reflect.DeepEqual(ta.TimeBoxes, tb.TimeBoxes) {
			t.Errorf("%s: time_boxes identical (%v): the change is invisible", c.name, ta.TimeBoxes)
		}
	}
	// Control: no time-box at all has an empty object, and the silenced
	// severities are listed one entry each.
	if n := len(read("    x: 2\n").Tenants["t"].TimeBoxes); n != 0 {
		t.Errorf("no time-box: %d entries", n)
	}
	if n := len(read(cases[0].a).Tenants["t"].TimeBoxes["_silent_mode"]); n != 2 {
		t.Errorf("target all: %d _silent_mode entries, want 2 (warning, critical)", n)
	}
	// Sub-second digits are kept: a change below the second is a change.
	got := read("    _silent_mode: {target: warning, expires: \"2027-01-01T00:00:00.9Z\"}\n").Tenants["t"].TimeBoxes["_silent_mode"]
	if len(got) != 1 || got[0].Expires != "2027-01-01T00:00:00.9Z" {
		t.Errorf("sub-second expires: %+v", got)
	}
}

// TestServedValues_UndeclaredMaintenanceHasNoTimeBox: without the maintenance
// filter declared the mode is not in force, so its time-box changes nothing
// and is not listed (the control above declares it and lists it).
func TestServedValues_UndeclaredMaintenanceHasNoTimeBox(t *testing.T) {
	t.Parallel()
	code, doc, _, stderr := served(t, map[string]string{
		"_defaults.yaml": fixtureDims + "defaults:\n  x: 1\n",
		"t.yaml":         "tenants:\n  t:\n    _state_maintenance: {target: enable, expires: \"2027-01-01T00:00:00Z\"}\n",
	}, "2026-07-01T03:00:00Z")
	mustOK(t, code, stderr)
	if tb := doc.Tenants["t"].TimeBoxes; len(tb) != 0 {
		t.Errorf("undeclared maintenance filter: time_boxes %+v, want none", tb)
	}
}

// #4253 review F4: both lines of a tenant writing one threshold twice are
// listed unserved — the kept one and the one folded away — whichever spelling
// the tenant layer keeps.
func TestServedValues_BothLinesOfATwiceWrittenThresholdAreListed(t *testing.T) {
	t.Parallel()
	retired := "mysql_" + "cpu"
	for _, c := range []struct{ canon, old string }{{`"abc"`, "disable"}, {"disable", `"abc"`}} {
		code, doc, _, stderr := served(t, map[string]string{
			"_defaults.yaml": defaultsOnly + "  mysql_threads_running: 30\n",
			"tenant-a.yaml": "tenants:\n  tenant-a:\n    mysql_threads_running: " + c.canon + "\n    " +
				retired + ": " + c.old + "\n",
		}, "")
		mustOK(t, code, stderr)
		if u := doc.Tenants["tenant-a"].Unserved; len(u) != 2 {
			t.Errorf("canonical %s, retired %s: unserved %v, want both lines", c.canon, c.old, u)
		}
	}
}

// #4253 review (CodeRabbit): the line the decode served is the one not
// listed unserved, whichever spelling it is — beside a canonical line the
// tenant layer does not take, the retired one is served — on the reading at
// one instant and on the whole day's (--schedules).
func TestServedValues_TheLineServedIsNotTheUnservedOne(t *testing.T) {
	t.Parallel()
	retired := "mysql_" + "cpu"
	for _, c := range []struct {
		canon, old, unserved string
		value                float64
	}{
		{`"junk"`, `"44"`, "mysql_threads_running", 44},
		{`"50"`, `"44"`, retired, 50},
	} {
		for _, extra := range [][]string{nil, {"--schedules"}} {
			code, doc, _, stderr := servedWith(t, map[string]string{
				"_defaults.yaml": defaultsOnly + "  mysql_threads_running: 30\n",
				"tenant-a.yaml": "tenants:\n  tenant-a:\n    mysql_threads_running: " + c.canon + "\n    " +
					retired + ": " + c.old + "\n",
			}, "", extra...)
			mustOK(t, code, stderr)
			u := doc.Tenants["tenant-a"].Unserved
			if _, listed := u[c.unserved]; !listed || len(u) != 1 {
				t.Errorf("canonical %s, retired %s %v: unserved %v, want only %s", c.canon, c.old, extra, u, c.unserved)
			}
			if extra == nil {
				wantValue(t, doc, "tenant-a", "mysql_threads_running", c.value)
			}
		}
	}
}
