package config

// A tenant file is parsed once (ParseTenantDoc) and shared by every
// tenant it declares. These pin that the sharing is invisible: each tenant
// gets exactly what a parse of its own gave (result, errors, error types),
// and no tenant's merge — nor a caller writing into what it got back — can
// reach another merge taken from the same parse.

import (
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"path/filepath"
	"reflect"
	"sort"
	"strings"
	"testing"
)

// tenantDocTrees are the shapes one shared parse must survive: several
// tenants per file (empty body, nested maps, a scheduled value, `_metadata`,
// a reserved-key null), a defaults chain, the root platform files' per-tenant
// blocks and profiles, and several files per tree.
func tenantDocTrees() map[string]map[string]string {
	return map[string]map[string]string{
		"one-file-many-tenants": {
			"_defaults.yaml": "defaults:\n  cpu: 80\n  _routing:\n    receiver: root\n    group_by: [a, b]\n",
			"team/all.yaml": "tenants:\n" +
				"  t-1:\n    cpu: \"10\"\n    _routing:\n      receiver: own\n" +
				"  t-2:\n" +
				"  t-3:\n    mem:\n      default: \"90\"\n      overrides:\n        - window: \"22:00-06:00\"\n          value: \"95\"\n" +
				"  t-4:\n    _routing: null\n    _metadata:\n      owner: x\n" +
				"  t-5:\n    cpu: \"50\"\n",
		},
		"chain-many-files": {
			"_defaults.yaml":         "defaults:\n  cpu: 80\n  mem: 85\n",
			"a/_defaults.yaml":       "defaults:\n  cpu: 70\n  _metadata:\n    owner: a\n",
			"a/b/_defaults.yaml":     "defaults:\n  disk: 60\n",
			"a/b/pair.yaml":          "tenants:\n  t-1:\n    cpu: \"1\"\n  t-2:\n    disk: \"2\"\n",
			"a/trio.yaml":            "tenants:\n  t-3:\n  t-4:\n    mem: \"4\"\n  t-5:\n    cpu: \"5\"\n",
			"root-tenants.yaml":      "tenants:\n  t-6:\n    cpu: \"6\"\n  t-7:\n",
			"a/b/c/_defaults.yaml":   "defaults:\n  cpu: 11\n",
			"a/b/c/one-tenant.yaml":  "tenants:\n  t-8:\n    mem: \"8\"\n",
			"a/b/c/another-one.yaml": "tenants:\n  t-9:\n",
		},
		"platform-and-profiles": {
			"_defaults.yaml": "defaults:\n  cpu: 80\n  mem: 85\n" +
				"tenants:\n  t-1:\n    cpu: \"61\"\n    _silent_mode: warning\n  t-3:\n    mem: \"63\"\n",
			"_profiles.yaml": "profiles:\n  gold:\n    cpu: 40\n    disk: 41\n  bronze:\n    mem: 99\n",
			"all.yaml": "tenants:\n" +
				"  t-1:\n    _profile: gold\n    mem: \"1\"\n" +
				"  t-2:\n    _profile: bronze\n" +
				"  t-3:\n    _profile: gold\n    disk: \"3\"\n" +
				"  t-4:\n",
		},
	}
}

