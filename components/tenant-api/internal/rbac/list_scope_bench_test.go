package rbac

import (
	"fmt"
	"testing"
)

// benchListFixture is the tenant-list shape at the supported scale: 2,500
// tenants, 20 rules, a caller in 5 groups.
func benchListFixture() (*Manager, *VerifiedPrincipal, []string) {
	cfg := &RBACConfig{}
	for i := range 20 {
		cfg.Groups = append(cfg.Groups, GroupRule{
			Name:         fmt.Sprintf("g%d", i),
			Tenants:      []string{fmt.Sprintf("t-%d-*", i)},
			Permissions:  []Permission{PermRead},
			Environments: []string{"production"},
		})
	}
	m := NewCandidate(cfg)
	p := &VerifiedPrincipal{Groups: []string{"g1", "g3", "g5", "g7", "g9"}}
	ids := make([]string, 2500)
	for i := range ids {
		ids[i] = fmt.Sprintf("t-%d-%d", i%20, i)
	}
	return m, p, ids
}

// BenchmarkListScope_For decides every tenant through one Evaluator, which
// matches the caller's rules once per list — the shape the handler's list
// loops use.
func BenchmarkListScope_For(b *testing.B) {
	m, p, ids := benchListFixture()
	b.ReportAllocs()
	for b.Loop() {
		e := m.For(p)
		for _, id := range ids {
			e.ScopeAllowed(id, "production", "", nil)
		}
	}
}
