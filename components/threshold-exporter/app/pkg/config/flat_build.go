//config:layer merge

package config

// Flat-plane parse helpers + multi-file merge, and BuildFlatConfig — the
// build of the ThresholdConfig the exporter's collector serves. Moved from
// package main (flat_scanner.go, and the body of config.go's commitFlatFrom)
// in #1988 so the build can be shared; package main calls the exported forms
// below. The directory walk itself is ScanDirTree (tree_scan.go).
//
// Functions:
//
//   BuildFlatConfig(...)     — scan → merged ThresholdConfig (parse, boundary
//                              rules, then the projection of the tree's layers:
//                              tree_layers.go).
//   applyBoundaryRules(...)  — enforce "state_filters / defaults /
//                              optional_overrides only in a defaults
//                              carrier; profiles only in `_` files"
//                              convention.
//   MergePartialConfigs(...) — the file layers of per-file partials
//                              merged into a single ThresholdConfig
//                              (tree_layers.go: newTreeLayers,
//                              projectFiles).

import (
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"log"
	"path"
	"path/filepath"
	"slices"
	"sort"
	"strings"
	"time"
	"unicode/utf8"

	"gopkg.in/yaml.v3"

	"github.com/vencil/threshold-exporter/pkg/confdname"
)

// FlatBuildInput is what BuildFlatConfig reads besides the scan: the previous
// commit's flat cache (for the partial reuse described below) and the subtree
// defaults chain the hierarchy plane derived from the same scan. The levels of
// that chain are the build's own decode of the scan's defaults files
// (chainDefaultsOf), not an input.
type FlatBuildInput struct {
	Root           string                     // conf.d root as given (display paths, subtree root test)
	PriorHashes    map[string]string          // previous commit's per-file hashes (nil on a cold load)
	PriorConfigs   map[string]ThresholdConfig // previous commit's parsed partials (nil on a cold load)
	TenantDefaults map[string][]string        // tenantID → defaults chain (InheritanceGraph.TenantDefaults)
	// ParsedDefaults is the hierarchy plane's parse of the scan's defaults
	// files (ParseDefaultsFiles), carried for the reports a load builds
	// beside the build (subtreeReservedKeys). BuildFlatConfig does not read
	// it.
	ParsedDefaults map[string]map[string]any
	Obs            ScanObserver // parse-failure counter; may be nil
	Logger         *log.Logger  // must be non-nil
	// Platform is the root platform files a reader decoded from this scan's
	// bytes before the build (LoadRootPlatformFiles — the exporter's
	// merged_hash runs first): the build takes such a file's decode in place
	// of its own when it is of the bytes the build holds, so the file is
	// decoded once and the build's partial carries the same record. nil:
	// the build decodes every file itself.
	Platform []PlatformFile
	// ProfileLogf receives the profile expansion's WARNs (unknown profile,
	// declared-key fill); nil = Logger.Printf. Only ScopeEffective
	// sets it, to keep those WARNs on the process log while discarding the
	// rest of the build's lines, as it did before.
	ProfileLogf func(format string, args ...any)
	// At is the instant the build answers for: a threshold value whose
	// `expires:` has passed at At is merged as if not written (expiry.go).
	// Required: a zero At panics (mustAt).
	At time.Time
}

// FlatBuild is BuildFlatConfig's result: the merged config the collector
// serves, the per-file partials it was merged from (the next commit's
// PriorConfigs), applySubtreeDefaults' returns (the filled count, and its
// unreachable set as undeliverableThresholds splits it), and the files this
// build dropped because they did not parse.
type FlatBuild struct {
	Config        ThresholdConfig
	FileConfigs   map[string]ThresholdConfig
	SubtreeFilled int
	// Undeliverable is tenantID → each threshold key the tenant inherits from
	// a subtree `_defaults.yaml` that nothing on the output plane iterates
	// (keyCanReachTheOutputPlane): the key is in neither the root defaults
	// nor `optional_overrides:`, so /metrics never carries it — filtered by
	// undeliverableThresholds (no reserved or routing key, no key
	// resolveBaseRows never serves, no key the subtree switches off). The
	// value is the one of the deepest defaults level that writes the key in
	// a threshold shape (a deeper level writing it in another shape, e.g. a
	// YAML bool, is skipped), normalised by scheduledValueFromRaw (a YAML
	// `1e6` is "1e+06") — not the file's text. nil when there is none.
	//
	// ⛔ THE ONE SET. The exporter's ERROR and
	// da_config_subtree_undeliverable_tenants (UndeliverableKeys), da-guard's
	// subtree_default_undeliverable (ScopedTenants.Undeliverable), `da-guard
	// served-values` (LoadReport.Undeliverable) and the not_served
	// `undeliverable` reason all read this field; the unfiltered set stays
	// inside BuildFlatConfig. Before, the exporter read the unfiltered set and
	// paged on a subtree `disable` da-guard passed.
	Undeliverable map[string]map[string]ScheduledValue
	// DisabledUndeclared is tenantID → the sorted keys the tenant inherits
	// from a subtree `_defaults.yaml` that nothing on the output plane
	// iterates (as for Undeliverable) and that the subtree switches off all
	// day — the default and every window disabled (disabledEverywhere):
	// /metrics is the same as if the root served the key and the subtree
	// disabled it. Not undeliverable — the exporter logs a WARN for it when
	// the set changes (a disable of a key with no root value changes no
	// output; it may be a typo) and does not count it on the gauge.
	// nil when there is none.
	DisabledUndeclared map[string][]string
	// ParseFailed is the scan keys (root-relative slash paths, in scan.Keys
	// order, which is sorted) of the files that contribute nothing to Config
	// because they failed to parse: a tenant file the walker rejected
	// (TreeFile.ParseFailed), a `_`-prefixed file parsePartialConfig
	// rejected, and a nested `_` file the syntax probe rejected — the three
	// places that count da_config_parse_failure_total on this build. nil
	// when every file parsed. The exporter does not read it: it has
	// the counter and the log line. A reader without either (tenant-api via
	// LoadDirAt) would otherwise see a broken tenant file as a tenant that
	// does not exist.
	ParseFailed []string
	// RootNullUndeclared is tenantID → each threshold key the tenant's
	// config sets (its own file, a root platform `tenants:` entry or a
	// profile) that /metrics does not serve because the root
	// `_defaults.yaml` writes it — or, for a `<base>_critical` key, its base
	// — as null, which is no write (rootNullUndeclared). da-guard reports it as
	// root_default_null_undeclared. nil when there is none.
	//
	// ⚠️ Filled only when this build decoded the root carrier's bytes —
	// every cold build (LoadDirAt, ScopeEffective). A warm exporter reload
	// that reuses the carrier's prior partial leaves it nil; the exporter
	// does not read it.
	RootNullUndeclared map[string][]RootNullKey
	// RootDefaultsUnread is, when the root carrier has no `defaults:`
	// mapping, each of its top-level keys that act when merged
	// (ActsWhenMerged — da-guard's root_defaults_unwrapped predicate: not a
	// ThresholdConfig field, not a key another reader takes from the top
	// level such as `_routing_defaults`), sorted by key. The defaults-chain merge
	// behind /effective reads the whole document then and shows them;
	// /metrics does not carry them. nil when there is none, and when the
	// root carrier failed to parse (it is in ParseFailed then).
	//
	// ⚠️ Filled only when this build decoded the root carrier's bytes, like
	// RootNullUndeclared.
	RootDefaultsUnread []UnreadKey
	// RootDefaultsRefused is the root carrier's RootDefaultRefusals: every
	// key under its `defaults:` whose value the root decode refuses, with the
	// text the file wrote. The value in Config.Defaults is the
	// verdict (refusedDefault); this is the only place the text is kept. nil
	// when there is none, and when the root carrier failed to parse.
	//
	// ⚠️ Filled only when this build decoded the root carrier's bytes, like
	// RootNullUndeclared.
	RootDefaultsRefused []RootDefaultRefusal
	// RootDefaultsUnjudged: the root carrier is in ParseFailed, so its
	// `defaults:` was never decoded — RootDefaultsRefused and the root's
	// reserved keys are no verdict then, not "none" (#3250 review N1).
	RootDefaultsUnjudged bool
	// BuiltinSeeded is the built-in keys this build gave the platform's
	// value (seedBuiltinDefaults' answer): the merged `defaults:` holds no
	// finite value for them — not written, written as null, or refused —
	// sorted. A built-in key not listed takes the value `defaults:` gives
	// (Config.Defaults). nil when BuiltinWithheld.
	BuiltinSeeded []string
	// BuiltinWithheld: the root carrier exists but this build could not read
	// it (unreadable on the walk, or dropped whole), so the built-in layer is
	// withheld and no built-in key has a value (builtin_defaults.go).
	BuiltinWithheld bool
	// RejectedChainValues is, per subtree defaults file of some tenant's
	// chain (root-relative slash path), the keys whose value
	// applySubtreeDefaults refuses as not threshold-shaped, so a tenant under
	// it that does not set the key itself keeps a shallower level's value or
	// none. A property of the file's bytes alone: the tenants under
	// it that do set the key are rejectedTenantSets.
	// nil when there is none.
	RejectedChainValues map[string]map[string]bool
	// rejectedTenantSets is, per tenant, the keys of RejectedChainValues
	// (file → keys) the tenant sets itself — the
	// overlay's own tenantAuthoredThreshold, so the value is not refused
	// for it. nil when there is none.
	rejectedTenantSets map[string]map[string]map[string]bool

	// chainLevels is each defaults carrier's level (chainDefaultsOf) this
	// build decoded from the bytes the scan holds (TreeFile.Data) — the
	// nested carriers it probed and the root carrier — by absolute path.
	// A resolve over the same scan reads them instead of decoding the files
	// again (effectiveResolver.level). nil when none.
	chainLevels map[string]ChainDefaults

	// respelledChain is the defaults files of the chain (absolute, as
	// TenantDefaults names them) whose level holds a dimensional key
	// (levelRespelled) — the files whose
	// decode may have re-spelled a key or found a threshold written twice
	// (spellingCandidates). nil when none.
	respelledChain map[string]bool
}

