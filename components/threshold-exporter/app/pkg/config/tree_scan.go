package config

// ============================================================
// The ONE conf.d tree walker (#1568, the #1911 family's end state)
// ============================================================
//
// Before this walker the same conf.d tree was walked by two independent
// functions with two hand-written skip rules in the exporter's package main:
// a FLAT scanner (bytes, hashes, mtimes) and a HIERARCHICAL scanner
// (tenants, defaults, graph). Both are gone from production; their names
// survive only as test projections onto this walk in
// app/scan_wrappers_test.go.
//
// Two enumerators over one tree is the defect CLASS (#1911): every cell of
// the skip rule — hidden dir, hidden file, extension case, `_` prefix,
// symlinked root, walk error, empty tree — had to be kept equal by hand, and
// the scanner-divergence audit (#1521, retired by #1957) existed because it
// was not.
//
// ScanDirTree is the single walk. It produces BOTH products in one pass.
// ⛔ It is the only RECURSIVE conf.d walker in the exporter module's
// production paths — pinned by app/confd_walker_population_test.go, which
// fails on any other production function that references a stdlib DIRECT
// directory-listing entry point (see that file's NOT GUARDED list and its
// named exclusions, none of which walks conf.d). (Not the only reader of conf.d in the repo: tenant-api
// lists it with its own non-recursive os.ReadDir — internal/handler/
// tenant_list.go, internal/confd/resolve.go, internal/federation/orphan/
// detector.go — and describe_tenant.py walks it in Python.) The
// exporter's manager (package main) reaches it through the one-line adapter
// `scanDirTree` (app/config_tree_scan.go), and since W2 (#1677) the two
// library readers in THIS package consume its product instead of walking on
// their own — ResolveEffective (hierarchy.go; tenant-api's /effective) and
// ScopeEffective (scope.go; cmd/da-guard) each run exactly one ScanDirTree
// and read tenants through TreeScan.Locate, defaults through
// TreeScan.Defaults, and bytes through TreeFile.Data.
// Where the two historical walkers disagreed, the cell takes the
// HIERARCHICAL walker's answer: that one is the oracle of the cross-language
// name-classification matrix (app/confd_name_classification_parity_test.go),
// so /metrics and /effective agree by construction rather than by audit.
//
// The defaults CHAIN is one rule too since #1674 (B8): the walker classifies
// carriers case-folded (confdname.IsDefaults, so `_DEFAULTS.YML` is one), and
// every chain — the exporter's graph, ResolveEffective, ScopeEffective, the
// flat plane's root Defaults — picks one carrier per directory from that set
// through TreeScan.DefaultsCarriers (SelectDefaultsCarriers). Before, the
// graph matched only the two exact lower-case names while ResolveEffective
// folded case, and the flat plane merged every root `_` file's defaults.
// tree_scan_parity_test.go pins, row by row, where the three planes agree
// and where they still diverge, so neither side can move silently.
//
// The hierarchy products are the Go port of the Python reference
// implementation (ADR-016; scripts/tools/dx/describe_tenant.py):
//
//	ConfDScanner._scan()          → ScanDirTree (this file)
//	ConfDScanner.effective_config → computeMergedHash (app/config_inheritance.go)
//
// The port is a *semantic translation*: any divergence from
// describe_tenant.py that changes the 16-char merged_hash is a bug, and
// fixtures in tests/golden/ pin the expected hashes
// (app/config_golden_parity_test.go). Rules carried over from that
// reference: directories starting with '_' are NOT pruned (they may hold
// nested defaults), several tenants may live in one file, and the defaults
// chain is root-first with ONE carrier per level (SelectDefaultsCarriers:
// `.yaml` beats `.yml`, case-folded). DuplicateTenantError (errors.go) is the typed
// cross-file duplicate-tenant error recorded on the scan; package main
// aliases it, so callers' errors.As unwrap it identically.
//
// ⛔ THE MTIME FAST-PATH CARRIES TENANT DECLARATIONS. Skipping the read of an
// unchanged file must not forget the tenants it declares: a scan that
// reused the hash but dropped `TenantIDs` would report the tenant as gone
// from the hierarchy while the flat plane still served it — the exact
// divergence shape this file exists to close, reintroduced by an
// optimisation. `prior` is therefore a *TreeScan, not a map of stats, and
// the carry is pinned by app/config_tree_scan_test.go.
//
// ⛔ EXPORTED FIELDS ARE READ-ONLY TO CALLERS. The fields are exported only
// because the exporter's package main reads them (and its tests build
// priors); a TreeScan is a value produced by the walk, and the next scan
// reuses it as its prior. Mutating one after the walk returns — above all
// appending to a TreeFile's TenantIDs, which is shared across scans — is a
// bug even though the compiler allows it.

import (
	"crypto/sha256"
	"errors"
	"fmt"
	"io/fs"
	"log"
	"os"
	"path"
	"path/filepath"
	"slices"
	"sort"
	"strings"
	"sync"
	"time"

	"github.com/vencil/threshold-exporter/pkg/confdname"
)

// TreeScanMtimeGuard is the safety window for coarse-mtime filesystems: a
// file modified within it is always re-read, even when its stat matches the
// prior scan, because the mtime alone cannot prove the bytes are unchanged.
const TreeScanMtimeGuard = 2 * time.Second

// FileStat is the mtime fast-path's identity of one file: ModTime+Size of
// the file the entry NAMES — the directory entry's own stat for a regular
// file, the TARGET's stat for a symlink (#1969; see walkDirTree, and
// TreeFile.LinkStat for the link's own half).
// Zero-value-comparable on purpose (the fast-path compares with ==).
type FileStat struct {
	ModTime int64 // UnixNano
	Size    int64
}

// sameLinkStat reports whether two TreeFile.LinkStat values agree: both nil
// (two regular files), or both set and equal. A regular file replaced by a
// symlink (or back) is therefore a change.
func sameLinkStat(a, b *FileStat) bool {
	if a == nil || b == nil {
		return a == b
	}
	return *a == *b
}

// guardMtime is the mtime the fast-path's TreeScanMtimeGuard ages: the
// file's own for a regular file, the NEWER of target and link for a symlink
// (both must be older than the guard; see walkDirTree).
func guardMtime(st FileStat, link *FileStat) int64 {
	if link == nil {
		return st.ModTime
	}
	return max(st.ModTime, link.ModTime)
}

// ScanObserver receives the walker's metric events. The exporter's
// *configMetrics implements it.
//
// ⛔ A nil ScanObserver means "no metrics": parse failures are logged but not
// counted and no scan metric is touched. Go's typed-nil rule makes this
// fragile at the call site — a nil *T stored in the interface is NOT == nil,
// so ScanDirTree would call methods on a nil receiver. Callers holding a
// possibly-nil pointer must convert it to a true nil interface first
// (package main does, in its scanDirTree adapter), or make its methods
// nil-receiver safe (*configMetrics does both; pinned by
// app's TestScanDirTree_NilConfigMetrics).
type ScanObserver interface {
	// ObserveScanElapsed records one scan's wall-clock duration.
	//
	// ⚠️ Deliberately NOT the `ObserveScanDuration() func()` shape main's
	// *configMetrics used to have (removed in #1941): a closure returned
	// through an interface
	// call cannot be inlined, so it escaped to the heap — measured +1
	// allocs/op on every scan, the warm fast-path included
	// (ScanDirTree_100_Warm 871→872, IncrementalLoad_1000_NoChange_MtimeGuard
	// 8096→8097). ScanDirTree takes t0 itself and hands over the elapsed
	// time, which keeps the fast path at the pre-#1941 allocation count.
	ObserveScanElapsed(d time.Duration)
	// SetLastScanComplete stamps the last-clean-scan gauge.
	SetLastScanComplete(t time.Time)
	// IncParseFailure counts one tenant-declaration parse failure, labelled
	// by file basename.
	IncParseFailure(fileBasename string)
	// IncParseRefused counts one parse failure that is parse-tree's refusal
	// (ADR-036 step 6, #3206), by file basename and parsetree.Kind; it is
	// always called right after IncParseFailure for the same file.
	IncParseRefused(fileBasename, kind string)
}

