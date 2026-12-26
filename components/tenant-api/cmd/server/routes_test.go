package main

// Route-manifest tripwire (ADR-305 §7).
//
// Every route that can MUTATE state (method ∈ {PUT, POST, DELETE, PATCH})
// must carry an entry in writeRouteManifest naming its org-scope gate
// mechanism — or an explicit, reasoned exemption. The router is built by the
// SAME buildRouter production code main() uses (conditional dependencies
// stubbed so every conditional route registers), then chi.Walk enumerates
// the write-method routes and the test fails in BOTH directions:
//
//   - a write route missing from the manifest (a NEW endpoint was added
//     without deciding its org-gate story), or
//   - a manifest entry no route registers (stale entry — the exemption /
//     mechanism claim is no longer demonstrably attached to anything).
//
// The manifest is deliberately hand-maintained: adding a write endpoint MUST
// be a conscious authorization decision, not an inherited default.

import (
	"context"
	"fmt"
	"net/http"
	"sort"
	"strings"
	"testing"
	"time"

	"github.com/go-chi/chi/v5"
	"github.com/vencil/tenant-api/internal/federation/token"
	"github.com/vencil/tenant-api/internal/handler"
	"github.com/vencil/tenant-api/internal/platform"
	"github.com/vencil/tenant-api/internal/rbac"
)

// Gate-mechanism labels. Free-form strings would rot; a small closed set
// keeps the manifest reviewable.
const (
	// gateTopOfHandler — handler.requireOrgWriteAt at the top of the handler,
	// before body read / feature branching.
	gateTopOfHandler = "top-of-handler requireOrgWriteAt"
	// gateInHandler — handler.OrgAllowed called inline where the tenant ID
	// becomes known (body / query / stored record).
	gateInHandler = "in-handler OrgAllowed"
	// gateHelperFunnel — per-tenant loop funnels through an OrgAllowed-based
	// helper (tenantsLackingPermission / executeBatchOps / runBatchPR).
	gateHelperFunnel = "helper funnel over OrgAllowed"
	// gateWritePlatformAdmin — platform-wide write (names no tenant; changes
	// state for the whole fleet) behind the platform-admin bar
	// rbac.PlatformAdminNonOrgScoped at the top of the handler (#3160). The
	// per-tenant org axis has nothing to judge here, but an ORG-SCOPED "*"
	// admin rule does not pass the bar: org-scope bounds a rule to some orgs'
	// tenants, and a fleet-wide write is bounded to none. (Before #3160 these
	// sites used the org-blind Allowed(p, "*", admin), which let it through.)
	gateWritePlatformAdmin = "platform-wide write; platform-admin bar in handler (non-org-scoped)"
	// gateReadOp — the route mutates nothing (read/preview computation via
	// POST); no write to gate.
	gateReadOp = "read-op exemption"
	// gateWritePlatformNonOrg — platform-wide write to a resource that belongs
	// to no tenant and no org (saved views), behind rbac.PlatformNonOrgScoped
	// at write level at the top of the handler (#3160). There is no tenant
	// whose org list could scope it, so — as for gateWritePlatformAdmin — an
	// ORG-SCOPED "*" rule does not pass; the route's "*" write gate is only a
	// coarse first layer (org-blind, so it admits that rule).
	gateWritePlatformNonOrg = "platform-wide write; non-org-scoped \"*\" write bar in handler"
	// gateWriteOpPlatformAdmin — read-op semantics (the POST computes a
	// report and commits nothing) behind the LOCKED platform-admin bar
	// (rbac.PlatformAdminNonOrgScoped) at the top of the handler with a
	// constant 403 — the write-method mirror of gateReadPlatformAdmin.
	// Deliberately NOT gateReadOp: that label claims the route middleware
	// enforces PermRead on {id}; here the route mounts the "*" read gate as a
	// coarse first layer and the real bar lives in the handler (ADR-305 /
	// LD-6 P7).
	gateWriteOpPlatformAdmin = "read-op semantics; platform-admin bar in handler (non-org-scoped, constant 403)"
)

