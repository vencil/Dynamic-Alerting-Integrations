package main

import (
	"fmt"
	"path/filepath"
)

// configSource is what the manager's mode decides: how a load, a watch tick
// and a reload read the config, and where its git-sync revision lives. Fixed
// at construction (NewConfigManager): singleFileSource for one YAML file,
// dirSource for a conf.d directory (decoded from a ConfigMap mount or not).
type configSource interface {
	// mode is Mode's answer: "single-file" or "directory".
	mode() string
	// load is Load's body.
	load(m *ConfigManager) error
	// tick is one watch tick (tickOnce).
	tick(m *ConfigManager)
	// reload is diffAndReload's body.
	reload(m *ConfigManager) (reloaded, noOp int, err error)
	// revisionDir is the directory a git-sync `.git-revision` sits in.
	revisionDir(m *ConfigManager) string
	// parseFailed is the committed config's unparseable files, as
	// GET /api/v1/config/identity serves them. The caller holds m.mu.
	parseFailed(m *ConfigManager) []string
}

// src is the manager's configSource; a manager built without one (a test's
// struct literal) is in single-file mode.
func (m *ConfigManager) src() configSource {
	if m.source == nil {
		return singleFileSource{}
	}
	return m.source
}

// singleFileSource reads one YAML file, whole, on every load.
type singleFileSource struct{}

func (singleFileSource) mode() string                        { return "single-file" }
func (singleFileSource) load(m *ConfigManager) error         { return m.loadSingleFile() }
func (singleFileSource) tick(m *ConfigManager)               { m.tickSingleFile() }
func (singleFileSource) parseFailed(*ConfigManager) []string { return nil }
func (singleFileSource) reload(m *ConfigManager) (int, int, error) {
	return m.reloadSingleFile()
}
func (singleFileSource) revisionDir(m *ConfigManager) string { return filepath.Dir(m.path) }

// dirSource reads a conf.d tree: one walk per load or tick, then the flat or
// hierarchical plane (dirPlane).
type dirSource struct{}

func (dirSource) mode() string                          { return "directory" }
func (dirSource) load(m *ConfigManager) error           { return m.fullDirLoad() }
func (dirSource) tick(m *ConfigManager)                 { m.tickDir() }
func (dirSource) parseFailed(m *ConfigManager) []string { return m.flat.parseFailed }
func (dirSource) reload(m *ConfigManager) (int, int, error) {
	return m.reloadDir()
}

// revisionDir is the conf.d directory — or, in decode mode (#4266), the
// mount: the decoded tree holds no hidden file.
func (dirSource) revisionDir(m *ConfigManager) string {
	if m.decodeSrc != "" {
		return m.decodeSrc
	}
	return m.path
}

// dirPlane is how a directory-mode manager compares a scan with what it
// installed, and reloads from it. The flat plane is the tree as files
// (composite hash, incremental per-file reload); the hierarchical plane is
// the tree as tenants with `_defaults` chains (per-file hashes, per-tenant
// merged_hash classification). A manager is on the flat plane until a scan
// finds a `_defaults` file, and on the hierarchical one for good from then.
type dirPlane interface {
	// changed judges a scan that passed scanVerdict against the installed
	// tree, and names the reload reason the debounce records.
	changed(scan *treeScan, installed installedTree) (bool, string)
	// scanError is a failed watch-tick scan as this plane reports it.
	scanError(err error) error
	// reload commits the reload tick's scan.
	reload(m *ConfigManager, prior reloadPriorState, scan *treeScan) (reloaded, noOp int, err error)
}

// installedTree is what change detection compares a scan with: the
// committed composite hash and the hierarchy plane's per-file hashes
// (absolute keys).
type installedTree struct {
	composite string
	hashes    map[string]string
}

// dirPlaneFor is the hierarchical plane when hierarchical is true, else the
// flat one.
func dirPlaneFor(hierarchical bool) dirPlane {
	if hierarchical {
		return hierPlane{}
	}
	return flatPlane{}
}

// flatPlane compares the composite hash with the last commit's and reloads
// incrementally. reason=source, so the debounce path emits
// da_config_reload_trigger_total{reason="source"}.
type flatPlane struct{}

func (flatPlane) changed(scan *treeScan, installed installedTree) (bool, string) {
	return scan.Composite != installed.composite, ReloadReasonSource
}

func (flatPlane) scanError(err error) error { return err }

func (flatPlane) reload(m *ConfigManager, _ reloadPriorState, scan *treeScan) (int, int, error) {
	return 0, 0, m.reloadFlat(scan)
}

// hierPlane compares per-file hashes against the installed hierarchy
// plane's: any file added, removed or changed is a change, and so is a
// composite that moved without one (an entry that became unreadable, a
// NotFile: #4042) — config_hash (lastHash) must follow the tree in this mode
// as it does in flat mode. reason=forced; the reload categorises the actual
// reason per tenant. O(N) per tick, negligible at the watch interval.
type hierPlane struct{}

func (hierPlane) changed(scan *treeScan, installed installedTree) (bool, string) {
	if len(scan.Files) != len(installed.hashes) || scan.Composite != installed.composite {
		return true, ReloadReasonForced
	}
	for _, f := range scan.Files {
		if installed.hashes[f.AbsPath] != f.Hash {
			return true, ReloadReasonForced
		}
	}
	return false, ReloadReasonForced
}

func (hierPlane) scanError(err error) error { return fmt.Errorf("hierarchical scan: %w", err) }

func (hierPlane) reload(m *ConfigManager, prior reloadPriorState, scan *treeScan) (int, int, error) {
	return m.reloadHierarchical(prior, scan)
}
