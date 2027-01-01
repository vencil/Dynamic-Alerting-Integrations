package config

// aliases_registry_test.go — pins deprecatedKeyAliases to the threshold
// registry's deprecated_aliases section.
//
// SSOT wiring: rule-packs/threshold-registry.yaml (hand-authored) is the
// alias SSOT; this package's
// deprecatedKeyAliases table is a runtime mirror. This test asserts the two
// are EQUAL — both directions — so a rename landing in the registry without
// the Go mirror (or an alias window closed in the registry but left open
// here) fails CI instead of silently drifting. There is no Python mirror:
// Python asks `da-guard key-spellings`.

import (
	"os"
	"path/filepath"
	"reflect"
	"testing"

	"gopkg.in/yaml.v3"
)

// registryDoc carries only the sections this pin needs.
type registryDoc struct {
	DeprecatedAliases map[string]string `yaml:"deprecated_aliases"`
	Keys              map[string]any    `yaml:"keys"`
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

// TestDeprecatedKeyAliasesPinnedToRegistry asserts the Go alias table equals
// the registry's deprecated_aliases section exactly (both directions).
func TestDeprecatedKeyAliasesPinnedToRegistry(t *testing.T) {
	doc := loadRegistryDoc(t)
	want := doc.DeprecatedAliases
	if want == nil {
		want = map[string]string{}
	}
	got := deprecatedKeyAliases
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("deprecatedKeyAliases (Go mirror) != registry deprecated_aliases (SSOT)\n"+
			"  Go mirror: %v\n  registry : %v\n"+
			"fix: edit deprecated_aliases in rule-packs/threshold-registry.yaml, then update aliases.go to match",
			got, want)
	}
}