// writeRouteManifest: method+pattern → org-gate mechanism + why that
// mechanism (or exemption) is the right one. Patterns are chi's registered
// route patterns as reported by chi.Walk.
var writeRouteManifest = map[string]string{
	"PUT /api/v1/tenants/{id}/": gateTopOfHandler +
		" — site #10: covers direct commit AND PR mode before body read / policy detail leak",
	"PUT /api/v1/tenants/{id}/custom-alerts": gateTopOfHandler +
		" — site #11: covers direct commit AND PR mode",
	"PUT /api/v1/tenants/{id}/routing": gateTopOfHandler +
		" — as custom-alerts: covers direct commit AND PR mode",
	"PUT /api/v1/tenants/{id}/federation": gateInHandler +
		" — site #9: PermAdmin on path {id}, same bar as token issuance",
	"PUT /api/v1/tenants/{id}/federation/log-visibility": gateInHandler +
		" — PermAdmin on path {id} (OrgAllowed), the metric subset's bar",
	"POST /api/v1/tenants/batch": gateHelperFunnel +
		" — sites #3/#4: PR-mode pre-validation inline OrgAllowed + executeBatchOps (sync/async, orgs resolved at execution time)",
	"POST /api/v1/tenants/simulate": gateReadOp +
		" — answers a fixed 501 SIMULATE_NOT_PROVIDED to any signed-in caller (ADR-305 §5); reads and writes nothing",
	"POST /api/v1/tenants/{id}/diff": gateReadOp +
		" — diff preview only; route middleware enforces PermRead on {id}; commits nothing",
	"POST /api/v1/tenants/{id}/recipe-preview": gateReadOp +
		" — would-fire preview; route read middleware on {id} (org-aware) decides before the recipe-preview container is asked (ADR-305 §5)",
	"POST /api/v1/tenants/{id}/validate": gateReadOp +
		" — validation preview only; route middleware enforces PermRead on {id}; commits nothing",
	"PUT /api/v1/groups/{id}/": gateHelperFunnel +
		" — sites #1/#2: tenantsLackingPermission(PermWrite) over every member a create names, over the stored members for an edit (write on at least one, #4839); route gate is the any-tenant WRITE gate (#2520), groupVisible answers a hidden id with 409",
	"PUT /api/v1/groups/{id}/members/{tenant}": gateHelperFunnel +
		" — tenantsLackingPermission(PermWrite) on the path {tenant} (#4839); route gate is the any-tenant WRITE gate (#2520), a hidden group is 404",
	"DELETE /api/v1/groups/{id}/members/{tenant}": gateHelperFunnel +
		" — tenantsLackingPermission(PermWrite) on the path {tenant} (#4839); route gate is the any-tenant WRITE gate (#2520), a hidden group is 404",
	"DELETE /api/v1/groups/{id}/": gateHelperFunnel +
		" — sites #1/#2: tenantsLackingPermission(PermWrite) over the stored member list; route gate is the any-tenant WRITE gate (#2520), a hidden group is 404",
	"POST /api/v1/groups/{id}/batch": gateHelperFunnel +
		" — site #5: one op per member through the /tenants/batch pipeline (runBatchPR inline OrgAllowed in PR mode; executeBatchOps at execution time otherwise)",
	"PUT /api/v1/views/{id}/": gateWritePlatformNonOrg +
		" — saved views hold filter definitions, not tenant config, and have no owner; an org-scoped \"*\" writer is refused (#3160)",
	"DELETE /api/v1/views/{id}/": gateWritePlatformNonOrg +
		" — same bar as PUT (#3160)",
	"POST /api/v1/federation/tokens/": gateInHandler +
		" — site #6: PermAdmin on body tenant_id before token issuance (data egress)",
	"DELETE /api/v1/federation/tokens/{id}": gateInHandler +
		" — site #8: PermAdmin on the token record's tenant before revocation",
	"PUT /api/v1/federation/policy/": gateWritePlatformAdmin +
		" — platform whitelist is platform-wide config; an org-scoped \"*\" admin is refused (#3160)",
	"POST /api/v1/federation/accounts/backfill": gateWritePlatformAdmin +
		" — fleet-wide AccountID backfill; same platform-admin bar as the whitelist (#3160)",
	"POST /api/v1/audit/tenants/{id}/access-report/dry-run": gateWriteOpPlatformAdmin +
		" — what-if dry-run over a candidate _rbac.yaml; 403 byte-identical to the GET access-report bar (P7)",
}