// BuildFlatConfig builds the merged ThresholdConfig from a scan: parse each
// file (or reuse its prior partial), apply the boundary rules, read the
// partials and the subtree chain's levels into the tree's layers
// (newTreeLayers), and project the merged config from them at the build's
// instant (treeLayers.decide). It is package main's
// commitFlatFrom without the commit — no manager state is read or
// written here, so the exporter and any other reader of a conf.d tree build
// the same config from the same scan.
//
// A file carries bytes only when its hash moved against the prior, so for
// a file without bytes the parsed partial from the previous commit is
// reused when its hash is unchanged — the walker's prior IS the tree of
// that previous commit (see package main's flatScanState.tree), which makes the
// reuse sound. A `_`-prefixed file that is unchanged but has no cached
// partial (it failed to parse last time, or it is a nested platform file
// this plane never caches) is re-read and re-judged, so its ERROR/WARN and
// its parse-failure count fire again exactly as on a cold load. A tenant
// file is never re-judged here: the walker parses it and has already
// logged and counted a failure on this scan (TreeFile.ParseFailed).
func BuildFlatConfig(scan *TreeScan, in FlatBuildInput) (FlatBuild, error) {
	at := mustAt(in.At) // before any return: a zero At is the caller's bug on every tree
	if len(scan.Files) == 0 {
		return FlatBuild{}, fmt.Errorf("%w in %s", ErrNoYAMLFiles, in.Root)
	}
	logger := in.Logger

	// The root carrier the chain selects. Computed before the loop:
	// an unselected root carrier is ignored on every plane, so it is not even
	// parsed here, let alone merged or cached.
	rootCarrier := rootCarrierKey(scan, logger)

	fileConfigs := make(map[string]ThresholdConfig, len(scan.Files))
	var parseFailed []string
	var rootNull []string // the root carrier's null `defaults:` keys
	var rootUnread []UnreadKey
	var rootRefused []RootDefaultRefusal
	// The subtree chain's levels, decoded here once per file (chainDefaultsOf):
	// absolute path → key → value. The root carrier's level is not among
	// them — its values are the merged `defaults:` — but whether it holds a
	// re-spelled key is (rootRespelled).
	var levels map[string]map[string]levelValue
	var respelled map[string]bool
	var chainLevels map[string]ChainDefaults
	rootRespelled := false
	for _, name := range scan.Keys {
		if isUnselectedRootCarrier(name, rootCarrier) {
			continue
		}
		f := scan.Files[name]
		// ⛔ THE WALKER ALREADY JUDGED IT. A tenant file whose one
		// decode failed was logged and counted by the walker on THIS scan;
		// re-reading it here would count it twice per scan (the historical
		// double count for syntax errors) and log it twice.
		if f.ParseFailed {
			parseFailed = append(parseFailed, name)
			continue
		}
		// ⛔ THE WALKER ALREADY DECODED IT. A tenant file this scan
		// parsed comes with its ThresholdConfig in scan.Partials, decoded by
		// the same config.ParseConfigFile parsePartialConfig calls — so the
		// walker's tenant set and this plane's are one verdict, and the bytes
		// are not decoded twice.
		if partial, ok := scan.Partials[name]; ok {
			applyBoundaryRules(name, &partial, logger)
			fileConfigs[name] = partial
			continue
		}
		fullPath := filepath.Join(in.Root, name)
		data := f.Data
		if data == nil {
			if in.PriorHashes[name] == f.Hash {
				if partial, ok := in.PriorConfigs[name]; ok {
					fileConfigs[name] = partial
					if name == rootCarrier {
						rootRespelled = partial.chainRespelled()
					}
					continue
				}
			}
			// Unchanged-but-uncached, or a prior the walker did not have:
			// read from disk and take the ordinary path below.
			var rerr error
			data, rerr = ReadConfFile(fullPath)
			if rerr != nil {
				logger.Printf("WARN: skip unreadable file %s: %v", fullPath, rerr)
				continue
			}
		}
		// ⛔ A nested `_` file is scanned (change detection must see it) but
		// contributes NOTHING to the merged config. `ThresholdConfig.Defaults`
		// is ONE global map with no subtree scope, and the merge is
		// last-writer-wins over sorted keys — so `nested/_defaults.yaml` sorts
		// after the root's and would re-price every tenant in the tree,
		// including tenants in unrelated subtrees. Measured; see
		// `TestASubtreeDefaultNeverLeaksIntoTheGlobalOnes`.
		//
		// ⛔ NOT `parsePartialConfig`, BUT NOT SILENT EITHER. Running the full
		// parse here logs `ERROR: skip unparseable defaults/profiles file …`
		// for a tree that is entirely valid: `Defaults` is
		// `map[string]float64`, so a subtree defaults file in the SCHEDULE
		// form (`{default: "90", overrides: […]}`) — which the hierarchical
		// plane accepts and `/effective` renders — cannot decode into it.
		// Skipping outright, though, dropped the parse-failure counter and the
		// ERROR for files that are GENUINELY broken (measured: a nested
		// `_defaults.yaml` containing `defaults: [this is not a map` scored 0
		// on the counter and produced no ERROR — a severity downgrade the
		// recursion introduced). The probe below separates the two: a syntax
		// error is still counted and still loud; content this plane simply
		// does not want is skipped in silence. (#1569 blind review.) The
		// probe's decode is also a nested defaults carrier's level, which
		// the subtree overlay reads (chainDefaultsOf).
		rootPlatform := isRootPlatformKey(name, rootCarrier)
		var partial ThresholdConfig
		var probe any
		var doc *yaml.Node
		var nested, ok bool
		if rootPlatform {
			partial, ok = platformDecodeOf(in.Platform, name, BytesSum(f, data))
		}
		if !ok {
			partial, probe, doc, nested, ok = decodeBuildFile(name, fullPath, data, rootPlatform, in.Obs, logger)
		}
		if name == rootCarrier {
			// Read off the bytes whether or not the typed decode takes
			// them: the level is the file's, not the decode's.
			cd, decoded := rootLevelOf(data)
			rootRespelled = cd.respelled
			if decoded && f.Data != nil {
				chainLevels = withChainLevel(chainLevels, f.AbsPath, cd)
			}
		}
		if !ok {
			parseFailed = append(parseFailed, name)
			continue
		}
		if nested {
			reportNestedPlatformTenants(fullPath, probe, logger)
			if f.IsDefaults {
				cd := chainDefaultsOf(probe, doc)
				if f.Data != nil {
					chainLevels = withChainLevel(chainLevels, f.AbsPath, cd)
				}
				if levels == nil {
					levels = map[string]map[string]levelValue{}
				}
				levels[f.AbsPath] = cd.level
				if cd.respelled {
					if respelled == nil {
						respelled = map[string]bool{}
					}
					respelled[f.AbsPath] = true
				}
			}
			continue
		}
		if name == rootCarrier {
			partial.setChainRespelled(rootRespelled)
			rootNull = rootNullDefaults(data)
			for _, k := range rootDefaultsUnread(data, &partial) {
				rootUnread = append(rootUnread, UnreadKey{File: name, Key: k})
			}
			rootRefused = RootDefaultRefusals(data)
		}
		applyBoundaryRules(name, &partial, logger)
		fileConfigs[name] = partial
	}

	// Merge all partials. Tenant existence is THIS scan's verdict
	// (declaredTenantIDs): a root platform file's `tenants:` entry for a
	// tenant no tenant file declares is dropped and named.
	exists := tenantExistenceFor(fileConfigs, scan)
	reportPlatformOrphans(fileConfigs, exists, logger)
	// The built-in layer, under the root carrier's values — withheld
	// when the root carrier exists but cannot be read (builtin_defaults.go).
	rootDropped := rootCarrier != "" && slices.Contains(parseFailed, rootCarrier)
	// (rootDropped is RootBuiltinWithheld's DropsConfFile half, already
	// known here without decoding the carrier again.)
	withheld := rootDropped || scan.RootDefaultsUnreadable()
	// The profile WARNs go to the caller's logger like every other
	// line of this build, not to the process-global log. The exporter passes
	// log.Default() (same output as ApplyProfiles' log.Printf); LoadDirAt with a
	// nil logger (tenant-api's snapshot reload) discards them.
	profileLogf := in.ProfileLogf
	if profileLogf == nil {
		profileLogf = logger.Printf
	}
	// The layers the merged config is projected from, read once; the
	// projection answering for the build's instant decides `expires:`.
	timed := expiryScan{at: at}
	layers := newTreeLayers(fileConfigs, exists, !withheld, subtreeChain{
		root: in.Root, tenantDefaults: in.TenantDefaults, levels: levels,
	}, &timed)
	run := layers.decide(&timed, profileLogf)
	if rootRespelled {
		if respelled == nil {
			respelled = map[string]bool{}
		}
		respelled[scan.Files[rootCarrier].AbsPath] = true
	}
	merged, seeded := run.cfg, layers.seeded
	n, unreachable, rejected := run.filled, run.unreachable, run.rejected
	undeliverable, disabledUndeclared := undeliverableThresholds(unreachable)
	return FlatBuild{
		Config: merged, FileConfigs: fileConfigs, SubtreeFilled: n,
		Undeliverable: undeliverable, DisabledUndeclared: unreachableKeys(disabledUndeclared),
		ParseFailed:          parseFailed,
		RootNullUndeclared:   rootNullUndeclared(&merged, rootNull),
		RootDefaultsUnread:   rootUnread,
		RootDefaultsRefused:  rootRefused,
		RootDefaultsUnjudged: rootCarrier != "" && slices.Contains(parseFailed, rootCarrier),
		BuiltinSeeded:        seeded,
		BuiltinWithheld:      withheld,
		RejectedChainValues:  rejected.byFile,
		rejectedTenantSets:   rejected.tenantSets,
		respelledChain:       respelled,
		chainLevels:          chainLevels,
	}, nil
}

