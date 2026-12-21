package main

// config_decode_test.go — a conf.d tree shipped through a flat
// ConfigMap whose keys carry the paths (pkg/confdmount), decoded by the
// manager (-config-decode-dir) into a real directory the unchanged walker
// reads.
//
// ⛔ The differential is the contract: the SAME conf.d loaded from the
// original hierarchical tree and from its encoded ConfigMap mount must give
// the same served config, the same /metrics series, the same per-tenant
// merged_hash and the same config_hash — before and after a hot reload that
// changes a subdirectory `_defaults.yaml`. Without the decode (the mount read
// as flat files called `fin..us..t-fin.yaml`) the subtree defaults are not
// applied and the comparison fails.
//
// The mount is built the way the kubelet's AtomicWriter builds a ConfigMap
// volume: the keys as files in `..<generation>`, `..data` a symlink to it,
// each key a top-level symlink `key -> ..data/key`; an update writes a new
// generation and swaps `..data` with one rename.
//
// Seams: NewConfigManager (WithDebounce, WithDecodeFrom) with a
// zero window (synchronous reload), SetMetrics(fresh) + SetLogger(buffer),
// SetBeforeReloadCommitForTest for the instant inside a reload.

import (
	"bytes"
	"errors"
	"fmt"
	"log"
	"os"
	"path/filepath"
	"reflect"
	"sort"
	"strings"
	"testing"
	"time"

	"github.com/vencil/threshold-exporter/internal/scrape"
	"github.com/vencil/threshold-exporter/pkg/confdmount"
)

// decodeFixture is a hierarchical conf.d: a root and a subtree
// `_defaults.yaml`, tenants at three depths. Tenant ids are neutral.
func decodeFixture(finCPU string) map[string]string {
	return map[string]string{
		"_defaults.yaml":         "defaults:\n  cpu_pct: 70\n  mem_pct: 80\n",
		"fin/_defaults.yaml":     "defaults:\n  cpu_pct: " + finCPU + "\n",
		"fin/us/t-fin.yaml":      "tenants:\n  t-fin:\n    mem_pct: \"85\"\n",
		"fin/eu/t-fin-eu.yaml":   "tenants:\n  t-fin-eu: {}\n",
		"ops/t-ops.yaml":         "tenants:\n  t-ops:\n    cpu_pct: \"95\"\n",
		"t-root.yaml":            "tenants:\n  t-root: {}\n",
		"_routing_profiles.yaml": "routing_profiles: {}\n",
	}
}

// writeTree writes files under root (the original, hierarchical layout),
// aged past the walker's mtime guard so an in-place edit is a real change.
func writeTree(t *testing.T, root string, files map[string]string) {
	t.Helper()
	for rel, body := range files {
		writeAgedAt(t, filepath.Join(root, filepath.FromSlash(rel)), body, time.Hour)
	}
}

// kubeletConfigMapMount (re)writes src as the kubelet does for a ConfigMap
// with these keys: a new `..<gen>` generation, `..data` swapped onto it by
// one rename, the key symlinks reconciled, the old generation removed.
func kubeletConfigMapMount(t *testing.T, src, gen string, keys map[string]string) {
	t.Helper()
	genDir := filepath.Join(src, ".."+gen)
	for k, v := range keys {
		writeAgedAt(t, filepath.Join(genDir, k), v, time.Hour)
	}
	old, _ := os.Readlink(filepath.Join(src, "..data"))
	tmp := filepath.Join(src, "..data_tmp")
	symlinkOrSkip(t, ".."+gen, tmp)
	if err := os.Rename(tmp, filepath.Join(src, "..data")); err != nil {
		t.Fatal(err)
	}
	ents, err := os.ReadDir(src)
	if err != nil {
		t.Fatal(err)
	}
	for _, e := range ents {
		if _, ok := keys[e.Name()]; !ok && !strings.HasPrefix(e.Name(), "..") {
			if err := os.Remove(filepath.Join(src, e.Name())); err != nil {
				t.Fatal(err)
			}
		}
	}
	for k := range keys {
		if _, err := os.Lstat(filepath.Join(src, k)); err != nil {
			symlinkOrSkip(t, filepath.Join("..data", k), filepath.Join(src, k))
		}
	}
	if old != "" {
		if err := os.RemoveAll(filepath.Join(src, old)); err != nil {
			t.Fatal(err)
		}
	}
}

