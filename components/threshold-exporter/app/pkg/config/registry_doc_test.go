package config

// registry_doc_test.go — the threshold registry, read for the tests that pin a
// generated table of this package to it.

import (
	"os"
	"path/filepath"
	"testing"

	"gopkg.in/yaml.v3"
)

// registryDoc carries only the sections this pin needs.
type registryDoc struct {
	Keys map[string]any `yaml:"keys"`
	// RetiredKeys: retired_threshold_keys_test.go's pin.
	RetiredKeys map[string]struct {
		ReplacedBy *string `yaml:"replaced_by"`
		Tracking   int     `yaml:"tracking"`
		Hint       string  `yaml:"hint"`
	} `yaml:"retired_keys"`
}

// findRepoRootForRegistry walks up from the test working directory until it
// finds the directory containing both rule-packs/ and Makefile (repo root in
// a normal checkout and in a git worktree) — same convention as the app
// module's rulepack_contract_test.go.
func findRepoRootForRegistry(t *testing.T) string {
	t.Helper()
	dir, err := os.Getwd()
	if err != nil {
		t.Fatalf("getwd: %v", err)
	}
	for {
		rp, mk := filepath.Join(dir, "rule-packs"), filepath.Join(dir, "Makefile")
		if fi, err := os.Stat(rp); err == nil && fi.IsDir() {
			if fi, err := os.Stat(mk); err == nil && !fi.IsDir() {
				return dir
			}
		}
		parent := filepath.Dir(dir)
		if parent == dir {
			t.Fatalf("could not locate repo root (rule-packs/ + Makefile) walking up from the test cwd")
		}
		dir = parent
	}
}

func loadRegistryDoc(t *testing.T) registryDoc {
	t.Helper()
	root := findRepoRootForRegistry(t)
	raw, err := os.ReadFile(filepath.Join(root, "rule-packs", "threshold-registry.yaml"))
	if err != nil {
		t.Fatalf("read threshold-registry.yaml: %v", err)
	}
	var doc registryDoc
	if err := yaml.Unmarshal(raw, &doc); err != nil {
		t.Fatalf("unmarshal threshold-registry.yaml: %v", err)
	}
	return doc
}
