package main

// config_info_test.go — da_config_info{config_hash}, the identity of the
// config the exporter serves.
//
// The identity is only worth anything if EVERY install path moves it: a
// path that commits a new config but leaves config_hash at the previous
// install's value makes a pod that serves other bytes pass as serving these.
// So each path the exporter installs through gets the same five-step script
// (identityScript), and each step asserts on the log header that the path
// under test is the one that actually ran — a script that silently took
// another path would otherwise pass while covering nothing.
//
// config_hash is read from the series as a scrape gathers it (servedHash),
// never from the manager's own field, and the expected value is computed
// here from the bytes the test wrote (compositeOf), not by the walker, so a
// walker that hashed the wrong bytes or the wrong file set — or an install
// that did not set the series — goes red. tests/shared/config_identity_golden.json
// pins the same value for `da-guard parse-tree`
// (cmd/da-guard TestConfigHash_ParseTreeMatchesTheGolden), so the two
// cannot drift apart with both halves green.

import (
	"bytes"
	"crypto/sha256"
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

	"github.com/prometheus/client_golang/prometheus"
	dto "github.com/prometheus/client_model/go"
)

// ConfigIdentity is what one install put in place, as the tests read it.
type ConfigIdentity struct {
	Loaded      bool
	Mode        string
	LastReload  time.Time
	ConfigHash  string   // da_config_info's label, as a scrape gathers it
	ParseFailed []string // sorted; never nil
}

// Identity reads the installed state in one lock window, and config_hash
// from m's own metrics (the seam: a manager without one reads "").
func (m *ConfigManager) Identity() ConfigIdentity {
	m.mu.RLock()
	defer m.mu.RUnlock()
	id := ConfigIdentity{Loaded: m.loaded, Mode: m.Mode(), LastReload: m.lastReload, ParseFailed: []string{}}
	if id.Mode == "directory" { // a single file that does not parse is never installed
		id.ParseFailed = append(id.ParseFailed, m.flat.parseFailed...)
	}
	if m.metrics != nil {
		id.ConfigHash = servedHash(m.metrics.ConfigInfo)
	}
	return id
}

// servedHash is da_config_info's config_hash as one scrape gathers it: ""
// for no series, and a marker that matches no hash for more than one.
func servedHash(c prometheus.Collector) string {
	reg := prometheus.NewRegistry()
	reg.MustRegister(c)
	mfs, err := reg.Gather()
	if err != nil {
		return "gather error: " + err.Error()
	}
	var hashes []string
	for _, mf := range mfs {
		for _, s := range mf.GetMetric() {
			if mf.GetName() != "da_config_info" || mf.GetType() != dto.MetricType_GAUGE || s.GetGauge().GetValue() != 1 || len(s.GetLabel()) != 1 || s.GetLabel()[0].GetName() != "config_hash" {
				return fmt.Sprintf("unexpected series %s %v", mf.GetName(), s)
			}
			hashes = append(hashes, s.GetLabel()[0].GetValue())
		}
	}
	switch len(hashes) {
	case 0:
		return ""
	case 1:
		return hashes[0]
	}
	return fmt.Sprintf("%d series: %q", len(hashes), hashes)
}

