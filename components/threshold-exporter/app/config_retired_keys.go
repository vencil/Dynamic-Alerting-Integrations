package main

import (
	"log"
	"slices"
	"sort"
	"strconv"

	"github.com/vencil/threshold-exporter/pkg/config"
)

// retiredKeyUsesOf lists, sorted by place, the retired threshold keys the
// config being committed still writes, each place as
// "<file>: <section>.<key>" (directory mode) or "<section>.<key>" (single
// file). The static checks refuse such a key before a merge; this is the
// signal for a deployment that runs none of them.
//
// Read like scheduledReservedOf: directory mode reads every file the commit
// was merged from (flatScanState.configs, cached partials included, so an
// unchanged file is named on a reload as on the cold load) and the committed
// hierarchy's defaults-chain cache for the subtree `_defaults.yaml`; single
// file mode reads cfg. A file that did not parse is in none of them.
func retiredKeyUsesOf(cfg *ThresholdConfig, flatScan *flatScanState, root string, subtree map[string]map[string]any) []config.RetiredThresholdKeyUse {
	var uses []config.RetiredThresholdKeyUse
	if flatScan == nil {
		uses = cfg.AppendRetiredThresholdKeyUses(nil, "")
	} else {
		uses = config.SubtreeRetiredThresholdKeyUses(root, subtree)
		for name := range flatScan.configs {
			c := flatScan.configs[name]
			uses = c.AppendRetiredThresholdKeyUses(uses, name)
		}
	}
	slices.SortFunc(uses, config.RetiredThresholdKeyUse.Compare)
	return uses
}

// publishRetiredKeys sets da_config_retired_key{key} and, when any is
// written, logs one WARN for this commit naming the places and each key's
// replacement.
func publishRetiredKeys(metrics *configMetrics, logger *log.Logger, uses []config.RetiredThresholdKeyUse) {
	written := make(map[string]bool)
	var places, hints []string
	for _, u := range uses {
		// One more than cappedList prints, so it marks the rest. Quoted: a
		// file name may hold bytes that are not UTF-8, which the log must not
		// carry raw.
		if len(places) <= maxLoggedScheduledReserved {
			places = append(places, strconv.Quote(u.Place()))
		}
		if !written[u.Retired] {
			written[u.Retired] = true
			hints = append(hints, u.Retired+": "+config.RetiredThresholdHint(u.Retired))
		}
	}
	metrics.SetRetiredKeys(written)
	if len(uses) == 0 {
		return
	}
	sort.Strings(hints)
	logger.Printf("WARN: %d config entries write a retired threshold key: %s — no shipped rule reads it, "+
		"so the value alerts on nothing. %s", len(uses), cappedList(places), cappedList(hints))
}