// Read-plane gate-mechanism labels (ADR-305 §7). Reads gate in the
// rbac middleware chokepoint, so — unlike the distributed write gates —
// the manifest records which middleware path a GET route takes.
const (
	// gateReadByIDOrg — per-tenant read (PermRead middleware + PathID):
	// the middleware resolves the tenant's orgs and routes through
	// AllowedInOrgRead, closing the read-by-id IDOR. The same org axis binds
	// list and write (ADR-305 §7: always enforced).
	gateReadByIDOrg = "read-by-id org gate (middleware AllowedInOrgRead)"
	// gateReadAnyTenant — collection read behind MiddlewareAnyTenant (#2520):
	// the route admits any caller who may read SOME tenant
	// (rbac.GrantsSomeTenant), so the handler named in the entry is the ONLY
	// thing between a ["db-a"] caller and other tenants' data. Every entry
	// carrying this label must name that handler-level filter. The gate is
	// org-blind (invariant I6: it judges no tenant); the per-tenant org axis
	// lives in those filters (ScopeAllowed / OrgAllowedRead). Before #2520
	// these routes read on "*" (the old gateReadListOrgBlind label).
	gateReadAnyTenant = "any-tenant read gate (MiddlewareAnyTenant) — handler filters per tenant"
	// gateReadPlatformNonOrg — route middleware checks read on "*"
	// (Middleware(PermRead, nil)); the handler's bar is readsViews:
	// rbac.PlatformNonOrgScoped at read level — an ORG-SCOPED "*" rule
	// fails it (#3160). For data with no per-tenant owner and no org.
	gateReadPlatformNonOrg = "platform-\"*\" read gate + non-org-scoped read bar in handler"
	// gateReadNoAuth — infra endpoint mounted with no RBAC middleware.
	gateReadNoAuth = "no-auth infra endpoint"
	// gateReadAuthenticated — identity only (MiddlewareAuthenticated): 401
	// without an identity, no grant required. Only for a response derived
	// from the caller's own principal that names nothing else (#2520).
	gateReadAuthenticated = "authenticated-only gate (MiddlewareAuthenticated) — caller's own principal, no grant required"
	// gateReadPlatformAdmin — route middleware checks read on "*" (PermRead,
	// nil); the LOCKED authorization bar (rbac.PlatformAdminNonOrgScoped) runs
	// at the top of the handler with a constant 403 (ADR-305 §7).
	// An org-scoped wildcard admin fails this bar — the same bar as the
	// platform-wide writes (gateWritePlatformAdmin; #3160).
	gateReadPlatformAdmin = "platform-admin bar in handler (non-org-scoped, constant 403)"
)

// readGateLabelTable: the route-table gate (apiRoute.Gate) each read-plane
// label stands for. gateReadNoAuth stands for no table row at all: those
// endpoints are mounted outside /api/v1 with no RBAC middleware.
var readGateLabelTable = map[string]gate{
	gateReadByIDOrg:        gateTenantRead,
	gateReadAnyTenant:      gateAnyTenantRead,
	gateReadPlatformNonOrg: gatePlatformRead,
	gateReadAuthenticated:  gateAuthenticated,
	gateReadPlatformAdmin:  gateAudit,
	gateReadNoAuth:         0,
}

