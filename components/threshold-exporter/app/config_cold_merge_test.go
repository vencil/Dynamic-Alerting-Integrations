package main

// #1978: a hierarchical cold load (populateHierarchyStateFrom) merges from
// the scan's own bytes and parses each defaults file once, instead of
// recomputeMergedHash's per-tenant re-read and re-parse of the tenant file
// and its whole chain. These tests pin that the change is invisible: the
// same merged_hash for every tenant, the same parsedDefaults cache, and the
// same parse-failure signal (metric + ERROR log + per-tenant skip) as the
// recomputeMergedHash path it replaced — which stays the debounced path's
// and is used here as the oracle.

import (
	"errors"
	"os"
	"path/filepath"
	"reflect"
	"sort"
	"strconv"
	"strings"
	"testing"

	promtest "github.com/prometheus/client_golang/prometheus/testutil"

	"github.com/vencil/threshold-exporter/pkg/config"
)

// coldMergeFixtures are trees that exercise every input shape the cold merge
// reads. Each is a map rel-path → content.
func coldMergeFixtures() map[string]map[string]string {
	return map[string]map[string]string{
		// Four-level chain, a subtree override of a scheduled value, an
		// empty-body tenant, `_metadata` (never inherited) and a reserved
		// key deleted by an explicit null.
		"multi-level": {
			"_defaults.yaml":       "defaults:\n  cpu: 80\n  mem: 85\n  _routing:\n    receiver: root\n",
			"a/_defaults.yaml":     "defaults:\n  cpu: 70\n  _metadata:\n    owner: team-a\n",
			"a/b/_defaults.yaml":   "defaults:\n  mem:\n    default: \"90\"\n    overrides:\n      - window: \"22:00-06:00\"\n        value: \"95\"\n",
			"a/b/c/_defaults.yaml": "defaults:\n  disk: 60\n",
			"a/b/c/t-deep.yaml":    "tenants:\n  t-deep:\n    cpu: \"65\"\n    _routing: null\n",
			"a/b/t-mid.yaml":       "tenants:\n  t-mid:\n",
			"t-root.yaml":          "tenants:\n  t-root:\n    cpu: \"50\"\n",
		},
		// One tenant file declaring several tenants; a `.yml` tenant file; a
		// case-variant carrier; a `.yaml`/`.yml` carrier pair in one
		// directory (one is selected, both are cached in parsedDefaults).
		"shapes": {
			"_defaults.yaml":       "defaults:\n  cpu: 80\n",
			"x/_Defaults.YAML":     "defaults:\n  cpu: 75\n",
			"x/multi.yaml":         "tenants:\n  m-1:\n    mem: \"10\"\n  m-2:\n    mem: \"20\"\n  m-3:\n",
			"y/_defaults.yaml":     "defaults:\n  cpu: 71\n",
			"y/_defaults.yml":      "defaults:\n  cpu: 72\n",
			"y/t-yml.yml":          "tenants:\n  t-yml:\n    disk: \"5\"\n",
			"z/_defaults.yaml":     "",
			"z/t-empty-chain.yaml": "tenants:\n  t-empty-chain:\n    cpu: \"1\"\n",
			// Whitespace with a tab: YAML rejects it, so t-ws's merge fails,
			// while parseDefaultsBytes caches it as an empty map without
			// parsing (its TrimSpace short-cut) — both halves must survive.
			"w/_defaults.yaml": "   \n\t\n",
			"w/t-ws.yaml":      "tenants:\n  t-ws:\n    cpu: \"2\"\n",
			"v/_defaults.yaml": "# comment only\n",
			"v/t-comment.yaml": "tenants:\n  t-comment:\n    cpu: \"3\"\n",
			"u/_defaults.yaml": "cpu: 33\nmem: 44\n", // no `defaults:` wrapper
			"u/t-bare.yaml":    "tenants:\n  t-bare:\n    cpu: \"4\"\n",
		},
		// A broken subtree defaults file (its tenants' merges fail), a
		// broken tenant file (the walker drops it), and a healthy sibling.
		"broken": {
			"_defaults.yaml":         "defaults:\n  cpu: 80\n",
			"bad/_defaults.yaml":     "defaults:\n  cpu: {unclosed-brace\n",
			"bad/t-under-bad.yaml":   "tenants:\n  t-under-bad:\n    cpu: \"1\"\n  t-under-bad-2:\n",
			"bad/deep/t-deeper.yaml": "tenants:\n  t-deeper:\n    cpu: \"2\"\n",
			"good/t-good.yaml":       "tenants:\n  t-good:\n    cpu: \"3\"\n",
			"good/t-broken.yaml":     "tenants:\n  t-broken: [unclosed\n",
		},
	}
}