// TestScopeEffectiveSharedParseMatchesPerTenantResolve: ScopeEffective
// resolves every tenant through ONE resolver — one parse per tenant file,
// shared — while ResolveEffective builds a resolver (a fresh parse) per call.
// Every field of every tenant's EffectiveConfig must agree, including the
// guard-only TenantOverridesRaw / MergedConfig / MergedDefaults, which the
// per-tenant resolve builds here as ScopeEffective does (resolveWithGuard);
// ResolveEffective itself leaves those two nil.
func TestScopeEffectiveSharedParseMatchesPerTenantResolve(t *testing.T) {
	t.Parallel()
	for name, files := range tenantDocTrees() {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			dir := writePlatformTree(t, files)
			scoped, err := ScopeEffective(dir, dir, ScanOptions{}, fixedNow)
			if err != nil {
				t.Fatal(err)
			}
			if len(scoped.Tenants) < 4 {
				t.Fatalf("only %d tenants in scope — the comparison would be near-vacuous", len(scoped.Tenants))
			}
			tree, err := EffectiveTree(dir, nil, ScanOptions{}, fixedNow)
			if err != nil {
				t.Fatal(err)
			}
			whole := map[string]*EffectiveConfig{}
			for _, ec := range tree.Tenants {
				whole[ec.TenantID] = ec
			}
			for _, got := range scoped.Tenants {
				want, err := ResolveEffective(dir, got.TenantID, fixedNow)
				if err != nil {
					t.Fatalf("ResolveEffective(%s): %v", got.TenantID, err)
				}
				if want.MergedConfig != nil || want.MergedDefaults != nil {
					t.Errorf("tenant %s: ResolveEffective built the guard's maps", got.TenantID)
				}
				guarded := resolveWithGuard(t, dir, got.TenantID)
				bare := *guarded
				bare.MergedConfig, bare.MergedDefaults = nil, nil
				if !reflect.DeepEqual(&bare, want) {
					t.Errorf("tenant %s: resolveWithGuard is not ResolveEffective plus the guard's maps", got.TenantID)
				}
				want = guarded
				// The not-served tables are ResolveEffective's and
				// EffectiveTree's; the gate (ScopeEffective) names the
				// same keys, but reads no dropped chain file as empty, so
				// ChainParseFailed is theirs alone — compared against the
				// whole-tree answer, then left out below.
				if w := whole[got.TenantID]; w == nil || !reflect.DeepEqual(w.NotServed, want.NotServed) ||
					!reflect.DeepEqual(w.ChainParseFailed, want.ChainParseFailed) {
					t.Errorf("tenant %s: EffectiveTree and ResolveEffective name different not-served keys", got.TenantID)
				}
				want.ChainParseFailed = nil
				if !reflect.DeepEqual(got, want) {
					t.Errorf("tenant %s: shared parse\n %+v\nper-tenant parse\n %+v", got.TenantID, got, want)
				}
			}
		})
	}
}

// resolveWithGuard is ResolveEffective(dir, tenantID) — its own walk, its
// own resolver — with the guard's maps built (effectiveResolver.guard).
func resolveWithGuard(t *testing.T, dir, tenantID string) *EffectiveConfig {
	t.Helper()
	scan, err := ScanDirTree(dir, nil, nil, discardLogger)
	if err != nil {
		t.Fatal(err)
	}
	tenantFile, err := scan.Locate(tenantID)
	if err != nil {
		t.Fatal(err)
	}
	view, err := effectiveScanView(scan, tenantID, tenantFile)
	if err != nil {
		t.Fatal(err)
	}
	r := newEffectiveResolver(view)
	r.guard = true
	built, err := loadDirBuild(view, view.AbsRoot, discardLogger, discardLogger.Printf, fixedNow)
	if err != nil {
		t.Fatal(err)
	}
	readBuild(r, &built, false, fixedNow)
	ec, err := r.resolve(tenantID)
	if err != nil {
		t.Fatalf("resolve(%s): %v", tenantID, err)
	}
	return ec.AsWritten()
}

// TestEffectiveResolverParsesEachTenantFileOnce is the optimisation itself,
// which the equality test above cannot see: resolving every tenant of the
// tree through one resolver parses each tenant file exactly once.
func TestEffectiveResolverParsesEachTenantFileOnce(t *testing.T) {
	t.Parallel()
	dir := writePlatformTree(t, tenantDocTrees()["chain-many-files"])
	scan, err := ScanDirTree(dir, nil, nil, discardLogger)
	if err != nil {
		t.Fatal(err)
	}
	r := newEffectiveResolver(scan)
	parses := map[string]int{}
	r.onTenantParse = func(p string) { parses[p]++ }
	ids := make([]string, 0, len(scan.Tenants))
	for id := range scan.Tenants {
		ids = append(ids, id)
	}
	sort.Strings(ids)
	for _, id := range ids {
		if _, err := r.resolve(id); err != nil {
			t.Fatalf("resolve %s: %v", id, err)
		}
	}
	files := map[string]struct{}{}
	for _, p := range scan.Tenants {
		files[p] = struct{}{}
	}
	if len(ids) <= len(files) {
		t.Fatalf("%d tenants over %d files — no file declares two, the test would not see a re-parse", len(ids), len(files))
	}
	if len(parses) != len(files) {
		t.Errorf("parsed %d tenant files, want every one of the %d", len(parses), len(files))
	}
	for p, n := range parses {
		if n != 1 {
			t.Errorf("%s parsed %d times, want once", p, n)
		}
	}
}

