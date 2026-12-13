//config:layer merge

package config

// Walker-plane half of the platform per-tenant layer.
//
// A ROOT platform file (`_defaults.yaml`, `_profiles.yaml`, any root
// `_`-prefixed file) may carry a `tenants:` block: the platform's per-tenant
// DEFAULT. The flat plane (/metrics) applies it
// (sortFlatMergeOrder / MergePartialConfigs); this file is what lets the
// merge core the walker plane shares — ResolveEffective (/effective),
// ScopeEffective (da-guard) and the exporter's merged_hash — apply the same
// layer instead of reading only the defaults chain and the tenant file. The
// tenant-api merge core (merge_tenant.go) applies it too, from the
// typed decode (it resolves each ScheduledValue, not the untyped values here).
//
// Semantics (the oracle is tests/shared/platform_tenant_overlay_matrix.json):
//
//   - WHICH FILES: rootPlatformKeys (flat_build.go) — the flat merge's own
//     predicates; a nested platform file's block is read by no plane
//     and an unselected root carrier contributes nothing.
//   - WHICH TENANTS: only one that EXISTS, i.e. that a tenant file declares.
//     The walker plane only ever merges such a tenant (Locate / the scan's
//     Tenants), so a platform entry cannot create one here either.
//   - PRECEDENCE: the blocks apply after the defaults chain and before the
//     tenant file, per top-level key: a later platform file (sort order)
//     over an earlier one, the tenant file over all of them — exactly the flat
//     plane's map overwrite. A platform key is therefore merged over the
//     chain as if the tenant file had written it (see overlayTenant).
//   - WHICH BYTES COUNT: a file contributes its block iff the flat plane's
//     decode (ParseConfigFile, parsePartialConfig's verdict) accepts it — a
//     file /metrics drops whole is not overlaid here either.

import (
	"sort"
	"strings"
)

// PlatformFile is ONE root platform file decoded once — its typed decode
// (parseRootPlatformFile), which records the file's `tenants:` and
// `profiles:` bodies as written — and shared read-only by every tenant it
// names (the same immutability promise as ChainDefaults: deepMerge copies
// every value it takes). The platform overlay reads its `tenants:` entries
// (PlatformOverlayFor), the profile set its `profiles:` bodies
// (PlatformProfilesOf), and a build over the same bytes its decode
// (FlatBuildInput.Platform).
type PlatformFile struct {
	File    string // scan key (root-relative slash path) — what platform_overlay reports
	AbsPath string // TreeFile.AbsPath — the reload's scope attribution
	Hash    string // TreeFile.Hash the file was decoded from — the reload's reuse key
	// decoded is the file's decode; nil when the typed decode refused the
	// bytes, so the file contributes nothing (WHICH BYTES COUNT above).
	decoded *ThresholdConfig
	// fresh: decoded is LoadRootPlatformFiles' own decode of the bytes, not
	// a reader's copy it reused, which a build may have changed
	// (applyBoundaryRules). Only such a decode stands in for the build's
	// (platformDecodeOf).
	fresh bool
}

// written is the file's record; nil when it has none (decoded is nil).
func (pf PlatformFile) written() *platformWritten {
	if pf.decoded == nil {
		return nil
	}
	return pf.decoded.platformRecord()
}

// Block returns the file's entry for tenantID (read-only), if any.
func (pf PlatformFile) Block(tenantID string) (map[string]any, bool) {
	w := pf.written()
	if w == nil {
		return nil, false
	}
	b, ok := w.tenants[tenantID]
	return b, ok
}

// PlatformBlock is one root platform file's entry for ONE tenant — the
// optional overlay input of ComputeEffectiveConfig / ComputeMergedHash, in
// merge order.
type PlatformBlock struct {
	File  string
	Block map[string]any
	spell *keySpellings // what normalizeKeys changed in Block; nil: nothing
}

// PlatformOverlaySource is one entry of EffectiveConfig.PlatformOverlay: a
// root platform file and the top-level keys whose value in the effective
// config it supplied (the tenant file does not write them and no later
// platform file overwrote them). Field names match describe_tenant.py.
//
// Keys are CANONICAL spellings: a platform entry written as
// `mysql_cpu` is attributed as `mysql_threads_running`, the key /metrics
// serves — while EffectiveConfig keeps the spelling the file used.
type PlatformOverlaySource struct {
	File string   `json:"file"`
	Keys []string `json:"keys"`
}