// readRouteManifest: GET pattern → its read-plane org-gate story. Same
// bidirectional discipline as writeRouteManifest — a new GET route missing here
// (a read endpoint added without deciding its org-gate story) OR a stale entry
// fails TestReadRoutesMatchOrgGateManifest. Each entry starts with its gate
// label, and TestReadRouteManifestMatchesTableGates holds the label to the
// route table's Gate for that route (readGateLabelTable). The five
// gateReadByIDOrg entries are the read-by-id IDOR surface P4c closed.
var readRouteManifest = map[string]string{
	// per-tenant reads — org-gated by the middleware (P4c)
	"GET /api/v1/tenants/{id}/":                          gateReadByIDOrg + " — primary IDOR: full tenant config incl. thresholds",
	"GET /api/v1/tenants/{id}/effective":                 gateReadByIDOrg + " — merged effective config + hashes",
	"GET /api/v1/tenants/{id}/metrics":                   gateReadByIDOrg + " — metric discovery catalog (Prometheus proxy)",
	"GET /api/v1/tenants/{id}/routing":                   gateReadByIDOrg + " — the tenant's own routing + the generator's merge, credentials never shown (ADR-203 §10)",
	"GET /api/v1/tenants/{id}/versions":                  gateReadByIDOrg + " — version reconciliation (Prometheus probe, #716)",
	"GET /api/v1/tenants/{id}/federation":                gateReadByIDOrg + " — per-tenant federation metric subset",
	"GET /api/v1/tenants/{id}/federation/log-visibility": gateReadByIDOrg + " — per-tenant log visibility selection",
	// list / wildcard reads — middleware org-blind by design
	"GET /api/v1/me":                        gateReadAuthenticated + " — caller's own identity and rule patterns (RulesMatching); names no tenant beyond the caller's own grants; zero grants → 200 with empty grants",
	"GET /api/v1/tenants":                   gateReadAnyTenant + " — filterTenantsByRBAC: ScopeAllowed / ScopeAllowedUnknownMetadata per row (list plane, P4a)",
	"GET /api/v1/tenants/search":            gateReadAnyTenant + " — same filterTenantsByRBAC row filter as the list; config_derivation scoped by configDerivedMeta",
	"GET /api/v1/groups":                    gateReadAnyTenant + " — ListGroups filters members + skips inaccessible groups (hasAccessibleMember/filterAccessibleMembers, org-aware P4c)",
	"GET /api/v1/groups/{id}/":              gateReadAnyTenant + " — single group; GetGroup filters members + hides inaccessible groups in-handler (groupVisible/filterAccessibleMembers, org-aware P4c; mirrors ListGroups)",
	"GET /api/v1/views":                     gateReadPlatformNonOrg + " — saved views have no owner, no org and no per-tenant filter; an org-scoped \"*\" reader is refused (#3160)",
	"GET /api/v1/views/{id}/":               gateReadPlatformNonOrg + " — single view; same as the list",
	"GET /api/v1/tasks/{id}":                gateReadAnyTenant + " — submitter-only (taskOwnedBy, else 404) + results org-filtered in-handler (filterTaskResults)",
	"GET /api/v1/prs":                       gateReadAnyTenant + " — PR list filtered in-handler (prVisible via filterAccessiblePRs / ?tenant=)",
	"GET /api/v1/federation/policy/":        gateReadAnyTenant + " — platform metric whitelist, names no tenant; tenant admins need it to choose their subset",
	"GET /api/v1/federation/tokens/":        gateReadAnyTenant + " — token list; per-tenant admin (OrgAllowed) enforced in-handler",
	"GET /api/v1/federation/tokens/history": gateReadAnyTenant + " — ended-token history (#4828); per-tenant admin (OrgAllowed) enforced in-handler, same bar as the list",
	// audit surface — platform-admin bar inside the handler (P6)
	"GET /api/v1/audit/tenants/{id}/access-report": gateReadPlatformAdmin + " — reverse access report; constant 403 for every non-admin caller (no enumeration oracle)",
	// no-auth infra
	"GET /health":  gateReadNoAuth,
	"GET /ready":   gateReadNoAuth,
	"GET /metrics": gateReadNoAuth,
}