// encodeKeys is what the assembly puts in the ConfigMap for files.
func encodeKeys(t *testing.T, files map[string]string) map[string]string {
	t.Helper()
	rels := make([]string, 0, len(files))
	for rel := range files {
		rels = append(rels, rel)
	}
	if bad := confdmount.CheckSet(rels); len(bad) > 0 {
		t.Fatalf("fixture breaks the encoding: %v", bad)
	}
	keys := map[string]string{confdmount.MarkerKey: confdmount.MarkerValue + "\n"}
	for rel, body := range files {
		k, err := confdmount.EncodeKey(rel)
		if err != nil {
			t.Fatal(err)
		}
		keys[k] = body
	}
	return keys
}

// decodeView is everything the differential compares.
type decodeView struct {
	config       *ThresholdConfig
	series       []string
	mergedHashes map[string]string
	configHash   string
}

func viewOf(t *testing.T, m *ConfigManager) decodeView {
	t.Helper()
	var series []string
	for _, line := range strings.Split(scrapeBody(t, m), "\n") {
		// The tenant series; the manager's own gauges and the Go runtime's
		// carry timestamps and durations that differ between two managers.
		if !strings.Contains(line, `tenant="`) {
			continue
		}
		series = append(series, line)
	}
	sort.Strings(series)
	m.mu.RLock()
	defer m.mu.RUnlock()
	hashes := make(map[string]string, len(m.hierarchy.mergedHashes))
	for k, v := range m.hierarchy.mergedHashes {
		hashes[k] = v
	}
	c := m.config
	// The exported (served) fields; the unexported ones hold per-file notes
	// keyed by absolute path, which differ between two roots by design.
	served := &ThresholdConfig{Defaults: c.Defaults, OptionalOverrides: c.OptionalOverrides,
		Dimensions: c.Dimensions, StateFilters: c.StateFilters, Tenants: c.Tenants,
		Profiles: c.Profiles, MaxMetricsPerTenant: c.MaxMetricsPerTenant}
	return decodeView{config: served, series: series, mergedHashes: hashes, configHash: m.lastHash}
}

func sameView(t *testing.T, what string, tree, decoded decodeView) {
	t.Helper()
	// Printed, not DeepEqual: an unset default is NaN, and NaN != NaN.
	if a, b := fmt.Sprintf("%+v", *tree.config), fmt.Sprintf("%+v", *decoded.config); a != b {
		t.Errorf("%s: served config differs\ntree:    %s\ndecoded: %s", what, a, b)
	}
	if !reflect.DeepEqual(tree.series, decoded.series) {
		t.Errorf("%s: /metrics series differ\ntree:\n%s\ndecoded:\n%s", what,
			strings.Join(tree.series, "\n"), strings.Join(decoded.series, "\n"))
	}
	if !reflect.DeepEqual(tree.mergedHashes, decoded.mergedHashes) {
		t.Errorf("%s: merged_hash differs\ntree:    %v\ndecoded: %v", what, tree.mergedHashes, decoded.mergedHashes)
	}
	if tree.configHash != decoded.configHash {
		t.Errorf("%s: config_hash differs: tree %s, decoded %s", what, tree.configHash, decoded.configHash)
	}
}

func newQuietManager(t *testing.T, m *ConfigManager) (*ConfigManager, *bytes.Buffer) {
	t.Helper()
	fresh, _ := freshMetrics(t)
	var buf bytes.Buffer
	m.SetMetrics(fresh)
	m.SetLogger(log.New(&buf, "", 0))
	t.Cleanup(m.Close)
	return m, &buf
}