// TreeFile is one YAML file the walk kept.
type TreeFile struct {
	AbsPath string // Clean absolute path under the RESOLVED root (hierarchy key)
	RelKey  string // root-relative slash path (flat key)
	Hash    string // full SHA-256 hex
	Stat    FileStat
	// LinkStat is the link's OWN lstat (ModTime+Size) when the entry is a
	// symlink, nil for a regular file (#1969): Stat is then the target's,
	// and the fast-path needs BOTH unchanged. A pointer, not a second
	// FileStat, so a regular file's TreeFile stays in its allocation size
	// class (the warm-path benches' B/op).
	LinkStat *FileStat
	// Data holds the file's bytes only when this scan READ the file AND the
	// caller has no prior hash for it or the hash moved. A file read only
	// because it was too young for the mtime guard, whose hash then matched
	// the prior, is NOT cached — the flat plane's cache has always held "what
	// needs re-parsing", not "what was read".
	Data []byte
	// TenantIDs is sorted; nil for `_`-prefixed, unparseable or tenant-less
	// files. ⛔ IMMUTABLE once parseTenantDecls returns it: a carried file
	// shares the prior's slice (no copy), so nothing may append to or
	// reorder it. Readers range over it or hand it to a sorting copy.
	TenantIDs  []string
	IsDefaults bool // confdname.IsDefaults(basename): lower-cases to `_defaults.yaml` / `.yml`
	Reused     bool // Hash + TenantIDs came from prior (mtime fast-path)
	// Parsed records that THIS scan ran parseTenantDecls on the file's
	// bytes. False when the declarations were carried from the prior — by
	// the mtime fast-path, or because the file was read (too young for the
	// guard, or stat mismatch) and hashed IDENTICAL to the prior. That second
	// carry is load-bearing for cost: a tree whose files are younger than
	// TreeScanMtimeGuard is read on every tick, and re-parsing 1000 unchanged
	// files each time is the parse cost the bench gate flagged. Declarations
	// are a function of the bytes, and the hash is the bytes.
	Parsed bool
	// ParseFailed records that the tenant-declaration parse of this file's
	// bytes failed. ⛔ A file in this state NEVER takes the mtime fast-path:
	// reusing its prior would silence da_config_parse_failure_total after the
	// one tick that read it, while the last-scan-complete gauge kept
	// stamping — the ConfigParseFailure rule (`increase(...[1h]) > 5`) would
	// then never fire for a file that is broken on every tick. Re-reading a
	// broken file each tick keeps the counter's meaning identical to the
	// walkers this one replaced; broken files are rare, so the cost is nil.
	ParseFailed bool
	// ReadInsideGuard records that THIS scan read the file while its mtime
	// was still within TreeScanMtimeGuard of the scan's clock (#4632). Bytes
	// read then are not proven settled: on a coarse-mtime filesystem the file
	// can be rewritten within the same mtime tick, to the same size, leaving
	// its stat unchanged — git's "racily clean" file. ⛔ Such a file NEVER
	// takes the mtime fast-path on the next scan: that scan reads it again,
	// and only a read made once the mtime is past the guard (this flag
	// false) lets a later scan reuse it. Scans inside the guard read the
	// file anyway (the fast-path never applies there), so the cost over the
	// fast-path before #4632 is one read per change: the first scan past the
	// guard, provided that scan becomes the next one's prior (the exporter's
	// quiet tick: adoptQuietScan). False on a reused file: the read it
	// carries was judged outside the guard.
	ReadInsideGuard bool
}

// Closed set of UnreadableFile.Reason values. The OS error itself is only
// logged: its text carries paths and platform wording, and a reader must
// not have to parse it.
const (
	// UnreadableStatError: the entry's stat failed — for a symlink, the
	// link's lstat or its target's stat (a dangling link, a target the
	// process may not search).
	UnreadableStatError = "stat_error"
	// UnreadableReadError: the stat succeeded but reading the bytes failed
	// (e.g. permission denied).
	UnreadableReadError = "read_error"
	// UnreadableWalkError: a directory below the root (RelKey is the
	// directory's path) could not be listed, so nothing under it was seen.
	UnreadableWalkError = "walk_error"
	// UnreadableSpecialFile: the entry (or, for a symlink, its target) is
	// neither a regular file nor a directory — a FIFO, a socket, a device
	// (IsSpecialFile). It is never opened: a FIFO with no writer blocks the
	// read forever (#2939).
	UnreadableSpecialFile = "special_file"
)

// UnreadableFile is one entry of TreeScan.Unreadable.
type UnreadableFile struct {
	RelKey string // root-relative slash path of the file (or, for walk_error, the directory)
	Reason string // UnreadableStatError, UnreadableReadError, UnreadableWalkError or UnreadableSpecialFile
	// Missing (UnreadableStatError only): the stat failed because the
	// exporter's walk cannot reach a file there — StatErrIsWrongPath, the one
	// split this package already makes for a path a caller names: ENOENT,
	// ENOTDIR, ELOOP and their Windows codes. A dangling link, a looping
	// link, and a chain of more than 40 links (the kernel's limit, ELOOP even
	// when the chain ends at a regular file: the exporter's own os.Stat fails
	// on it the same way, so no reader reaches that file through this path).
	// Any other stat failure (EACCES from an unsearchable directory on the
	// way, EIO, ENAMETOOLONG, …) says nothing about what is there and leaves
	// this false. Set by statErrorFile; read through Role, never on its own.
	Missing bool
}

// statErrorFile is the walk's record of an entry whose stat failed with err.
func statErrorFile(relKey string, err error) UnreadableFile {
	return UnreadableFile{RelKey: relKey, Reason: UnreadableStatError, Missing: StatErrIsWrongPath(err)}
}

// Closed set of NotFile.Reason values.
const (
	// NotFileDirectory: a directory whose name is a config file name.
	NotFileDirectory = "directory"
	// NotFileDirLink: a symlink whose target is a directory — config-named,
	// or one the walk does not reach by itself (see dirLinkTargetIsWalked).
	NotFileDirLink = "directory_symlink"
)

// NotFile is one entry of TreeScan.NotFiles.
type NotFile struct {
	RelKey string // root-relative slash path
	Reason string // NotFileDirectory or NotFileDirLink
}

// TreeScan is everything one walk of the conf.d tree yields.
type TreeScan struct {
	AbsRoot   string
	Files     map[string]*TreeFile // RelKey → file
	Keys      []string             // RelKeys sorted; treeIdentity's file order
	Composite string               // the walk's identity: treeIdentity

	// Partials is RelKey → the file's decoded ThresholdConfig, for every
	// file THIS scan parsed successfully (#1957). The walker decides a
	// file's validity and tenant set with ParseConfigFile — the same decode
	// the exporter's flat plane builds /metrics from — and hands the result
	// over here so that plane does not decode the same bytes a second time.
	//
	// ⛔ LAZY and TRANSIENT: nil when the scan parsed nothing (every quiet
	// tick, where the mtime fast-path or the same-hash carry decides each
	// file), and cleared by ReleaseData together with TreeFile.Data. A scan
	// retained as the next prior therefore holds no decoded config; the flat
	// plane's own per-file cache (package main's flatScanState.configs) is
	// what survives between commits. Absent for `_`-prefixed files (never
	// parsed here) and for files whose parse failed (TreeFile.ParseFailed).
	// Values share their maps with nothing else the walker keeps; a consumer
	// that strips sections assigns fields on its own copy of the struct.
	Partials map[string]ThresholdConfig

	// Hierarchy products. When Conflict is non-nil the Tenants map and the
	// graph are nil: a duplicate tenant across files is a rejected
	// configuration, not a graph with one edge fewer. That is the EXPORTER's
	// whole-tree verdict; the per-tenant view that survives a conflict (what
	// /effective and da-guard answer) is Locate.
	Tenants  map[string]string // tenantID → AbsPath
	Defaults map[string]bool   // AbsPath → true
	// Conflict is the FIRST cross-file duplicate in walk order (PathA/PathB
	// are the first two declaring files for that tenant, in walk order).
	Conflict *DuplicateTenantError

	// Unreadable is every config-named entry the walk dropped because its
	// stat or its read failed or because it is a special file (#2939: a FIFO,
	// a socket, a device, or a symlink to one — never opened), and every
	// directory below the root it could not list — the "cannot stat" /
	// "cannot read" / "not a regular file" / "walk error" WARNs as data
	// (#2115), sorted by RelKey; nil when there is none. Such an entry
	// is in no other map, exactly as before: this records the drop, it does
	// not change it. An entry whose target is a directory (a config-named
	// symlink to a directory) is NOT listed: the walk never follows one, and
	// a ConfigMap volume can carry such links by design.
	Unreadable []UnreadableFile

	// RootWalkErr is the walk's error on the root directory itself (it could
	// not be listed), nil otherwise. Not an Unreadable entry: the tree then
	// holds no file, and the exporter's load stops on "no .yaml files". The
	// readers that name unreadable paths (LoadDirReportAt, ScopeEffective) read
	// it to tell "empty" from "could not be listed" and name the root as
	// RootUnreadable (#2588, #2627).
	RootWalkErr error

	// NotFiles is every entry the full walk met that a reader of conf.d
	// could take for a config file but that is not one, sorted by RelKey
	// (#2897): a config-named directory (NotFileDirectory — the walk
	// descends it like any directory), a config-named symlink to a
	// directory, and a symlink to a directory the walk does not reach by
	// itself, whatever its name (NotFileDirLink — the #1972 WARN). The
	// exporter loads nothing from these and never did; the record changes
	// no other map. It exists because the route generator's walker
	// (`_lib_confd.list_config_tree`) names each of them as unusable and
	// refuses the tree, and `da-guard parse-tree` reports what the
	// generator would read without a walker of its own. (A special file is
	// not here: every mode records it in Unreadable, UnreadableSpecialFile.)
	// nil when there is none, and always nil for the root-only modes.
	NotFiles []NotFile

	// Dirs is every directory under the root that the full walk enters,
	// whose name is not a config file name (a config-named one is a NotFile,
	// NotFileDirectory), sorted (#3206): with NotFiles, Unreadable and
	// RootWalkErr the record of the walk is complete, so `parse-tree` gives
	// every directory an entry (role "dir") and no reader lists a directory
	// itself. A directory it enters but cannot list is in Unreadable
	// (walk_error) instead; the root itself is never here — it appears (as
	// ".") only when it cannot be listed (RootWalkErr). nil when there is
	// none, and always nil for the root-only modes.
	Dirs []string

	// attrib is every tenant's FIRST declaring file in walk order, recorded
	// even when the tree has a conflict. When Conflict is nil it is the very
	// map exported as Tenants (no second allocation on the clean path).
	// dups holds, per tenant declared in more than one file, that tenant's
	// own first two declaring files; nil unless the tree has a conflict.
	// Unexported and read only through Locate, so the exported contract
	// ("Tenants is nil under a conflict") is unchanged. Immutable once the
	// walk returns.
	attrib map[string]string
	dups   map[string]*DuplicateTenantError

	// graph is built on first use (InheritanceGraph), not by the walk: the
	// flat plane's paths (incrementalLoadFrom, the flat branch of detectChange)
	// never read it, and building it on every quiet tick was ~1 ms and ~2k
	// allocs the bench gate charged to IncrementalLoad_1000_NoChange_MtimeGuard.
	// Tenants and Defaults are immutable once the walk returns, so the lazy
	// build is a pure function of the scan and sync.Once makes it safe for
	// concurrent readers of a retained scan.
	graphOnce sync.Once
	graph     *InheritanceGraph

	// carriers is the per-directory defaults selection, built on first use
	// for the same reason and under the same immutability as graph.
	carriersOnce sync.Once
	carriers     DefaultsCarriers
}

