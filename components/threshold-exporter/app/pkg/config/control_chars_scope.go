//config:layer view

package config

import (
	"path/filepath"

	"gopkg.in/yaml.v3"
)

// scopeControlChars is ScopedTenants.ControlChars: controlCharsOf over the
// files that bear on the scope (bearsOnScope), that the exporter's load did
// not drop (a dropped file is named once, by ParseFailed) and that some
// reader reads — every tenant file, every `_` file at the root but a
// defaults spelling the chain does not select, each directory's selected
// defaults carrier, and `_routing_profiles` at any level. In a root `_` file
// the entries of tenants outside a narrower scope are left out. In scan
// order, each file's in document order.
func scopeControlChars(scan *TreeScan, scopeRel string, inScope map[string]struct{}, parseFailed []string) []ControlChar {
	dropped := make(map[string]bool, len(parseFailed))
	for _, k := range parseFailed {
		dropped[k] = true
	}
	carriers := map[string]bool{}
	for _, abs := range scan.DefaultsCarriers().ByDir {
		if rel, err := filepath.Rel(scan.AbsRoot, abs); err == nil {
			carriers[filepath.ToSlash(rel)] = true
		}
	}
	rootCarrier := selectedRootCarrierKey(scan)
	var out []ControlChar
	for _, key := range scan.Keys {
		f, ok := scan.Files[key]
		if !ok || f.Data == nil || dropped[key] || !bearsOnScope(key, scopeRel) {
			continue
		}
		var keep func(string) bool
		if isPlatformKey(key) {
			if !carriers[key] && !isRootPlatformKey(key, rootCarrier) && !isRoutingProfilesKey(key) {
				continue
			}
			if scopeRel != "." {
				keep = func(id string) bool { _, ok := inScope[id]; return ok }
			}
		}
		var doc yaml.Node
		if yaml.Unmarshal(f.Data, &doc) != nil {
			continue
		}
		for _, c := range controlCharsOf(&doc, keep) {
			c.File = key
			out = append(out, c)
		}
	}
	return out
}
