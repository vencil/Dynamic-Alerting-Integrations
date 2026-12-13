//config:layer merge

package config

// tenant_side_walk.go — the tenant side walk over the values as written
// (walkTenantSide), for /effective, `da-guard effective` and merged_hash,
// and what its record reports: platform_overlay, profile_overlay and the
// tenant side of key_sources. The walk's steps and their rules are
// tenant_side.go's, shared with the typed build.

import (
	"slices"
	"sort"
	"strings"
)

// tenantWalk is walkTenantSide's result.
type tenantWalk struct {
	// side is the tenant side laid, with its sources recorded. side.own is
	// the tenant's block itself when no platform entry or profile key was
	// laid over it (no copy; side.from is nil then).
	side tenantSide[any]
	// profile is the name of the profile the side elects, when the profile
	// set defines it (EffectiveConfig.BoundProfile); "" for none.
	profile string
	// notFilled is each key the elected profile writes that profileFill
	// skips only because the root declares it without a platform value —
	// the decision ApplyProfiles WARNs about on /metrics — → the profile
	// file that supplied it. nil: none.
	notFilled map[string]string
}

// walkTenantSide walks a tenant side over the values as written: tenantRaw
// (the tenant's own block, TenantDoc.tenantRaw — never written here) over
// overlay (its root platform entries, merge order), then the profile the
// result elects from profiles (nil: no profile expansion) filling in what
// neither writes.
func walkTenantSide(tenantRaw map[string]any, overlay []PlatformBlock, profiles *PlatformProfiles) tenantWalk {
	w := tenantWalk{side: tenantSide[any]{own: tenantRaw}}
	if len(overlay) > 0 {
		w.side = tenantSide[any]{
			own:  make(map[string]any, len(tenantRaw)+len(overlay[0].Block)),
			from: make(map[string]sideFrom, len(overlay[0].Block)),
		}
		for _, pb := range overlay {
			w.side.lay(pb.Block, sideFrom{layer: KeyLayerPlatform, file: pb.File})
		}
		w.side.lay(tenantRaw, sideFrom{})
	}
	name, profile := profiles.profileFor(w.side.own)
	if profile == nil {
		return w
	}
	w.profile = name
	fill := profileFill(profile, w.side.own, profiles.declared, func(key string) {
		if w.notFilled == nil {
			w.notFilled = map[string]string{}
		}
		w.notFilled[key] = profile[key].file
	})
	if len(fill) == 0 {
		return w
	}
	if w.side.from == nil { // own is the tenant's block: lay the fill on a copy
		own := make(map[string]any, len(w.side.own)+len(fill))
		for k, v := range w.side.own {
			own[k] = v
		}
		w.side = tenantSide[any]{own: own, from: make(map[string]sideFrom, len(fill))}
	}
	fillSide(&w.side, fill,
		func(e profileEntry) any { return e.value },
		func(e profileEntry) sideFrom { return sideFrom{layer: KeyLayerProfile, file: e.file} })
	return w
}

// carried reports whether a tenant side's laid value v for k is one the
// effective config carries: never `_metadata` (mergeInto drops it; its layers are merged per
// key by the metadata readers, metadata_layers.go); a null only on a
// reserved key, where it deletes the value `chain` (the merged defaults
// chain) has for it — a threshold written as null writes nothing.
func carried(k string, v any, chain map[string]any) bool {
	if k == metadataKey {
		return false
	}
	if v != nil {
		return true
	}
	_, inherited := chain[k]
	return strings.HasPrefix(k, "_") && inherited
}

// platformSources is EffectiveConfig.PlatformOverlay off the walk's record:
// per root platform file (overlay order), the CANONICAL spellings of the
// keys whose laid value is that file's and that the effective config
// carries (carried). nil when none.
func (w tenantWalk) platformSources(overlay []PlatformBlock, chain map[string]any) []PlatformOverlaySource {
	byFile := w.sourcesOf(KeyLayerPlatform, chain, func(k string) string {
		canon, _ := canonicalKeyFor(k)
		return canon
	})
	if byFile == nil {
		return nil
	}
	var out []PlatformOverlaySource
	for _, pb := range overlay {
		if keys := byFile[pb.File]; len(keys) > 0 {
			out = append(out, PlatformOverlaySource{File: pb.File, Keys: keys})
		}
	}
	return out
}

// profileSources is EffectiveConfig.ProfileOverlay off the walk's record:
// per file of the profile set (merge order), the keys (canonical: the fill
// lays a profile's canonical view) whose laid value is that file's part of
// the elected profile and that the effective config carries. nil when none.
func (w tenantWalk) profileSources(profiles *PlatformProfiles, chain map[string]any) []ProfileOverlaySource {
	byFile := w.sourcesOf(KeyLayerProfile, chain, func(k string) string { return k })
	if byFile == nil || profiles == nil {
		return nil
	}
	var out []ProfileOverlaySource
	for _, f := range profiles.files {
		if keys := byFile[f]; len(keys) > 0 {
			out = append(out, ProfileOverlaySource{Profile: w.profile, File: f, Keys: keys})
		}
	}
	return out
}

// sourcesOf is, per file of layer, the sorted names (name of each key) of
// the keys the record credits to it that the effective config carries,
// each name once. nil when there is none.
func (w tenantWalk) sourcesOf(layer string, chain map[string]any, name func(string) string) map[string][]string {
	var byFile map[string][]string
	for k, f := range w.side.from {
		if f.layer != layer || !carried(k, w.side.own[k], chain) {
			continue
		}
		if byFile == nil {
			byFile = make(map[string][]string)
		}
		n := name(k)
		if slices.Contains(byFile[f.file], n) {
			continue
		}
		byFile[f.file] = append(byFile[f.file], n)
	}
	for _, keys := range byFile {
		sort.Strings(keys)
	}
	return byFile
}

// sideSource is the KeySource of k when the tenant side s supplies its
// value (a key it lays non-null; tenantFile names the tenant file's), ok
// false otherwise — the layer the walk recorded for it.
func sideSource(s *tenantSide[any], k, tenantFile string) (KeySource, bool) {
	v, laid := s.own[k]
	if !laid || v == nil {
		return KeySource{}, false
	}
	if f, ok := s.from[k]; ok {
		return KeySource{Layer: f.layer, File: f.file}, true
	}
	return KeySource{Layer: KeyLayerTenant, File: tenantFile}, true
}