func writeColdMergeFixture(t *testing.T, files map[string]string) string {
	t.Helper()
	root := t.TempDir()
	for rel, content := range files {
		writeFile(t, filepath.Join(root, filepath.FromSlash(rel)), content)
	}
	return root
}

// coldLoaded runs a cold load with its own metrics and a discarded-to-buffer
// logger, and returns the manager.
func coldLoaded(t *testing.T, root string) *ConfigManager {
	t.Helper()
	fresh, _ := freshMetrics(t)
	logger, _ := newTestLogger()
	mgr := NewConfigManager(root)
	mgr.SetMetrics(fresh)
	mgr.SetLogger(logger)
	if err := mgr.fullDirLoad(); err != nil {
		t.Fatalf("fullDirLoad: %v", err)
	}
	return mgr
}

// assertColdStateMatchesRecompute checks mgr's installed hierarchy state
// against the recomputeMergedHash / parseDefaultsBytes oracle, which re-reads
// every file from disk. It returns how many tenants carry a hash, so callers
// can refuse a vacuous comparison.
func assertColdStateMatchesRecompute(t *testing.T, mgr *ConfigManager) int {
	t.Helper()
	mgr.mu.RLock()
	sources := mgr.hierarchy.tenantSources
	got := mgr.hierarchy.mergedHashes
	graph := mgr.hierarchy.graph
	gotParsed := mgr.hierarchy.parsedDefaults
	mgr.mu.RUnlock()
	if graph == nil {
		t.Fatal("no inheritance graph installed")
	}

	withhold := builtinWithheldOn(t, mgr.path) // #3832
	oracle := NewConfigManager(mgr.path)
	oracleMetrics, _ := freshMetrics(t)
	oracleLog, _ := newTestLogger()
	oracle.SetMetrics(oracleMetrics)
	oracle.SetLogger(oracleLog)

	tids := make([]string, 0, len(sources))
	for tid := range sources {
		tids = append(tids, tid)
	}
	sort.Strings(tids)
	for _, tid := range tids {
		want, werr := oracle.recomputeMergedHash(tid, sources[tid], graph.TenantDefaults[tid], config.TenantLayers{WithholdBuiltin: withhold})
		have, ok := got[tid]
		switch {
		case werr != nil && ok:
			t.Errorf("tenant %s: cold load installed merged_hash %s, recompute fails: %v", tid, have, werr)
		case werr == nil && !ok:
			t.Errorf("tenant %s: cold load installed no merged_hash, recompute gives %s", tid, want)
		case werr == nil && have != want:
			t.Errorf("tenant %s: cold merged_hash %s != recompute %s", tid, have, want)
		}
	}
	for tid := range got {
		if _, ok := sources[tid]; !ok {
			t.Errorf("merged_hash installed for %s, which has no source", tid)
		}
	}

	// parsedDefaults: every defaults file the tree holds, in
	// parseDefaultsBytes' shape; a file that fails to parse is absent.
	wantParsed := map[string]map[string]any{}
	_ = filepath.WalkDir(mgr.path, func(p string, d os.DirEntry, err error) error {
		if err != nil || d.IsDir() || !strings.HasPrefix(d.Name(), "_") {
			return nil
		}
		b, rerr := os.ReadFile(p)
		if rerr != nil {
			t.Fatalf("read %s: %v", p, rerr)
		}
		if parsed, perr := config.ParseDefaultsBytes(b); perr == nil {
			wantParsed[p] = parsed
		}
		return nil
	})
	// The manager keys by the scan's absolute path under the resolved root.
	gotByPath := map[string]map[string]any{}
	for p, v := range gotParsed {
		gotByPath[p] = v
	}
	if len(gotByPath) != len(wantParsed) {
		t.Errorf("parsedDefaults has %d files, want %d: got %v", len(gotByPath), len(wantParsed), parsedDefaultsKeys(gotByPath))
	}
	for p, want := range wantParsed {
		resolved := p
		if r, err := filepath.EvalSymlinks(p); err == nil {
			resolved = r
		}
		have, ok := gotByPath[resolved]
		if !ok {
			t.Errorf("parsedDefaults lacks %s", resolved)
			continue
		}
		if !reflect.DeepEqual(have, want) {
			t.Errorf("parsedDefaults[%s] = %#v, want %#v", resolved, have, want)
		}
	}
	return len(got)
}

