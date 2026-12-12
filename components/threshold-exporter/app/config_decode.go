package main

// ============================================================
// Path-encoded ConfigMap mount → real conf.d tree (#4266, ADR-016)
// ============================================================
//
// A ConfigMap is flat, so the assembly encodes each file's conf.d-relative
// path into its key (`finance/us/_defaults.yaml` → `finance..us.._defaults.yaml`,
// the contract is pkg/confdmount's). With -config-decode-dir the manager's
// path is that decode directory — a fixed, real directory — and every walk
// that can lead to a commit is preceded by confdmount.Materialize, which
// brings the directory to the mount's current generation. The ONE walker
// (pkg/config.ScanDirTree) then reads a real tree and is not changed; nor is
// any of the reload machinery that later re-reads files by absolute path
// (coldMergeInputs.bytesOf, rebuildParsedDefaults, recomputeMergedHashWith …):
// those paths are under the decode directory, which does not move.
//
// ⛔ WHEN THE DIRECTORY IS WRITTEN. Materialize is the only writer, and it
// runs
//   - in detectChange (the watch tick), under reloadMu held through the
//     tick's walk too — so it never writes while a reload (which holds
//     reloadMu from its walk to its last deferred read) is reading, and no
//     reload decodes under the tick's walk; the kubelet's `..data` swap is
//     therefore seen on the next tick, and the debounce/SHA-256 path is
//     unchanged;
//   - in scanAndCheckHierarchical (every debounced or expiry reload), which
//     already holds reloadMu: the reload's walk and its deferred reads see
//     one generation, the one it decoded;
//   - in fullDirLoad, the cold path that takes no reloadMu (see the field's
//     doc): in production it runs once, before WatchLoop starts.
// Per-file atomic rename rather than a whole-tree swap: the root has to be
// one real directory for the absolute-path keys to stay stable, and a
// directory cannot be renamed over a non-empty one; under reloadMu nothing
// reads between the renames, so per-file is enough.
//
// ⛔ A DECODE THAT FAILS PART-WAY (a write or rename refused by the disk)
// leaves the directory holding some files of the new generation. Nothing
// reads it in that state: every reader of the tree runs only after its own
// decode succeeded — the tick returns on the error before its walk and
// before retryFailedMergedHashes, a reload returns from
// scanAndCheckHierarchical before its walk, and the committed config is
// served from memory. The next decode that succeeds rewrites the files that
// differ. (Kept as a stated property rather than a test: the failure needs
// a write the kernel refuses, which the test suite, running as root, cannot
// produce portably.)
//
// ⛔ WHEN IT IS NOT USED. Without the flag nothing here runs except
// confdmount.RefuseEncodedRoot — one Lstat per walk — so a flat tree reloads
// exactly as before, and a mount carrying the encoding marker is refused by
// name instead of being read as flat files called `finance..us..db-a.yaml`.

import (
	"fmt"
	"log"
	"time"

	"github.com/jonboulle/clockwork"

	"github.com/vencil/threshold-exporter/pkg/confdmount"
)

// NewDecodingConfigManager is a directory-mode manager whose conf.d is the
// path-encoded ConfigMap mounted at src, decoded into dir before each walk
// (-config-decode-dir). dir is created when missing; it must be empty or
// one this decoder made (confdmount.Materialize's rules).
func NewDecodingConfigManager(src, dir string, debounceWindow time.Duration) *ConfigManager {
	return &ConfigManager{
		path:      dir,
		isDir:     true,
		decodeSrc: src,
		clock:     clockwork.NewRealClock(),
		metrics:   getConfigMetrics(),
		logger:    log.Default(),
		debounce:  debouncerState{window: debounceWindow},
	}
}

// mountDecodeError is a decode of the ConfigMap mount that failed
// (confdmount.Materialize's error, whatever it was). Its own type so the
// watch path counts it as scan_failures{mount_decode} (#4477), not as a
// missing config directory — unless the cause is the mount itself missing
// or unlistable (*confdmount.MountRootError), which classifyScanFailure
// counts as walk_error / root_unreadable, as in plain mode.
type mountDecodeError struct {
	src, dst string
	cause    error
}

func (e *mountDecodeError) Error() string {
	return fmt.Sprintf("decode the ConfigMap mount %s into %s: %v (previous decode kept)", e.src, e.dst, e.cause)
}

func (e *mountDecodeError) Unwrap() error { return e.cause }

// prepareScanRoot runs before a walk of m.path: the decode in decode mode,
// else the refusal of an encoded mount. The caller holds reloadMu, or is
// the cold load.
func (m *ConfigManager) prepareScanRoot() error {
	if m.decodeSrc == "" {
		return confdmount.RefuseEncodedRoot(m.path)
	}
	res, err := confdmount.Materialize(m.decodeSrc, m.path)
	if err != nil {
		return &mountDecodeError{src: m.decodeSrc, dst: m.path, cause: err}
	}
	if res.Changed() {
		form := "mirrored (no encoding marker)"
		if res.Encoded {
			form = "decoded (" + confdmount.MarkerValue + ")"
		}
		m.getLogger().Printf("Config mount %s %s into %s: %d file(s), %d written, %d removed (generation %q)",
			m.decodeSrc, form, m.path, res.Files, res.Written, res.Removed, res.Generation)
	}
	return nil
}