func TestDecodedMount_ServesWhatTheTreeServes(t *testing.T) {
	t.Parallel()
	base := t.TempDir()
	treeDir := filepath.Join(base, "tree")
	mount := filepath.Join(base, "mount")
	decodeDir := filepath.Join(base, "decoded")
	if err := os.MkdirAll(mount, 0o755); err != nil {
		t.Fatal(err)
	}
	writeTree(t, treeDir, decodeFixture("60"))
	kubeletConfigMapMount(t, mount, "2026_12_02_00_00_00.1", encodeKeys(t, decodeFixture("60")))

	tree, _ := newQuietManager(t, NewConfigManager(treeDir, WithDebounce(0)))
	dec, decLog := newQuietManager(t, NewConfigManager(decodeDir, WithDecodeFrom(mount), WithDebounce(0)))
	if err := tree.Load(); err != nil {
		t.Fatalf("tree Load: %v", err)
	}
	if err := dec.Load(); err != nil {
		t.Fatalf("decoded Load: %v\nlog:\n%s", err, decLog.String())
	}
	before := viewOf(t, tree)
	// Anti-vacuity: the subtree default reached the subtree tenants only.
	if got := before.config.Tenants["t-fin"]["cpu_pct"].Default; got != "60" {
		t.Fatalf("tree serves t-fin cpu_pct %q, want the fin/ subtree's 60 (fixture broken)", got)
	}
	if _, sub := before.config.Tenants["t-root"]["cpu_pct"]; sub || before.config.Defaults["cpu_pct"] != 70 {
		t.Fatalf("t-root should serve the root default 70 (got override %v, root %v; fixture broken)",
			sub, before.config.Defaults["cpu_pct"])
	}
	if before.mergedHashes["t-fin"] == "" {
		t.Fatal("no merged_hash for t-fin (fixture not hierarchical)")
	}
	sameView(t, "after Load", before, viewOf(t, dec))

	// Hot reload: the subtree default changes, a tenant moves directory, one
	// is removed — on disk for the tree, through a `..data` swap for the mount.
	next := decodeFixture("40")
	delete(next, "fin/eu/t-fin-eu.yaml")
	next["ops/eu/t-fin-eu.yaml"] = "tenants:\n  t-fin-eu: {}\n"
	if err := os.RemoveAll(filepath.Join(treeDir, "fin", "eu")); err != nil {
		t.Fatal(err)
	}
	writeTree(t, treeDir, next)
	kubeletConfigMapMount(t, mount, "2026_12_02_00_01_00.2", encodeKeys(t, next))

	tree.tickOnce()
	dec.tickOnce()
	after := viewOf(t, tree)
	if got := after.config.Tenants["t-fin"]["cpu_pct"].Default; got != "40" {
		t.Fatalf("tree serves t-fin cpu_pct %q after the reload, want 40 (harness saw no reload)", got)
	}
	if v, sub := after.config.Tenants["t-fin-eu"]["cpu_pct"]; sub {
		t.Fatalf("t-fin-eu, now under ops/, still carries a subtree cpu_pct %+v", v)
	}
	sameView(t, "after a `..data` swap", after, viewOf(t, dec))
	if _, err := os.Stat(filepath.Join(decodeDir, "fin", "eu")); !errors.Is(err, os.ErrNotExist) {
		t.Errorf("the decode directory kept fin/eu after the mount dropped it: %v", err)
	}
}

// A reload holds reloadMu from its walk to its last deferred read; the watch
// tick's decode takes the same lock, so a `..data` swap that lands while a
// reload runs is not written into the tree under it — the reload's deferred
// reads see the generation its walk saw.
func TestDecodedMount_TickDoesNotRewriteTheTreeUnderARunningReload(t *testing.T) {
	t.Parallel()
	base := t.TempDir()
	mount := filepath.Join(base, "mount")
	decodeDir := filepath.Join(base, "decoded")
	if err := os.MkdirAll(mount, 0o755); err != nil {
		t.Fatal(err)
	}
	kubeletConfigMapMount(t, mount, "g1", encodeKeys(t, decodeFixture("60")))
	m, _ := newQuietManager(t, NewConfigManager(decodeDir, WithDecodeFrom(mount), WithDebounce(0)))
	if err := m.Load(); err != nil {
		t.Fatal(err)
	}
	kubeletConfigMapMount(t, mount, "g2", encodeKeys(t, decodeFixture("40")))

	finDefaults := filepath.Join(decodeDir, "fin", "_defaults.yaml")
	var inReload []byte
	tickDone := make(chan error, 1)
	ranDuringReload := false
	m.SetBeforeReloadCommitForTest(func() {
		// Inside the g2 reload: g3 arrives and the next tick runs.
		kubeletConfigMapMount(t, mount, "g3", encodeKeys(t, decodeFixture("20")))
		go func() {
			_, _, err := m.detectChange()
			tickDone <- err
		}()
		select {
		case err := <-tickDone:
			// Put the result back: the check after the reload reads it.
			tickDone <- err
			ranDuringReload = true
		case <-time.After(300 * time.Millisecond):
		}
		inReload, _ = os.ReadFile(finDefaults)
	})
	m.triggerDebouncedReload(ReloadReasonSource) // window 0: synchronous, under reloadMu
	m.SetBeforeReloadCommitForTest(nil)

	if ranDuringReload {
		t.Fatal("the tick's decode ran while a reload held the tree")
	}
	if !strings.Contains(string(inReload), "cpu_pct: 40") {
		t.Fatalf("inside the g2 reload the tree held %q, want g2's subtree default (40)", inReload)
	}
	if err := <-tickDone; err != nil {
		t.Fatalf("the waiting tick failed: %v", err)
	}
	if b, _ := os.ReadFile(finDefaults); !strings.Contains(string(b), "cpu_pct: 20") {
		t.Fatalf("after the reload the tick decoded %q, want g3 (20)", b)
	}
	if got := m.GetConfig().Tenants["t-fin"]["cpu_pct"].Default; got != "40" {
		t.Fatalf("the g2 reload committed t-fin cpu_pct %q, want 40", got)
	}
}

