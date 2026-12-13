package main

// The package-main name of the cold load's parsed defaults chain, and the
// app-only `logMergeSkip`. The inheritance merge itself lives in pkg/config
// (ComputeMergedHash for merged_hash; ResolveEffective / ScopeEffective for
// the reported view); golden fixtures in config_golden_parity_test.go pin the
// 16-char merged_hash output across Go and Python implementations.

import (
	"log"

	"github.com/vencil/threshold-exporter/pkg/config"
)

// chainDefaults: the parse-once defaults chain of a cold load — see
// config.ChainDefaults (built by config.ParseChainDefaults); coldMergedHash
// hashes over it with config.ComputeMergedHash. Named for the
// merge CHAIN on purpose: it is not the `hierarchy.parsedDefaults` cache (a
// map of plain defaults dicts), even though a cold load fills that cache from
// these very parses.
type chainDefaults = config.ChainDefaults

// logMergeSkip — APP-ONLY. Standardizes the skip-with-context log line
// used when one tenant's merge fails while others succeed. Stays in
// `package main` because the logging convention is exporter-specific
// (the log.Printf format is read by ops dashboards).
//
// logger may be nil → falls back to log.Default() (production safety).
// Callers in ConfigManager methods pass m.getLogger() for #4b
// per-test isolation.
func logMergeSkip(logger *log.Logger, tenantID, reason string, err error) {
	if logger == nil {
		logger = log.Default()
	}
	logger.Printf("WARN: skipping merged_hash for tenant=%s (%s): %v", tenantID, reason, err)
}
