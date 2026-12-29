//config:layer merge

package config

import "sort"

// PatchTenants is prev with the tenants of a tenant-only change patched in:
// the merge a full rebuild (MergePartialConfigs + applyProfiles) gives for
// the same tree, without re-merging the files that did not change.
// newConfigs is every file's parse after the change (a file that no longer
// parses is absent), oldConfigs the parses prev was merged from; changed,
// added and removed are scan keys; exists is TenantExistenceFor of the new
// scan (nil: every declared tenant exists).
//
// Every field of prev is carried except the ones patchRebuiltFields names,
// which this function rebuilds or resets; a field added to ThresholdConfig
// is therefore carried unless it is added there
// (TestPatchTenantsFieldCoverage).
//
// Invariants that keep it equal to the full rebuild:
//
//   - each patched tenant is rebuilt from EVERY file declaring it, in
//     sortFlatMergeOrder with the later file winning per key
//     (reclaimTenantFrom), so a tenant file beats a platform file's
//     `tenants:` entry and a key another file supplies is kept;
//   - a tenant survives only while `exists` holds it: a platform file's
//     `tenants:` block cannot keep a tenant alive once the last tenant file
//     declaring it is gone;
//   - a changed file that no longer parses declares nothing: its tenants are
//     dropped as if the file had been deleted, unless another surviving file
//     declares them;
//   - a tenant a file stops declaring (edited out, renamed, or its file
//     removed) is dropped unless another surviving file declares it, which
//     covers a tenant moving between files in one change.
//
// ⛔ An untouched tenant's inner map is SHARED with prev, which scrapes may be
// reading. A later stage may only fill keys into it (applyProfiles does);
// one that overwrites or deletes a key it did not just add must copy first.
// Patched tenants get a fresh map (reclaimTenantFrom), never a parse's own.
//
// prev is not modified. Defaults, Profiles, StateFilters, Dimensions,
// NamespaceTenants, Clusters and OptionalOverrides are shared with prev, not copied.
func PatchTenants(prev *ThresholdConfig, newConfigs, oldConfigs map[string]ThresholdConfig, changed, added, removed []string, exists map[string]struct{}) ThresholdConfig {
	merged := *prev
	// patchRebuiltFields: what prev decided for its own tenant set or its own
	// instant does not hold for the patched one.
	merged.Tenants = make(map[string]map[string]ScheduledValue, len(prev.Tenants))
	// The caller patches only a tree whose values hold no `expires:`
	// (HoldsTimedValue false): MergeFlatAt decides such a tree as nothing
	// time-boxed, the same answer at every instant, and so does the patch.
	merged.expiry = &expiryState{}
	merged.knownTenants = nil
	merged.universeTenants = nil

	for k, v := range prev.Tenants {
		merged.Tenants[k] = v
	}
	// changed + added are applied as one sorted sequence so precedence
	// matches MergePartialConfigs.
	patchFiles := append(append([]string{}, changed...), added...)
	sort.Strings(patchFiles)
	declaredIn := indexTenantDeclarations(newConfigs)
	for _, name := range patchFiles {
		if partial, ok := newConfigs[name]; ok {
			for tenant := range partial.Tenants {
				// tenant came from a file in newConfigs, so the index has it.
				ov, _ := reclaimTenantFrom(newConfigs, declaredIn, tenant)
				merged.Tenants[tenant] = ov
			}
		}
	}
	// A tenant can leave without its file leaving: one a changed file no
	// longer declares (or no longer parses, so newConfigs lacks it).
	for _, name := range changed {
		oldPartial, hadOld := oldConfigs[name]
		if !hadOld {
			continue
		}
		newPartial := newConfigs[name] // zero value when the file did not parse
		for tenant := range oldPartial.Tenants {
			if _, stillDeclared := newPartial.Tenants[tenant]; stillDeclared {
				continue
			}
			if ov, survives := reclaimTenantFrom(newConfigs, declaredIn, tenant); survives && tenantExists(exists, tenant) {
				merged.Tenants[tenant] = ov
				continue
			}
			delete(merged.Tenants, tenant)
		}
	}
	for _, name := range removed {
		if partial, ok := oldConfigs[name]; ok {
			for tenant := range partial.Tenants {
				if ov, survives := reclaimTenantFrom(newConfigs, declaredIn, tenant); survives && tenantExists(exists, tenant) {
					merged.Tenants[tenant] = ov
				} else {
					delete(merged.Tenants, tenant)
				}
			}
		}
	}
	return merged
}