// DefaultsCarriers returns SelectDefaultsCarriers over the scan's Defaults,
// computed once per scan. It is the chain rule every plane reads — the
// graph below, ResolveEffective / ScopeEffective, and the exporter's flat
// root Defaults — so they cannot pick different files for one directory.
// Answered under a conflict too (the per-tenant readers need it there).
func (s *TreeScan) DefaultsCarriers() DefaultsCarriers {
	s.carriersOnce.Do(func() {
		s.carriers = SelectDefaultsCarriers(s.Defaults)
	})
	return s.carriers
}

// InheritanceGraph returns the scan's inheritance graph, building it on the
// first call. Nil when the scan has a conflict (no tenants were attributed).
// Chains are cached per directory because tenants in one directory share a
// chain; iteration is sorted so the graph's slices are stable across scans
// (debounce batching relies on the order).
func (s *TreeScan) InheritanceGraph() *InheritanceGraph {
	s.graphOnce.Do(func() {
		if s.Conflict != nil {
			return
		}
		g := NewInheritanceGraph()
		byDir := s.DefaultsCarriers().ByDir
		chainCache := make(map[string][]string)
		tenantIDs := make([]string, 0, len(s.Tenants))
		for tid := range s.Tenants {
			tenantIDs = append(tenantIDs, tid)
		}
		sort.Strings(tenantIDs)
		for _, tid := range tenantIDs {
			dir := filepath.Dir(s.Tenants[tid])
			chain, cached := chainCache[dir]
			if !cached {
				chain = chainFromCarriers(dir, s.AbsRoot, byDir, nativePathOps)
				chainCache[dir] = chain
			}
			g.AddTenant(tid, chain)
		}
		s.graph = g
	})
	return s.graph
}

// ScanDirTree walks root once and returns both the flat products (per-file
// hashes keyed by root-relative path, composite hash, mtimes, byte cache)
// and the hierarchy products (tenant sources, defaults files, inheritance
// graph).
//
// Rules (one answer per cell; the hierarchical walker's where they differed):
//   - root is absolutised, cleaned and symlink-resolved via AbsScanRoot; a
//     missing root or a root that is not a directory is an error.
//   - a walk error is logged and the walk continues (never SkipDir); one
//     on a directory below the root is recorded in Unreadable (#2115).
//   - directories whose name starts with '.' are pruned whole (never the
//     root); files whose name starts with '.' are skipped.
//   - only files whose lower-cased name ends in `.yaml` / `.yml` are kept.
//   - an entry whose stat or read fails is logged and dropped from every map;
//     a symlinked file is statted through its target too, so a dangling
//     link is dropped here (#1969). The drop is recorded in Unreadable
//     (#2115), except for a symlink whose target is a directory.
//   - `_`-prefixed files are hashed but never parsed for tenants; the ones
//     confdname.IsDefaults accepts are entered in `Defaults` (every spelling;
//     which ONE a directory's chain reads is DefaultsCarriers' question).
//   - every other kept file is decoded IN FULL (ParseConfigFile, #1957 —
//     the flat plane's decode) and declares the keys of its `tenants:`; the
//     decoded config is handed over in `Partials`. A parse failure is
//     logged, counted on obs (when non-nil) and drops the file from
//     `Tenants` only — it stays hashed and watched.
//   - the same tenant declared in two files is a conflict (see TreeScan):
//     the whole-tree verdict (Conflict, nil Tenants) is the exporter's, the
//     per-tenant verdict (Locate) is the read-only diagnostics'.
//
// prior enables the mtime fast-path: a file whose FileStat equals the
// prior's (for a symlink: the link's lstat AND the target's stat) and that
// is older than TreeScanMtimeGuard reuses the prior's hash
// AND TenantIDs without being read — unless the prior READ it while its
// mtime was still inside the guard (TreeFile.ReadInsideGuard, #4632): those
// bytes may predate a same-tick, same-size rewrite, so that file is read
// once more first. prior may be nil (cold scan: every file is read and
// cached).
//
// Permission-only changes are not seen by the fast-path (#4458): chmod (or
// chown, an ACL change) moves neither ModTime nor Size, so a file that was
// read once and then made unreadable (a tenant file whose prior is
// ParseFailed is always re-read; reserved `_` files are never parsed here,
// so never ParseFailed, and are reused even when their parse downstream
// fails) keeps being reused by every scan that runs more than the guard
// after its mtime (when the chmod happened does not matter; with the default
// 30s interval that is nearly every scan) —
// no `cannot read` WARN, no Unreadable entry (da_config_unreadable_files /
// da_config_defaults_unusable stay 0) and its tenants keep being served —
// until its mtime or size changes, or a cold scan (a restart) reads it and
// drops it. Pinned by TestUnreadableFilesGauge_PermissionDeniedPastGuard.
//
// obs may be nil (a TRUE nil interface — see ScanObserver for the typed-nil
// trap): parse failures are then logged but not counted and no scan metric
// is touched. This is the flat wrapper's historical contract; every manager
// path passes m.getMetrics(). When obs is non-nil the scan carries the
// hierarchical scanner's metric contract, moved here so the paths that call
// the walker directly keep it: the scan duration is observed on EVERY call
// including error returns (a scan that errors out fast is itself useful
// signal), and the last-scan-complete gauge is stamped ONLY on a clean
// success — never on an error, a duplicate-tenant conflict, an unlistable
// root or a tree with no kept file (TreeScan.Usable, #2592), so a rejected
// tree cannot look like a completed scan. logger nil falls back
// to log.Default().
//
// ⛔ A prior or an obs needs a clock, and pkg/config reads none (#4458): pass
// it through ScanDirTreeWith's ScanOptions.Now. ScanDirTree itself has no
// clock, so with a non-nil prior or obs it panics (ScanDirTreeWith).
func ScanDirTree(root string, prior *TreeScan, obs ScanObserver, logger *log.Logger) (*TreeScan, error) {
	return ScanDirTreeWith(root, prior, obs, logger, ScanOptions{})
}

// ScanOptions changes what one ScanDirTreeWith reads. The zero value is
// ScanDirTree: the tree as it is on disk, with no clock. It is passed down the call path
// explicitly (never a package variable), so the exporter's serving path,
// which passes none, reads exactly what it always read.
type ScanOptions struct {
	// Overlay, when non-nil, is one file's bytes read at one path of the
	// tree in place of the disk (`da-guard effective --overlay`, #2906).
	Overlay *FileOverlay
	// Overlays are more files read in place of the disk, in the same walk
	// (`da-guard write` judging the tree with its whole batch
	// written, #3206); no two (Overlay included) may name one path.
	// OverlayMakesDirs is ScanDirTreeFilesWith's mkdirs for them.
	Overlays         []FileOverlay
	OverlayMakesDirs bool
	// SkipDuplicated (ScopeEffectiveWith): a tenant declared in two or more
	// files is set aside (ScopedTenants.Duplicated) instead of stopping the
	// scope with a DuplicateTenantError, so every other tenant is still
	// judged — what `da-guard write` compares a tree's validation by
	// (#3206). The scan ignores it.
	SkipDuplicated bool
	// Tenants, when non-nil, is the only tenants EffectiveTreeWith resolves
	// (`da-guard effective --tenant`, ADR-038 §5): the walk, the platform
	// files and every file's verdict are the whole tree's as always; a
	// tenant outside it is not resolved. The scan ignores it.
	Tenants map[string]bool
	// QuietBuild (ScopeEffectiveWith / EffectiveTreeWith): the build's
	// profile WARNs (a tenant electing an unknown profile), which otherwise
	// reach the process log (scopeParseFailed, #2513), are discarded — for a
	// reader that resolves a tree only to judge it (`da-guard write`'s key
	// verdict, #3489), whose caller already prints them once. The scan
	// ignores it.
	QuietBuild bool
	// Now is the walk's clock (#4458): the mtime fast-path ages a file
	// against it (TreeScanMtimeGuard) and obs is told the scan's duration
	// and completion instant by it. pkg/config reads no wall clock, so the
	// composition root hands its own in (package main: time.Now). Required
	// when prior or obs is non-nil — ScanDirTreeWith panics without it;
	// unread otherwise.
	Now func() time.Time
}