// Without -config-decode-dir an encoded mount is refused by name — at load,
// and on the watch path (the previous config keeps serving) — instead of
// being read as flat files called `fin..us..t-fin.yaml`.
func TestEncodedMount_RefusedWithoutDecode(t *testing.T) {
	t.Parallel()
	mount := t.TempDir()
	kubeletConfigMapMount(t, mount, "g1", encodeKeys(t, decodeFixture("60")))
	m, _ := newQuietManager(t, NewConfigManager(mount, WithDebounce(0)))
	var ere *confdmount.EncodedRootError
	if err := m.Load(); !errors.As(err, &ere) {
		t.Fatalf("Load of an encoded mount: %v, want an EncodedRootError", err)
	}

	// A flat mount that later turns into an encoded one: the tick refuses
	// it and the flat config keeps serving.
	flat := t.TempDir()
	kubeletConfigMapMount(t, flat, "g1", map[string]string{"t-root.yaml": "tenants:\n  t-root:\n    cpu_pct: \"50\"\n"})
	f, _ := newQuietManager(t, NewConfigManager(flat, WithDebounce(0)))
	if err := f.Load(); err != nil {
		t.Fatal(err)
	}
	kubeletConfigMapMount(t, flat, "g2", encodeKeys(t, decodeFixture("60")))
	if _, _, err := f.detectChange(); !errors.As(err, &ere) {
		t.Fatalf("detectChange on an encoded mount: %v, want an EncodedRootError", err)
	}
	f.tickOnce()
	if got := f.GetConfig().Tenants["t-root"]["cpu_pct"].Default; got != "50" {
		t.Fatalf("the refused mount replaced the served config: t-root cpu_pct %q", got)
	}
	// Counted under its own reason, not as a missing directory.
	assertOnlyScanFailure(t, f.getMetrics(), scrape.ScanFailureReasonEncodedMount, 1)
}

// assertOnlyScanFailure: scan_failures{want} is n and every other reason is
// 0 — the failure is told apart from the rest of the closed set.
func assertOnlyScanFailure(t *testing.T, cm *configMetrics, want string, n float64) {
	t.Helper()
	for _, r := range scrape.ScanFailureReasons {
		exp := 0.0
		if r == want {
			exp = n
		}
		if got := scanFailures(cm, r); got != exp {
			t.Errorf("scan_failures{%s} = %v, want %v", r, got, exp)
		}
	}
}

// A key that breaks the encoding fails the reload and keeps the previous
// decode (and config) in place.
func TestDecodedMount_BadKeyKeepsThePreviousTree(t *testing.T) {
	t.Parallel()
	base := t.TempDir()
	mount := filepath.Join(base, "mount")
	decodeDir := filepath.Join(base, "decoded")
	if err := os.MkdirAll(mount, 0o755); err != nil {
		t.Fatal(err)
	}
	kubeletConfigMapMount(t, mount, "g1", encodeKeys(t, decodeFixture("60")))
	m, _ := newQuietManager(t, NewConfigManager(decodeDir, WithDecodeFrom(mount), WithDebounce(0)))
	if err := m.Load(); err != nil {
		t.Fatal(err)
	}
	bad := encodeKeys(t, decodeFixture("40"))
	bad["fin...x.yaml"] = "tenants:\n  t-x: {}\n" // `fin` / `.x.yaml`: undecodable
	kubeletConfigMapMount(t, mount, "g2", bad)
	if _, _, err := m.detectChange(); err == nil {
		t.Fatal("an undecodable key was accepted")
	}
	m.tickOnce()
	if got := m.GetConfig().Tenants["t-fin"]["cpu_pct"].Default; got != "60" {
		t.Fatalf("t-fin cpu_pct %q after a refused generation, want the previous 60", got)
	}
	// The tick counts it as mount_decode, and so does a reload that
	// was already scheduled when the bad generation appeared.
	assertOnlyScanFailure(t, m.getMetrics(), scrape.ScanFailureReasonMountDecode, 1)
	_, _, err := m.diffAndReload()
	var mde *mountDecodeError
	if !errors.As(err, &mde) {
		t.Fatalf("reload scan on an undecodable mount: %v, want a mountDecodeError", err)
	}
	assertOnlyScanFailure(t, m.getMetrics(), scrape.ScanFailureReasonMountDecode, 2)
	if b, _ := os.ReadFile(filepath.Join(decodeDir, "fin", "_defaults.yaml")); !strings.Contains(string(b), "cpu_pct: 60") {
		t.Fatalf("the decode directory changed on a refused generation: %q", b)
	}
}

