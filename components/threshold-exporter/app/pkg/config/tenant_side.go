//config:layer value

package config

// tenant_side.go — a tenant's side of the merge, walked once for either
// value type.
//
// Above a tenant's defaults chain sits its tenant side, lowest first:
//
//	the elected profile < root platform `tenants.<id>` entries (merge order) < the tenant's file
//
// It is laid by one walk, tenantSide, over either value type: the typed
// build walks the per-file decodes (ScheduledValue: projectFiles lays the
// files through overlayTenantLayer, applyProfiles fills the profile), and
// /effective, `da-guard effective` and merged_hash walk the values as
// written (any: walkTenantSide, tenant_side_walk.go). The rules are the
// walk's, not its drivers':
//
//   - LAYERS, per threshold (lay): a layer's key replaces what the layers
//     below it laid under any spelling of that threshold, unless the layer
//     writes that spelling too — then the canonical-wins dedup inside the
//     layer decides (overlayAcrossSpellings has the measured reason);
//   - THE PROFILE fills in last, and only what no layer above it sets under
//     any spelling (fillSide, with profileFill's one per-key decision);
//   - SOURCES: a walk that records (tenantSide.from) notes, as it lays each
//     key, the layer whose value is the one laid. platform_overlay,
//     profile_overlay and the tenant side of key_sources are read off that
//     record (tenant_side_walk.go): no step works out afterwards who won.
//
// A threshold written as null is no write (null_threshold.go): the records
// the written walk reads (TenantDoc.tenantRaw, a platform file's record, the
// profile set) and the typed decode leave it out, so no layer of the walk
// sees one.

// sideFrom is the layer of a tenant side a laid key's value came from.
type sideFrom struct {
	// layer is the KeySource.Layer of a platform entry or of the profile;
	// a key the walk does not record a source for is the tenant file's.
	layer string
	// file is the root platform file or the profile's file.
	file string
}

// tenantSide is one tenant's side as the walk has laid it so far: own, the
// keys laid, and — when the walk records — from, the source of each key
// laid from a platform entry or the profile (a key own holds that from does
// not name is the tenant file's). from is nil when the walk does not record.
type tenantSide[V any] struct {
	own  map[string]V
	from map[string]sideFrom
}

// lay lays one layer, src, over the side, per threshold
// (overlayAcrossSpellings): each key src writes replaces what is laid under
// every other spelling of that threshold src does not write itself. A
// recording walk notes at as the source of each key src writes; at.layer ""
// is the tenant file.
func (s *tenantSide[V]) lay(src map[string]V, at sideFrom) {
	if s.from == nil {
		overlayAcrossSpellings(s.own, src)
		return
	}
	var buf [2]string
	for k, v := range src {
		for _, o := range otherSpellings(k, &buf) {
			if _, writes := src[o]; !writes {
				delete(s.own, o)
				delete(s.from, o)
			}
		}
		s.own[k] = v
		if at.layer == "" {
			delete(s.from, k)
		} else {
			s.from[k] = at
		}
	}
}

// fillSide fills the side with fill — the profile keys profileFill chose
// for it — each value as value makes it from the profile's entry; a
// recording walk notes at(entry) as its source.
func fillSide[V, P any](s *tenantSide[V], fill map[string]P, value func(P) V, at func(P) sideFrom) {
	for k, p := range fill {
		s.own[k] = value(p)
		if s.from != nil {
			s.from[k] = at(p)
		}
	}
}
