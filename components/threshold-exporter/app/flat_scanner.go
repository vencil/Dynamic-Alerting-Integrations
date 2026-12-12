package main

// Single-file loader. The flat plane's parse helpers, the multi-file merge
// and the build of the collector's ThresholdConfig live in
// pkg/config/flat_build.go (#1988; the directory walk in
// pkg/config/tree_scan.go, #1941); the reload paths (config.go) call them as
// config.X.
//
//   loadFile(path)           — single YAML file → ThresholdConfig + hash.
//                              Directory mode has no separate eager loader:
//                              Load delegates to fullDirLoad (config.go) so
//                              the initial load and the watch loop share one
//                              composite-hash construction + per-file cache.

import (
	"crypto/sha256"
	"fmt"

	"github.com/vencil/threshold-exporter/pkg/config"
)

// loadFile reads a single YAML config file and returns the parsed config + content hash.
func loadFile(path string) (ThresholdConfig, string, error) {
	var cfg ThresholdConfig

	data, err := config.ReadConfFile(path)
	if err != nil {
		return cfg, "", fmt.Errorf("read config %s: %w", path, err)
	}

	hash := fmt.Sprintf("%x", sha256.Sum256(data))

	cfg, err = config.ParseTenantFile(data)
	if err != nil {
		return cfg, "", fmt.Errorf("parse config %s: %w", path, err)
	}

	return cfg, hash, nil
}