// The mount itself gone (or not a directory) in decode mode is what
// the plain walk calls walk_error — not mount_decode, which is for keys that
// break the encoding — and the previous config keeps serving.
func TestDecodedMount_MissingMountIsAWalkError(t *testing.T) {
	t.Parallel()
	for name, replace := range map[string]func(t *testing.T, mount string){
		"removed": func(t *testing.T, mount string) {
			t.Helper()
		},
		"a file": func(t *testing.T, mount string) {
			t.Helper()

			if err := os.WriteFile(mount, []byte("x"), 0o644); err != nil {
				t.Fatal(err)
			}
		},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			base := t.TempDir()
			mount := filepath.Join(base, "mount")
			if err := os.MkdirAll(mount, 0o755); err != nil {
				t.Fatal(err)
			}
			kubeletConfigMapMount(t, mount, "g1", encodeKeys(t, decodeFixture("60")))
			m, _ := newQuietManager(t, NewConfigManager(filepath.Join(base, "decoded"), WithDecodeFrom(mount), WithDebounce(0)))
			if err := m.Load(); err != nil {
				t.Fatal(err)
			}
			if err := os.RemoveAll(mount); err != nil {
				t.Fatal(err)
			}
			replace(t, mount)
			var mre *confdmount.MountRootError
			if _, _, err := m.detectChange(); !errors.As(err, &mre) || !mre.Missing {
				t.Fatalf("detectChange on a missing mount: %v, want a Missing MountRootError", err)
			}
			m.tickOnce()
			if got := m.GetConfig().Tenants["t-fin"]["cpu_pct"].Default; got != "60" {
				t.Fatalf("t-fin cpu_pct %q after the mount went away, want the previous 60", got)
			}
			assertOnlyScanFailure(t, m.getMetrics(), scrape.ScanFailureReasonWalkError, 1)
		})
	}
}

// A mount that exists but cannot be listed is root_unreadable, as in
// plain mode. chmod does not stop root, so this runs only as non-root (CI).
func TestDecodedMount_UnlistableMountIsRootUnreadable(t *testing.T) {
	t.Parallel()
	if os.Geteuid() == 0 {
		t.Skip("running as root: chmod does not stop root")
	}
	base := t.TempDir()
	mount := filepath.Join(base, "mount")
	if err := os.MkdirAll(mount, 0o755); err != nil {
		t.Fatal(err)
	}
	kubeletConfigMapMount(t, mount, "g1", encodeKeys(t, decodeFixture("60")))
	m, _ := newQuietManager(t, NewConfigManager(filepath.Join(base, "decoded"), WithDecodeFrom(mount), WithDebounce(0)))
	if err := m.Load(); err != nil {
		t.Fatal(err)
	}
	if err := os.Chmod(mount, 0); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = os.Chmod(mount, 0o755) })
	var mre *confdmount.MountRootError
	if _, _, err := m.detectChange(); !errors.As(err, &mre) || mre.Missing {
		t.Fatalf("detectChange on an unlistable mount: %v, want a MountRootError that is not Missing", err)
	}
	m.tickOnce()
	if got := m.GetConfig().Tenants["t-fin"]["cpu_pct"].Default; got != "60" {
		t.Fatalf("t-fin cpu_pct %q after the mount became unlistable, want the previous 60", got)
	}
	assertOnlyScanFailure(t, m.getMetrics(), scrape.ScanFailureReasonRootUnreadable, 1)
}
