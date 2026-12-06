package config

import (
	"errors"
	"fmt"
	"log"
	"os"
	"strings"
	"time"
)

// RejectDuplicateTenant is the issue-#127 hard reject shared by every full
// load: a tenant declared in two files is a misconfiguration, and the
// caller propagates the typed error without committing any state. The
// walker records the conflict on the scan instead of failing the walk, so
// the flat products of a rejected tree are still available for diagnosis;
// this is the one place that turns the record back into the error callers
// unwrap with errors.As(&DuplicateTenantError{}).
//
// Historically the hierarchical scan was a SECOND walk that could also
// fail on its own (its non-duplicate errors were logged as
// "WARN: hierarchical scan during <loader> failed" and ignored, because
// hierarchical mode is opt-in). With one walk there is no second failure
// to tolerate: a tree the flat plane cannot read is a hard error for the
// load, as it always was.
func RejectDuplicateTenant(scan *TreeScan) error {
	if scan.Conflict != nil {
		return fmt.Errorf("config rejected (mixed-mode duplicate tenant): %w", scan.Conflict)
	}
	return nil
}

// ErrNoYAMLFiles is LoadDirReportAt's refusal of a tree the walk kept no
// config file from: the exporter refuses to load it. When the walk dropped
// files it could not read (every config file of the tree is unreadable), the
// error comes with a LoadReport whose Unreadable names them, so a caller can
// tell that tree from one with no config file at all (#2627). A root the walk
// cannot list is refused with it too, Unreadable holding RootUnreadable.
var ErrNoYAMLFiles = errors.New("no .yaml files found")

// NoTenantReason is why a file in LoadReport.NoTenant contributes no tenant.
const NoTenantReason = "declares no tenant: a file whose name does not start with `_` " +
	"is read only through its `tenants:` mapping, and this one has none (or an empty one)"

// LoadReport is what LoadDirReportAt says about the files of the tree besides
// the config it built.
type LoadReport struct {
	// TreeIdentity is the identity of the walk this load read
	// (TreeScan.Composite, pkg/config treeIdentity, #3965): the value
	// `da-guard parse-tree` reports as config_hash for the same tree, so a
	// reader can tell two walks of one tree read the same thing. Set on
	// every return once the walk ran, an error return included. ⚠️ It is
	// the identity of the scan given: a scan taken over overlays is the
	// overlaid tree's, not the disk's — the caller that made the overlays
	// claims none (ScopedTenants does that for its own scan).
	TreeIdentity string
	// ParseFailed is LoadDirAt's parseFailed.
	ParseFailed []string
	// NoTenant is the scan keys (root-relative slash paths, sorted) of the
	// files whose name does not start with `_` that the walker parsed and
	// found no tenant in (TreeFile.TenantIDs empty, not ParseFailed): a
	// flat-format file with no `tenants:` wrapper, an empty file, or
	// `tenants: {}`. The exporter serves no tenant from such a file and logs
	// nothing about it (#2115 R3). nil when there is none.
	NoTenant []string
	// Unreadable is TreeScan.Unreadable: the config-named entries the walk
	// dropped because their stat or read failed (a dangling symlink, a file
	// the process may not read) and the directories below the root it could
	// not list (everything under them is lost), each with a closed-set
	// reason. The exporter
	// logs a WARN for each and serves the rest of the tree without it — the
	// load still succeeds (#2115). A symlink to a directory is not listed.
	// nil when there is none.
	Unreadable []UnreadableFile
	// RootListErr is set only beside ErrNoYAMLFiles, when the root itself
	// cannot be read: `cannot list configDir` with the walk's reason
	// (Unreadable is then RootUnreadable), or `stat configDir` when the
	// process may not stat it (RootStatUnreadable), for the caller to print
	// (#2627). The walk's own WARN for the root is not logged then: this
	// error carries the same reason.
	RootListErr error
	// Undeliverable is the build's FlatBuild.Undeliverable (filtered by
	// undeliverableThresholds: reserved keys, keys resolveBaseRows never
	// serves and switched-off keys left out): tenantID → each key the tenant inherits
	// from a subtree `_defaults.yaml` that the root `_defaults.yaml` and
	// `optional_overrides:` do not declare, with its value
	// (the deepest threshold-shaped one, normalised). The exporter serves no
	// series for such a key, logs an ERROR and counts the tenant on
	// da_config_subtree_undeliverable_tenants; the key is in no tenant map of
	// the config. nil when there is none (#1976).
	Undeliverable map[string]map[string]ScheduledValue
	// RootDefaultsUnread is the build's FlatBuild.RootDefaultsUnread: when
	// the root `_defaults.yaml` has no `defaults:` mapping, its top-level
	// keys that act when merged (ActsWhenMerged), so /metrics does not carry
	// them while /effective shows them (#2296). nil when there is none.
	RootDefaultsUnread []UnreadKey
	// RootDefaultsRefused is the build's FlatBuild.RootDefaultsRefused: the
	// root `defaults:` keys whose value the root decode refuses, with the
	// text the file wrote (#3250).
	RootDefaultsRefused []RootDefaultRefusal
	// RootDefaultsUnjudged is the build's FlatBuild.RootDefaultsUnjudged: the
	// root carrier is in ParseFailed, so RootDefaultsRefused is no verdict.
	RootDefaultsUnjudged bool
	// ValueProblems (#3591): every reserved value the exporter does not
	// read, judged in the file and layer that writes it, never on a merged
	// value (LayerValueProblems). Set by LoadDirFromScanAt only — the shared
	// key verdict's reading; nil from every other load.
	ValueProblems []LayerValueProblem
	// ScheduledReserved (#3621): every `tenants:` / `profiles:` entry of the
	// files the flat merge read (FlatBuild.FileConfigs: the root platform
	// files and the tenant files) whose reserved key the file wrote with a
	// schedule — the decode kept only its `default`, which is all the
	// exporter reads (#3269) — sorted by file then entry. The per-file record
	// the exporter's WARN reads (ScheduledReservedEntries), with the file
	// named. Set by LoadDirFromScanAt only, as ValueProblems; nil when none.
	ScheduledReserved []ScheduledReservedEntry
	// ScheduleProblems (#3834): ScheduledReserved judged as ValueProblems
	// are — in the file and layer that writes each, only where the exporter
	// reads the key (LayerScheduleProblems). Set by LoadDirFromScanAt only.
	ScheduleProblems []LayerValueProblem
	// SubtreeReserved (#3881): subtreeReservedKeys over the chain the build
	// was given — tenantID → each key a subtree `_defaults.yaml` writes and
	// does not carry, with its writes — the set ScopedTenants.SubtreeReserved
	// reads for the in-scope tenants (da-guard's
	// subtree_default_reserved_key). DefaultsFiles: the scan's defaults
	// carriers with their bytes (ScopedTenants.DefaultsFiles over the whole
	// tree), which that finding's filter reads (guard.SubtreeReservedReported).
	// SubtreeReserved is set by every load that builds, DefaultsFiles by
	// LoadDirFromScanAt only; each nil when none.
	SubtreeReserved map[string]map[string][]SubtreeReservedWrite
	DefaultsFiles   []DefaultsFile
}