// LoadRootPlatformFiles decodes every root platform file of `scan`
// (rootPlatformKeys, merge order) once, with its record
// (parseRootPlatformFile). An entry of `prior` with the same file and hash
// is reused instead of decoded again — the reload path's cache, and the
// decodes a build over the same scan made (platformFilesOfBuild); a reader
// with neither passes nil. `bytesOf` supplies a file's bytes when it must be
// decoded; a file it cannot supply is left out (the walker already logged
// an unreadable file).
func LoadRootPlatformFiles(scan *TreeScan, prior []PlatformFile, bytesOf func(*TreeFile) ([]byte, error)) []PlatformFile {
	keys := rootPlatformKeys(scan)
	if len(keys) == 0 {
		return nil
	}
	out := make([]PlatformFile, 0, len(keys))
	for _, k := range keys {
		f := scan.Files[k]
		if reused, ok := findPlatformFile(prior, k, f.Hash); ok {
			out = append(out, reused)
			continue
		}
		data, err := bytesOf(f)
		if err != nil {
			continue
		}
		pf := PlatformFile{File: k, AbsPath: f.AbsPath, Hash: f.Hash}
		if cfg, err := parseRootPlatformFile(data); err == nil {
			pf.decoded, pf.fresh = &cfg, true
		}
		out = append(out, pf)
	}
	return out
}

func findPlatformFile(files []PlatformFile, key, hash string) (PlatformFile, bool) {
	for _, pf := range files {
		if pf.File == key && pf.Hash == hash {
			return pf, true
		}
	}
	return PlatformFile{}, false
}

// platformFilesOfBuild is the root platform files a build over scan decoded
// (fileConfigs: FlatBuild.FileConfigs), as LoadRootPlatformFiles' prior:
// each whose decode is of the bytes the scan hashed (writtenOf the file's
// hash). A file the build did not decode, or decoded without its record,
// is not among them, so it is decoded from the bytes.
func platformFilesOfBuild(scan *TreeScan, fileConfigs map[string]ThresholdConfig) []PlatformFile {
	var out []PlatformFile
	for _, k := range rootPlatformKeys(scan) {
		f := scan.Files[k]
		if cfg, ok := fileConfigs[k]; ok && cfg.writtenOf(f.Hash) != nil {
			out = append(out, PlatformFile{File: k, AbsPath: f.AbsPath, Hash: f.Hash, decoded: &cfg})
		}
	}
	return out
}

// platformDecodeOf is the decode LoadRootPlatformFiles made of the root
// platform file name, from `files`, when it is of the bytes whose SHA-256 is
// sum; ok false otherwise.
func platformDecodeOf(files []PlatformFile, name, sum string) (ThresholdConfig, bool) {
	for _, pf := range files {
		if pf.File == name && pf.fresh && pf.decoded.writtenOf(sum) != nil {
			return *pf.decoded, true
		}
	}
	return ThresholdConfig{}, false
}

// PlatformOverlayFor returns tenantID's entries across `files`, in merge
// order; nil when no root platform file names the tenant. The caller asks
// only for a tenant that exists (a tenant file declares it).
func PlatformOverlayFor(files []PlatformFile, tenantID string) []PlatformBlock {
	var out []PlatformBlock
	for _, pf := range files {
		w := pf.written()
		if w == nil {
			continue
		}
		if b, ok := w.tenants[tenantID]; ok {
			out = append(out, PlatformBlock{File: pf.File, Block: b, spell: w.tenantSpell[tenantID]})
		}
	}
	return out
}