// UndeliverableKeys is Undeliverable's keys per tenant, sorted (a stable
// order for the exporter's ERROR line and da-guard's findings); nil when
// there is none.
func (b *FlatBuild) UndeliverableKeys() map[string][]string {
	return unreachableKeys(b.Undeliverable)
}

// decodeBuildFile is the decode BuildFlatConfig hands one file's bytes to,
// and its verdict: a nested `_` file is only probed (nested true, probe its
// content and doc the node it was decoded from; see
// probeNestedPlatformFile), every other file is decoded whole
// (parsePartialConfig — ParseTenantFile for a tenant file, the walker's own
// decode). rootPlatform: name is a root platform file (rootPlatformKeys),
// decoded with its record (parseRootPlatformFile) — the same verdict. ok
// false: the build drops the file (ParseFailed). DropsConfFile asks the same
// function, so the two cannot disagree.
func decodeBuildFile(name, fullPath string, data []byte, rootPlatform bool, obs ScanObserver, logger *log.Logger) (partial ThresholdConfig, probe any, doc *yaml.Node, nested, ok bool) {
	if isNestedPlatformFile(name) {
		probe, doc, ok = probeNestedPlatformFile(fullPath, data, obs, logger)
		return ThresholdConfig{}, probe, doc, true, ok
	}
	if rootPlatform {
		partial, ok = judgedPartial(parseRootPlatformFile, name, fullPath, data, obs, logger)
		return partial, nil, nil, false, ok
	}
	partial, ok = parsePartialConfig(name, fullPath, data, obs, logger)
	return partial, nil, nil, false, ok
}