// TestTenantDocIsolatesTenantsSharingOneParse is the isolation guarantee
// (TenantDoc: a deep copy of the tenant's block per merge). A caller that
// writes into what one merge returned — tenantRaw is exported as
// EffectiveConfig.TenantOverridesRaw — must not change any later merge taken
// from the same parse, of that tenant or another.
func TestTenantDocIsolatesTenantsSharingOneParse(t *testing.T) {
	t.Parallel()
	b := []byte("tenants:\n" +
		"  t-1:\n    cpu: \"10\"\n    _routing:\n      receiver: own\n      group_by: [a, b]\n" +
		"  t-2:\n    cpu: \"20\"\n")
	chain := [][]byte{[]byte("defaults:\n  cpu: 80\n  _routing:\n    receiver: root\n")}
	doc := ParseTenantDoc(b)

	for _, tid := range []string{"t-1", "t-2"} {
		first, err := computeEffectiveConfigDocDetailed(doc, tid, chain, nil, nil, true)
		if err != nil {
			t.Fatal(err)
		}
		// Write into everything the caller got that came from the file.
		first.tenantRaw["cpu"] = "999"
		first.tenantRaw["injected"] = true
		if r, ok := first.tenantRaw["_routing"].(map[string]any); ok {
			r["receiver"] = "hijacked"
			r["group_by"].([]any)[0] = "hijacked"
		}
		first.hashed["cpu"] = "888"

		for _, other := range []string{"t-1", "t-2"} {
			got, err := computeEffectiveConfigDocDetailed(doc, other, chain, nil, nil, true)
			if err != nil {
				t.Fatal(err)
			}
			want, err := computeEffectiveConfigBytesDetailed(b, other, chain, nil, nil, true)
			if err != nil {
				t.Fatal(err)
			}
			if !reflect.DeepEqual(got, want) {
				t.Errorf("after writing into %s's result, %s from the shared parse\n %+v\nwant (own parse)\n %+v", tid, other, got, want)
			}
		}
	}
}

// TestTenantDocKeepsEachTenantsErrors: every tenant merged from one shared
// parse gets the error — text, type, and position in the merge — its own
// parse gave: a syntax error as its own *tenantParseError (after the chain's
// parse errors, which still win), an absent or non-mapping body as the
// extract error for that tenant only.
func TestTenantDocKeepsEachTenantsErrors(t *testing.T) {
	t.Parallel()
	good := []byte("defaults:\n  cpu: 80\n")
	bad := []byte("defaults:\n  cpu: {unclosed\n")
	cases := []struct {
		name   string
		tenant string
		chain  [][]byte
		tids   []string
	}{
		{"broken-file", "tenants:\n  t-1: [unclosed\n  t-2:\n", [][]byte{good}, []string{"t-1", "t-2"}},
		{"broken-file-and-chain", "tenants:\n  t-1: [unclosed\n", [][]byte{good, bad}, []string{"t-1", "t-2"}},
		{"one-tenant-not-a-mapping", "tenants:\n  t-1:\n    cpu: \"1\"\n  t-2: 5\n  t-3:\n", [][]byte{good}, []string{"t-1", "t-2", "t-3", "t-absent"}},
		{"no-tenants-key", "defaults:\n  cpu: 1\n", [][]byte{good}, []string{"t-1", "t-2"}},
		{"non-dict-root", "- a\n- b\n", nil, []string{"t-1", "t-2"}},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			doc := ParseTenantDoc([]byte(tc.tenant))
			for _, tid := range tc.tids {
				got, gotErr := computeEffectiveConfigDocDetailed(doc, tid, tc.chain, nil, nil, true)
				want, wantErr := computeEffectiveConfigBytesDetailed([]byte(tc.tenant), tid, tc.chain, nil, nil, true)
				if fmt.Sprint(gotErr) != fmt.Sprint(wantErr) {
					t.Errorf("%s: err %v, own parse %v", tid, gotErr, wantErr)
				}
				var gt, wt *tenantParseError
				var gc, wc *chainParseError
				if errors.As(gotErr, &gt) != errors.As(wantErr, &wt) || errors.As(gotErr, &gc) != errors.As(wantErr, &wc) {
					t.Errorf("%s: error type differs: %T vs %T", tid, gotErr, wantErr)
				}
				if !reflect.DeepEqual(got, want) {
					t.Errorf("%s: result %+v, own parse %+v", tid, got, want)
				}
				h, herr := effectiveMergedHashDoc(doc, tid, tc.chain, TenantLayers{})
				wh, wherr := effectiveMergedHash([]byte(tc.tenant), tid, tc.chain, TenantLayers{})
				if h != wh || fmt.Sprint(herr) != fmt.Sprint(wherr) {
					t.Errorf("%s: hash %q/%v, own parse %q/%v", tid, h, herr, wh, wherr)
				}
			}
			// Each tenant's *tenantParseError is its own value.
			_, e1 := computeEffectiveConfigDocDetailed(doc, tc.tids[0], nil, nil, nil, true)
			_, e2 := computeEffectiveConfigDocDetailed(doc, tc.tids[1], nil, nil, nil, true)
			if e1 != nil && strings.HasPrefix(e1.Error(), "parse tenant:") && e1 == e2 {
				t.Errorf("two tenants share one error value %p", e1)
			}
		})
	}
}