func parsedDefaultsKeys(m map[string]map[string]any) []string {
	out := make([]string, 0, len(m))
	for k := range m {
		out = append(out, k)
	}
	sort.Strings(out)
	return out
}

// TestColdLoadMergedHashesMatchRecompute is the byte-identity pin of #1978:
// every tenant's cold-load merged_hash equals the one recomputeMergedHash
// (the pre-#1978 cold path, still the debounced path) derives from disk —
// over the hand-written shape fixtures and the 1000-tenant-shaped bench
// fixture at a smaller size — and a merge that fails on one path fails on
// the other. It also runs a second, WARM fullDirLoad on each manager: that
// scan carries every file (same hash as the prior), so the cold merge has no
// scan bytes and reads the files itself — the fallback branch.
func TestColdLoadMergedHashesMatchRecompute(t *testing.T) {
	t.Parallel()
	cases := coldMergeFixtures()
	names := make([]string, 0, len(cases)+1)
	for n := range cases {
		names = append(names, n)
	}
	sort.Strings(names)
	names = append(names, "bench-fixture-150")

	minHashed := map[string]int{
		"multi-level":       3,
		"shapes":            7, // 8 tenants; t-ws fails (see w/_defaults.yaml)
		"broken":            1, // t-good only
		"bench-fixture-150": 150,
	}
	for _, name := range names {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			var root string
			if name == "bench-fixture-150" {
				root = t.TempDir()
				if err := writeHierarchicalBenchFixtureContent(root, 150); err != nil {
					t.Fatal(err)
				}
			} else {
				root = writeColdMergeFixture(t, cases[name])
			}
			mgr := coldLoaded(t, root)
			n := assertColdStateMatchesRecompute(t, mgr)
			if n < minHashed[name] {
				t.Fatalf("only %d tenants hashed, want >= %d — the comparison would be near-vacuous", n, minHashed[name])
			}

			mgr.mu.RLock()
			first := mgr.hierarchy.mergedHashes
			mgr.mu.RUnlock()

			// Warm: the prior makes every file's bytes unavailable from
			// the scan (same hash → TreeFile.Data nil).
			if err := mgr.fullDirLoad(); err != nil {
				t.Fatalf("warm fullDirLoad: %v", err)
			}
			mgr.mu.RLock()
			tree := mgr.flat.tree
			second := mgr.hierarchy.mergedHashes
			mgr.mu.RUnlock()
			for rel, f := range tree.Files {
				if f.Data != nil {
					t.Fatalf("warm scan still holds bytes for %s — the fallback branch is not exercised", rel)
				}
			}
			if !reflect.DeepEqual(first, second) {
				t.Errorf("warm fullDirLoad changed merged hashes:\n cold %v\n warm %v", first, second)
			}
			assertColdStateMatchesRecompute(t, mgr)
		})
	}
}