// BytesSum is the SHA-256 of data (hex, TreeFile.Hash's form): f.Hash when
// data is f.Data itself — the bytes the walk hashed — else computed.
func BytesSum(f *TreeFile, data []byte) string {
	if f != nil && f.Data != nil && len(f.Data) == len(data) && (len(data) == 0 || &f.Data[0] == &data[0]) {
		return f.Hash
	}
	sum := sha256.Sum256(data)
	return hex.EncodeToString(sum[:])
}

// decodeConfDoc is data's generic decode and the node it was decoded from,
// after parse-tree's verdict (judgeConfDoc), whose own parse it reuses when
// the verdict made one. An empty document decodes to nil.
func decodeConfDoc(data []byte) (raw any, doc *yaml.Node, err error) {
	doc, err = judgeConfDoc(data)
	if err == nil {
		doc, err = parsedOrUnmarshal(data, doc)
	}
	if err == nil && doc.Kind != 0 {
		err = doc.Decode(&raw)
	}
	if err != nil {
		return nil, nil, err
	}
	return raw, doc, nil
}

// rootLevelOf is the root carrier's bytes read as a level of the chain
// (chainDefaultsOf); decoded is false, and the level empty, for bytes that do
// not decode.
func rootLevelOf(data []byte) (cd ChainDefaults, decoded bool) {
	raw, doc, err := decodeConfDoc(data)
	if err != nil {
		return ChainDefaults{}, false
	}
	return chainDefaultsOf(raw, doc), true
}

// withChainLevel is levels with absPath's level cd (FlatBuild.chainLevels).
func withChainLevel(levels map[string]ChainDefaults, absPath string, cd ChainDefaults) map[string]ChainDefaults {
	if levels == nil {
		levels = map[string]ChainDefaults{}
	}
	levels[absPath] = cd
	return levels
}

// DropsConfFile reports whether the exporter's build drops the config file
// at rel (a root-relative slash scan key) holding data — whether it is in
// FlatBuild.ParseFailed, and so in da-guard validation's parse_failed
// — judged alone: decodeBuildFile, BuildFlatConfig's own per-file
// decode, nothing logged or counted. selectedCarrier is false only for a
// defaults carrier its directory's chain does not select: an unselected ROOT
// carrier is never parsed (isUnselectedRootCarrier), an unselected nested one
// is probed like any nested `_` file. No verdict depends on another file.
func DropsConfFile(rel string, data []byte, selectedCarrier bool) bool {
	if !selectedCarrier && isRootCarrierKey(rel) {
		return false
	}
	_, _, _, _, ok := decodeBuildFile(rel, rel, data, false, nil, discardLogger)
	return !ok
}

// DroppedFiles is DropsConfFile over every file a ScanDirTreeFiles walk
// kept, sorted: FlatBuild.ParseFailed of a cold build of that tree, without
// the build (`da-guard parse-tree`). TestDroppedFiles_IsTheBuilds
// holds the two equal.
func (s *TreeScan) DroppedFiles() []string {
	root := selectedRootCarrierKey(s)
	var out []string
	for _, k := range s.Keys { // sorted
		if DropsConfFile(k, s.Files[k].Data, !isUnselectedRootCarrier(k, root)) {
			out = append(out, k)
		}
	}
	return out
}

// scanKeyBase is the underscore convention's unit of judgement: the FILE NAME,
// not the whole scan key. Keys are root-relative slash paths
// (`nested/_defaults.yaml`), and every `_`-prefix test in this package means
// "is this file platform-scoped" — a question the directory part cannot answer.
// One helper so the three call sites cannot drift apart, and so
// `parsePartialConfig`, whose own parameter is named `path`, can ask it without
// shadowing the package.
func scanKeyBase(key string) string { return path.Base(key) }

// isNestedPlatformFile reports whether a scan key names an underscore-prefixed
// platform file BELOW the conf.d root.
//
// ⛔ ONE PREDICATE, TWO CALLERS, ON PURPOSE. `fullDirLoad` and
// `incrementalLoadFrom` each decide which files reach the merged config, and a
// predicate copied into both is precisely the shape of the defect this whole
// change set exists to close: two enumerations over one tree that can drift
// apart silently. (CodeRabbit, #1569.)
func isNestedPlatformFile(key string) bool {
	return strings.Contains(key, "/") && strings.HasPrefix(scanKeyBase(key), "_")
}

// isRoutingProfilesKey: the route generator reads `routing_profiles:` from
// this file name at any level.
func isRoutingProfilesKey(key string) bool {
	base := path.Base(key)
	return base == "_routing_profiles.yaml" || base == "_routing_profiles.yml"
}

// warnNestedControlChars WARNs for the control characters of a `_` file below
// the root whose name a reader reads (a defaults carrier, the routing
// profiles; one a sibling spelling shadows included): it is no partial, so the load's own WARN (ControlChars) does not
// see it.
func warnNestedControlChars(logger *log.Logger, fullPath string, doc *yaml.Node) {
	if !confdname.IsDefaults(filepath.Base(fullPath)) && !isRoutingProfilesKey(filepath.ToSlash(fullPath)) {
		return
	}
	if cc := controlCharsOf(doc, nil); len(cc) > 0 {
		logger.Printf("WARN: %q holds %d keys or values with a control character or a line break, first %s",
			fullPath, len(cc), cc[0].Problem())
	}
}

// reportUnparseableNestedPlatformFile is probeNestedPlatformFile without
// the node.
func reportUnparseableNestedPlatformFile(fullPath string, data []byte, metrics ScanObserver, logger *log.Logger) (any, bool) {
	probe, _, ok := probeNestedPlatformFile(fullPath, data, metrics, logger)
	return probe, ok
}