// overlayTenant returns the override the merge applies over the defaults
// chain — the tenant file's block with every top-level key it does NOT
// write taken from the platform blocks (a later block over an earlier one)
// — and the attribution of those keys.
//
// ⛔ SHALLOW, PER TOP-LEVEL KEY, like the flat plane: a tenant key replaces
// the platform's value for that key wholesale (its `_routing` map, its
// scheduled value) rather than deep-merging into it; each surviving
// platform value then deep-merges into the chain exactly as a tenant value
// would. With no overlay the tenant block is returned as is (no copy).
//
// Attribution: a key is reported when the platform value is what the
// effective config carries for it — never `_metadata` (the effective config
// carries none: deepMerge drops it; its platform layer is merged per key by
// the metadata readers instead, metadata_layers.go), and
// never a null on a threshold key (deepMerge ignores it). A null on a
// RESERVED (`_`-prefixed) key deletes the inherited value, so it is
// reported exactly when `chain` (the merged defaults chain) has that key
// to delete.
func overlayTenant(tenantRaw map[string]any, overlay []PlatformBlock, chain map[string]any) (map[string]any, []PlatformOverlaySource) {
	if len(overlay) == 0 {
		return tenantRaw, nil
	}
	combined := make(map[string]any, len(tenantRaw)+len(overlay[0].Block))
	owner := make(map[string]int)
	// Per THRESHOLD, not per spelling — the flat plane's
	// projectFiles rule: a later layer writing either spelling drops
	// the other spelling an earlier layer wrote.
	for i, pb := range overlay {
		overlayAcrossSpellings(combined, pb.Block)
		for k := range pb.Block {
			owner[k] = i
		}
	}
	overlayAcrossSpellings(combined, tenantRaw)
	for k := range owner {
		if _, tenantWrites := tenantRaw[k]; tenantWrites {
			delete(owner, k)
		} else if _, kept := combined[k]; !kept {
			delete(owner, k) // another spelling in a later layer replaced it
		}
	}
	// Attribution names the CANONICAL spelling (#2368 owner ruling E9) —
	// the key /metrics serves — once, even when one block writes both.
	seen := make([]map[string]struct{}, len(overlay))
	byFile := make([][]string, len(overlay))
	for k, i := range owner {
		if k == "_metadata" {
			continue
		}
		if combined[k] == nil {
			if _, inherited := chain[k]; !strings.HasPrefix(k, "_") || !inherited {
				continue
			}
		}
		canon, _ := canonicalKeyFor(k)
		if seen[i] == nil {
			seen[i] = make(map[string]struct{})
		}
		if _, dup := seen[i][canon]; dup {
			continue
		}
		seen[i][canon] = struct{}{}
		byFile[i] = append(byFile[i], canon)
	}
	var sources []PlatformOverlaySource
	for i, keys := range byFile {
		if len(keys) == 0 {
			continue
		}
		sort.Strings(keys)
		sources = append(sources, PlatformOverlaySource{File: overlay[i].File, Keys: keys})
	}
	return combined, sources
}

// platformInherited is the part of the platform layer a tenant key falls
// back to when it is deleted from the tenant file — what
// EffectiveConfig.MergedDefaults (the guard's "inherited value") merges
// over the chain. nil when nothing qualifies.
//
// ⛔ NOT THE WHOLE PLATFORM UNION. The layer replaces per TOP-LEVEL key
// (overlayTenant), so a key the tenant file writes as a mapping (`_routing`,
// a scheduled `{default: …}`) is replaced wholesale by the tenant's value:
// a leaf removed from the tenant's mapping falls back to the CHAIN, not to
// the platform's mapping. Such a key is left out. Every other platform
// value is kept — including a MAPPING platform value (the schedule form)
// over a scalar the tenant writes: deleting the scalar falls back to the
// platform's mapping, so MergedDefaults holds its leaves and the guard never
// calls the scalar redundant (dropping it made the guard compare the
// scalar with the chain's value and advise a deletion that moved /metrics).
// Same rule as PlatformProfiles.inherited. The cost is conservative: a
// scalar equal to a schedule's value (platform `{default: 80}`, tenant 80)
// is truly redundant but is not reported — a missed hint, never a wrong one.
func platformInherited(overlay []PlatformBlock, tenantRaw map[string]any) map[string]any {
	var out map[string]any
	for _, pb := range overlay {
		if out == nil && len(pb.Block) > 0 {
			out = make(map[string]any)
		}
		overlayAcrossSpellings(out, pb.Block) // overlayTenant's layering
	}
	var buf [2]string
	for k := range out {
		// The tenant's mapping replaces the platform value under ANY
		// spelling of the threshold, as it does in overlayTenant.
		//
		// ⚠️ Not observable today, measured: with this cross-spelling half
		// reverted to `tenantRaw[k]`, da-guard's findings are identical on
		// every tree tried (chain legacy / platform canonical / tenant
		// legacy mapping, and the mirror). The guard compares a tenant's
		// leaves only with MergedDefaults under the SAME spelling, and
		// under that spelling MergedDefaults holds a chain scalar either
		// way. Kept because it is the #2191 rule stated per threshold —
		// a leaf dropped from the tenant's mapping falls back to the chain
		// (/metrics: the mapping still wins over the platform) — and a
		// consumer reading MergedDefaults per threshold would need it.
		if _, tenantMap := tenantRaw[k].(map[string]any); tenantMap {
			delete(out, k)
			continue
		}
		for _, s := range otherSpellings(k, &buf) {
			if _, tenantMap := tenantRaw[s].(map[string]any); tenantMap {
				delete(out, k)
				break
			}
		}
	}
	if len(out) == 0 {
		return nil
	}
	return out
}

// ApplyPlatformOverlay is overlayTenant's merged override without the
// attribution: the tenant block with the platform keys it does not write
// filled in. For package main's reload classifier, which asks which keys
// the tenant's own layer (file + platform entries) sets.
func ApplyPlatformOverlay(tenantRaw map[string]any, overlay []PlatformBlock) map[string]any {
	combined, _ := overlayTenant(tenantRaw, overlay, nil)
	return combined
}
