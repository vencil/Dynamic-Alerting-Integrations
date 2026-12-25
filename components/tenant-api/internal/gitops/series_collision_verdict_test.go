package gitops

// A series_collision finding (two keys of a tenant giving one /metrics
// series) refuses a write for that tenant: the exporter's scrape would fail
// for every tenant, and no other check of a write sees two keys together.
// Tenant ids are fixture names (docs/internal/dev-rules.md §2).

import (
	"strings"
	"testing"
)

func collisionFinding(file, tenant string) KeyFinding {
	f := kvFinding("container_cpu", file, tenant)
	f.Kind, f.Reason, f.Blocks = KindSeriesCollision, "same_series", true
	f.SameSeriesAs = []string{"container_cpu_critical"}
	return f
}

func TestKeyVerdictRefusal_SeriesCollisionRefusesTheTenantsWrite(t *testing.T) {
	t.Parallel()
	files := []ProposedFile{{Path: "team/ta.yaml", Tenants: []string{"ta"}}}
	refusal := func(f KeyFinding) *KeyVerdictError {
		return keyVerdictRefusal(files, &KeyVerdict{Status: KeyVerdictComplete, Findings: []KeyFinding{f}})
	}
	for name, tc := range map[string]struct {
		finding KeyFinding
		file    string // the file the line names; "" for none
	}{
		"in the tenant's own file": {collisionFinding("team/ta.yaml", "ta"), "team/ta.yaml"},
		// The write binds a profile holding both keys: refused, the
		// platform's file not named.
		"both keys from a profile": {collisionFinding("_profiles.yaml", "ta"), ""},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			r := refusal(tc.finding)
			if r == nil || len(r.ByTenant["ta"]) != 1 {
				t.Fatalf("refusal %v, want one line for ta", r)
			}
			line := r.ByTenant["ta"][0]
			for _, want := range []string{"key container_cpu", `"container_cpu_critical"`, "every tenant", "keep one"} {
				if !strings.Contains(line, want) {
					t.Errorf("line %q lacks %q", line, want)
				}
			}
			if tc.file != "" && !strings.Contains(line, " in "+tc.file) || strings.Contains(line, "_profiles.yaml") {
				t.Errorf("line %q: want it to name the file %q and no platform file", line, tc.file)
			}
		})
	}
	// Another tenant's collision is not this write's.
	if r := refusal(collisionFinding("team/tb.yaml", "tb")); r != nil {
		t.Errorf("another tenant's collision refused the write: %v", r)
	}
	// Control: a profile's unread key still refuses no tenant's write
	// (ADR-205 §6).
	unread := kvFinding("nosuch", "_profiles.yaml", "ta")
	unread.Blocks = true
	if r := refusal(unread); r != nil {
		t.Errorf("a profile's unread key refused the write: %v", r)
	}
}