// probeNestedPlatformFile keeps a genuinely broken nested
// `_defaults.yaml` / `_profiles.yaml` loud, even though its content is
// deliberately excluded from the merged config.
//
// ⛔ THE DISTINCTION IS BETWEEN "BROKEN" AND "NOT FOR THIS PLANE", and losing
// it was a severity downgrade. `Defaults` is `map[string]float64`, so a
// perfectly valid subtree defaults file written in the schedule form fails to
// decode into `ThresholdConfig` — running the full parse on files this plane
// discards therefore logged an ERROR for healthy trees. Skipping them outright
// then went too far the other way: a file with real syntax damage stopped
// incrementing `parse_failure` and stopped logging at all. A probe that asks
// only "can this file be read at all" answers the right question — the same
// one `ERROR:` has always meant here.
//
// ⛔ "BROKEN" IS parse-tree's VERDICT (ADR-203 step 6), for a nested
// carrier and every other nested `_` file alike. The route generator reads
// every `_` file below the root (`_domain_policy.yaml`,
// `_routing_profiles.yaml`, `_profiles.yaml`, a notes file) through
// `da-guard parse-tree` and refuses the whole tree when one cannot be read, so
// a file parse-tree refuses is a parse failure here too — counted, ERROR-
// logged, in LoadDirAt's parseFailed (da-guard exit 3) — exactly as a syntax
// error always was. Before step 6 only what the YAML parser refused
// counted for a non-carrier, and a tag or repeated key the `any` decode
// refuses was silent; parse-tree refuses those (decode_error,
// duplicate_key), so that line is gone. What parse-tree reads, the `any`
// decode reads too (parse-tree decodes the whole document into `any`), so
// a file past the verdict is never a parse failure of this plane.
//
// Returns the probe's decode, the node it was decoded from, and ok=true for a
// file parse-tree reads, so reportNestedPlatformTenants and a nested
// carrier's level (chainDefaultsOf) read it WITHOUT a second parse (a
// separate decode there measured +10k allocs / +1.4 MiB per
// DiffAndReload_Hierarchical_1000 reload — every nested carrier parsed
// twice on every full load, #1982 bench gate).
func probeNestedPlatformFile(fullPath string, data []byte, metrics ScanObserver, logger *log.Logger) (any, *yaml.Node, bool) {
	probe, doc, err := decodeConfDoc(data) // cannot fail past the verdict; kept loud if it does
	if err == nil {
		warnNestedControlChars(logger, fullPath, doc)
		// Syntactically fine; its content simply is not for this plane —
		// except a key that exists ONLY on this plane. Subtree
		// inheritance carries `defaults:` down the tree, but the per-tenant
		// cap is one global value read from the root carrier alone, so a
		// nested one would otherwise vanish without a word.
		if top, ok := probe.(map[string]any); ok {
			if _, set := top["max_metrics_per_tenant"]; set {
				logger.Printf("WARN: max_metrics_per_tenant found in %s — only the ROOT _defaults.yaml may set it (one global cap, not inherited per subtree), ignoring", fullPath)
			}
			// Same shape — `dimensions:` is read from the root
			// carrier alone (one declaration for the whole tree), so a
			// subtree one is ignored and says so.
			if _, set := top["dimensions"]; set {
				logger.Printf("WARN: dimensions found in %s — only the ROOT _defaults.yaml may declare it (one declaration for the whole tree, not inherited per subtree), ignoring", fullPath)
			}
		}
		return probe, doc, true
	}
	observeParseFailure(metrics, filepath.Base(fullPath), err)
	logger.Printf("ERROR: skip unparseable defaults/profiles file %q: %v (entire block dropped — fix file or remove)", fullPath, err)
	return nil, nil, false
}

// parsePartialConfig decodes one config file's bytes with the ONE decode,
// config.ParseConfigFile — the same function the conf.d walker judges
// tenant files with, so a file this rejects declares no tenant on any plane.
// On parse failure it records the parse_failure metric and logs — ERROR for
// underscore-prefixed files (a broken _defaults/_profiles silently nullifies an
// entire block → every dependent tenant override breaks; cycle-6 RCA, planning
// archive §S#37d, cost 5+ hours at WARN) or WARN for tenant files — then
// returns ok=false so the caller can skip the file. `name` is the base filename
// (drives the underscore severity choice); `path` is the display path used for
// logs and the metric basename. Shared by incrementalLoadFrom and fullDirLoad so
// the flat-mode parse paths report failures identically.
func parsePartialConfig(name, path string, data []byte, metrics ScanObserver, logger *log.Logger) (ThresholdConfig, bool) {
	decode := ParseTenantFile // same verdict as the walker's
	if strings.HasPrefix(scanKeyBase(name), "_") {
		decode = ParseConfigFile
	}
	return judgedPartial(decode, name, path, data, metrics, logger)
}

// judgedPartial is parsePartialConfig with the decode given: the verdict
// it reports, logged and counted as there.
func judgedPartial(decode func([]byte) (ThresholdConfig, error), name, path string, data []byte, metrics ScanObserver, logger *log.Logger) (ThresholdConfig, bool) {
	partial, err := decode(data)
	if err != nil {
		observeParseFailure(metrics, filepath.Base(path), err)
		if strings.HasPrefix(scanKeyBase(name), "_") {
			logger.Printf("ERROR: skip unparseable defaults/profiles file %q: %v (entire block dropped — fix file or remove)", path, err)
		} else {
			logger.Printf("WARN: skip unparseable file %q: %v", path, err)
		}
		return partial, false
	}
	return partial, true
}