// FileOverlay is "these bytes at this tree path": Rel is root-relative
// with '/', Data the bytes.
//
//   - Rel names a file the walk lists: its bytes are Data instead of the
//     file's (substitute). Its stat is the file's own.
//   - nothing exists at Rel: a regular file holding Data is taken as present
//     there, in its walk-order place (create). Its parent must be a directory
//     the walk descends — every directory on the way exists, is a real
//     directory (not a symlink) and could be listed.
//
// Anything else is refused with an error wrapping ErrOverlay, and nothing
// is scanned: a Rel that is not clean or leaves the root, a name the walk
// does not read (hidden, or not `.yaml` / `.yml`), something at Rel that is
// not a file the walk lists (a directory, a symlink to one, a special or
// unreadable file), or a create whose parent the walk does not descend.
type FileOverlay struct {
	Rel  string
	Data []byte
	// Remove: the file the walk lists at Rel is taken as gone (Data is not
	// read) — the source of a move (`da-guard write`, #3206). Rel must be a
	// file the walk lists.
	Remove bool
}

// ErrOverlay is wrapped by every refusal of a FileOverlay.
var ErrOverlay = errors.New("overlay refused")

// OverlayError is the refusal of the FileOverlay at Rel (it wraps
// ErrOverlay); Reason says why.
type OverlayError struct {
	Rel    string
	Reason string
}

func (e *OverlayError) Error() string {
	return fmt.Sprintf("%v: path %q: %s", ErrOverlay, e.Rel, e.Reason)
}

func (e *OverlayError) Unwrap() error { return ErrOverlay }

// ScanDirTreeWith is ScanDirTree with opts (see ScanOptions; the zero value
// is ScanDirTree itself). A non-nil prior or obs with no opts.Now panics: the
// caller forgot the clock (#4458).
func ScanDirTreeWith(root string, prior *TreeScan, obs ScanObserver, logger *log.Logger, opts ScanOptions) (*TreeScan, error) {
	if logger == nil {
		logger = log.Default()
	}
	now := opts.Now
	if now == nil && (prior != nil || obs != nil) {
		panic("config: ScanDirTreeWith with a prior or an observer needs ScanOptions.Now " +
			"(the composition root's clock, e.g. time.Now in package main; #4458)")
	}
	if obs != nil {
		t0 := now()
		defer func() { obs.ObserveScanElapsed(now().Sub(t0)) }()
	}
	var ov *overlaySet
	if opts.Overlay != nil || len(opts.Overlays) > 0 {
		ov = &overlaySet{mkdirs: opts.OverlayMakesDirs}
		if opts.Overlay != nil {
			ov.files = append(ov.files, *opts.Overlay)
		}
		ov.files = append(ov.files, opts.Overlays...)
	}
	scan, err := walkDirTree(root, prior, obs, logger, walkFull, ov, now)
	if err != nil {
		return nil, err
	}
	if obs != nil && scan.Usable() {
		obs.SetLastScanComplete(now())
	}
	return scan, nil
}

// Usable reports whether the scan is a whole tree a consumer may apply: no
// duplicate-tenant Conflict, the root itself was listed (RootWalkErr nil),
// and at least one config file was kept. It is the condition for
// ScanDirTree's last-scan-complete stamp (#2592): an unlistable root or an
// emptied tree is a frozen exporter, not a completed scan, and stamping it
// kept ConfigScanFailing quiet. Package main's scanVerdict asks the same
// three questions to pick a scan-failure reason.
func (s *TreeScan) Usable() bool {
	return s.Conflict == nil && s.RootWalkErr == nil && len(s.Files) > 0
}

// walkMode selects how much of the tree walkDirTree visits. Unexported on
// purpose: the only non-full callers are scanRootDefaults and
// scanRootPlatform in this package.
type walkMode int

const (
	// walkFull is ScanDirTree: the whole tree, every kept file hashed,
	// tenant files parsed for their declarations.
	walkFull walkMode = iota
	// walkRootCarriers visits ONLY the root directory and keeps ONLY the
	// entries the full walk would classify as defaults carriers there.
	walkRootCarriers
	// walkRootPlatform visits ONLY the root directory and keeps every
	// `_`-prefixed entry there — the defaults carriers AND the other root
	// platform files — so one walk answers both "which carrier" and "which
	// files carry a per-tenant `tenants:` layer" (#2208).
	walkRootPlatform
	// walkListOnly is walkFull without the tenant-declaration parse. For
	// ScanDirTreeFiles (`da-guard parse-tree`, #2897) only. (It used to be
	// the only mode that refused a special file; since #2939 every mode
	// does, by the same IsSpecialFile.)
	walkListOnly
	// walkNamesOnly is walkListOnly without reading any file: each kept
	// entry is opened (OpenConfFile, which also refuses a directory or a
	// special file) and closed, never read or hashed. For ScanDirTreeNames
	// (`da-guard parse-tree --list-only`, #3206) only.
	walkNamesOnly
)

// ScanDirTreeFiles is the walk of ScanDirTree — the same files, the same
// unreadable entries, the same defaults carriers, the same NotFiles — for a
// reader that wants every kept file's bytes and nothing decoded (#2897): no
// tenant file is parsed, so Tenants, Partials and Conflict are empty, and
// no metric or mtime fast path is involved. A special file is in
// Unreadable (UnreadableSpecialFile), never read, exactly as in ScanDirTree.
func ScanDirTreeFiles(root string, logger *log.Logger) (*TreeScan, error) {
	if logger == nil {
		logger = log.Default()
	}
	return walkDirTree(root, nil, nil, logger, walkListOnly, nil, nil)
}

// ScanDirTreeFilesWith is ScanDirTreeFiles of the tree as it is once every
// overlay is written (`da-guard write`, #3206): each one's bytes are
// read at its path in place of the disk, as FileOverlay says, all in the one
// walk; no two may name one path. mkdirs: a create whose directories are
// missing is taken as the writer that makes them leaves it — each missing
// directory recorded as the walk records it once it exists (Dirs, or a
// NotFileDirectory for a config-named one) — instead of refused; a
// directory on the way that exists is held to FileOverlay's rule. A refusal
// is an *OverlayError naming the path.
func ScanDirTreeFilesWith(root string, logger *log.Logger, overlays []FileOverlay, mkdirs bool) (*TreeScan, error) {
	if logger == nil {
		logger = log.Default()
	}
	return walkDirTree(root, nil, nil, logger, walkListOnly, &overlaySet{files: overlays, mkdirs: mkdirs}, nil)
}

// overlaySet is what one walk reads in place of the disk: the overlays, and
// whether a create's missing directories are taken as made
// (ScanDirTreeFilesWith).
type overlaySet struct {
	files  []FileOverlay
	mkdirs bool
}

// ScanDirTreeNames is ScanDirTreeFiles without reading a byte (#3206): the
// same walk, the same files, unreadable entries, defaults carriers and
// NotFiles, but each kept file is only opened and closed (OpenConfFile), so
// no TreeFile has Data or a Hash and Composite means nothing. It answers
// "which files are there and which can be opened" for a reader that wants no
// content — `da-guard parse-tree --list-only`.
//
// ⚠️ One difference from ScanDirTreeFiles, by construction: a file that opens
// but whose read then fails (an I/O error mid-file) is kept here and is an
// UnreadableReadError there. A defaults carrier in that state is therefore a
// selection candidate here and not there.
func ScanDirTreeNames(root string, logger *log.Logger) (*TreeScan, error) {
	if logger == nil {
		logger = log.Default()
	}
	return walkDirTree(root, nil, nil, logger, walkNamesOnly, nil, nil)
}

// scanRootDefaults is the root-only, carriers-only mode of the ONE walker
// (#1674 round 2). It exists for callers that need exactly one answer —
// "which defaults carrier does the chain read at the root, and what are its
// bytes" (RootMaxMetricsPerTenant, i.e. da-guard; until #2208 also the
// tenant-api merge core, which now reads scanRootPlatform) — and must not pay
// a full walk for it: measured on a 1000-file tree, a full ScanDirTree per
// call was ~100x main's cost.
//
// ⛔ It is walkDirTree with a mode, NOT a second lister: the root's entries
// go through the same hidden / extension / stat / read / classification code
// as a full scan, so readability and carrier selection
// (TreeScan.DefaultsCarriers) cannot drift from what the exporter reads.
// confd_walker_population_test pins walkDirTree as the only listing site.
// The returned scan has no tenants; only Files/Keys/Defaults and
// DefaultsCarriers are meaningful.
func scanRootDefaults(root string) (*TreeScan, error) {
	return walkDirTree(root, nil, nil, discardLogger, walkRootCarriers, nil, nil)
}

// scanRootPlatform is the root-only, platform-files mode of the ONE walker
// (#2208), for the tenant-api merge core (mergeTenantConfig): it needs the
// root defaults carrier AND every other root platform file, whose
// `tenants:` blocks /metrics applies to a tenant (rootPlatformKeys).
//
// ⛔ A SEPARATE MODE, NOT A WIDER walkRootCarriers. scanRootDefaults backs
// RootMaxMetricsPerTenant (da-guard) and is pinned file-for-file by
// TestRootOnlyScanSelectsWhatTheFullScanSelects ("the root-only walk holds
// nothing but root carriers"); widening it would make those callers read and
// hash every root `_` file for an answer that needs one.
//
// Carriers are `_`-prefixed, so this scan's DefaultsCarriers is the full
// scan's root pick; rootPlatformKeys over it is the full scan's root
// platform set (nothing below the root is kept, so there is nothing nested
// to exclude). Same lister, same hidden / extension / stat / read rules.
func scanRootPlatform(root string) (*TreeScan, error) {
	return walkDirTree(root, nil, nil, discardLogger, walkRootPlatform, nil, nil)
}