// LoadDirAt is a cold, stateless load of a conf.d directory answering for
// the instant at: the ThresholdConfig the exporter's ConfigManager.Load()
// commits for the same tree at that instant (#1988). It runs the exporter's
// own steps in the exporter's order — one ScanDirTree with no prior,
// RejectDuplicateTenant, the empty-tree refusal, the subtree defaults chain
// and ParseDefaultsFiles the hierarchy plane derives from that scan, then
// BuildFlatConfig — so a reader outside package main gets the collector's
// config instead of a re-derivation of it.
//
// at is required: a threshold value whose `expires:` has passed at at is
// merged as if not written (expiry.go, #4263), and the config holds until its
// ValidUntil. A zero at panics (mustAt): pkg/config never reads the wall
// clock, the caller's entry point takes the instant once (#4458).
//
// Directory mode only: the exporter's single-file mode (a path to one YAML
// file) is not a conf.d tree and is not served here.
//
// logger receives the walker's and the build's WARN/ERROR lines; nil discards
// them, because a library reader called per request would otherwise repeat
// them into its caller's log (see discardLogger). Nothing is counted: there is
// no ScanObserver.
//
// parseFailed is the scan keys (root-relative slash paths, sorted) of the files
// the load skipped because they did not parse — FlatBuild.ParseFailed, the
// files the exporter counts on da_config_parse_failure_total and logs. Such a
// file is skipped, not fatal, exactly as in the exporter, so err stays nil;
// without this list a caller could not tell "this tenant's file is broken"
// from "there is no such tenant" (#1988 W1). nil when every file parsed.
//
// ⚠️ Cold means every file is read and decoded on every call. A caller serving
// requests should cache the result.
func LoadDirAt(dir string, logger *log.Logger, at time.Time) (cfg *ThresholdConfig, parseFailed []string, err error) {
	cfg, rep, _, _, err := loadDirReport(dir, logger, at)
	return cfg, rep.ParseFailed, err
}

