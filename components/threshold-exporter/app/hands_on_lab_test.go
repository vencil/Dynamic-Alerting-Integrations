package main

// docs/getting-started/hands-on-lab.md step 7 shows the state threshold-exporter
// serves for tests/fixtures/hands-on-lab/conf.d. This test holds that output;
// tests/dx/test_hands_on_lab.py holds the other steps.

import (
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"testing"
)

func TestHandsOnLabMetrics(t *testing.T) {
	dir := filepath.Join("..", "..", "..", "tests", "fixtures", "hands-on-lab")
	// The reader's conf.d: the example files over what `da-tools init` wrote.
	confDir := t.TempDir()
	if err := os.CopyFS(confDir, os.DirFS(filepath.Join(dir, "conf.d"))); err != nil {
		t.Fatal(err)
	}
	defaults, err := os.ReadFile(filepath.Join(dir, "expected", "_defaults.yaml"))
	if err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(confDir, "_defaults.yaml"), defaults, 0o600); err != nil {
		t.Fatal(err)
	}
	// The page's `grep -E`.
	shown := regexp.MustCompile(`^user_(state_filter\{filter="maintenance"|silent_mode)`)
	var got []string
	for _, line := range servedLines(t, confDir) {
		if shown.MatchString(line) {
			got = append(got, line)
		}
	}
	want, err := os.ReadFile(filepath.Join(dir, "expected", "metrics.txt"))
	if err != nil {
		t.Fatal(err)
	}
	if g, w := strings.Join(got, "\n"), strings.TrimSpace(string(want)); g != w {
		t.Errorf("/metrics differs from expected/metrics.txt\n got:\n%s\nwant:\n%s", g, w)
	}
}