// dirLinkTargetIsWalked reports whether the directory symlink at linkPath
// resolves to a directory the walk from absRoot (already symlink-resolved,
// see AbsScanRoot) reaches by itself: inside absRoot, with no `.`-prefixed
// segment on the way (walkFull SkipDirs those). Then nothing under the link
// is lost — the same files are loaded through their real path — and #1972's
// WARN would be a false alarm. The root itself counts as reached.
//
// Anything else — a target outside the root, one whose path passes a hidden
// segment (kubelet's `team-a -> ..data/team-a` resolves into `..<ts>/`), or
// one that cannot be resolved — is NOT walked, and the caller warns.
//
// ⛔ Python twin: `_lib_consumer_read._dir_symlink_problem` (rule-file
// sources, not conf.d), for a link on no hidden path. Same rule, or one
// plane names a loss the other calls clean.
func dirLinkTargetIsWalked(absRoot, linkPath string) bool {
	real, err := filepath.EvalSymlinks(linkPath)
	if err != nil {
		return false
	}
	rel, err := filepath.Rel(absRoot, real)
	if err != nil {
		return false
	}
	if rel == "." {
		return true
	}
	// `..` (outside the root) is a hidden segment too.
	return !confdname.HasHiddenSegment(filepath.ToSlash(rel))
}