// TestEffectiveResolverParsesEachChainFileOnce: resolving every tenant of the
// tree through one resolver parses each defaults file once — for the merge,
// merged_hash and the view alike — however many tenant chains hold it. (That the shared parse gives each
// tenant what a resolver of its own gives is
// TestScopeEffectiveSharedParseMatchesPerTenantResolve.)
func TestEffectiveResolverParsesEachChainFileOnce(t *testing.T) {
	t.Parallel()
	dir := writePlatformTree(t, tenantDocTrees()["chain-many-files"])
	scan, err := ScanDirTree(dir, nil, nil, discardLogger)
	if err != nil {
		t.Fatal(err)
	}
	r := newEffectiveResolver(scan)
	parses := map[string]int{}
	r.onChainParse = func(p string) { parses[p]++ }
	held := map[string]int{} // chain file → tenants whose chain holds it
	for id, file := range scan.Tenants {
		if _, err := r.resolve(id); err != nil {
			t.Fatalf("resolve %s: %v", id, err)
		}
		for _, p := range r.chain(filepath.Dir(file)) {
			held[p]++
		}
	}
	if held[filepath.Join(scan.AbsRoot, "_defaults.yaml")] < 2 {
		t.Fatalf("the root defaults file is in %d chains — the test would not see a re-parse", held[filepath.Join(scan.AbsRoot, "_defaults.yaml")])
	}
	if len(parses) != len(held) {
		t.Errorf("parsed %d defaults files, want every one of the %d in a chain", len(parses), len(held))
	}
	for p, n := range parses {
		if n != 1 {
			t.Errorf("%s parsed %d times, want once", p, n)
		}
	}
}

// TestEffectiveResolverReadsTheBuildsRecords: a resolver given the build
// over its scan (readBuild) decodes no chain file and parses no tenant file
// — it reads the levels and the tenant records the build decoded
// (FlatBuild.chainLevels, readBuildRecords) — and answers every tenant exactly
// as a resolver decoding each file itself. The trees hold the shapes a
// level's readings differ on (both spellings of a threshold at the root and
// below it, a refused root value of a built-in key, a reserved key a subtree
// level does not carry, a schedule, a dimensional key) and the ones the two
// decodes of a tenant file read differently (a bare-number tenant id and
// `_profile`, a dimensional key and a retired spelling beside the canonical
// one, a threshold leaf YAML misreads).
func TestEffectiveResolverReadsTheBuildsRecords(t *testing.T) {
	t.Parallel()
	trees := tenantDocTrees()
	trees["chain-readings"] = map[string]string{
		"_defaults.yaml": "defaults:\n  container_cpu: abc\n  mysql_cpu: 50\n  mysql_threads_running: \"oops\"\n" +
			"  mem: 85\n  'disk{mount=\"/\"}': 70\n",
		"a/_defaults.yaml": "defaults:\n  mysql_cpu: 40\n  mysql_threads_running: 41\n  _silent_mode: warning\n" +
			"  cpu:\n    default: \"150\"\n    overrides:\n      - window: \"22:00-06:00\"\n        value: \"300\"\n",
		"a/b/_defaults.yaml": "defaults:\n  _state_maintenance: enable\n  mem: 0x1F\n",
		"a/b/t.yaml":         "tenants:\n  t-1:\n    cpu: \"160\"\n  t-2:\n    mysql_cpu: \"60\"\n",
		"a/u.yaml":           "tenants:\n  t-3:\n  t-4:\n    _silent_mode: critical\n",
	}
	trees["tenant-readings"] = map[string]string{
		"_defaults.yaml": "defaults:\n  cpu: 80\n  'disk{mount=\"/\"}': 60\n",
		"_profiles.yaml": "profiles:\n  \"010\":\n    cpu: 40\n",
		"a.yaml":         "tenants:\n  010:\n    _profile: 010\n  t-2:\n    \"disk{ mount = '/' }\": 70\n    cpu: 0x1F\n",
		"b/t.yaml":       "tenants:\n  t-3:\n    mysql_cpu: 50\n    mysql_threads_running: 60\n  t-4:\n",
	}
	for name, files := range trees {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			dir := writePlatformTree(t, files)
			scan, err := ScanDirTree(dir, nil, nil, discardLogger)
			if err != nil {
				t.Fatal(err)
			}
			built, err := loadDirBuild(scan, scan.AbsRoot, discardLogger, discardLogger.Printf, fixedNow)
			if err != nil {
				t.Fatal(err)
			}
			if len(built.chainLevels) == 0 {
				t.Fatal("the build kept no chain level — the comparison would be vacuous")
			}
			reading := newEffectiveResolver(scan)
			readBuild(reading, &built, false, fixedNow)
			parses, tenantParses := 0, 0
			reading.onChainParse = func(string) { parses++ }
			reading.onTenantParse = func(string) { tenantParses++ }
			decoding := newEffectiveResolver(scan)
			decoding.served = newServedVerdicts(&built, false, fixedNow)
			for id := range scan.Tenants {
				got, gerr := reading.resolve(id)
				want, werr := decoding.resolve(id)
				if fmt.Sprint(gerr) != fmt.Sprint(werr) || !reflect.DeepEqual(got, want) {
					t.Errorf("tenant %s: from the build's levels\n %+v (%v)\nfrom its own decode\n %+v (%v)", id, got, gerr, want, werr)
				}
			}
			if parses != 0 {
				t.Errorf("the resolver decoded %d chain files the build had decoded", parses)
			}
			if tenantParses != 0 {
				t.Errorf("the resolver parsed %d tenant files the build had decoded", tenantParses)
			}
		})
	}
}