// applyBoundaryRules enforces the boundary convention: state_filters,
// optional_overrides, dimensions, namespace_tenants, clusters and defaults only in a defaults CARRIER, profiles only
// in a platform (`_`-prefixed) file. logger may be nil → falls back to
// log.Default() (production safety).
//
// ⛔ TWO QUESTIONS, NOT ONE. This used to ask only "is the basename
// `_`-prefixed" and let every platform file through, so a root
// `_defaults-multidb.yaml` or `_profiles.yaml` carrying a `defaults:` block
// had it merged into the ONE global Defaults map served on /metrics — while
// the inheritance chain (/effective, describe_tenant) reads only the carrier
// and never saw it. "Is this a platform file" and "is this the defaults
// carrier" are separate predicates; the carrier one is the SSOT
// confdname.IsDefaults, the same one the walker classifies with.
//
// A carrier is necessary, not sufficient: when a directory has more than one
// (`_defaults.yaml` + `_defaults.yml`) only the one the chain selects is
// read — and the others are not read at all. That is a TREE property, so it
// is decided by the callers (BuildFlatConfig skips an unselected root carrier
// before parsing; see isUnselectedRootCarrier), not per file here.
func applyBoundaryRules(name string, partial *ThresholdConfig, logger *log.Logger) {
	if logger == nil {
		logger = log.Default()
	}
	// ⛔ BASENAME, not the whole key. Keys are root-relative, so
	// `HasPrefix(name, "_")` would read `nested/_defaults.yaml` as a TENANT file
	// and strip its platform sections with a WARN — quietly, and for a file the
	// convention plainly marks as platform-scoped.
	base := scanKeyBase(name)
	isPlatformFile := confdname.IsReserved(base)
	isCarrier := confdname.IsDefaults(base)

	if isPlatformFile && !isCarrier {
		// ⛔ Loud, and the same shape as the tenant-file strip below: the
		// operator put these keys here on purpose and must learn they are not
		// served. Profiles stay allowed from any platform file (their own
		// convention, unchanged by #1676).
		if len(partial.Defaults) > 0 {
			logger.Printf("WARN: defaults found in %s — not a defaults carrier (only _defaults.yaml / _defaults.yml is), ignoring", name)
			partial.Defaults = nil
		}
		if len(partial.StateFilters) > 0 {
			logger.Printf("WARN: state_filters found in %s — not a defaults carrier (only _defaults.yaml / _defaults.yml is), ignoring", name)
			partial.StateFilters = nil
		}
		if len(partial.OptionalOverrides) > 0 {
			logger.Printf("WARN: optional_overrides found in %s — platform-scoped, not a defaults carrier (only _defaults.yaml / _defaults.yml is), ignoring", name)
			partial.OptionalOverrides = nil
		}
		if len(partial.Dimensions) > 0 {
			logger.Printf("WARN: dimensions found in %s — platform-scoped, not a defaults carrier (only _defaults.yaml / _defaults.yml is), ignoring", name)
			partial.Dimensions = nil
		}
		if len(partial.NamespaceTenants) > 0 {
			logger.Printf("WARN: namespace_tenants found in %s — platform-scoped, not a defaults carrier (only _defaults.yaml / _defaults.yml is), ignoring", name)
			partial.NamespaceTenants = nil
		}
		if len(partial.Clusters) > 0 {
			logger.Printf("WARN: clusters found in %s — platform-scoped, not a defaults carrier (only _defaults.yaml / _defaults.yml is), ignoring", name)
			partial.Clusters = nil
		}
		if partial.MaxMetricsPerTenant != 0 {
			logger.Printf("WARN: max_metrics_per_tenant found in %s — not a defaults carrier (only the ROOT _defaults.yaml / _defaults.yml is), ignoring", name)
			partial.MaxMetricsPerTenant = 0
		}
	}

	if !isPlatformFile {
		if len(partial.StateFilters) > 0 {
			logger.Printf("WARN: state_filters found in %s — should only be in _defaults.yaml, ignoring", name)
			partial.StateFilters = nil
		}
		// ⛔ SECURITY: same boundary as Defaults, and for a sharper reason. A
		// tenant file naming its own keys here would be self-authorising: the
		// write gate refuses keys outside the platform surface, so a tenant
		// that could extend that surface from its own file would walk straight
		// past the refusal via a direct GitOps push (tenant-api is not the only
		// writer). Strip and say so.
		if len(partial.OptionalOverrides) > 0 {
			logger.Printf("WARN: optional_overrides found in %s — platform-scoped, should only be in _defaults.yaml, ignoring", name)
			partial.OptionalOverrides = nil
		}
		// ⛔ SECURITY: same boundary, same reason — a tenant file that could
		// declare its own dimensions would extend the served surface itself.
		if len(partial.Dimensions) > 0 {
			logger.Printf("WARN: dimensions found in %s — platform-scoped, should only be in _defaults.yaml, ignoring", name)
			partial.Dimensions = nil
		}
		// ⛔ SECURITY: a tenant file that could claim a namespace would
		// receive another tenant's alerts, or silence them.
		if len(partial.NamespaceTenants) > 0 {
			logger.Printf("WARN: namespace_tenants found in %s — platform-scoped, should only be in _defaults.yaml, ignoring", name)
			partial.NamespaceTenants = nil
		}
		if len(partial.Clusters) > 0 {
			logger.Printf("WARN: clusters found in %s — platform-scoped, should only be in _defaults.yaml, ignoring", name)
			partial.Clusters = nil
		}
		if len(partial.Defaults) > 0 {
			logger.Printf("WARN: defaults found in %s — should only be in _defaults.yaml, ignoring", name)
			partial.Defaults = nil
		}
		// ⛔ SECURITY: the cap exists to bound what ONE tenant can make
		// the exporter emit. A tenant file that could set it would raise its
		// own ceiling — or disable it with a negative value — via a direct
		// GitOps push. Same boundary as Defaults above.
		if partial.MaxMetricsPerTenant != 0 {
			logger.Printf("WARN: max_metrics_per_tenant found in %s — platform-scoped, only the ROOT _defaults.yaml may set it, ignoring", name)
			partial.MaxMetricsPerTenant = 0
		}
	}
	if !isPlatformFile {
		if len(partial.Profiles) > 0 {
			logger.Printf("WARN: profiles found in %s — should only be in _profiles.yaml, ignoring", name)
			partial.Profiles = nil
		}
	}
	WarnRefusedDimensionBases(name, partial.Dimensions, logger)
}

// WarnRefusedDimensionBases logs each `dimensions:` base that is a
// `_critical` tier (DimensionBaseRefused): it declares nothing, so no
// key of that shape is served. Sorted, so the log is the same every reload.
// applyBoundaryRules calls it for every directory-mode file; the single-file
// Load, which applies no boundary rules, calls it itself.
func WarnRefusedDimensionBases(name string, dims map[string][]string, logger *log.Logger) {
	if logger == nil {
		return
	}
	var refused []string
	for base := range dims {
		if DimensionBaseRefused(base) {
			refused = append(refused, base)
		}
	}
	sort.Strings(refused)
	for _, base := range refused {
		tier := strings.TrimSuffix(base, criticalSuffix)
		logger.Printf("WARN: dimensions in %s declares %q, a `_critical` tier, not a base, so no %s{...} key is "+
			"served (#3556). Write a per-dimension critical threshold as %s{label=\"v\"}: \"N:critical\" and "+
			"declare its labels under %q", name, base, base, tier, tier)
	}
}

// isPlatformKey reports whether a flat-cache key names a platform
// (`_`-prefixed) file. Only ROOT platform files ever reach the flat merge —
// nested ones are dropped before it (isNestedPlatformFile) — so inside
// `configs` this is "a root platform file".
func isPlatformKey(key string) bool { return strings.HasPrefix(scanKeyBase(key), "_") }

// sortFlatMergeOrder sorts flat-cache keys into the ONE merge order every
// flat path uses: platform files first, then tenant files, each group by
// filename.
//
// ⛔ THE GROUPING IS THE SEMANTICS, NOT A TIE-BREAK. A platform file's
// `tenants:` block is the platform's per-tenant DEFAULT; the tenant's own
// file wins key by key, whatever either file is called. A plain filename
// sort made that depend on ASCII: `tx.yaml` sorts after `_defaults.yaml` and
// won, while `TX.yaml` / `0tx.yaml` sort before it and LOST — the platform's
// 60 served over the tenant's 70 on /metrics, while /effective reported 70.
//
// Only Tenants are order-sensitive across the two groups: the boundary rules
// strip defaults / state_filters / optional_overrides / profiles from tenant
// files, so every other section is merged from platform files alone, in the
// same relative order as before.
//
// ⚠️ Classified ONCE, then each group sorted with sort.Strings. A comparator
// that called isPlatformKey per comparison measured 15-40% slower on
// BenchmarkMergePartialConfigs_1000 than main's plain sort (blind review);
// the stable partition keeps the cost at one pass plus the same sort.
func sortFlatMergeOrder(names []string) {
	n := 0
	for i, name := range names {
		if isPlatformKey(name) {
			names[n], names[i] = names[i], names[n]
			n++
		}
	}
	sort.Strings(names[:n])
	sort.Strings(names[n:])
}

