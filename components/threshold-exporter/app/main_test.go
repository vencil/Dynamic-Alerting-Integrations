package main

// Config-path resolution tests + the shared newTestManager fixture.

import (
	"os"
	"path/filepath"
	"testing"
)

// newTestManager creates a ConfigManager preloaded with the given config.
func newTestManager(cfg *ThresholdConfig) *ConfigManager {
	m := &ConfigManager{}
	m.config = cfg
	m.loaded = cfg != nil
	return m
}

// pickConfigPath is resolveConfigPath's rule with its inputs as parameters,
// so these cases read no package global and no path outside t.TempDir().
func TestPickConfigPath(t *testing.T) {
	t.Parallel()
	// The default locations are the deployment contract (the chart mounts
	// conf.d there; a legacy deployment mounts config.yaml).
	if defaultConfigDir != "/etc/threshold-exporter/conf.d" || defaultConfigFile != "/etc/threshold-exporter/config.yaml" {
		t.Errorf("default locations = %q, %q; want /etc/threshold-exporter/conf.d and /etc/threshold-exporter/config.yaml",
			defaultConfigDir, defaultConfigFile)
	}
	tmp := t.TempDir()
	existingDir := filepath.Join(tmp, "conf.d")
	if err := os.Mkdir(existingDir, 0o755); err != nil {
		t.Fatal(err)
	}
	notADir := filepath.Join(tmp, "conf.d-file")
	if err := os.WriteFile(notADir, nil, 0o644); err != nil {
		t.Fatal(err)
	}
	missingDir := filepath.Join(tmp, "missing")
	const defFile = "/default/config.yaml"
	for _, tc := range []struct {
		name, dir, file, defaultDir, want string
	}{
		{"-config-dir wins over -config", "/x/dir", "/x/file.yaml", existingDir, "/x/dir"},
		{"-config when -config-dir is empty", "", "/x/file.yaml", existingDir, "/x/file.yaml"},
		{"no flag: the default directory when it exists", "", "", existingDir, existingDir},
		{"no flag: the default file when the directory is missing", "", "", missingDir, defFile},
		{"no flag: the default file when the directory is a file", "", "", notADir, defFile},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			if got := pickConfigPath(tc.dir, tc.file, tc.defaultDir, defFile); got != tc.want {
				t.Errorf("pickConfigPath(%q, %q, %q) = %q, want %q", tc.dir, tc.file, tc.defaultDir, got, tc.want)
			}
		})
	}
}
