package main

// The load WARNs about a control character or a line break and still serves
// the file: refusing it would drop every tenant the file declares.

import (
	"log"
	"path/filepath"
	"strings"
	"testing"
)

const lineBreakOwner = "    _metadata: {owner: \"ops\\nFAKE: line\"}\n    key_0: \"5\"\n"

func TestLoad_WarnsControlCharsAndServesTheFile(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	writeTestYAML(t, filepath.Join(dir, "_defaults.yaml"), "defaults:\n  key_0: 10\n")
	writeTestYAML(t, filepath.Join(dir, "a.yaml"), "tenants:\n  t-a:\n"+lineBreakOwner)
	writeTestYAML(t, filepath.Join(dir, "b.yaml"), "tenants:\n  t-b:\n    key_0: \"1\"\n")
	single := filepath.Join(t.TempDir(), "config.yaml")
	writeTestYAML(t, single, "defaults:\n  key_0: 10\ntenants:\n  t-a:\n"+lineBreakOwner)

	for path, place := range map[string]string{
		dir:    "a.yaml: tenants.t-a._metadata.owner: its value holds U+000A",
		single: ": tenants.t-a._metadata.owner: its value holds U+000A",
	} {
		var buf syncBuffer
		fresh, _ := freshMetrics(t)
		m := NewConfigManager(path, WithDebounce(0), WithMetrics(fresh))
		m.SetLogger(log.New(&buf, "", 0))
		if err := m.Load(); err != nil {
			t.Fatalf("Load: %v", err)
		}
		if got := buf.String(); !strings.Contains(got, "WARN: 1 config keys or values hold") || !strings.Contains(got, place) ||
			strings.Contains(got, "FAKE: line") {
			t.Errorf("log = %q, want it to name %q and not print the value", got, place)
		}
		if got := m.GetConfig().Tenants["t-a"]["key_0"].Default; got != "5" {
			t.Errorf("%s: t-a key_0 = %q, want it served", path, got)
		}
	}
}