// patchRebuiltFields names the ThresholdConfig fields PatchTenants does not
// carry from prev; every other field is carried. TestPatchTenantsFieldCoverage
// holds this list and PatchTenants' resets to each other.
//
//   - Tenants: rebuilt from prev's plus the patched files.
//   - expiry: decided for prev's tree at prev's instant; the patch is taken
//     only for a tree with no time-boxed value, which it decides as
//     MergeFlatAt does: nothing time-boxed.
//   - knownTenants, universeTenants: a caller's or a layer's view of the
//     tenant set, set on a config after the merge.
var patchRebuiltFields = []string{"Tenants", "expiry", "knownTenants", "universeTenants"}

// tenantExists reports whether a tenant is in the scan's existence set; nil
// means every tenant a surviving file declares exists (tenantExistenceFor).
func tenantExists(exists map[string]struct{}, tenant string) bool {
	if exists == nil {
		return true
	}
	_, ok := exists[tenant]
	return ok
}

// tenantDeclarations is the files declaring each tenant, in
// sortFlatMergeOrder. A tenant declared by one file — every tenant of a
// valid tree, since a full load rejects a duplicate — costs one map entry,
// not a slice.
type tenantDeclarations struct {
	single map[string]string   // tenant → its only declaring file
	multi  map[string][]string // tenant → sorted files, only when >1 declares it
}

// indexTenantDeclarations builds the tenantDeclarations of newConfigs once
// per patch, so a change touching every file stays linear in the tree.
func indexTenantDeclarations(newConfigs map[string]ThresholdConfig) tenantDeclarations {
	names := make([]string, 0, len(newConfigs))
	for name := range newConfigs {
		names = append(names, name)
	}
	sortFlatMergeOrder(names)

	idx := tenantDeclarations{single: make(map[string]string, len(newConfigs))}
	for _, name := range names {
		for tenant := range newConfigs[name].Tenants {
			if _, seen := idx.single[tenant]; !seen {
				if _, dup := idx.multi[tenant]; !dup {
					idx.single[tenant] = name
					continue
				}
			}
			// Second or later declaration: promote to the slice form.
			if idx.multi == nil {
				idx.multi = map[string][]string{}
			}
			if first, wasSingle := idx.single[tenant]; wasSingle {
				idx.multi[tenant] = []string{first}
				delete(idx.single, tenant)
			}
			idx.multi[tenant] = append(idx.multi[tenant], name)
		}
	}
	return idx
}

// reclaimTenantFrom returns the overrides the files of newConfigs declare for
// tenant, and whether any file does: the union per key across every
// declaring file in sortFlatMergeOrder, the later file winning — per
// threshold across spellings and `_metadata` per key, as projectFiles
// lays them.
//
// ⛔ Every branch returns a FRESH map, the single-file one included: the
// result is hung in a merged config that applyProfiles writes into, and a
// parse's own map would carry those writes back into the cached partial.
func reclaimTenantFrom(newConfigs map[string]ThresholdConfig, declaredIn tenantDeclarations, tenant string) (map[string]ScheduledValue, bool) {
	if only, single := declaredIn.single[tenant]; single {
		src := newConfigs[only].Tenants[tenant]
		overrides := make(map[string]ScheduledValue, len(src))
		for k, v := range src {
			overrides[k] = v
		}
		return overrides, true
	}
	sources := declaredIn.multi[tenant]
	if len(sources) == 0 {
		return nil, false
	}
	overrides := make(map[string]ScheduledValue)
	for _, name := range sources {
		overlayTenantLayer(overrides, newConfigs[name].Tenants[tenant])
	}
	return overrides, true
}