// LoadDirReportAt is LoadDirAt, also naming the files that contribute no
// tenant (LoadReport.NoTenant), the files the walk could not stat or read
// (LoadReport.Unreadable) and the inherited subtree keys the build could not
// deliver (LoadReport.Undeliverable). It adds no verdict of its own: each is
// read off the walker's or the build's own result on the same cold scan.
//
// A tree with no config file the walk could keep is refused (ErrNoYAMLFiles),
// as the exporter refuses it; the report then carries only Unreadable — the
// files the walk dropped, when every config file is unreadable, or
// RootUnreadable alone when the walk could not list the root at all, the
// error then reading `cannot list configDir` with the walk's reason, or
// RootStatUnreadable when the root cannot even be stat'ed for a reason other
// than a wrong path (StatErrIsWrongPath) (#2627). at is LoadDirAt's.
func LoadDirReportAt(dir string, logger *log.Logger, at time.Time) (cfg *ThresholdConfig, rep LoadReport, err error) {
	cfg, rep, _, _, err = loadDirReport(dir, logger, at)
	return cfg, rep, err
}

// LoadDirReportWrittenAt is LoadDirReportAt plus, per tenant whose effective
// config shows a key in another spelling than the config keys it by, that
// tenant's EffectiveConfig.KeySpellings (#2031; nil when none): the config
// keys every dimensional key by its canonical spelling, and `da-guard
// served-values` spells its keys through it (WrittenKey), as `da-guard
// effective` does. at is LoadDirAt's (FlatBuildInput.At, #4263).
func LoadDirReportWrittenAt(dir string, logger *log.Logger, at time.Time) (cfg *ThresholdConfig, rep LoadReport, written map[string]map[string]string, err error) {
	cfg, rep, scan, built, err := loadDirReport(dir, logger, at)
	if err != nil || built == nil {
		return cfg, rep, nil, err
	}
	return cfg, rep, writtenKeys(scan, built), nil
}

func loadDirReport(dir string, logger *log.Logger, at time.Time) (cfg *ThresholdConfig, rep LoadReport, scan *TreeScan, built *FlatBuild, err error) {
	at = mustAt(at) // before the walk: a refused tree is no excuse for a zero instant (#4458)
	if logger == nil {
		logger = discardLogger
	}
	absRoot := AbsScanRoot(dir)
	if _, serr := os.Stat(absRoot); serr != nil && !StatErrIsWrongPath(serr) {
		statErr := fmt.Errorf("stat configDir %q: %w", dir, serr)
		return nil, LoadReport{Unreadable: []UnreadableFile{RootStatUnreadable}, RootListErr: statErr}, nil, nil,
			fmt.Errorf("%w: %w", statErr, ErrNoYAMLFiles)
	}
	scanLogger, rootWarn := withRootWalkWarnHeld(logger, absRoot)
	scan, err = ScanDirTree(dir, nil, nil, scanLogger)
	// The root's walk WARN is dropped only when RootListErr carries it below
	// (the caller prints that); otherwise — e.g. the root's listing failed
	// part-way, so the walk kept files — it is logged as the walker wrote it.
	reported := rootListReported(scan, err)
	rootWarn.release(reported)
	if err != nil {
		return nil, LoadReport{}, nil, nil, err
	}
	cfg, rep, built, err = loadDirFromScan(scan, dir, logger, reported, at)
	return cfg, rep, scan, built, err
}

// LoadDirFromScanAt is LoadDirReportWrittenAt over a full walk the caller
// already has (ScanDirTree / ScanDirTreeWith — not ScanDirTreeFiles, which
// decodes no tenant): the very post-walk half of the exporter's load, so a
// tree read with overlays (`da-guard write` judging the tree its batch
// leaves, #3489) is built exactly as served-values builds the disk. dir is
// what names the tree in the build and in errors (LoadDirReportAt's
// argument). at is LoadDirAt's (FlatBuildInput.At, #4263).
func LoadDirFromScanAt(scan *TreeScan, dir string, logger *log.Logger, at time.Time) (cfg *ThresholdConfig, rep LoadReport,
	written map[string]map[string]string, err error) {
	at = mustAt(at) // before the refusals, as loadDirReport (#4458)
	if logger == nil {
		logger = discardLogger
	}
	cfg, rep, built, err := loadDirFromScan(scan, dir, logger, rootListReported(scan, nil), at)
	if err != nil || built == nil {
		return cfg, rep, nil, err
	}
	addLayerReports(&rep, scan, built)
	return cfg, rep, writtenKeys(scan, built), nil
}