// routeStubTracker is the minimal platform.Tracker stub that makes the
// conditional /prs registration fire. Handlers never execute under chi.Walk.
type routeStubTracker struct{}

func (routeStubTracker) WatchLoop(<-chan struct{})     {}
func (routeStubTracker) PendingPRs() []platform.PRInfo { return nil }
func (routeStubTracker) PendingPRForTenant(string) (platform.PRInfo, bool) {
	return platform.PRInfo{}, false
}
func (routeStubTracker) HasPendingPR(string) bool           { return false }
func (routeStubTracker) ClaimTenants(ids []string) []string { return ids }
func (routeStubTracker) ReleaseClaims([]string)             {}
func (routeStubTracker) RegisterPR(platform.PRInfo)         {}
func (routeStubTracker) LastSyncTime() time.Time            { return time.Time{} }
func (routeStubTracker) RefreshNow(context.Context)         {}

// buildRouterAllRoutes builds the production router with the CONDITIONAL
// dependencies stubbed non-nil so every route registers. Zero-value stubs are
// fine: chi.Walk never invokes a handler, it only enumerates the routing tree.
func buildRouterAllRoutes(t *testing.T) *chi.Mux {
	t.Helper()
	rbacMgr, err := rbac.NewManager("", nil)
	if err != nil {
		t.Fatalf("rbac.NewManager: %v", err)
	}
	deps := &handler.Deps{
		RBAC:       rbacMgr,
		Federation: &token.Manager{}, // registers /federation/tokens/* + accounts/backfill
		PRTracker:  routeStubTracker{},
	}
	return buildRouter(routerDeps{
		Deps:      deps,
		RBAC:      rbacMgr,
		RateLimit: func(next http.Handler) http.Handler { return next },
	})
}

func TestWriteRoutesMatchOrgGateManifest(t *testing.T) {
	t.Parallel()

	r := buildRouterAllRoutes(t)

	writeMethods := map[string]bool{"PUT": true, "POST": true, "DELETE": true, "PATCH": true}
	seen := make(map[string]bool, len(writeRouteManifest))
	var unregistered []string

	walkErr := chi.Walk(r, func(method, route string, _ http.Handler, _ ...func(http.Handler) http.Handler) error {
		if !writeMethods[method] {
			return nil
		}
		key := method + " " + route
		if _, ok := writeRouteManifest[key]; !ok {
			unregistered = append(unregistered, key)
			return nil
		}
		seen[key] = true
		return nil
	})
	if walkErr != nil {
		t.Fatalf("chi.Walk: %v", walkErr)
	}

	sort.Strings(unregistered)
	if len(unregistered) > 0 {
		t.Errorf("write-method route(s) not in writeRouteManifest — every mutating endpoint "+
			"must declare its org-scope gate mechanism (or a reasoned exemption) in "+
			"cmd/server/routes_test.go before it ships (ADR-305 §7):\n  %s",
			strings.Join(unregistered, "\n  "))
	}

	var stale []string
	for key := range writeRouteManifest {
		if !seen[key] {
			stale = append(stale, key)
		}
	}
	sort.Strings(stale)
	if len(stale) > 0 {
		t.Errorf("stale writeRouteManifest entr%s (no such registered route — remove the entry "+
			"or fix its method/pattern):\n  %s",
			map[bool]string{true: "y", false: "ies"}[len(stale) == 1],
			strings.Join(stale, "\n  "))
	}

}

