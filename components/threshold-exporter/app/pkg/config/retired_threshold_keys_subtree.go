//config:layer merge

package config

import "path/filepath"

// SubtreeRetiredThresholdKeyUses is AppendRetiredThresholdKeyUses for the
// `_defaults.yaml` files below root, File relative to root: parsed is
// the defaults-chain cache (absolute path → `defaults:` block). The root's own
// is left out: it is one of the files the flat build decodes. A null is no
// write, as in the root file.
func SubtreeRetiredThresholdKeyUses(root string, parsed map[string]map[string]any) []RetiredThresholdKeyUse {
	rootDir := AbsScanRoot(root)
	var out []RetiredThresholdKeyUse
	for path, level := range parsed {
		if filepath.Dir(filepath.Clean(path)) == rootDir {
			continue
		}
		for key, v := range level {
			if r := RetiredThresholdKeyOf(key); r != "" && v != nil {
				out = append(out, RetiredThresholdKeyUse{Retired: r,
					File: subtreeRelPath(rootDir, path), Section: "defaults", Key: key})
			}
		}
	}
	return out
}