// LoadDirReportLayersAt is LoadDirReportWrittenAt whose LoadReport also
// carries what LoadDirFromScanAt adds — ValueProblems, ScheduledReserved,
// ScheduleProblems, DefaultsFiles (addLayerReports) — so a reader that needs
// those and the load's own root handling reads the tree once (#4535:
// `da-guard served-values --config-facts`).
func LoadDirReportLayersAt(dir string, logger *log.Logger, at time.Time) (cfg *ThresholdConfig, rep LoadReport, written map[string]map[string]string, err error) {
	cfg, rep, scan, built, err := loadDirReport(dir, logger, at)
	if err != nil || built == nil {
		return cfg, rep, nil, err
	}
	addLayerReports(&rep, scan, built)
	return cfg, rep, writtenKeys(scan, built), nil
}

// addLayerReports fills the per-layer parts of rep that only a reader
// judging the files themselves needs: one definition for
// LoadDirFromScanAt and LoadDirReportLayersAt.
func addLayerReports(rep *LoadReport, scan *TreeScan, built *FlatBuild) {
	rep.ValueProblems = LayerValueProblems(scan, built)
	rep.ScheduledReserved = scheduledReservedOfFiles(built.FileConfigs)
	rep.ScheduleProblems = LayerScheduleProblems(scan, built)
	rep.DefaultsFiles = scopeDefaultsFiles(scan, ".")
}

// loadDirFromScan is the one post-walk half of loadDirReport and
// LoadDirFromScanAt. reported: the root could not be listed and RootListErr
// says so (rootListReported).
func loadDirFromScan(scan *TreeScan, dir string, logger *log.Logger, reported bool, at time.Time) (cfg *ThresholdConfig,
	rep LoadReport, built *FlatBuild, err error) {
	defer func() { rep.TreeIdentity = scan.Composite }() // every return, #3965
	if err := RejectDuplicateTenant(scan); err != nil {
		return nil, LoadReport{}, nil, err
	}
	if reported {
		listErr := fmt.Errorf("cannot list configDir %q: %w", dir, scan.RootWalkErr)
		return nil, LoadReport{Unreadable: []UnreadableFile{RootUnreadable}, RootListErr: listErr}, nil,
			fmt.Errorf("%w: %w", listErr, ErrNoYAMLFiles)
	}
	if len(scan.Files) == 0 {
		return nil, LoadReport{Unreadable: scan.Unreadable}, nil, fmt.Errorf("%w in %s", ErrNoYAMLFiles, dir)
	}
	in := loadDirBuildInput(scan, dir, logger, nil)
	in.At = at
	b, err := BuildFlatConfig(scan, in)
	if err != nil {
		return nil, LoadReport{}, nil, err
	}
	built = &b
	rep.SubtreeReserved = subtreeReservedKeys(in.Root, in.TenantDefaults, in.ParsedDefaults)
	rep.ParseFailed = built.ParseFailed
	rep.Unreadable = scan.Unreadable
	rep.Undeliverable = built.Undeliverable
	rep.RootDefaultsUnread = built.RootDefaultsUnread
	rep.RootDefaultsRefused = built.RootDefaultsRefused
	rep.RootDefaultsUnjudged = built.RootDefaultsUnjudged
	rep.NoTenant = noTenantKeys(scan)
	return &built.Config, rep, built, nil
}

// noTenantKeys is LoadReport.NoTenant read off a scan: the keys (sorted) of
// the files whose name does not start with `_` that the walker parsed and
// found no tenant in. One function for LoadDirReportAt and EffectiveTree
// (ScopedTenants.NoTenant), so `da-guard served-values` and `da-guard
// effective` name the same files (#2115). nil when there is none.
func noTenantKeys(scan *TreeScan) []string {
	var out []string
	for _, k := range scan.Keys { // sorted
		f := scan.Files[k]
		if !isPlatformKey(k) && !f.ParseFailed && len(f.TenantIDs) == 0 {
			out = append(out, k)
		}
	}
	return out
}

// rootListReported is LoadDirReportAt's one condition for "the root could not
// be listed, and RootListErr reports it": the scan succeeded, kept no file,
// and the walk failed on the root itself. It decides both that RootListErr is
// set and that the walker's root WARN is dropped, so the two cannot drift: a
// root whose listing failed part-way (files kept) is not reported this way,
// and its WARN is logged (#2627).
func rootListReported(scan *TreeScan, scanErr error) bool {
	return scanErr == nil && scan != nil && len(scan.Files) == 0 && scan.RootWalkErr != nil
}

