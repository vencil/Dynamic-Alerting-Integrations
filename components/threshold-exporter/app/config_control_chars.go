package main

import (
	"log"
	"sort"

	"github.com/vencil/threshold-exporter/pkg/config"
)

// controlCharsOf lists, sorted, the keys and values of the config being
// committed that hold a control character or a line break their field does not
// take, as "<file>: <problem>" (directory mode) or "<problem>" (single file).
//
// Read like metadataStringFormOf: every file the commit was merged from. A
// `_` file below the root is no partial; its WARN is logged where it is read
// (pkg/config warnNestedControlChars).
func controlCharsOf(cfg *ThresholdConfig, flatScan *flatScanState) []string {
	var out []string
	add := func(prefix string, cc []config.ControlChar) {
		for _, c := range cc {
			out = append(out, prefix+c.Problem())
		}
	}
	if flatScan == nil {
		add("", cfg.ControlChars())
		return out
	}
	for name := range flatScan.configs {
		c := flatScan.configs[name]
		add(name+": ", c.ControlChars())
	}
	sort.Strings(out)
	return out
}

// warnControlChars WARNs once for this commit when any entry is named. The
// file is loaded and served as before: refusing it here would drop every
// tenant it declares. da-guard and tenant-api refuse it where it is written.
func warnControlChars(logger *log.Logger, entries []string) {
	if len(entries) > 0 {
		logger.Printf("WARN: %d config keys or values hold a control character or a line break, loaded as written "+
			"(da-guard and tenant-api refuse them): %s", len(entries), cappedList(entries))
	}
}