// TestColdMergedHashMatchesRecomputeOnEveryError drives coldMergedHash and
// recomputeMergedHash directly with inputs the walker would never let reach
// the cold load (a tenant file that does not parse, a tenant absent from its
// file, an unreadable chain entry behind a broken one) and requires the same
// hash-or-error text and the same parse-failure counts from both.
func TestColdMergedHashMatchesRecomputeOnEveryError(t *testing.T) {
	t.Parallel()
	root := t.TempDir()
	good := filepath.Join(root, "_defaults.yaml")
	bad := filepath.Join(root, "bad", "_defaults.yaml")
	missing := filepath.Join(root, "gone", "_defaults.yaml")
	writeFile(t, good, "defaults:\n  cpu: 80\n")
	writeFile(t, bad, "defaults:\n  cpu: {unclosed\n")
	okTenant := filepath.Join(root, "t.yaml")
	brokenTenant := filepath.Join(root, "broken.yaml")
	writeFile(t, okTenant, "tenants:\n  t1:\n    cpu: \"5\"\n")
	writeFile(t, brokenTenant, "tenants:\n  t1: [unclosed\n")

	cases := []struct {
		name   string
		tid    string
		tenant string
		chain  []string
	}{
		{"ok", "t1", okTenant, []string{good}},
		{"ok-no-chain", "t1", okTenant, nil},
		{"broken-defaults-first", "t1", okTenant, []string{bad, good}},
		{"broken-defaults-second", "t1", okTenant, []string{good, bad}},
		{"broken-tenant", "t1", brokenTenant, []string{good}},
		{"broken-tenant-and-defaults", "t1", brokenTenant, []string{bad}},
		{"tenant-not-in-file", "t-nope", okTenant, []string{good}},
		{"unreadable-after-broken", "t1", okTenant, []string{bad, missing}},
		{"unreadable-tenant", "t1", filepath.Join(root, "absent.yaml"), []string{good}},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			oracleMetrics, _ := freshMetrics(t)
			oracleLog, oracleBuf := newTestLogger()
			oracle := NewConfigManager(root)
			oracle.SetMetrics(oracleMetrics)
			oracle.SetLogger(oracleLog)
			wantHash, wantErr := oracle.recomputeMergedHash(tc.tid, tc.tenant, tc.chain, config.TenantLayers{})

			coldMetrics, _ := freshMetrics(t)
			coldLog, coldBuf := newTestLogger()
			cold := NewConfigManager(root)
			cold.SetMetrics(coldMetrics)
			cold.SetLogger(coldLog)
			// No scan bytes → every input goes through the read fallback;
			// then the same again with the bytes pre-seeded, the cold
			// load's normal case.
			for _, seeded := range []bool{false, true} {
				in := &coldMergeInputs{data: map[string][]byte{}, defaults: map[string]*coldDefaultsEntry{}}
				if seeded {
					for _, p := range append([]string{tc.tenant}, tc.chain...) {
						if b, err := os.ReadFile(p); err == nil {
							in.data[p] = b
						}
					}
				}
				gotHash, gotErr := cold.coldMergedHash(tc.tid, tc.tenant, tc.chain, in, config.TenantLayers{})
				if gotHash != wantHash {
					t.Errorf("seeded=%v: hash %q, recompute %q", seeded, gotHash, wantHash)
				}
				if (gotErr == nil) != (wantErr == nil) || (gotErr != nil && gotErr.Error() != wantErr.Error()) {
					t.Errorf("seeded=%v: err %v, recompute %v", seeded, gotErr, wantErr)
				}
				if wantErr != nil && errors.Is(wantErr, os.ErrNotExist) != errors.Is(gotErr, os.ErrNotExist) {
					t.Errorf("seeded=%v: errors.Is(ErrNotExist) differs: %v vs %v", seeded, gotErr, wantErr)
				}
			}
			// Both seeded and unseeded ran on `cold`, so its counters and
			// log hold exactly twice the oracle's.
			for _, base := range []string{"_defaults.yaml", "broken.yaml", "t.yaml"} {
				w := promtest.ToFloat64(oracleMetrics.parseFailures.WithLabelValues(base))
				g := promtest.ToFloat64(coldMetrics.parseFailures.WithLabelValues(base))
				if g != 2*w {
					t.Errorf("parse_failure{%s}: cold %v, want 2 × recompute %v", base, g, w)
				}
			}
			if want := oracleBuf.String() + oracleBuf.String(); coldBuf.String() != want {
				t.Errorf("log differs:\n cold:\n%s\n recompute (×2):\n%s", coldBuf.String(), want)
			}
		})
	}
}