// walkDirTree is ScanDirTree without the metric contract: the walk, the
// hash, the classification and the hierarchy products. mode is walkFull for
// every production caller except scanRootDefaults and scanRootPlatform.
// ov is what the walk reads in place of the disk: ScanOptions.Overlay
// (walkFull) or ScanDirTreeFilesWith's overlays (walkListOnly); nil
// everywhere else. now is ScanOptions.Now: non-nil whenever prior is
// (ScanDirTreeWith checks), read only by the mtime fast-path.
func walkDirTree(root string, prior *TreeScan, obs ScanObserver, logger *log.Logger, mode walkMode, ov *overlaySet,
	now func() time.Time) (*TreeScan, error) {
	absRoot := AbsScanRoot(root)

	info, serr := os.Stat(absRoot)
	if serr != nil {
		return nil, fmt.Errorf("stat %q: %w", absRoot, serr)
	}
	if !info.IsDir() {
		return nil, fmt.Errorf("%q is not a directory", absRoot)
	}

	// Phase 1: enumerate. Stats come from the DirEntry so no extra os.Stat
	// per regular file (a symlink is statted through its target, below);
	// the read is deferred to phase 2 so the fast-path can skip it.
	// name is not stored: it is rel's last element (phase 2 slices it), so
	// the struct stays at its pre-#1969 size and the warm path's B/op with it.
	type entry struct {
		abs  string
		rel  string
		stat FileStat
		link *FileStat // symlinks only; see TreeFile.LinkStat
	}
	var entries []entry
	var unreadable []UnreadableFile
	var notFiles []NotFile
	var dirs []string // TreeScan.Dirs
	var rootWalkErr error
	// fullTree: the modes that walk the whole tree (walkFull's rules).
	fullTree := mode == walkFull || mode == walkListOnly || mode == walkNamesOnly
	relKey := func(path string) string {
		if r, err := filepath.Rel(absRoot, path); err == nil {
			return filepath.ToSlash(r)
		}
		return filepath.ToSlash(path)
	}
	dropUnreadable := func(path, reason string) {
		unreadable = append(unreadable, UnreadableFile{RelKey: relKey(path), Reason: reason})
	}
	dropStatError := func(path string, err error) {
		unreadable = append(unreadable, statErrorFile(relKey(path), err))
	}
	walkErr := filepath.WalkDir(absRoot, func(path string, d fs.DirEntry, werr error) error {
		if werr != nil {
			logger.Printf("WARN: walk error at %s: %v", path, werr)
			// A real directory below the root that cannot be listed (e.g.
			// permission denied): every file under it is lost, so it is
			// recorded like an unreadable file (#2115). The root's own
			// failure is not recorded here: the tree then holds no file and
			// the caller's "no .yaml files" error already stops the load. A
			// symlink to a directory never gets here (it is a leaf, not
			// walked).
			if path != absRoot {
				// ⛔ ONE RECORD PER PATH (#3206). A config-named directory
				// was recorded as a NotFile when WalkDir entered it; that it
				// cannot be listed is the stronger fact (nothing under it was
				// seen), and it says "a directory" as well — so the walk error
				// replaces the NotFile instead of standing beside it. Two
				// records for one path would give `parse-tree` two entries
				// for it, which every reader refuses whole.
				rel := relKey(path)
				notFiles = slices.DeleteFunc(notFiles, func(nf NotFile) bool { return nf.RelKey == rel })
				dirs = slices.DeleteFunc(dirs, func(d string) bool { return d == rel })
				dropUnreadable(path, UnreadableWalkError)
			} else {
				rootWalkErr = werr
			}
			return nil
		}
		name := d.Name()
		if d.IsDir() {
			if path != absRoot && (!fullTree || confdname.IsHidden(name)) {
				return fs.SkipDir
			}
			// Descended like any directory; recorded only (TreeScan.NotFiles,
			// TreeScan.Dirs).
			if path != absRoot && confdname.IsScanned(name) {
				notFiles = append(notFiles, NotFile{RelKey: relKey(path), Reason: NotFileDirectory})
			} else if path != absRoot {
				dirs = append(dirs, relKey(path))
			}
			return nil
		}
		if !confdname.IsScanned(name) {
			// ⛔ A DIRECTORY SYMLINK IS NOT FOLLOWED — SAY SO (#1972).
			// WalkDir lstat's every entry, so a symlink to a directory is a
			// non-dir leaf here and, lacking a config name, used to be dropped
			// in silence. kubelet's AtomicWriter projects a ConfigMap
			// `items[].path` with a sub-directory (`team-a/x.yaml`) as ONE
			// top-level directory link, `team-a -> ..data/team-a`: every
			// tenant under it vanished with no log and no WARN. Not followed
			// on purpose (a loop, or a tree seen twice through two names), so
			// the fix is to make the loss audible, not to walk it.
			//
			// `.`-prefixed names are excluded or every ConfigMap volume's own
			// `..data` link would fire. A link whose final target is a
			// directory this same walk reaches on its own (inside the root,
			// no `.`-prefixed segment — see dirLinkTargetIsWalked) loses
			// nothing and stays silent: `current -> team-b` next to a real
			// `team-b/` must not be reported as unloaded.
			//
			// Cost: every non-config-named, non-hidden symlink pays one extra
			// os.Stat per tick (a config-named one is statted below anyway).
			// In the kubelet flat layout that is zero for `.yaml` keys, but a
			// ConfigMap with other keys (`README.md -> ..data/README.md`)
			// pays it once per such key on every tick. Only a directory link
			// additionally pays EvalSymlinks. Repeats on every tick while the
			// link exists, the same cadence as the dangling-target WARN below.
			if fullTree && d.Type()&fs.ModeSymlink != 0 && !confdname.IsHidden(name) {
				if ti, terr := os.Stat(path); terr == nil && ti.IsDir() && !dirLinkTargetIsWalked(absRoot, path) {
					logger.Printf("WARN: %s is a symlink to a directory and is not followed; config files under it are NOT loaded", path)
					notFiles = append(notFiles, NotFile{RelKey: relKey(path), Reason: NotFileDirLink})
				}
			}
			return nil
		}
		if mode == walkRootCarriers && !confdname.IsDefaults(name) {
			return nil
		}
		if mode == walkRootPlatform && !confdname.IsReserved(name) {
			return nil
		}
		// ⛔ A SYMLINKED FILE IS JUDGED BY ITS LINK *AND* ITS TARGET (#1969).
		// d.Info() is the entry's LSTAT: for a symlink that is the link's own
		// mtime and size, which never move when the target does — a K8s
		// ConfigMap volume swaps `..data` to a new payload directory and
		// leaves every `key -> ..data/key` link untouched, and an in-place
		// edit of a link's target touches no link either. The mtime
		// fast-path below compared those link stats, matched, and carried
		// the PRIOR hash on every tick: a ConfigMap `..data` swap never
		// reloaded. The target's stat alone is not enough either: retargeting
		// the link itself (`ln -sfn`, or an atomic rename of a new link over
		// it) to another, already-written file whose size and mtime equal
		// the old target's leaves the target stat unchanged — only the
		// link's lstat moves. So a symlinked entry carries BOTH — Stat is
		// the target's (os.Stat), LinkStat the link's (d.Info()) — and the
		// fast-path needs both unchanged. Only symlinks pay the extra
		// syscall; ordinary entries keep d.Info() alone (the warm-path
		// benches pin that).
		//
		// The guard's age is the NEWER of the two mtimes, i.e. both must be
		// older than TreeScanMtimeGuard. The guard exists because an mtime
		// inside the filesystem's resolution window cannot prove the bytes
		// settled; that is true of whichever side moved last, so the
		// conservative reading is the one that re-reads when either is young.
		//
		// A target that cannot be statted (dangling link, permission) drops
		// the entry with a WARN, exactly like a read failure in phase 2: the
		// file is in no map, so a dangling defaults carrier is not a
		// candidate for DefaultsCarriers and the next spelling in the
		// directory is selected instead of the unreadable one keeping its
		// prior hash. The WARN repeats on every tick while the link dangles,
		// the same cadence as the phase-2 read-failure WARN.
		//
		// Residual gap, left open on purpose: two ModTime+Size pairs are not
		// identity. A change is missed only when BOTH the link's lstat and
		// the target's stat come out equal to the prior's — e.g. a `..data`
		// swap (links untouched) to a payload file with the same size and the
		// same mtime (to the filesystem's resolution) as the old one. What
		// protects the kubelet path is that kubelet writes the new payload at
		// swap time, so the target's mtime differs from the old file's and
		// the stat comparison fails. (The guard does not help there: the
		// default -reload-interval is 30s against a 2s TreeScanMtimeGuard, so
		// the tick that sees a swap almost never falls inside it.) dev+inode
		// would close the gap, but they live in FileInfo.Sys() —
		// *syscall.Stat_t on unix, no inode on Windows — so it needs a
		// per-platform build-tagged file; not done. (A SAME file rewritten
		// within its mtime tick after a read inside the guard is a different
		// case, closed by TreeFile.ReadInsideGuard, #4632.)
		var st FileStat
		var link *FileStat
		if d.Type()&fs.ModeSymlink != 0 {
			linkInfo, lerr := d.Info()
			if lerr != nil {
				logger.Printf("WARN: cannot stat %s: %v", path, lerr)
				dropStatError(path, lerr)
				return nil
			}
			targetInfo, terr := os.Stat(path)
			if terr != nil {
				logger.Printf("WARN: cannot stat symlink target of %s (dropped): %v", path, terr)
				dropStatError(path, terr)
				return nil
			}
			// ⛔ #2939: never opened, in any mode — see IsSpecialFile.
			if IsSpecialFile(targetInfo.Mode()) {
				logger.Printf("WARN: %s is a symlink to a special file (not a regular file) and is not read", path)
				dropUnreadable(path, UnreadableSpecialFile)
				return nil
			}
			st = FileStat{ModTime: targetInfo.ModTime().UnixNano(), Size: targetInfo.Size()}
			link = &FileStat{ModTime: linkInfo.ModTime().UnixNano(), Size: linkInfo.Size()}
		} else {
			// ⛔ #2939: never opened, in any mode — see IsSpecialFile.
			// d.Type() is the lstat type bits (a directory never gets here).
			if IsSpecialFile(d.Type()) {
				logger.Printf("WARN: %s is a special file (not a regular file) and is not read", path)
				dropUnreadable(path, UnreadableSpecialFile)
				return nil
			}
			entryInfo, ierr := d.Info()
			if ierr != nil {
				logger.Printf("WARN: cannot stat %s: %v", path, ierr)
				dropStatError(path, ierr)
				return nil
			}
			st = FileStat{ModTime: entryInfo.ModTime().UnixNano(), Size: entryInfo.Size()}
		}
		rel, rerr := filepath.Rel(absRoot, path)
		if rerr != nil {
			logger.Printf("WARN: cannot relativise %s: %v", path, rerr)
			return nil
		}
		entries = append(entries, entry{abs: filepath.Clean(path), rel: filepath.ToSlash(rel), stat: st, link: link})
		return nil
	})
	// ⚠️ Unreachable today (#2592): the callback above returns only nil or
	// fs.SkipDir, and WalkDir turns SkipDir into nil, so a walk error never
	// gets here — it is logged (and, below the root, recorded in Unreadable;
	// on the root, in RootWalkErr) by the callback instead. Kept so that a
	// future callback returning a real error fails the scan rather than
	// being dropped; the root's own stat failures are the error returns
	// above.
	if walkErr != nil {
		return nil, fmt.Errorf("walk %q: %w", absRoot, walkErr)
	}

	// The overlays' entries: the listed file each one substitutes, or a new
	// entry in its walk-order place (create). overlayData is rel → bytes,
	// nil for none.
	var overlayData map[string][]byte
	if ov != nil && len(ov.files) > 0 {
		listed := make(map[string]int, len(entries))
		for i, e := range entries {
			listed[e.rel] = i
		}
		overlayData = make(map[string][]byte, len(ov.files))
		var creates []entry
		made := map[string]bool{}    // directories the creates take as made
		removed := map[string]bool{} // listed files taken as gone
		for _, o := range ov.files {
			if _, twice := overlayData[o.Rel]; twice || removed[o.Rel] {
				return nil, &OverlayError{Rel: o.Rel, Reason: "is given twice"}
			}
			at, isListed := listed[o.Rel]
			if o.Remove {
				if !isListed {
					return nil, &OverlayError{Rel: o.Rel, Reason: "is no file the walk lists; there is nothing to remove"}
				}
				removed[o.Rel] = true
				continue
			}
			missing, oerr := overlayCheck(absRoot, o.Rel, isListed, ov.mkdirs, unreadable)
			if oerr != nil {
				return nil, oerr
			}
			if isListed {
				if _, rerr := ReadConfFile(entries[at].abs); rerr != nil {
					// Listed by name, yet not a file phase 2 reads (a
					// config-named symlink to a directory, a file it may not
					// read): substituting it would resolve a tree the
					// exporter never serves.
					return nil, &OverlayError{Rel: o.Rel, Reason: "exists but is not a file the walk lists " +
						"(a directory, a symlink to one, a special or unreadable file): " + rerr.Error()}
				}
			} else {
				abs := filepath.Join(absRoot, filepath.FromSlash(o.Rel))
				creates = append(creates, entry{abs: filepath.Clean(abs), rel: o.Rel})
				for _, d := range missing {
					made[d] = true
				}
			}
			overlayData[o.Rel] = append(make([]byte, 0, len(o.Data)), o.Data...) // never nil: Data marks "cached"
		}
		if len(removed) > 0 {
			kept := entries[:0:0]
			for _, e := range entries {
				if !removed[e.rel] {
					kept = append(kept, e)
				}
			}
			entries = kept
		}
		if len(creates) > 0 {
			// Walk order is lexical per directory, depth first: the creates
			// in that order, merged into the walk's (already in it).
			sort.Slice(creates, func(i, j int) bool { return walkOrderLess(creates[i].rel, creates[j].rel) })
			merged := make([]entry, 0, len(entries)+len(creates))
			i, j := 0, 0
			for i < len(entries) || j < len(creates) {
				if j == len(creates) || (i < len(entries) && !walkOrderLess(creates[j].rel, entries[i].rel)) {
					merged = append(merged, entries[i])
					i++
				} else {
					merged = append(merged, creates[j])
					j++
				}
			}
			entries = merged
		}
		// A directory a create takes as made is recorded as the walk would
		// record it once it exists: a config-named one is a NotFile
		// (NotFileDirectory), any other a Dirs entry (none is hidden:
		// overlayCheck refuses a hidden segment).
		for d := range made {
			if _, file := overlayData[d]; file {
				return nil, &OverlayError{Rel: d, Reason: "is a file one overlay creates and a directory another one's path runs through"}
			}
			if confdname.IsScanned(path.Base(d)) {
				notFiles = append(notFiles, NotFile{RelKey: d, Reason: NotFileDirectory})
			} else {
				dirs = append(dirs, d)
			}
		}
	}

	scan := &TreeScan{
		AbsRoot:  absRoot,
		Files:    make(map[string]*TreeFile, len(entries)),
		Keys:     make([]string, 0, len(entries)),
		Defaults: make(map[string]bool),
	}

	// Phase 2: hash + classify, in WALK order (the duplicate-tenant error
	// names the first two files in that order, as it always has).
	var walkOrder []*TreeFile
	for _, e := range entries {
		name := e.rel[strings.LastIndexByte(e.rel, '/')+1:]
		f := &TreeFile{
			AbsPath:    e.abs,
			RelKey:     e.rel,
			Stat:       e.stat,
			LinkStat:   e.link,
			IsDefaults: confdname.IsDefaults(name),
		}

		var pf *TreeFile
		if prior != nil {
			pf = prior.Files[e.rel]
		}
		odata, overlaid := overlayData[e.rel]
		if !overlaid && pf != nil && pf.Hash != "" && !pf.ParseFailed && !pf.ReadInsideGuard &&
			pf.Stat == f.Stat && sameLinkStat(pf.LinkStat, f.LinkStat) &&
			now().Sub(time.Unix(0, guardMtime(f.Stat, f.LinkStat))) > TreeScanMtimeGuard {
			f.Hash = pf.Hash
			// ⛔ THE CARRY. Reusing the hash without the declarations would
			// make the tenant vanish from the hierarchy on every quiet tick.
			// The slice is SHARED, not copied: TenantIDs is never mutated
			// after parseTenantDecls builds it (see the field's doc), and a
			// copy per file was 1000 allocs on every quiet tick of a
			// 1000-tenant tree.
			f.TenantIDs = pf.TenantIDs
			f.Reused = true
		} else {
			// The guard clock for ReadInsideGuard, taken BEFORE the read: a
			// stall between the read and a later clock would age the bytes
			// past the guard they were read inside. An earlier instant only
			// flags more reads, never fewer (#4632).
			var readAt time.Time
			if now != nil {
				readAt = now()
			}
			// ReadConfFile, not os.ReadFile: an entry swapped for a FIFO
			// since phase 1 judged it is refused here without blocking.
			var data []byte
			var rerr error
			switch {
			case overlaid:
				data = odata
			case mode == walkNamesOnly:
				// Opened, judged (a directory or a special file is refused
				// on the fd) and closed; never read.
				var fh *os.File
				if fh, _, rerr = OpenConfFile(e.abs); rerr == nil {
					_ = fh.Close() // read-only fd, nothing read
				}
			default:
				data, rerr = ReadConfFile(e.abs)
			}
			if rerr != nil {
				logger.Printf("WARN: cannot read %s: %v", e.abs, rerr)
				// A config-named symlink to a directory stats fine and fails
				// here; it is never followed, so it is not "unreadable"
				// (see TreeScan.Unreadable). The extra stat runs only on
				// this failure path.
				if errors.Is(rerr, ErrSpecialFile) {
					unreadable = append(unreadable, UnreadableFile{RelKey: e.rel, Reason: UnreadableSpecialFile})
				} else if ti, serr := os.Stat(e.abs); serr != nil || !ti.IsDir() {
					unreadable = append(unreadable, UnreadableFile{RelKey: e.rel, Reason: UnreadableReadError})
				} else if fullTree {
					notFiles = append(notFiles, NotFile{RelKey: e.rel, Reason: NotFileDirLink})
				}
				continue
			}
			// Read while its mtime was still inside the guard: the next scan
			// reads it again instead of reusing it (#4632, ReadInsideGuard). A
			// scan with no clock (a cold scan, no prior, no observer) cannot
			// tell, so it says inside: a later scan re-reads once, never reuses
			// bytes nobody judged settled.
			f.ReadInsideGuard = now == nil || readAt.Sub(time.Unix(0, guardMtime(f.Stat, f.LinkStat))) <= TreeScanMtimeGuard
			// ScanDirTreeNames opened and closed the file, never read it: no
			// hash, no bytes, no declarations.
			if mode != walkNamesOnly {
				f.Hash = fmt.Sprintf("%x", sha256.Sum256(data))
				if pf == nil || pf.Hash != f.Hash {
					f.Data = data
				}
				switch {
				case confdname.IsReserved(name), mode == walkListOnly:
					// Never parsed for tenants (ScanDirTreeFiles parses nothing).
				case pf != nil && pf.Hash == f.Hash && !pf.ParseFailed:
					// Same bytes as the prior: the declarations cannot differ, so
					// carry them instead of parsing again. A prior that failed to
					// parse is excluded on purpose — it must be re-parsed (and
					// re-counted) every scan, see ParseFailed. Shared, not copied
					// (immutable once built).
					f.TenantIDs = pf.TenantIDs
				default:
					var partial ThresholdConfig
					f.TenantIDs, partial, f.ParseFailed = parseTenantDecls(e.abs, data, obs, logger)
					f.Parsed = true
					if !f.ParseFailed {
						if scan.Partials == nil {
							scan.Partials = make(map[string]ThresholdConfig)
						}
						scan.Partials[e.rel] = partial
					}
				}
			}
		}

		scan.Files[e.rel] = f
		scan.Keys = append(scan.Keys, e.rel)
		walkOrder = append(walkOrder, f)
		if f.IsDefaults {
			scan.Defaults[e.abs] = true
		}
	}

	// Composite (treeIdentity) is taken over these, once they are sorted.
	sort.Strings(scan.Keys)
	if len(unreadable) > 0 {
		sort.Slice(unreadable, func(i, j int) bool { return unreadable[i].RelKey < unreadable[j].RelKey })
		scan.Unreadable = unreadable
	}
	scan.RootWalkErr = rootWalkErr
	if len(notFiles) > 0 {
		sort.Slice(notFiles, func(i, j int) bool { return notFiles[i].RelKey < notFiles[j].RelKey })
		scan.NotFiles = notFiles
	}
	if len(dirs) > 0 {
		sort.Strings(dirs)
		scan.Dirs = dirs
	}
	scan.Composite = treeIdentity(scan)

	// Tenant attribution + cross-file duplicate detection (#127 guardrail:
	// silently preferring one file would mask config drift).
	//
	// ⛔ The loop does NOT stop at the first conflict (#1677 W2). Stopping
	// left every tenant unattributed, so a per-tenant reader (ResolveEffective,
	// ScopeEffective) could not tell "tx is a duplicate" from "innocent ty
	// lives in c.yaml". The whole-tree verdict is unchanged — Conflict is the
	// first duplicate in walk order and Tenants stays nil under it — and the
	// per-tenant view is kept unexported behind Locate.
	tenants := make(map[string]string)
	var dups map[string]*DuplicateTenantError
	for _, f := range walkOrder {
		for _, tid := range f.TenantIDs {
			prev, exists := tenants[tid]
			if !exists {
				tenants[tid] = f.AbsPath
				continue
			}
			if prev == f.AbsPath {
				continue
			}
			if _, seen := dups[tid]; seen {
				continue // a third declaring file: the first two are what we name
			}
			dup := &DuplicateTenantError{TenantID: tid, PathA: prev, PathB: f.AbsPath}
			if dups == nil {
				dups = make(map[string]*DuplicateTenantError)
			}
			dups[tid] = dup
			if scan.Conflict == nil {
				scan.Conflict = dup
			}
		}
	}
	scan.attrib = tenants
	scan.dups = dups
	if scan.Conflict == nil {
		scan.Tenants = tenants
	}
	// The inheritance graph is NOT built here — see InheritanceGraph.
	return scan, nil
}