// declaredTenantIDs is the set of tenants that EXIST: those some tenant
// (non-`_`) file declares, on this scan's verdict.
//
// ⛔ THE WALKER'S ANSWER, NOT A SECOND ONE. TreeFile.TenantIDs is filled by
// the walker's own decode (config.ParseConfigFile) for tenant files only —
// `_` files are never parsed for tenants and a file whose decode failed
// declares none — and carried across the mtime fast-path with the hash. So
// "does tx exist" here is the question /effective's Locate answers from the
// same walk. A platform file can supply defaults for a tenant in this set; it
// cannot add one to it.
func declaredTenantIDs(scan *TreeScan) map[string]struct{} {
	out := make(map[string]struct{}, len(scan.Files))
	for key, f := range scan.Files {
		if isPlatformKey(key) {
			continue // never parsed for tenants; stated, not assumed
		}
		for _, tid := range f.TenantIDs {
			out[tid] = struct{}{}
		}
	}
	return out
}

// tenantExistenceFor returns declaredTenantIDs(scan) when some root platform
// file in `configs` carries a `tenants:` block, and nil otherwise.
//
// ⛔ nil MEANS "NOTHING TO FILTER", and every consumer reads it that way
// (MergePartialConfigs, PatchTenants, reportPlatformOrphans). With no
// platform `tenants:` entry in the merge, every tenant in it came from a
// tenant file and therefore exists — so the set would answer "yes" to every
// question asked of it. Not building it keeps the common tree (no platform
// per-tenant block at all) off a 1000-entry map per reload, which the bench
// gate charges to IncrementalLoad_1000_OneFileChanged.
func tenantExistenceFor(configs map[string]ThresholdConfig, scan *TreeScan) map[string]struct{} {
	for name, partial := range configs {
		if isPlatformKey(name) && len(partial.Tenants) > 0 {
			return declaredTenantIDs(scan)
		}
	}
	return nil
}

// reportPlatformOrphans WARNs once per (platform file, tenant) for every
// tenant a root platform file's `tenants:` block names that no tenant file
// declares. The merge drops those entries (MergePartialConfigs,
// PatchTenants); this is the sentence that says so. Called on every commit
// that builds the flat config, never on a quiet tick, so it repeats once per
// load/reload like the other boundary WARNs.
func reportPlatformOrphans(configs map[string]ThresholdConfig, exists map[string]struct{}, logger *log.Logger) {
	if exists == nil {
		return // no platform `tenants:` entry at all (tenantExistenceFor)
	}
	if logger == nil {
		logger = log.Default()
	}
	names := make([]string, 0, len(configs))
	for name := range configs {
		if isPlatformKey(name) && len(configs[name].Tenants) > 0 {
			names = append(names, name)
		}
	}
	sort.Strings(names)
	for _, name := range names {
		ids := make([]string, 0, len(configs[name].Tenants))
		for tid := range configs[name].Tenants {
			if _, ok := exists[tid]; !ok {
				ids = append(ids, tid)
			}
		}
		sort.Strings(ids)
		for _, tid := range ids {
			if !utf8.ValidString(tid) {
				// Never a declared tenant (ParseTenantFile); the line
				// below would write the raw bytes into the log.
				logger.Printf("WARN: tenants entry %q in platform file %q ignored — tenant id is not valid UTF-8, so no tenant file can declare it", tid, name)
				continue
			}
			logger.Printf("WARN: tenants.%s in platform file %s ignored — no tenant file declares tenant %q; "+
				"a platform file can only provide defaults for a tenant that already exists", tid, name, tid)
		}
	}
}

// reportNestedPlatformTenants WARNs when a NESTED platform file carries a
// non-empty `tenants:` block. Its content never reaches any plane — the
// flat merge drops nested `_` files whole (see isNestedPlatformFile) and the
// inheritance chain reads only a carrier's `defaults:` — so without this the
// tenant values in it vanish with no log at all. Behaviour is unchanged: the
// block is still dropped; it is just no longer silent. A syntactically
// broken file is reportUnparseableNestedPlatformFile's to report; this
// takes THAT function's decode (`probe`) and never parses on its own.
func reportNestedPlatformTenants(name string, probe any, logger *log.Logger) {
	doc, ok := probe.(map[string]any)
	if !ok {
		return
	}
	var ids []string
	switch tenants := doc["tenants"].(type) {
	case map[string]any:
		for tid := range tenants {
			ids = append(ids, tid)
		}
	case map[any]any: // a non-string key somewhere in the mapping
		for tid := range tenants {
			ids = append(ids, fmt.Sprint(tid))
		}
	}
	if len(ids) == 0 {
		return
	}
	sort.Strings(ids)
	for i, tid := range ids {
		ids[i] = fmt.Sprintf("%q", tid) // a key is data: never raw bytes in the log
	}
	logger.Printf("WARN: tenants: block in nested platform file %q ignored (tenants %s) — "+
		"the tenants: block of a nested platform file is not read by any plane; "+
		"only a root platform file can provide per-tenant defaults", name, strings.Join(ids, ", "))
}

// isRootPlatformKey reports whether a scan key is a ROOT platform file whose
// `tenants:` block the flat merge reads: `_`-prefixed (isPlatformKey), not
// below the root (isNestedPlatformFile), and not a root carrier the
// chain did not select (isUnselectedRootCarrier). It is the
// conjunction BuildFlatConfig applies file by file before
// MergePartialConfigs, stated once so the walker plane reads the
// same files instead of restating the rules.
func isRootPlatformKey(key, rootCarrier string) bool {
	return isPlatformKey(key) && !isNestedPlatformFile(key) && !isUnselectedRootCarrier(key, rootCarrier)
}

// rootPlatformKeys returns the scan keys isRootPlatformKey accepts, in the
// order the flat merge applies them (sortFlatMergeOrder's platform group,
// sort.Strings).
func rootPlatformKeys(scan *TreeScan) []string {
	carrier := selectedRootCarrierKey(scan)
	var out []string
	for _, k := range scan.Keys {
		if isRootPlatformKey(k, carrier) {
			out = append(out, k)
		}
	}
	sort.Strings(out)
	return out
}

// isRootCarrierKey reports whether a scan key is a defaults carrier at the
// conf.d ROOT (nested carriers never reach the flat merge at all).
func isRootCarrierKey(key string) bool {
	return !strings.Contains(key, "/") && confdname.IsDefaults(key)
}