// TestReadRoutesMatchOrgGateManifest is the read-plane sibling of the write
// manifest (ADR-305 §7): every GET route must declare, in
// readRouteManifest, whether it is org-gated by the read-by-id middleware path
// (gateReadByIDOrg), behind the any-tenant gate with a named handler filter
// (gateReadAnyTenant), on the identity-only gate (gateReadAuthenticated), or
// on a platform gate (gateReadPlatformNonOrg / gateReadPlatformAdmin /
// gateReadNoAuth).
// A new GET route missing from the manifest — a read endpoint added without a
// conscious org-gate decision, exactly the read-by-id IDOR shape P4c closed — or
// a stale entry, fails the test in both directions.
func TestReadRoutesMatchOrgGateManifest(t *testing.T) {
	t.Parallel()

	r := buildRouterAllRoutes(t)

	seen := make(map[string]bool, len(readRouteManifest))
	var unregistered []string
	walkErr := chi.Walk(r, func(method, route string, _ http.Handler, _ ...func(http.Handler) http.Handler) error {
		if method != "GET" {
			return nil
		}
		key := method + " " + route
		if _, ok := readRouteManifest[key]; !ok {
			unregistered = append(unregistered, key)
			return nil
		}
		seen[key] = true
		return nil
	})
	if walkErr != nil {
		t.Fatalf("chi.Walk: %v", walkErr)
	}

	sort.Strings(unregistered)
	if len(unregistered) > 0 {
		t.Errorf("GET route(s) not in readRouteManifest — every read endpoint must declare its "+
			"org-gate story (read-by-id org gate vs org-blind list/wildcard) in cmd/server/routes_test.go "+
			"before it ships (ADR-305 §7):\n  %s", strings.Join(unregistered, "\n  "))
	}

	var stale []string
	for key := range readRouteManifest {
		if !seen[key] {
			stale = append(stale, key)
		}
	}
	sort.Strings(stale)
	if len(stale) > 0 {
		t.Errorf("stale readRouteManifest entr%s (no such registered GET route — remove the entry "+
			"or fix its pattern):\n  %s",
			map[bool]string{true: "y", false: "ies"}[len(stale) == 1],
			strings.Join(stale, "\n  "))
	}
}

// TestReadRouteManifestMatchesTableGates: the gate label each
// readRouteManifest entry starts with is the gate the route table mounts on
// that route (apiRoute.Gate, which registerAPIRoute turns into the
// middleware). TestReadRoutesMatchOrgGateManifest compares only the set of
// GET paths, so without this a read-by-id route moved off gateTenantRead
// (dropping the org check) would keep the same path and pass.
func TestReadRouteManifestMatchesTableGates(t *testing.T) {
	t.Parallel()

	rbacMgr, err := rbac.NewManager("", nil)
	if err != nil {
		t.Fatalf("rbac.NewManager: %v", err)
	}
	deps := &handler.Deps{RBAC: rbacMgr, Federation: &token.Manager{}, PRTracker: routeStubTracker{}}
	tableGate := map[string]gate{}
	for _, rt := range apiRoutes(deps) {
		if rt.Method == http.MethodGet {
			tableGate[rt.Method+" "+apiV1Prefix+rt.Mount+rt.Path] = rt.Gate
		}
	}

	var bad []string
	for key, story := range readRouteManifest {
		var labels []string
		for label := range readGateLabelTable {
			if strings.HasPrefix(story, label) {
				labels = append(labels, label)
			}
		}
		if len(labels) != 1 {
			bad = append(bad, fmt.Sprintf("%s: the entry starts with %d gate labels, want exactly one of readGateLabelTable", key, len(labels)))
			continue
		}
		want := readGateLabelTable[labels[0]]
		got, inTable := tableGate[key]
		switch {
		case want == 0 && inTable:
			bad = append(bad, fmt.Sprintf("%s: declared %q, but the route table mounts gate %d on it", key, labels[0], got))
		case want != 0 && !inTable:
			bad = append(bad, fmt.Sprintf("%s: declared %q, but the route table has no such GET row", key, labels[0]))
		case want != 0 && got != want:
			bad = append(bad, fmt.Sprintf("%s: declared %q (gate %d), but the route table mounts gate %d", key, labels[0], want, got))
		}
	}
	for key := range tableGate {
		if _, ok := readRouteManifest[key]; !ok {
			bad = append(bad, fmt.Sprintf("%s: a GET row of the route table with no readRouteManifest entry", key))
		}
	}
	sort.Strings(bad)
	if len(bad) > 0 {
		t.Errorf("readRouteManifest and the route table disagree on a read route's gate:\n  %s", strings.Join(bad, "\n  "))
	}
}