// TestColdLoadBrokenDefaultsKeepsItsSignal pins the observability contract
// of a broken subtree `_defaults.yaml` on a COLD load exactly (the older
// TestRecomputeMergedHash_DefaultsParseFailureEmitsErrorAndMetric asserts
// >= 1): one ERROR line naming the file and chain index per dependent
// tenant, one logMergeSkip WARN per dependent tenant, a parse-failure
// increment per dependent tenant plus the flat plane's own one for the
// nested file, the parsedDefaults WARN, and the healthy tenant untouched.
// The numbers are the ones the pre-#1978 path produced on the same tree.
func TestColdLoadBrokenDefaultsKeepsItsSignal(t *testing.T) {
	t.Parallel()
	root := writeColdMergeFixture(t, map[string]string{
		"_defaults.yaml":       "defaults:\n  cpu: 80\n",
		"team/_defaults.yaml":  "defaults:\n  cpu: {unclosed-brace\n",
		"team/pair.yaml":       "tenants:\n  t-1:\n    cpu: \"1\"\n  t-2:\n    cpu: \"2\"\n",
		"other/t-healthy.yaml": "tenants:\n  t-healthy:\n    cpu: \"3\"\n",
	})
	fresh, _ := freshMetrics(t)
	logger, buf := newTestLogger()
	mgr := NewConfigManager(root)
	mgr.SetMetrics(fresh)
	mgr.SetLogger(logger)
	if err := mgr.Load(); err != nil {
		t.Fatalf("Load: %v", err)
	}
	logs := buf.String()

	for _, tid := range []string{"t-1", "t-2"} {
		assertLogLineWith(t, logs, "for tenant="+tid+":",
			"ERROR: skip unparseable defaults/profiles file",
			filepath.Join("team", "_defaults.yaml"), "(chain index 1)")
		assertLogLineWith(t, logs, "skipping merged_hash for tenant="+tid+" ",
			"WARN:", "(initial-hierarchy-scan)", "parse defaults[1]:")
	}
	if n := len(logLinesWith(logs, "(chain index")); n != 2 {
		t.Errorf("%d per-tenant ERROR lines, want 2 (one per dependent tenant); log:\n%s", n, logs)
	}
	if n := len(logLinesWith(logs, "skipping merged_hash")); n != 2 {
		t.Errorf("%d logMergeSkip lines, want 2; log:\n%s", n, logs)
	}
	assertLogLineWith(t, logs, "parsedDefaults cache: parse", "WARN:", filepath.Join("team", "_defaults.yaml"))
	if got := promtest.ToFloat64(fresh.parseFailures.WithLabelValues("_defaults.yaml")); got != 3 {
		t.Errorf("parse_failure{_defaults.yaml} = %v, want 3 (2 dependent tenants + the flat plane's nested probe)", got)
	}

	mgr.mu.RLock()
	hashes := mgr.hierarchy.mergedHashes
	parsed := mgr.hierarchy.parsedDefaults
	mgr.mu.RUnlock()
	if _, ok := hashes["t-healthy"]; !ok || len(hashes) != 1 {
		t.Errorf("merged hashes = %v, want exactly t-healthy", hashes)
	}
	if len(parsed) != 1 {
		t.Errorf("parsedDefaults = %v, want only the root file", parsed)
	}
}