// writtenRecordCorpus is tenant files of every shape the two decodes read
// differently: the keys of `tenants:` (bare `010`, `1.0`), a dimensional
// key written two ways, a retired spelling beside its canonical one, a
// threshold leaf YAML misreads (`0x1F`, `.nan`), `_profile` as a bare
// number and in the schedule form, a reserved mapping with `default`, a
// scheduled value, nulls, merge keys and anchors, a helper block the typed
// decode skips, and the shapes the typed decode refuses while the generic
// one accepts (writtenRecordRefused).
func writtenRecordCorpus() []string {
	return append([]string{
		"",
		"tenants:\n",
		"tenants:\n  t1:\n",
		"tenants:\n  t1:\n    cpu: 80\n  t2:\n    cpu: \"80\"\n  t3:\n    cpu: 80.0\n",
		"tenants:\n  010:\n    cpu: 1\n  1.0:\n    cpu: 2\n  0x1:\n    cpu: 3\n",
		"tenants:\n  t1:\n    'disk{mount=\"/\"}': 70\n    \"disk{ mount = '/' }\": 71\n",
		"tenants:\n  t1:\n    mysql_cpu: 50\n    mysql_threads_running: 60\n",
		"tenants:\n  t1:\n    mysql_cpu: 50\n",
		"tenants:\n  t1:\n    cpu: 0x1F\n    mem: .nan\n    disk: 017\n    net: true\n",
		"tenants:\n  t1:\n    _profile: 010\n  t2:\n    _profile:\n      default: gold\n      reason: x\n",
		"tenants:\n  t1:\n    _routing:\n      default: a\n      receiver: b\n    _metadata:\n      owner: x\n",
		"tenants:\n  t1:\n    cpu:\n      default: \"90\"\n      overrides:\n        - window: \"22:00-06:00\"\n          value: \"95\"\n      expires: 2030-01-01\n",
		"tenants:\n  t1:\n    cpu: null\n    mem: ~\n    _routing: null\n",
		"base: &b {cpu: 80}\ntenants:\n  t1: *b\n  t2:\n    <<: *b\n    mem: 5\n",
		"x-anchors: {a: [1, {b: 2}]}\ntenants:\n  t1:\n    cpu: 1\n",
		"tenants:\n  t1:\n    _custom_alerts:\n      - recipe: x\n        threshold: 0x1F\n",
		"profiles:\n  gold:\n    cpu: 1\ntenants:\n  t1:\n    _profile: gold\n",
		"defaults:\n  cpu: 5\ntenants:\n  t1:\n    cpu: 1\n",
	}, writtenRecordRefused()...)
}