// Locate is the per-tenant view of the walk, and the ONLY one that survives
// a conflict: it answers for one tenant regardless of whether some OTHER
// tenant is duplicated.
//
//   - tenant declared in two or more files → that tenant's own
//     *DuplicateTenantError (its first two declaring files, walk order);
//   - tenant declared nowhere (or only in `_`-prefixed / unparseable files)
//     → ErrTenantNotFound;
//   - otherwise → the absolute path (under AbsRoot) of its declaring file.
//
// ⚠️ This is deliberately NOT what the exporter does with a conflict: the
// exporter rejects the whole tree (Conflict / nil Tenants). Locate is for the
// read-only diagnostics (ResolveEffective, ScopeEffective), where refusing to
// describe an innocent tenant because a neighbour is broken would only hide
// the one answer the operator asked for.
func (s *TreeScan) Locate(tenantID string) (absPath string, err error) {
	if d, ok := s.dups[tenantID]; ok {
		return "", d
	}
	attrib := s.attrib
	if attrib == nil {
		// A TreeScan not produced by the walk (e.g. a test-built prior) has
		// no private attribution; Tenants is the same information there.
		attrib = s.Tenants
	}
	p, ok := attrib[tenantID]
	if !ok {
		return "", ErrTenantNotFound
	}
	return p, nil
}

// parseTenantDecls judges one tenant file with the FULL decode
// (ParseConfigFile, #1957) and returns its sorted tenant IDs — the keys of
// the decoded Tenants — together with the decoded config, which the caller
// hands to the flat plane through TreeScan.Partials. It calls it through
// ParseTenantFile, which also rejects a non-UTF-8 tenant id (#2266).
//
// ⛔ THE FULL DECODE, NOT THE SHAPE THIS FUNCTION NEEDS. It used to decode
// only `tenants:` into map[string]yaml.Node, which accepted files the flat
// plane's full decode rejects (a scalar tenant body, a `defaults:` block of
// the wrong shape beside the tenants); those tenants then resolved through
// /effective and da-guard while /metrics never served them. A file rejected
// here now declares NO tenant on any plane. The cold-scan cost of decoding
// the whole file is paid once: the flat plane reuses the result instead of
// decoding the same bytes again.
//
// ⛔ THE ONE PLACE A TENANT FILE'S PARSE FAILURE IS REPORTED (#1957).
// Returns (nil, _, true) for a file the decode rejects: logged in the flat
// plane's historical wording (`WARN: skip unparseable file …`) and counted on
// obs (when non-nil) exactly ONCE per scan (a watch tick that detects a
// change scans twice; see package main's IncParseFailure for the defaults-
// file unit, which differs). The flat plane reads
// TreeFile.ParseFailed and neither re-logs nor re-counts — before #1957 a
// syntax error was counted by both, and after the decode was unified a type
// error would have been too. Returns (nil, cfg, false) for a valid file
// without tenants (a commented-out placeholder, a file carrying only
// profiles, is not an error).
func parseTenantDecls(absPath string, data []byte, obs ScanObserver, logger *log.Logger) (ids []string, cfg ThresholdConfig, failed bool) {
	cfg, perr := ParseTenantFile(data)
	if perr != nil {
		logger.Printf("WARN: skip unparseable file %q: %v", absPath, perr)
		// Basename, not full path, to cap label cardinality (A-8d).
		observeParseFailure(obs, filepath.Base(absPath), perr)
		return nil, ThresholdConfig{}, true
	}
	if len(cfg.Tenants) == 0 {
		return nil, cfg, false
	}
	ids = make([]string, 0, len(cfg.Tenants))
	for tid := range cfg.Tenants {
		ids = append(ids, tid)
	}
	sort.Strings(ids)
	return ids, cfg, false
}

