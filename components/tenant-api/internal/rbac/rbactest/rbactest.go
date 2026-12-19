// Package rbactest builds rbac.Managers for tests together with the identity
// resolver the same deployment would mount in front of them.
//
// In production one file — the oauth2-proxy config (proxyconfig.Load) —
// declares the claim headers twice over: rbac.NewManager validates
// match.claims against them, and main.go builds the rbac.HeaderResolver that
// loads them from the request. A test that declares claims has to hand the
// same map to both; NewManager records it so Identity can return the resolver
// that goes with the manager, without the rbac package carrying the map for
// tests.
package rbactest

import (
	"sync"
	"testing"

	"github.com/vencil/tenant-api/internal/proxyconfig"
	"github.com/vencil/tenant-api/internal/rbac"
)

// declared maps each *rbac.Manager NewManager built to the claim headers it
// was built with. Entries are only added, one per manager, so parallel tests
// never see each other's values.
var declared sync.Map

// NewManager is rbac.NewManager for tests: it fails t on a load error and
// records claimHeaders for Identity. path "" gives the empty rule set.
func NewManager(t testing.TB, path string, claimHeaders map[string]string) *rbac.Manager {
	t.Helper()
	m, err := rbac.NewManager(path, claimHeaders)
	if err != nil {
		t.Fatalf("rbac.NewManager: %v", err)
	}
	declared.Store(m, claimHeaders)
	return m
}

// Identity returns the resolver for the claim headers m was built with by
// NewManager. A manager built any other way declares no claims, and gets the
// zero resolver (default email and groups headers, no claims).
func Identity(m *rbac.Manager) rbac.HeaderResolver {
	v, _ := declared.Load(m)
	claims, _ := v.(map[string]string)
	return rbac.HeaderResolver{Identity: proxyconfig.Identity{ClaimHeaders: claims}}
}