// compositeOf is the directory-mode config_hash of a tree holding exactly
// `files` (root-relative slash key → content): SHA-256 over one record
// `f\x00<key>\x00<SHA-256 hex of the content>\n` per file in sorted key order
// (pkg/config treeIdentity, written here without it). Every key must be one
// the walker keeps and the tree must hold nothing unreadable and no NotFile;
// the tests below only write such trees.
func compositeOf(files map[string]string) string {
	keys := make([]string, 0, len(files))
	for k := range files {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	h := sha256.New()
	for _, k := range keys {
		fmt.Fprintf(h, "f\x00%s\x00%x\n", k, sha256.Sum256([]byte(files[k])))
	}
	return fmt.Sprintf("%x", h.Sum(nil))
}

// identityTree is a conf.d directory plus the content map compositeOf needs.
type identityTree struct {
	t     *testing.T
	dir   string
	files map[string]string
}

func newIdentityTree(t *testing.T) *identityTree {
	t.Helper()

	return &identityTree{t: t, dir: t.TempDir(), files: map[string]string{}}
}

func (tr *identityTree) put(key, content string) {
	tr.t.Helper()
	p := filepath.Join(tr.dir, filepath.FromSlash(key))
	if err := os.MkdirAll(filepath.Dir(p), 0o755); err != nil {
		tr.t.Fatal(err)
	}
	if err := os.WriteFile(p, []byte(content), 0o600); err != nil {
		tr.t.Fatal(err)
	}
	tr.files[key] = content
}

func (tr *identityTree) del(key string) {
	tr.t.Helper()
	if err := os.Remove(filepath.Join(tr.dir, filepath.FromSlash(key))); err != nil {
		tr.t.Fatal(err)
	}
	delete(tr.files, key)
}

// identityManager is a synchronous (debounce 0) manager on `path` with its
// own metrics and a captured log (test-map.md: metrics / logger go through
// the seams).
func identityManager(t *testing.T, path string) (*ConfigManager, *bytes.Buffer) {
	t.Helper()
	fresh, _ := freshMetrics(t)
	var buf bytes.Buffer
	m := NewConfigManager(path, WithDebounce(0))
	m.SetMetrics(fresh)
	m.SetLogger(log.New(&buf, "", 0))
	t.Cleanup(m.Close)
	return m, &buf
}

func tenantDoc(tenant, value string) string {
	return fmt.Sprintf("tenants:\n  %s:\n    mysql_connections: %q\n", tenant, value)
}

const brokenYAML = "tenants: [this is not\n"

// wantIdentity asserts the manager's identity: loaded, directory mode, the
// hash of the tree's current bytes and exactly `failed` as parse_failed.
func wantIdentity(t *testing.T, m *ConfigManager, tr *identityTree, failed ...string) ConfigIdentity {
	t.Helper()
	id := m.Identity()
	if !id.Loaded || id.Mode != "directory" {
		t.Fatalf("identity: loaded=%v mode=%q, want loaded directory", id.Loaded, id.Mode)
	}
	if want := compositeOf(tr.files); id.ConfigHash != want {
		t.Errorf("config_hash = %s, want %s (the composite of the bytes on disk)", id.ConfigHash, want)
	}
	if failed == nil {
		failed = []string{}
	}
	if !reflect.DeepEqual(id.ParseFailed, failed) {
		t.Errorf("parse_failed = %q, want %q", id.ParseFailed, failed)
	}
	return id
}

// ranPath asserts that the reload just run logged `header` (which path
// committed), then clears the log.
func ranPath(t *testing.T, buf *bytes.Buffer, header string) {
	t.Helper()
	if !strings.Contains(buf.String(), header) {
		t.Fatalf("the reload did not take the path under test: want a %q line, log:\n%s", header, buf.String())
	}
	buf.Reset()
}

// identityScript is the five steps every directory install path must pass:
// a valid write moves config_hash (and last_reload) with an empty
// parse_failed; a tenant file that does not parse is named in parse_failed
// while config_hash covers its new bytes; fixing it clears the set; a
// duplicate tenant (the whole tree rejected) changes nothing.
//
// key maps a bare file name to its key (a subdirectory for the nested
// path); reload runs the path under test; header is the log line that path
// writes on a commit.
func identityScript(t *testing.T, tr *identityTree, m *ConfigManager, buf *bytes.Buffer,
	key func(string) string, reload func() error, header string) {
	t.Helper()
	before := wantIdentity(t, m, tr)
	buf.Reset()

	tr.put(key("t-a.yaml"), tenantDoc("t-a", "71"))
	if err := reload(); err != nil {
		t.Fatalf("valid write: %v", err)
	}
	ranPath(t, buf, header)
	valid := wantIdentity(t, m, tr)
	if valid.ConfigHash == before.ConfigHash || !valid.LastReload.After(before.LastReload) {
		t.Fatalf("a valid write did not move the identity: %+v -> %+v", before, valid)
	}

	tr.put(key("t-b.yaml"), brokenYAML)
	if err := reload(); err != nil {
		t.Fatalf("broken write: %v", err)
	}
	ranPath(t, buf, header)
	wantIdentity(t, m, tr, key("t-b.yaml"))

	tr.put(key("t-b.yaml"), tenantDoc("t-b", "61"))
	if err := reload(); err != nil {
		t.Fatalf("fix: %v", err)
	}
	ranPath(t, buf, header)
	fixed := wantIdentity(t, m, tr)

	tr.put(key("t-dup.yaml"), tenantDoc("t-a", "99"))
	if err := reload(); err == nil {
		t.Fatalf("a duplicate tenant was accepted")
	}
	if got := m.Identity(); !reflect.DeepEqual(got, fixed) {
		t.Errorf("a rejected tree changed the identity: %+v -> %+v", fixed, got)
	}
}

func bare(name string) string { return name }

// Load → fullDirLoad → fullDirLoadFrom → commitFlatFrom.
func TestConfigInfo_FullLoad(t *testing.T) {
	t.Parallel()
	tr := newIdentityTree(t)
	tr.put("t-a.yaml", tenantDoc("t-a", "70"))
	tr.put("t-b.yaml", tenantDoc("t-b", "60"))
	m, buf := identityManager(t, tr.dir)
	if err := m.Load(); err != nil {
		t.Fatal(err)
	}
	identityScript(t, tr, m, buf, bare, m.Load, "Config loaded (directory)")
}

// A cold load that meets a broken file installs without it and says so.
func TestConfigInfo_ColdLoadWithABrokenFile(t *testing.T) {
	t.Parallel()
	tr := newIdentityTree(t)
	tr.put("t-a.yaml", tenantDoc("t-a", "70"))
	tr.put("t-b.yaml", brokenYAML)
	m, _ := identityManager(t, tr.dir)
	if err := m.Load(); err != nil {
		t.Fatal(err)
	}
	wantIdentity(t, m, tr, "t-b.yaml")
}

// The flat-mode watch path: diffAndReload → incrementalLoadFrom, tenant-only
// changes (the patch branch).
func TestConfigInfo_IncrementalPatchBranch(t *testing.T) {
	t.Parallel()
	tr := newIdentityTree(t)
	tr.put("t-a.yaml", tenantDoc("t-a", "70"))
	tr.put("t-b.yaml", tenantDoc("t-b", "60"))
	m, buf := identityManager(t, tr.dir)
	if err := m.Load(); err != nil {
		t.Fatal(err)
	}
	reload := func() error { _, _, err := m.diffAndReload(); return err }
	identityScript(t, tr, m, buf, bare, reload, "Config reloaded (incremental")
}

// A change below the root takes incrementalLoadFrom's redirect into
// fullDirLoadFrom (anyNestedKey); the keys are root-relative paths.
func TestConfigInfo_IncrementalNestedRedirect(t *testing.T) {
	t.Parallel()
	tr := newIdentityTree(t)
	nested := func(name string) string { return "team/" + name }
	tr.put(nested("t-a.yaml"), tenantDoc("t-a", "70"))
	tr.put(nested("t-b.yaml"), tenantDoc("t-b", "60"))
	m, buf := identityManager(t, tr.dir)
	if err := m.Load(); err != nil {
		t.Fatal(err)
	}
	reload := func() error { _, _, err := m.diffAndReload(); return err }
	identityScript(t, tr, m, buf, nested, reload, "Config loaded (directory)")
}

// The hierarchical watch path: a tree with a defaults carrier reloads
// through diffAndReload → installNewHierarchyState → commitFlatFrom.
func TestConfigInfo_Hierarchical(t *testing.T) {
	t.Parallel()
	tr := newIdentityTree(t)
	tr.put("_defaults.yaml", "defaults:\n  mysql_connections: 80\n")
	tr.put("t-a.yaml", tenantDoc("t-a", "70"))
	tr.put("t-b.yaml", tenantDoc("t-b", "60"))
	m, buf := identityManager(t, tr.dir)
	if err := m.Load(); err != nil {
		t.Fatal(err)
	}
	reload := func() error { _, _, err := m.diffAndReload(); return err }
	identityScript(t, tr, m, buf, bare, reload, "Config loaded (directory)")
	if !m.hierarchy.enabled {
		t.Fatal("the tree never went hierarchical; the path under test did not run")
	}

	// A broken defaults carrier is committed without its block and named.
	tr.del("t-dup.yaml")
	tr.put("_defaults.yaml", "defaults: [this is not\n")
	if err := reload(); err != nil {
		t.Fatal(err)
	}
	ranPath(t, buf, "Config loaded (directory)")
	wantIdentity(t, m, tr, "_defaults.yaml")
}

// In hierarchical mode a tick decided "changed" from the files alone,
// so an entry that became unreadable — no file added, removed or rewritten —
// was never reloaded and config_hash stayed on the tree before it, while a
// fresh walk of the same tree gave another identity.
func TestConfigInfo_HierarchicalFollowsAnUnreadableEntry(t *testing.T) {
	t.Parallel()
	tr := newIdentityTree(t)
	tr.put("_defaults.yaml", "defaults:\n  mysql_connections: 80\n")
	tr.put("t-a.yaml", tenantDoc("t-a", "70"))
	m, _ := identityManager(t, tr.dir)
	if err := m.Load(); err != nil {
		t.Fatal(err)
	}
	tr.put("t-b.yaml", tenantDoc("t-b", "60"))
	if _, _, err := m.diffAndReload(); err != nil {
		t.Fatal(err)
	}
	if !m.hierarchy.enabled {
		t.Fatal("the tree never went hierarchical; the path under test did not run")
	}
	if err := os.Symlink(filepath.Join(tr.dir, "nowhere.yaml"), filepath.Join(tr.dir, "t-c.yaml")); err != nil {
		t.Skipf("os.Symlink unavailable here (%v)", err)
	}
	changed, _, err := m.detectChange()
	if err != nil || !changed {
		t.Fatalf("detectChange = %v, %v: a dangling link appeared and the tick saw no change", changed, err)
	}
	if _, _, err := m.diffAndReload(); err != nil {
		t.Fatal(err)
	}
	scan, err := scanDirTree(tr.dir, nil, nil, log.New(&bytes.Buffer{}, "", 0))
	if err != nil {
		t.Fatal(err)
	}
	if got := m.Identity().ConfigHash; got != scan.Composite {
		t.Errorf("config_hash = %s after the reload, a fresh walk gives %s", got, scan.Composite)
	}
	if changed, _, err := m.detectChange(); err != nil || changed {
		t.Errorf("after the reload, detectChange = %v, %v: the next tick would reload again", changed, err)
	}
}

// A `_` file the incremental path rejects is named on the commit that
// rejected it (full-rebuild branch), STILL named on a later tenant-only
// commit that does not re-read it (patch branch: the carry), and cleared
// when fixed.
func TestConfigInfo_IncrementalUnderscoreFileCarry(t *testing.T) {
	t.Parallel()
	tr := newIdentityTree(t)
	tr.put("_profiles.yaml", "profiles:\n  gold:\n    mysql_connections: \"95\"\n")
	tr.put("t-a.yaml", tenantDoc("t-a", "70"))
	m, buf := identityManager(t, tr.dir)
	if err := m.Load(); err != nil {
		t.Fatal(err)
	}
	reload := func() error { _, _, err := m.diffAndReload(); return err }
	buf.Reset()

	tr.put("_profiles.yaml", "profiles: [this is not\n")
	if err := reload(); err != nil {
		t.Fatal(err)
	}
	ranPath(t, buf, "Config reloaded (incremental, 1 changed")
	wantIdentity(t, m, tr, "_profiles.yaml")

	tr.put("t-a.yaml", tenantDoc("t-a", "71"))
	if err := reload(); err != nil {
		t.Fatal(err)
	}
	ranPath(t, buf, "Config reloaded (incremental, 1 changed")
	wantIdentity(t, m, tr, "_profiles.yaml")

	tr.put("_profiles.yaml", "profiles:\n  gold:\n    mysql_connections: \"96\"\n")
	if err := reload(); err != nil {
		t.Fatal(err)
	}
	ranPath(t, buf, "Config reloaded (incremental, 1 changed")
	wantIdentity(t, m, tr)
}

// Single-file mode: config_hash is the SHA-256 of the file's bytes; a file
// that does not parse is never installed, so the identity stays put.
func TestConfigInfo_SingleFile(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	path := filepath.Join(dir, "config.yaml")
	write := func(s string) {
		if err := os.WriteFile(path, []byte(s), 0o600); err != nil {
			t.Fatal(err)
		}
	}
	write(tenantDoc("t-a", "70"))
	m, _ := identityManager(t, path)
	if err := m.Load(); err != nil {
		t.Fatal(err)
	}
	first := m.Identity()
	if first.Mode != "single-file" || !first.Loaded || len(first.ParseFailed) != 0 ||
		first.ConfigHash != fmt.Sprintf("%x", sha256.Sum256([]byte(tenantDoc("t-a", "70")))) {
		t.Fatalf("single-file identity: %+v", first)
	}

	write(brokenYAML)
	if err := m.Load(); err == nil {
		t.Fatal("a broken single file was installed")
	}
	if got := m.Identity(); !reflect.DeepEqual(got, first) {
		t.Errorf("a rejected single file changed the identity: %+v -> %+v", first, got)
	}

	write(tenantDoc("t-a", "71"))
	if err := m.Load(); err != nil {
		t.Fatal(err)
	}
	if got := m.Identity(); got.ConfigHash != fmt.Sprintf("%x", sha256.Sum256([]byte(tenantDoc("t-a", "71")))) {
		t.Errorf("config_hash did not follow the file: %+v", got)
	}
}

// configIdentityGolden is tests/shared/config_identity_golden.json.
type configIdentityGolden struct {
	Data                  map[string]string `json:"data"`
	ExpectedScannedKeys   []string          `json:"expected_scanned_keys"`
	ExpectedDirectoryHash string            `json:"expected_directory_hash"`
	Rename                struct {
		From, To              string
		ExpectedDirectoryHash string `json:"expected_directory_hash"`
	} `json:"rename"`
	SingleFileKey          string `json:"single_file_key"`
	ExpectedSingleFileHash string `json:"expected_single_file_hash"`
}

// The cross-language golden: the exporter, loading a ConfigMap-shaped tree
// (hidden file, non-YAML files, `.yml`, upper-case extension, `_` files,
// UTF-8 bytes), serves as da_config_info the config_hash the golden pins —
// the value cmd/da-guard's TestConfigHash_ParseTreeMatchesTheGolden pins for
// `da-guard parse-tree` over the same data.
func TestConfigInfo_CrossLanguageGolden(t *testing.T) {
	t.Parallel()
	raw, err := os.ReadFile(filepath.Join(findRepoRoot(t), "tests", "shared", "config_identity_golden.json")) // #nosec G304 -- repo test fixture
	if err != nil {
		t.Fatal(err)
	}
	var g configIdentityGolden
	if err := json.Unmarshal(raw, &g); err != nil {
		t.Fatal(err)
	}
	if len(g.Data) < 8 || len(g.ExpectedScannedKeys) == 0 || len(g.ExpectedScannedKeys) >= len(g.Data) {
		t.Fatalf("golden gutted or no longer excludes anything: %d keys, %d scanned", len(g.Data), len(g.ExpectedScannedKeys))
	}
	dir := t.TempDir()
	for k, v := range g.Data {
		if err := os.WriteFile(filepath.Join(dir, k), []byte(v), 0o600); err != nil {
			t.Fatal(err)
		}
	}
	scan, err := scanDirTree(dir, nil, nil, log.New(&bytes.Buffer{}, "", 0))
	if err != nil {
		t.Fatal(err)
	}
	if !reflect.DeepEqual(scan.Keys, g.ExpectedScannedKeys) {
		t.Errorf("scanned keys = %q, want %q", scan.Keys, g.ExpectedScannedKeys)
	}
	m, _ := identityManager(t, dir)
	if err := m.Load(); err != nil {
		t.Fatal(err)
	}
	if got := m.Identity(); got.ConfigHash != g.ExpectedDirectoryHash || len(got.ParseFailed) != 0 {
		t.Errorf("directory identity = %+v, want config_hash %s and nothing failed", got, g.ExpectedDirectoryHash)
	}

	// The key is in the identity — the same bytes under a key of
	// another class (a tenant file renamed into a platform one) is another.
	if g.Rename.From == "" || g.Rename.ExpectedDirectoryHash == g.ExpectedDirectoryHash {
		t.Fatalf("golden rename case gutted: %+v", g.Rename)
	}
	renamed := t.TempDir()
	for k, v := range g.Data {
		if k == g.Rename.From {
			k = g.Rename.To
		}
		if err := os.WriteFile(filepath.Join(renamed, k), []byte(v), 0o600); err != nil {
			t.Fatal(err)
		}
	}
	mr, _ := identityManager(t, renamed)
	if err := mr.Load(); err != nil {
		t.Fatal(err)
	}
	if got := mr.Identity().ConfigHash; got != g.Rename.ExpectedDirectoryHash {
		t.Errorf("renamed directory config_hash = %s, want %s", got, g.Rename.ExpectedDirectoryHash)
	}

	single, _ := identityManager(t, filepath.Join(dir, g.SingleFileKey))
	if err := single.Load(); err != nil {
		t.Fatal(err)
	}
	if got := single.Identity().ConfigHash; got != g.ExpectedSingleFileHash {
		t.Errorf("single-file config_hash = %s, want %s", got, g.ExpectedSingleFileHash)
	}
}

// The series as a scrape sees it: none before the first install, exactly
// one after it (value 1, the installed hash), and the next install replaces
// it rather than adding a second.
func TestConfigInfo_OneSeriesNamingTheInstall(t *testing.T) {
	t.Parallel()
	tr := newIdentityTree(t)
	tr.put("t-a.yaml", tenantDoc("t-a", "70"))
	m, _ := identityManager(t, tr.dir)
	if got := servedHash(m.metrics.ConfigInfo); got != "" {
		t.Fatalf("before the first install: %q, want no series", got)
	}
	if err := m.Load(); err != nil {
		t.Fatal(err)
	}
	first := servedHash(m.metrics.ConfigInfo)
	if first != compositeOf(tr.files) || first != m.lastHash {
		t.Fatalf("after Load: %q, want %s (lastHash %s)", first, compositeOf(tr.files), m.lastHash)
	}
	tr.put("t-a.yaml", tenantDoc("t-a", "71"))
	if err := m.Load(); err != nil {
		t.Fatal(err)
	}
	if got := servedHash(m.metrics.ConfigInfo); got == first || got != compositeOf(tr.files) {
		t.Errorf("after a second install: %q, want only %s", got, compositeOf(tr.files))
	}
}