// RelHashes / RelMtimes / DataCache are the flat plane's projections (keys
// are root-relative slash paths). Fresh maps every call: the manager keeps
// the previous scan's maps as the next prior and must not see them mutate.
func (s *TreeScan) RelHashes() map[string]string {
	out := make(map[string]string, len(s.Files))
	for k, f := range s.Files {
		out[k] = f.Hash
	}
	return out
}

// RelMtimes — see RelHashes.
func (s *TreeScan) RelMtimes() map[string]FileStat {
	out := make(map[string]FileStat, len(s.Files))
	for k, f := range s.Files {
		out[k] = f.Stat
	}
	return out
}

// DataCache — see RelHashes. Only files whose Data is non-nil appear.
func (s *TreeScan) DataCache() map[string][]byte {
	out := make(map[string][]byte)
	for k, f := range s.Files {
		if f.Data != nil {
			out[k] = f.Data
		}
	}
	return out
}

// ReleaseData drops the cached bytes AND the decoded Partials once the plane
// that needed them has consumed them. The manager retains the scan as the
// next prior, and the prior reads only Hash, Stat, TenantIDs and
// ParseFailed — keeping a cold load's bytes or decoded configs alive until
// the first reload would be a silent retention the cache never had.
func (s *TreeScan) ReleaseData() {
	for _, f := range s.Files {
		f.Data = nil
	}
	s.Partials = nil
}

// AbsHashes is the hierarchy plane's projection (keys are Clean absolute
// paths under the resolved root).
func (s *TreeScan) AbsHashes() map[string]string {
	out := make(map[string]string, len(s.Files))
	for _, f := range s.Files {
		out[f.AbsPath] = f.Hash
	}
	return out
}

// AbsScanRoot is ResolveScanRoot preceded by the absolutisation every caller
// needs and one of them once forgot.
//
// ⛔ The exporter's `-config-dir` is frequently relative, while the walker
// stores absolute paths. Comparing the two without this made EVERY defaults
// file look like a subtree file — measured on the repo's own flat golden
// fixtures, whose ROOT defaults keys were then copied into tenant maps. That
// was fixed in place; this hoists the three-line derivation out of the one
// caller that had it so a second caller cannot get it subtly different.
// (#1569 sweep B-2.)
func AbsScanRoot(dir string) string {
	clean := filepath.Clean(dir)
	if abs, err := filepath.Abs(dir); err == nil {
		clean = filepath.Clean(abs)
	}
	return ResolveScanRoot(clean)
}

// ResolveScanRoot is the ONE derivation of "which directory is the conf.d
// root" that every enumerator over that tree must use.
//
// ⛔ IT EXISTS BECAUSE HAVING TWO OF THEM IS THIS TICKET'S ENTIRE DEFECT
// CLASS. `filepath.WalkDir` lstats its root and never follows a symlink, so
// each scanner that starts from an unresolved `-config-dir` silently sees an
// EMPTY tree when that path is a link. Fixing only the flat scanner produced
// exactly the split this PR closes, one layer down: measured on a symlinked
// root, `GetConfig()` had the tenant while `hierarchy.enabled` was false and
// `tenantSources` was empty, so the tenant's series carried the ROOT default
// (50) instead of the subtree's (90) — and the divergence audit reports only
// the opposite direction, so the gauge stayed at 0. (#1569 blind review.)
// ResolveEffective / ScopeEffective reach it through ScanDirTree since W2
// (#1677 F1), and ScopeEffective also resolves its --scope with AbsScanRoot
// so a root and a scope spelled through different links still compare as
// one tree (pinned by tree_scan_parity_test.go).
//
// ⚠️ Falls back to the given path when resolution fails (dangling link,
// permission), so the caller's own error handling still decides — this
// function never turns a broken path into a different one.
func ResolveScanRoot(dir string) string {
	if resolved, err := filepath.EvalSymlinks(dir); err == nil {
		return resolved
	}
	return dir
}

// overlayCheck holds the FileOverlay at rel to FileOverlay's rule; listed:
// the walk lists a file at rel (a substitute; the caller checks that phase 2
// reads it). For a create it returns the directories on the way that are
// missing (root-relative, outermost first) — always none unless mkdirs,
// which takes them as made instead of refusing. unreadable is the walk's own
// record, for a parent it could not list. Every refusal is an *OverlayError.
func overlayCheck(absRoot, rel string, listed, mkdirs bool, unreadable []UnreadableFile) ([]string, error) {
	refuse := func(format string, a ...any) ([]string, error) {
		return nil, &OverlayError{Rel: rel, Reason: fmt.Sprintf(format, a...)}
	}
	if rel == "" || strings.HasPrefix(rel, "/") || filepath.IsAbs(rel) || filepath.VolumeName(rel) != "" {
		return refuse("must be relative to the config dir")
	}
	if path.Clean(rel) != rel || rel == "." || rel == ".." || strings.HasPrefix(rel, "../") || strings.Contains(rel, "\\") {
		return refuse("must be a clean path inside the config dir (no '..', no '.' segment, '/' only)")
	}
	if !confdname.IsScannedPath(rel) {
		return refuse("is not a name the walk reads (a hidden segment, or not a .yaml / .yml file)")
	}
	if listed {
		return nil, nil // substitute
	}
	// Create: every directory on the way exists, is a real directory and was
	// listed by the walk (under mkdirs: or is missing, and so is every one
	// below it) — then nothing may be at rel itself.
	parts := strings.Split(rel, "/")
	cur := absRoot
	var missing []string
	for k, seg := range parts[:len(parts)-1] {
		if missing == nil {
			cur = filepath.Join(cur, seg)
			fi, err := os.Lstat(cur)
			switch {
			case mkdirs && errors.Is(err, fs.ErrNotExist):
			case err != nil || !fi.IsDir():
				return refuse("its parent %q is not a directory the walk descends (missing, a symlink or not a directory)", strings.Join(parts[:k+1], "/"))
			default:
				continue
			}
		}
		missing = append(missing, strings.Join(parts[:k+1], "/"))
	}
	if missing == nil {
		if _, err := os.Lstat(filepath.Join(absRoot, filepath.FromSlash(rel))); err == nil || !errors.Is(err, fs.ErrNotExist) {
			return refuse("exists but is not a file the walk lists (a directory, a symlink to one, a special or unreadable file)")
		}
	}
	for _, u := range unreadable {
		if u.Reason == UnreadableWalkError && (u.RelKey == path.Dir(rel) || strings.HasPrefix(path.Dir(rel), u.RelKey+"/")) {
			return refuse("its parent %q could not be listed", u.RelKey)
		}
	}
	return missing, nil
}

// treeIdentity is the walk's identity (TreeScan.Composite, #4042): the
// SHA-256 of one record per thing the walk saw that an answer read from the
// tree can depend on, in this order —
//
//	f\x00<key>\x00<the file's SHA-256 hex>\n   every kept file, Keys order
//	u\x00<key>\n                                every Unreadable entry, by key
//	n\x00<key>\x00<reason>\n                    every NotFile, by key
//
// The key is in the record: a file renamed into another class
// (`db.yaml` → `_db.yaml`) or moved into a subdirectory changes what is served
// and, until #4042, left the hash of hashes alone. An Unreadable record
// names the path only, not why: a reason that flaps between stat and read
// failures on a flaky filesystem would otherwise reload on every flip, and
// the entry is dropped from what is served either way. Directories (Dirs)
// are not in it: an empty directory changes no answer.
//
// ⛔ THE ONE DEFINITION. The exporter's config_hash (/api/v1/config/identity),
// its flat- and hierarchical-mode change detection, and `da-guard parse-tree`
// (whose config_hash patch-config takes as what a pod serving a ConfigMap
// reports) all read this value; nothing re-implements it.
// tests/shared/config_identity_golden.json pins it against values computed
// without this code.
//
// Meaningful only for a walk that read every kept file (Hash set): not for
// ScanDirTreeNames (`parse-tree --list-only`), and over an overlay it is the
// identity of the tree the overlay describes, not of the one on disk.
func treeIdentity(scan *TreeScan) string {
	h := sha256.New()
	// One buffer for every record (#1939): `Write([]byte(s))` made a fresh
	// copy per file — 1000 allocations per tick on a 1000-file tree.
	var buf []byte
	for _, k := range scan.Keys {
		buf = append(append(append(append(buf[:0], 'f', 0), k...), 0), scan.Files[k].Hash...)
		h.Write(append(buf, '\n'))
	}
	for _, u := range scan.Unreadable {
		buf = append(append(buf[:0], 'u', 0), u.RelKey...)
		h.Write(append(buf, '\n'))
	}
	for _, n := range scan.NotFiles {
		buf = append(append(append(append(buf[:0], 'n', 0), n.RelKey...), 0), n.Reason...)
		h.Write(append(buf, '\n'))
	}
	return fmt.Sprintf("%x", h.Sum(nil))
}

// walkOrderLess reports whether WalkDir visits root-relative file a before b.
func walkOrderLess(a, b string) bool {
	as, bs := strings.Split(a, "/"), strings.Split(b, "/")
	for i := 0; i < len(as) && i < len(bs); i++ {
		if as[i] != bs[i] {
			return as[i] < bs[i]
		}
	}
	return len(as) < len(bs)
}