// isUnselectedRootCarrier reports whether a scan key is a ROOT defaults
// carrier other than the one the chain selected (rootCarrierKey).
//
// ⛔ Such a file contributes NOTHING to the flat plane — not defaults, not
// state_filters, not optional_overrides, and not profiles or tenants either.
// The multi-carrier WARN says it "is ignored on every plane", and a
// version that dropped only the three carrier sections left an unselected
// `_defaults.yml` still adding a `profiles:` entry and a `tenants:` entry to
// /metrics (blind review). It is therefore never parsed or cached here
// (BuildFlatConfig skips it). A cached partial cannot outlive a selection
// that moved: any tree holding a carrier reloads hierarchically, through a
// full flat build, never through the exporter's incremental path.
func isUnselectedRootCarrier(key, rootCarrier string) bool {
	return isRootCarrierKey(key) && key != rootCarrier
}

// rootCarrierKey returns the scan key of the root directory's selected
// defaults carrier ("" when the root has none), and WARNs once per call for
// every directory in the tree holding more than one carrier.
//
// ⛔ CALLED ONLY WHERE A FULL LOAD BUILDS THE FLAT CONFIG (BuildFlatConfig),
// never on the quiet watch tick — detectChange does not merge — so a
// misconfigured tree logs once per load/reload, not on every watch tick.
// The selection is the scan's own (TreeScan.DefaultsCarriers), the one that
// scan's inheritance graph is built from, so within one load /metrics' root
// Defaults and the chain's L0 are the same file. ⚠️ That is a statement
// about a single scan, not about merged_hash across reloads: a reload that
// deletes a chain file can leave the exporter's cached merged_hash stale
// (pre-existing, not addressed here).
func rootCarrierKey(scan *TreeScan, logger *log.Logger) string {
	for _, w := range scan.DefaultsCarriers().AmbiguityWarnings() {
		logger.Print(w)
	}
	return selectedRootCarrierKey(scan)
}

// selectedRootCarrierKey is rootCarrierKey's selection without its WARNs,
// for readers that must not log per call: the walker plane's resolver and a
// reload tick's platform-overlay rebuild.
func selectedRootCarrierKey(scan *TreeScan) string {
	chosen, ok := scan.DefaultsCarriers().ByDir[scan.AbsRoot]
	if !ok {
		return ""
	}
	rel, err := filepath.Rel(scan.AbsRoot, chosen)
	if err != nil {
		return ""
	}
	return filepath.ToSlash(rel)
}

// mergePartialInto merges one partial config's platform sections into
// merged: defaults and state_filters overwrite by key, optional_overrides and
// dimensions union, max_metrics_per_tenant is taken when set. Its `tenants:`
// and `profiles:` bodies are layers of the tree (newTreeLayers), laid by the
// projection (projectFiles).
func mergePartialInto(merged *ThresholdConfig, partial ThresholdConfig) {
	for k, v := range partial.Defaults {
		merged.Defaults[k] = v
	}
	for k, v := range partial.StateFilters {
		merged.StateFilters[k] = v
	}
	// Union, not replace: like Defaults above, several `_defaults.yaml` files
	// across the directory tree each contribute part of the platform surface.
	// De-duplicated because the same key legitimately appears at more than one
	// level of the hierarchy.
	if len(partial.OptionalOverrides) > 0 {
		seen := make(map[string]struct{}, len(merged.OptionalOverrides))
		for _, k := range merged.OptionalOverrides {
			seen[k] = struct{}{}
		}
		for _, k := range partial.OptionalOverrides {
			if _, dup := seen[k]; dup {
				continue
			}
			seen[k] = struct{}{}
			merged.OptionalOverrides = append(merged.OptionalOverrides, k)
		}
	}
	// Union per base, as OptionalOverrides: each carrier adds labels.
	for base, labels := range partial.Dimensions {
		if merged.Dimensions == nil {
			merged.Dimensions = make(map[string][]string)
		}
		merged.Dimensions[base] = unionLabels(merged.Dimensions[base], labels)
	}
	// Only the root carrier arrives here with any (as MaxMetricsPerTenant
	// below), so no entry can meet another file's.
	for ns, tenant := range partial.NamespaceTenants {
		if merged.NamespaceTenants == nil {
			merged.NamespaceTenants = make(map[string]string, len(partial.NamespaceTenants))
		}
		merged.NamespaceTenants[ns] = tenant
	}
	merged.Clusters = append(merged.Clusters, partial.Clusters...)
	// This field was never copied, so in directory mode (the mode the
	// Helm chart runs) the cap was always the built-in DefaultMaxMetricsPerTenant
	// whatever `_defaults.yaml` said. Order-independent by construction:
	// applyBoundaryRules zeroes it in every file except a defaults carrier, and
	// a nested carrier never reaches this merge — so only the root carrier
	// arrives here non-zero.
	if partial.MaxMetricsPerTenant != 0 {
		merged.MaxMetricsPerTenant = partial.MaxMetricsPerTenant
	}
}

// Exported forms of the helpers above, for package main's reload paths
// (config.go). Behavior pin: every one is `return x(args...)`.

func ScanKeyBase(key string) string        { return scanKeyBase(key) }
func IsNestedPlatformFile(key string) bool { return isNestedPlatformFile(key) }
func ReportUnparseableNestedPlatformFile(fullPath string, data []byte, metrics ScanObserver, logger *log.Logger) (any, bool) {
	return reportUnparseableNestedPlatformFile(fullPath, data, metrics, logger)
}
func ReportNestedPlatformTenants(name string, probe any, logger *log.Logger) {
	reportNestedPlatformTenants(name, probe, logger)
}
func IsPlatformKey(key string) bool { return isPlatformKey(key) }
func TenantExistenceFor(configs map[string]ThresholdConfig, scan *TreeScan) map[string]struct{} {
	return tenantExistenceFor(configs, scan)
}
func ReportPlatformOrphans(configs map[string]ThresholdConfig, exists map[string]struct{}, logger *log.Logger) {
	reportPlatformOrphans(configs, exists, logger)
}
func ParsePartialConfig(name, path string, data []byte, metrics ScanObserver, logger *log.Logger) (ThresholdConfig, bool) {
	return parsePartialConfig(name, path, data, metrics, logger)
}
func ApplyBoundaryRules(name string, partial *ThresholdConfig, logger *log.Logger) {
	applyBoundaryRules(name, partial, logger)
}

// MergePartialConfigs is the merged config of the file layers of configs
// (newTreeLayers, projectFiles), every value kept and no built-in layer:
// the platform sections in sortFlatMergeOrder, and each tenant's map with a
// tenant file's key beating the same key in a platform file's `tenants:`
// block regardless of either filename. A platform file's entry for a tenant
// not in `exists` (tenantExistenceFor; nil = nothing to filter) is dropped:
// a platform file cannot create a tenant (reportPlatformOrphans says so).
// An unselected root defaults carrier never reaches `configs` (see
// isUnselectedRootCarrier), so every file merged here is one the chain reads
// or a non-carrier the boundary rules have already judged.
func MergePartialConfigs(configs map[string]ThresholdConfig, exists map[string]struct{}) ThresholdConfig {
	return newTreeLayers(configs, exists, false, subtreeChain{}, nil).projectFiles(nil)
}