// withRootWalkWarnHeld is logger with the walker's WARN for the root
// directory itself (`WARN: walk error at <absRoot>: …`) held back until the
// caller knows whether RootListErr will carry the same reason (#2627): the
// returned filter's release(true) drops it (the caller prints RootListErr),
// release(false) logs it — after the walk's other lines. Every other line
// goes to logger at once, unchanged, through its own prefix and flags.
func withRootWalkWarnHeld(logger *log.Logger, absRoot string) (*log.Logger, *rootWarnFilter) {
	f := &rootWarnFilter{dst: logger, hold: "WARN: walk error at " + absRoot + ": "}
	if logger == discardLogger {
		return logger, f
	}
	return log.New(f, "", 0), f
}

// rootWarnFilter is withRootWalkWarnHeld's writer.
type rootWarnFilter struct {
	dst  *log.Logger
	hold string
	held []string
}

func (f *rootWarnFilter) Write(p []byte) (int, error) {
	line := strings.TrimSuffix(string(p), "\n")
	if strings.HasPrefix(line, f.hold) {
		f.held = append(f.held, line)
		return len(p), nil
	}
	if err := f.dst.Output(2, line); err != nil {
		return 0, err
	}
	return len(p), nil
}

// release ends the hold: drop discards the held lines (the reason is
// reported another way), otherwise they are logged.
func (f *rootWarnFilter) release(drop bool) {
	if !drop {
		for _, line := range f.held {
			_ = f.dst.Output(2, line)
		}
	}
	f.held = nil
}

// loadDirBuild is LoadDirAt's build step over a scan it already has: the
// subtree defaults chain and ParseDefaultsFiles derived from that scan, then
// BuildFlatConfig. Split out so ScopeEffective can take the exporter's
// parse-failure verdict (FlatBuild.ParseFailed) from its own scan instead of
// re-deriving "which files are broken" (#2179).
//
// A scan with a duplicate-tenant Conflict has no inheritance graph (the
// exporter rejects such a tree before this step; ScopeEffective does not
// when the duplicate is outside its scope), so no subtree chain applies.
// Per-file parse verdicts do not depend on the chain.
//
// profileLogf is FlatBuildInput.ProfileLogf (nil = logger.Printf); at is
// FlatBuildInput.At.
func loadDirBuild(scan *TreeScan, dir string, logger *log.Logger, profileLogf func(format string, args ...any), at time.Time) (FlatBuild, error) {
	in := loadDirBuildInput(scan, dir, logger, profileLogf)
	in.At = at
	return BuildFlatConfig(scan, in)
}

// loadDirBuildInput is loadDirBuild's input: the subtree defaults chain and
// ParseDefaultsFiles derived from the scan. Split out so ScopeEffective reads
// the subtree chain the build was given (subtreeReservedKeys, #2388) rather
// than deriving its own.
func loadDirBuildInput(scan *TreeScan, dir string, logger *log.Logger, profileLogf func(format string, args ...any)) FlatBuildInput {
	// Mirrors populateHierarchyStateFrom: a tree with neither a defaults file
	// nor a tenant installs no hierarchy state, so no subtree chain applies.
	var tenantDefaults map[string][]string
	var parsedDefaults map[string]map[string]any
	if len(scan.Defaults) > 0 || len(scan.Tenants) > 0 {
		if g := scan.InheritanceGraph(); g != nil {
			tenantDefaults = g.TenantDefaults
		}
		parsedDefaults = ParseDefaultsFiles(scan.Defaults, scanDefaultsSource(scan), logger)
	}

	return FlatBuildInput{
		Root:           dir,
		TenantDefaults: tenantDefaults,
		ParsedDefaults: parsedDefaults,
		Logger:         logger,
		ProfileLogf:    profileLogf,
	}
}

// scanDefaultsSource serves ParseDefaultsFiles from the bytes this scan
// already read (a cold scan has no priors, so every file it read carries
// Data), falling back to the disk for a file it did not. Each file is parsed
// once, as the cold load does (#1978).
func scanDefaultsSource(scan *TreeScan) DefaultsSource {
	data := make(map[string][]byte, len(scan.Files))
	for _, f := range scan.Files {
		if f.Data != nil {
			data[f.AbsPath] = f.Data
		}
	}
	return func(absPath string) ([]byte, ChainDefaults, error) {
		b, ok := data[absPath]
		if !ok {
			var err error
			if b, err = ReadConfFile(absPath); err != nil {
				return nil, ChainDefaults{}, err
			}
		}
		return b, ParseChainDefaults(b), nil
	}
}