// TestReloadBrokenNestedDefaultsKeepsItsFlatPlaneCount is the RELOAD twin of
// TestColdLoadBrokenDefaultsKeepsItsSignal (#2046): a nested `_defaults.yaml`
// that turns syntactically broken on an incremental reload must still cost
// the flat plane its own parse_failure increment
// (reportUnparseableNestedPlatformFile), on top of the hierarchy plane's one
// per dependent tenant. The control reload edits the same file but keeps it
// valid and must add 0 — so the broken-reload delta is attributable to the
// syntax damage, not to "the file changed".
//
// ⚠️ WHICH CALL SITE THIS REACHES. The tree has a carrier, so the watch
// path reloads it hierarchically (commitFlatFrom); and even on a flat tree
// `incrementalLoadFrom` redirects any nested key to `fullDirLoadFrom`
// (`anyNestedKey`). Either way the flat-plane probe that
// runs here is the one in pkg/config's flat build — `incrementalLoadFrom`'s
// own copy is unreachable today (see the comment on it). ⛔ MEASURED: passing
// nil metrics to the pkg/config probe drops this delta to +1 (red); passing
// nil at `incrementalLoadFrom`'s call site leaves it green, because that
// branch never runs. Removing the `anyNestedKey` redirect also leaves it
// green since #1577 (the carrier keeps the reload hierarchical); that
// redirect is pinned by TestConfigIdentity_IncrementalNestedRedirect.
//
// Content changes size on every write, so the scanner's hash sees them
// regardless of TreeScanMtimeGuard — no sleep or backdating is needed.
func TestReloadBrokenNestedDefaultsKeepsItsFlatPlaneCount(t *testing.T) {
	t.Parallel()
	root := writeColdMergeFixture(t, map[string]string{
		"_defaults.yaml":     "defaults:\n  mysql_connections: 80\n",
		"sub/_defaults.yaml": "defaults:\n  mysql_connections: 60\n",
		"sub/t-1.yaml":       "tenants:\n  t-1: {}\n",
	})
	nested := filepath.Join(root, "sub", "_defaults.yaml")
	fresh, _ := freshMetrics(t)
	logger, buf := newTestLogger()
	mgr := NewConfigManager(root)
	defer mgr.Close()
	mgr.SetMetrics(fresh)
	mgr.SetLogger(logger)
	if err := mgr.Load(); err != nil {
		t.Fatalf("Load: %v", err)
	}
	counter := func() float64 {
		return promtest.ToFloat64(fresh.parseFailures.WithLabelValues("_defaults.yaml"))
	}
	if got := counter(); got != 0 {
		t.Fatalf("healthy cold load: parse_failure{_defaults.yaml} = %v, want 0; log:\n%s", got, buf.String())
	}

	// Control: the file changes but stays valid.
	writeFile(t, nested, "defaults:\n  mysql_connections: 65\n# still valid\n")
	before := counter()
	if err := watchReload(mgr); err != nil {
		t.Fatalf("reload (valid edit): %v", err)
	}
	if d := counter() - before; d != 0 {
		t.Errorf("valid edit of the nested defaults: parse_failure{_defaults.yaml} +%v, want +0; log:\n%s", d, buf.String())
	}
	// Proof the control reload actually consumed the edit, so its +0 is not
	// a reload that never happened.
	if got, ok := seriesFor(t, mgr, "t-1", "mysql_connections"); !ok || got != 65 {
		t.Fatalf("after the valid edit t-1 emits %v (present=%v), want the edited subtree's 65", got, ok)
	}

	// Break it.
	buf.Reset()
	writeFile(t, nested, "defaults: [this is not a map\n")
	before = counter()
	if err := watchReload(mgr); err != nil {
		t.Fatalf("reload (broken edit): %v", err)
	}
	if d := counter() - before; d != 2 {
		t.Errorf("broken nested defaults on reload: parse_failure{_defaults.yaml} +%v, want +2 "+
			"(1 dependent tenant + the flat plane's nested probe); log:\n%s", d, buf.String())
	}
	// The path is %q-quoted since #2278 (a non-UTF-8 file name must not
	// reach the log raw), so the flat plane's line reads `file "<path>":`.
	assertLogLineWith(t, buf.String(), "ERROR: skip unparseable defaults/profiles file "+strconv.Quote(nested)+":")
}