// writtenRecordRefused are tenant files the generic decode (ParseTenantDoc)
// accepts and the typed one (ParseTenantFile) refuses — a value of a shape
// ThresholdConfig has no room for. Measured: every such file is one where
// a typed field gets the wrong YAML kind; the walker declares no tenant of
// it, so no reader holds a record of it, and a reader handed its bytes
// parses them (the exporter's merged_hash when the bytes it reads are not
// the scan's).
func writtenRecordRefused() []string {
	return []string{
		"tenants:\n  t1: 5\n",
		"tenants:\n  t1: [1, 2]\n",
		"tenants: [a, b]\n",
		"tenants: 5\n",
		"defaults: [x]\ntenants:\n  t1:\n    cpu: 80\n",
		"defaults:\n  cpu: [1]\ntenants:\n  t1:\n    cpu: 80\n",
		"max_metrics_per_tenant: abc\ntenants:\n  t1:\n    cpu: 80\n",
		"profiles: 5\ntenants:\n  t1:\n    cpu: 80\n",
		"optional_overrides: 5\ntenants:\n  t1:\n    cpu: 80\n",
		"dimensions:\n  cpu: 5\ntenants:\n  t1:\n    cpu: 80\n",
		"tenants:\n  t1:\n    cpu: {default: [1]}\n",
		"tenants:\n  t1:\n    cpu: {default: 5, overrides: 5}\n",
		"tenants:\n  t1:\n    cpu: {default: 5, overrides: [{window: [1], value: 3}]}\n",
		"tenants:\n  t1:\n    cpu: {default: 5, expires: [1]}\n",
		"tenants:\n  t1:\n    _metadata: {default: [1]}\n",
	}
}

// TestTheTypedDecodeRecordsWhatParseTenantDocReads: for every file the typed
// decode takes, the record it keeps (WrittenTenantsOf) is what ParseTenantDoc
// gives for the same bytes — the same document, the same spellings — so a
// reader may take either; and the files it refuses are exactly the ones a
// reader must still parse (writtenRecordRefused).
func TestTheTypedDecodeRecordsWhatParseTenantDocReads(t *testing.T) {
	t.Parallel()
	refused := map[string]bool{}
	for _, in := range writtenRecordRefused() {
		refused[in] = true
	}
	taken := 0
	for _, in := range writtenRecordCorpus() {
		b := []byte(in)
		want := ParseTenantDoc(b)
		cfg, err := ParseTenantFile(b)
		if refused[in] {
			if err == nil || want.err != nil {
				t.Errorf("%q: typed err %v, generic err %v — want the typed decode alone to refuse it", in, err, want.err)
			}
			continue
		}
		if err != nil {
			t.Errorf("%q: the typed decode refused it: %v", in, err)
			continue
		}
		taken++
		sum := sha256.Sum256(b)
		got := cfg.WrittenTenantsOf(hex.EncodeToString(sum[:]))
		if got == nil {
			t.Errorf("%q: the typed decode kept no record of its bytes", in)
			continue
		}
		if other := cfg.WrittenTenantsOf(hex.EncodeToString(make([]byte, sha256.Size))); other != nil {
			t.Errorf("%q: the record answers for bytes it was not decoded from", in)
		}
		record := *got
		record.source = [sha256.Size]byte{} // ParseTenantDoc's caller holds its bytes
		if !reflect.DeepEqual(&record, want) {
			t.Errorf("%q: record\n %#v\nParseTenantDoc\n %#v", in, record, *want)
		}
	}
	if taken < 15 {
		t.Fatalf("only %d files taken — the comparison would be near-vacuous", taken)
	}
	b := []byte("tenants:\n  t1:\n    cpu: 1\n")
	sum := sha256.Sum256(b)
	if cfg, err := ParseConfigFile(b); err != nil || cfg.WrittenTenantsOf(hex.EncodeToString(sum[:])) != nil {
		t.Errorf("ParseConfigFile kept a record (err %v) — only ParseTenantFile keeps one", err)
	}
}

// retiredSpellingProfile is a root platform file whose profile writes a
// threshold under its retired spelling beside the canonical one, and a null
// threshold (platformRecordCorpus). Here, not beside its reader: this file
// may spell the retired key.
const retiredSpellingProfile = "profiles:\n  gold:\n    cpu: null\n    mysql_cpu: 3\n    mysql_threads_running: 4\n"
