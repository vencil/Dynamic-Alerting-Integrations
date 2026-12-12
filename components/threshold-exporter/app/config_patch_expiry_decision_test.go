package main

import (
	"fmt"
	"log"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/jonboulle/clockwork"
)

// A flat tree with no time-boxed value is decided with nothing time-boxed by
// both reload branches: the full merge (config.MergeFlatAt) and the
// tenant-only patch (config.PatchTenants). The scrape's expiry reading
// (ResolveThresholdExpiriesAtLogf) is the same after either — here the WARN
// for an `expires:` that does not parse, on a key the root gives no default,
// which only a decided config names.
func TestPatchTenants_ExpiryDecisionMatchesTheFullMerge(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	write := func(n, body string) {
		if err := os.WriteFile(filepath.Join(dir, n), []byte(body), 0o600); err != nil {
			t.Fatal(err)
		}
	}
	line := "    probe_metric_without_default:\n      default: \"5\"\n      expires: \"nope\"\n"
	write("_profiles.yaml", "profiles:\n  p:\n    redis_connected_clients: \"70\"\n")
	write("t.yaml", "tenants:\n  tx:\n"+line)
	write("u.yaml", "tenants:\n  ty:\n    redis_connected_clients: \"9\"\n")
	m := NewConfigManager(dir, WithDebounce(0))
	t.Cleanup(m.Close)
	fresh, _ := freshMetrics(t)
	m.SetMetrics(fresh)
	fc := clockwork.NewFakeClockAt(time.Date(2026, 7, 1, 0, 0, 0, 0, time.UTC))
	m.SetClock(fc)
	var logBuf syncBuffer
	m.SetLogger(log.New(&logBuf, "", 0))
	if err := m.Load(); err != nil {
		t.Fatalf("Load: %v", err)
	}
	warns := func() []string {
		var out []string
		m.GetConfig().ResolveThresholdExpiriesAtLogf(fc.Now(), func(format string, args ...any) {
			out = append(out, fmt.Sprintf(format, args...))
		})
		return out
	}
	full := warns()
	if len(full) != 1 {
		t.Fatalf("after the full load: WARNs %q, want the one for the unparsed expires", full)
	}
	_, fullDecided := m.GetConfig().ExpiryAt()

	// A tenant-only edit of another file: the patch branch.
	write("u.yaml", "tenants:\n  ty:\n    redis_connected_clients: \"10\"\n")
	m.tickOnce()
	if got := logBuf.String(); !strings.Contains(got, "Config reloaded (incremental, 1 changed, 0 added, 0 removed)") {
		t.Fatalf("the edit did not take the incremental patch; log:\n%s", got)
	}
	patched := warns()
	if fmt.Sprint(patched) != fmt.Sprint(full) {
		t.Errorf("after the patch: WARNs %q, want the full merge's %q", patched, full)
	}
	if _, patchDecided := m.GetConfig().ExpiryAt(); patchDecided != fullDecided {
		t.Errorf("ExpiryAt decided: patch %v, full merge %v", patchDecided, fullDecided)
	}
}