// TestColdLoadMergesFromTheScanBytesAndParsesEachDefaultsFileOnce pins the
// optimisation itself, which the equality tests above cannot see (a cold
// load that re-read every file from disk, or re-parsed every defaults file
// per tenant, computes the same hashes). Every tenant file and every
// `_defaults.yaml` is rewritten AFTER the scan and BEFORE the merge: the
// installed hashes must still be those of the scanned bytes, no file may be
// read from disk, and each defaults file must be parsed exactly once.
func TestColdLoadMergesFromTheScanBytesAndParsesEachDefaultsFileOnce(t *testing.T) {
	t.Parallel()
	root := t.TempDir()
	if err := writeHierarchicalBenchFixtureContent(root, 300); err != nil {
		t.Fatal(err)
	}
	logger, _ := newTestLogger()
	scan, err := scanDirTree(root, nil, nil, logger)
	if err != nil {
		t.Fatalf("scan: %v", err)
	}
	graph := scan.InheritanceGraph()

	// The oracle's hashes, from disk while it still holds the scanned bytes.
	oracle := NewConfigManager(root)
	oracle.SetLogger(logger)
	want := map[string]string{}
	for tid, src := range scan.Tenants {
		h, herr := oracle.recomputeMergedHash(tid, src, graph.TenantDefaults[tid], config.TenantLayers{})
		if herr != nil {
			t.Fatalf("oracle %s: %v", tid, herr)
		}
		want[tid] = h
	}
	wantRootDefaults, err := config.ParseDefaultsBytes(scan.Files["_defaults.yaml"].Data)
	if err != nil {
		t.Fatal(err)
	}

	// Rewrite the tree under the scan. Each appended key lands in the
	// document's last mapping (the tenant body / the defaults block), so
	// every tenant's merged document changes.
	for _, f := range scan.Files {
		suffix := "    zz_after_scan: \"1\"\n"
		if f.IsDefaults {
			suffix = "  zz_after_scan: 1\n"
		}
		if werr := os.WriteFile(f.AbsPath, append(append([]byte{}, f.Data...), suffix...), 0o600); werr != nil {
			t.Fatal(werr)
		}
	}
	changed := 0
	for tid, src := range scan.Tenants {
		if h, _ := oracle.recomputeMergedHash(tid, src, graph.TenantDefaults[tid], config.TenantLayers{}); h != want[tid] {
			changed++
		}
	}
	if changed != len(scan.Tenants) {
		t.Fatalf("the rewrite changed %d of %d tenants' disk hashes — the test would not see a disk read", changed, len(scan.Tenants))
	}

	var diskReads []string
	parses := map[string]int{}
	in := newColdMergeInputs(scan)
	in.onDiskRead = func(p string) { diskReads = append(diskReads, p) }
	in.onParse = func(p string) { parses[p]++ }
	mgr := NewConfigManager(root)
	mgr.SetLogger(logger)
	mgr.populateHierarchyStateWith(scan, in)

	if len(diskReads) != 0 {
		t.Errorf("cold merge read %d file(s) from disk instead of the scan's bytes, e.g. %s", len(diskReads), diskReads[0])
	}
	if len(parses) != len(scan.Defaults) {
		t.Errorf("parsed %d defaults files, want every one of the %d the scan found", len(parses), len(scan.Defaults))
	}
	for p, n := range parses {
		if n != 1 {
			t.Errorf("%s parsed %d times, want once", p, n)
			break
		}
	}
	mgr.mu.RLock()
	got := mgr.hierarchy.mergedHashes
	gotRoot := mgr.hierarchy.parsedDefaults[scan.Files["_defaults.yaml"].AbsPath]
	mgr.mu.RUnlock()
	if !reflect.DeepEqual(got, want) {
		diff := 0
		for tid := range want {
			if got[tid] != want[tid] {
				diff++
			}
		}
		t.Errorf("%d of %d merged hashes are not those of the scanned bytes", diff, len(want))
	}
	if !reflect.DeepEqual(gotRoot, wantRootDefaults) {
		t.Errorf("parsedDefaults[root] = %v, want the scanned bytes' %v", gotRoot, wantRootDefaults)
	}
}

// recomputeMergedHash is recomputeMergedHashWith with a fresh
// tenantFilesOnce: one tenant's merged_hash with a read and parse of its own,
// the oracle the cold load and the parse-once paths are checked against.
func (m *ConfigManager) recomputeMergedHash(tenantID, tenantFile string, defaultsChain []string, layers config.TenantLayers) (string, error) {
	return m.recomputeMergedHashWith(tenantID, tenantFile, defaultsChain, layers, &tenantFilesOnce{})
}
