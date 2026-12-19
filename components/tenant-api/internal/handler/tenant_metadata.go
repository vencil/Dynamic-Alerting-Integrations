package handler

import (
	"fmt"
	"log/slog"
	"path/filepath"
	"sync"
	"sync/atomic"

	"github.com/vencil/tenant-api/internal/boundedcall"
	cfg "github.com/vencil/threshold-exporter/pkg/config"
)

// metadataRootReadGuards bounds the tenant-metadata readers' read of the
// conf.d root platform files (#2370) — the list's (loadAllTenants) and the
// one behind ScopeMetaFunc — with one boundedcall.Guard per conf.d
// directory. Not GET's guard (defaultRootReadGuard): a stuck read here must
// not fail GET /tenants/{id}, and the reverse. Per directory so that a read
// stuck under one conf.d never touches another's (tests run many in
// parallel; a test may store a guard with a short Timeout for its own
// directory before the first read). The key is filepath.Clean(configDir), so
// two spellings of one directory share a guard.
var metadataRootReadGuards sync.Map // filepath.Clean(configDir) → *boundedcall.Guard

// platformReadCounters counts loadPlatformMetadata's reads of a conf.d, keyed
// as metadataRootReadGuards. Only a test stores an entry (for its own
// directory), to pin how often one request reads the root platform layer.
var platformReadCounters sync.Map // filepath.Clean(configDir) → *atomic.Int64

func metadataRootReadGuard(configDir string) *boundedcall.Guard {
	g, _ := metadataRootReadGuards.LoadOrStore(filepath.Clean(configDir), &boundedcall.Guard{})
	return g.(*boundedcall.Guard)
}

// loadPlatformMetadata reads configDir's root platform layer for tenant
// metadata — what cfg.MetadataResolver reads from it: every root platform
// file's `tenants.<id>` entries (`_metadata`, `_profile`), their `profiles:`
// (each profile's `_metadata`), and the root carrier's `optional_overrides`,
// read through cfg.LoadRootPlatformChecked — under configDir's guard.
//
// It returns an error when that layer could not be read in full: the root
// could not be walked, a root platform file could not be read, or the read
// did not return in time (a hung mount). A file that
// was read but that the exporter's decode rejects is not an error: it adds
// no metadata, on /metrics as here.
//
// ⚠️ A read that timed out stays blocked until the file returns (removing
// the file does not end a read already in progress). Until then every call here fails at once with
// boundedcall.ErrStuck instead of starting another read; the first call
// after the blocked read returns reads the files again.
func loadPlatformMetadata(configDir string) (cfg.RootPlatform, error) {
	if c, ok := platformReadCounters.Load(filepath.Clean(configDir)); ok {
		c.(*atomic.Int64).Add(1)
	}
	return readRootPlatform(metadataRootReadGuard(configDir), configDir, cfg.LoadRootPlatformChecked)
}

// readRootPlatform is the one bounded read of configDir's root platform
// layer: load runs under guard (boundedcall), so a read that does not return
// in time (a hung mount) fails instead of hanging the caller, and while it
// stays blocked every read under the same guard fails at once
// (boundedcall.ErrStuck); a panic in load comes back as
// boundedcall.ErrPanicked. The bound's error is wrapped to say what was
// being read; load's own error is returned as it is. Each caller passes its
// own guard: a read stuck for one must not fail the others.
func readRootPlatform(guard *boundedcall.Guard, configDir string, load func(string) (cfg.RootPlatform, error)) (cfg.RootPlatform, error) {
	type result struct {
		root cfg.RootPlatform
		err  error
	}
	r, err := boundedcall.Do(guard, func() result {
		root, err := load(configDir)
		return result{root, err}
	})
	if err != nil {
		return cfg.RootPlatform{}, fmt.Errorf("reading the conf.d root platform files: %w", err)
	}
	return r.root, r.err
}

// platformMetadataOrNone is loadPlatformMetadata for the metadata readers:
// when the root platform layer cannot be read it logs an ERROR naming the
// reader and returns the empty layer and known=false, instead of failing.
// Every reader reads known=false the same way (#4648): no tenant's labels
// can be read — the list marks every healthy row's metadata unknown
// (loadAllTenants), the write plane reads every tenant as unlabeled
// (ScopeMetaFunc) and its labels as unknown (scopeLabelsOf). None answers
// from the tenant file's own `_metadata` alone.
func platformMetadataOrNone(configDir, reader string) (root cfg.RootPlatform, known bool) {
	root, err := loadPlatformMetadata(configDir)
	if err != nil {
		slog.Error("root platform files unreadable: tenant metadata incomplete",
			"reader", reader, "config_dir", configDir, "error", err)
		return cfg.RootPlatform{}, false
	}
	return root, true
}
