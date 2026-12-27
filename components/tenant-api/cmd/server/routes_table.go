package main

// The API route table (ADR-305 §7): every /api/v1 route is one apiRoute row
// naming its method, path, path parameters, gate and endpoint.
// registerAPIRoutes turns the rows into chi routes and refuses — panics at
// startup — a row whose gate is left out or whose path parameters and
// declarations disagree, so neither can be forgotten by omission.

import (
	"fmt"
	"net/http"
	"regexp"
	"sort"

	"github.com/go-chi/chi/v5"
	"github.com/vencil/tenant-api/internal/handler"
	"github.com/vencil/tenant-api/internal/handler/federation"
	"github.com/vencil/tenant-api/internal/rbac"
)

// gate is the route-level RBAC check a route runs. Its zero value is no gate:
// a row that leaves Gate out is refused at startup, so "no check" is never a
// default. A route open to every signed-in caller says gateAuthenticated.
//
// The two gates for routes whose URL names no tenant (#2520):
//
//   - gateAnyTenantRead / gateAnyTenantWrite (MiddlewareAnyTenant): the
//     caller holds the permission on at least one tenant
//     (rbac.GrantsSomeTenant). For routes whose HANDLER decides visibility
//     per tenant — every one of them is listed with its filter in
//     readRouteManifest / writeRouteManifest (routes_test.go). A caller
//     granted only ["db-a"] or ["db-*"] passes and sees its own tenants.
//   - gatePlatformRead / gatePlatformWrite (Middleware(perm, nil)): the
//     permission on the platform wildcard "*", i.e. a rule listing "*". For
//     routes whose handler bar is a NON-org-scoped "*" rule
//     (rbac.PlatformNonOrgScoped): saved views — read for GET, write for
//     PUT/DELETE — and, at admin level (PlatformAdminNonOrgScoped),
//     federation policy PUT, account backfill and the /audit surface — there
//     the any-tenant gate would admit no caller the handler does not then
//     refuse, so they keep the narrower gate. The route gate is only a coarse
//     first layer: an org-scoped "*" rule passes it and is refused by the
//     handler bar.
//
// Every gate that checks a permission denies everything when _rbac.yaml has
// no rules (ADR-305 §7); gateAuthenticated checks none, so /me still answers
// a signed-in caller (with no grants).
type gate int

const (
	_ gate = iota // not a gate: a row without Gate is refused

	// gateAuthenticated admits any signed-in caller (MiddlewareAuthenticated):
	// no rule has to match, even with an _rbac.yaml that has none.
	gateAuthenticated
	// gateAnyTenantRead / gateAnyTenantWrite: the permission on some tenant.
	gateAnyTenantRead
	gateAnyTenantWrite
	// gatePlatformRead / gatePlatformWrite: the permission on "*".
	gatePlatformRead
	gatePlatformWrite
	// gateTenantRead / gateTenantWrite: the permission on the tenant the
	// path's {id} names (Middleware(perm, handler.PathID)). Only the read gate
	// checks the tenant's org (AllowedInOrgRead); the write gate is org-blind,
	// and a write handler must bar on the org itself (handler.requireOrgWriteAt).
	gateTenantRead
	gateTenantWrite
	// gateAudit is gatePlatformRead, then the /audit bar (handler.AuditBar):
	// a caller below PlatformAdminNonOrgScoped gets one constant 403. It must
	// run before anything the request carries is looked at (GateFirst).
	gateAudit

	gateCount // one past the last gate
)

// middlewares is what the gate mounts, in order.
func (g gate) middlewares(m *rbac.Manager) []func(http.Handler) http.Handler {
	switch g {
	case gateAuthenticated:
		return []func(http.Handler) http.Handler{m.MiddlewareAuthenticated()}
	case gateAnyTenantRead:
		return []func(http.Handler) http.Handler{m.MiddlewareAnyTenant(rbac.PermRead)}
	case gateAnyTenantWrite:
		return []func(http.Handler) http.Handler{m.MiddlewareAnyTenant(rbac.PermWrite)}
	case gatePlatformRead:
		return []func(http.Handler) http.Handler{m.Middleware(rbac.PermRead, nil)}
	case gatePlatformWrite:
		return []func(http.Handler) http.Handler{m.Middleware(rbac.PermWrite, nil)}
	case gateTenantRead:
		return []func(http.Handler) http.Handler{m.Middleware(rbac.PermRead, handler.PathID)}
	case gateTenantWrite:
		return []func(http.Handler) http.Handler{m.Middleware(rbac.PermWrite, handler.PathID)}
	case gateAudit:
		return []func(http.Handler) http.Handler{m.Middleware(rbac.PermRead, nil), handler.AuditBar(m)}
	}
	panic(fmt.Sprintf("gate %d mounts nothing", g))
}

// readsPath: the gate reads the path's {id}, so it must run after the
// declaration that checks it (handler.PathParam panics otherwise).
func (g gate) readsPath() bool { return g == gateTenantRead || g == gateTenantWrite }

// apiRoute is one row of the API route table.
type apiRoute struct {
	Method string
	// Mount is the sub-router the route is registered in, "" for /api/v1
	// itself. A route at Path "/" of a mount answers the mount's path with
	// and without the trailing slash.
	Mount string
	Path  string
	// Params declares every path parameter of Mount+Path, in the order they
	// are checked: handler.AcceptPathParam / AcceptPathID, nothing else.
	Params []func(http.Handler) http.Handler
	Gate   gate
	// GateFirst runs the gate before the path parameters are declared, for a
	// gate that must answer the same whatever the path says (gateAudit: no
	// tenant-enumeration oracle). Otherwise the parameters are checked first,
	// and the gate sees only values they accepted.
	GateFirst bool
	// Bar is what the handler asks for beyond the gate, for REFERENCE.md
	// (reference_doc_test.go); "" when the gate is the whole check.
	Bar string
	// Endpoint is the handler with the query it takes (handler.WithQuery).
	Endpoint *handler.QueryRoute
	// Only, when set, registers the route only when it reports true.
	Only func(*handler.Deps) bool
}

// patternParam is one {name} or {name:regexp} of a chi route pattern.
var patternParam = regexp.MustCompile(`\{([^}:]+)(?::[^}]*)?\}`)

// withPRTracker: PR/MR tracking is configured (PR write mode).
func withPRTracker(d *handler.Deps) bool { return d.PRTracker != nil }

// withFederationTokens: a federation token signing key is configured.
func withFederationTokens(d *handler.Deps) bool { return d.Federation != nil }

// apiRoutes is every /api/v1 route.
func apiRoutes(deps *handler.Deps) []apiRoute {
	q := handler.WithQuery
	no := handler.NoQuery
	tenantID := func(k handler.IDKind) []func(http.Handler) http.Handler {
		return []func(http.Handler) http.Handler{handler.AcceptPathID(k)}
	}
	const tenant, group, view = "/tenants/{id}", "/groups/{id}", "/views/{id}"
	return []apiRoute{
		// Identity endpoint: the caller's own rules (RulesMatching) and
		// nothing else — authentication only, like OIDC userinfo. A caller
		// with no grant gets 200 with empty grants, so it can tell "not
		// configured for me" from an error.
		{Method: http.MethodGet, Path: "/me", Gate: gateAuthenticated, Endpoint: q(no, handler.Me(deps))},

		// Tenant list, RBAC-filtered: only the tenants the caller can read.
		{Method: http.MethodGet, Path: "/tenants", Gate: gateAnyTenantRead, Endpoint: q(no, handler.ListTenants(deps))},
		// Server-side search / filter / pagination; snapshot cache shared
		// with /tenants via Deps.SearchCache.
		{Method: http.MethodGet, Path: "/tenants/search", Gate: gateAnyTenantRead, Endpoint: q(handler.SearchQuery, handler.SearchTenants(deps))},
		// ADR-305 §5: the portal's simulate-preview widget is answered here.
		// POST only, so the other methods still address a tenant named
		// "simulate".
		{Method: http.MethodPost, Path: "/tenants/simulate", Gate: gateAuthenticated, Endpoint: q(no, handler.IgnoredBody(http.HandlerFunc(handler.SimulateNotProvided)))},

		// Per-tenant routes. /diff and /validate check a write id and gate on
		// read; the federation PUTs check a write id behind a read gate (their
		// tenant-admin check is in the handler); /recipe-preview is a POST
		// that reads.
		{Method: http.MethodGet, Mount: tenant, Path: "/", Params: tenantID(handler.TenantRead), Gate: gateTenantRead, Endpoint: q(no, handler.GetTenant(deps))},
		{Method: http.MethodPost, Mount: tenant, Path: "/diff", Params: tenantID(handler.TenantWrite), Gate: gateTenantRead, Endpoint: q(no, handler.DiffTenant(deps))},
		{Method: http.MethodPut, Mount: tenant, Path: "/", Params: tenantID(handler.TenantWrite), Gate: gateTenantWrite, Endpoint: q(no, handler.PutTenant(deps))},
		{Method: http.MethodPost, Mount: tenant, Path: "/validate", Params: tenantID(handler.TenantWrite), Gate: gateTenantRead, Endpoint: q(no, handler.ValidateTenant(deps))},
		// ADR-200/ADR-201: merged effective config + dual hashes.
		{Method: http.MethodGet, Mount: tenant, Path: "/effective", Params: tenantID(handler.TenantRead), Gate: gateTenantRead, Endpoint: q(no, handler.GetTenantEffective(deps))},
		// ADR-105 §3: metric discovery catalog for recipe authoring; a
		// read-only Prometheus proxy.
		{Method: http.MethodGet, Mount: tenant, Path: "/metrics", Params: tenantID(handler.TenantRead), Gate: gateTenantRead, Endpoint: q(handler.DiscoverQuery, handler.DiscoverMetrics(deps))},
		// ADR-102 §3: version reconciliation — are this tenant's version
		// thresholds in effect, which are orphaned / missing. A read-only
		// Prometheus probe on its own route, so /effective's disk read gains
		// no external dependency.
		{Method: http.MethodGet, Mount: tenant, Path: "/versions", Params: tenantID(handler.TenantRead), Gate: gateTenantRead, Endpoint: q(no, handler.TenantVersions(deps))},
		// ADR-305 §5: would-fire preview of one recipe. The gate authorizes
		// the caller on {id}; only then does the handler ask this pod's
		// recipe-preview container (it reads no identity). POST: it carries
		// the recipe; it writes nothing.
		{Method: http.MethodPost, Mount: tenant, Path: "/recipe-preview", Params: tenantID(handler.TenantRead), Gate: gateTenantRead, Endpoint: q(no, handler.PreviewRecipe(deps))},
		// ADR-105 §3: comment-preserving write of a tenant's _custom_alerts;
		// commits to GitOps.
		{Method: http.MethodPut, Mount: tenant, Path: "/custom-alerts", Params: tenantID(handler.TenantWrite), Gate: gateTenantWrite, Endpoint: q(no, handler.PutTenantCustomAlerts(deps))},
		// ADR-203 §10: the tenant's notification routing, as a form reads
		// and writes it; merged and judged by the generator container.
		{Method: http.MethodGet, Mount: tenant, Path: "/routing", Params: tenantID(handler.TenantRead), Gate: gateTenantRead, Endpoint: q(no, handler.GetTenantRouting(deps))},
		{Method: http.MethodPut, Mount: tenant, Path: "/routing", Params: tenantID(handler.TenantWrite), Gate: gateTenantWrite, Endpoint: q(no, handler.PutTenantRouting(deps))},
		// Federation metric subset (ADR-404) and log visibility selection
		// (ADR-405): the gate confirms read on the tenant; PUT's
		// tenant-admin check is inside the handler.
		{Method: http.MethodGet, Mount: tenant, Path: "/federation", Params: tenantID(handler.TenantRead), Gate: gateTenantRead, Endpoint: q(no, federation.GetTenantFederation(deps))},
		{Method: http.MethodPut, Mount: tenant, Path: "/federation", Params: tenantID(handler.TenantWrite), Gate: gateTenantRead, Bar: "admin on the tenant", Endpoint: q(no, federation.PutTenantFederation(deps))},
		{Method: http.MethodGet, Mount: tenant, Path: "/federation/log-visibility", Params: tenantID(handler.TenantRead), Gate: gateTenantRead, Endpoint: q(no, federation.GetTenantLogVisibility(deps))},
		{Method: http.MethodPut, Mount: tenant, Path: "/federation/log-visibility", Params: tenantID(handler.TenantWrite), Gate: gateTenantRead, Bar: "admin on the tenant", Endpoint: q(no, federation.PutTenantLogVisibility(deps))},

		// Batch operations: read on some tenant at the gate; per-tenant
		// write permission is enforced inside the handler.
		{Method: http.MethodPost, Path: "/tenants/batch", Gate: gateAnyTenantRead, Bar: "write on every tenant named", Endpoint: q(handler.BatchQuery, handler.BatchTenants(deps))},

		// Groups, RBAC-filtered. Every group route decides per member
		// (groupVisible; DELETE needs write on every member, a PUT edit on
		// one, a member route on that member), so the write routes take the
		// any-tenant WRITE gate.
		{Method: http.MethodGet, Path: "/groups", Gate: gateAnyTenantRead, Endpoint: q(no, handler.ListGroups(deps))},
		{Method: http.MethodGet, Mount: group, Path: "/", Params: tenantID(handler.Group), Gate: gateAnyTenantRead, Endpoint: q(no, handler.GetGroup(deps))},
		{Method: http.MethodPut, Mount: group, Path: "/", Params: tenantID(handler.Group), Gate: gateAnyTenantWrite, Bar: "creating: write on every member; editing: write on one member", Endpoint: q(no, handler.PutGroup(deps))},
		{Method: http.MethodDelete, Mount: group, Path: "/", Params: tenantID(handler.Group), Gate: gateAnyTenantWrite, Bar: "write on every member", Endpoint: q(no, handler.DeleteGroup(deps))},
		{Method: http.MethodPost, Mount: group, Path: "/batch", Params: tenantID(handler.Group), Gate: gateAnyTenantRead, Bar: "write on every member", Endpoint: q(handler.BatchQuery, handler.GroupBatch(deps))},
		// Members one at a time: write on that tenant, inside the handler;
		// the group must be visible. A new member is held to the write rule;
		// removing one takes any id a read accepts, so a stored member the
		// write rule refuses (ADR-202) can be removed.
		{Method: http.MethodPut, Mount: group, Path: "/members/{tenant}", Params: []func(http.Handler) http.Handler{handler.AcceptPathID(handler.Group), handler.AcceptPathParam("tenant", handler.TenantWrite)}, Gate: gateAnyTenantWrite, Bar: "write on that member", Endpoint: q(no, handler.PutGroupMember(deps))},
		{Method: http.MethodDelete, Mount: group, Path: "/members/{tenant}", Params: []func(http.Handler) http.Handler{handler.AcceptPathID(handler.Group), handler.AcceptPathParam("tenant", handler.TenantRead)}, Gate: gateAnyTenantWrite, Bar: "write on that member", Endpoint: q(no, handler.DeleteGroupMember(deps))},

		// Saved views. ⛔ Platform "*" gate on purpose: a view has no owner,
		// no org and no per-tenant filter — the handlers return and
		// overwrite every view as stored — so the any-tenant gate would hand
		// every tenant-scoped caller the whole set. The real bar is in each
		// handler: a "*" rule with NO org-scope (rbac.PlatformNonOrgScoped) —
		// read for GET, write for PUT/DELETE. An org-scoped "*" rule passes
		// this gate and is refused there.
		{Method: http.MethodGet, Path: "/views", Gate: gatePlatformRead, Bar: "that rule has no `org-scope`", Endpoint: q(no, handler.ListViews(deps))},
		{Method: http.MethodGet, Mount: view, Path: "/", Params: tenantID(handler.View), Gate: gatePlatformRead, Bar: "that rule has no `org-scope`", Endpoint: q(no, handler.GetView(deps))},
		{Method: http.MethodPut, Mount: view, Path: "/", Params: tenantID(handler.View), Gate: gatePlatformWrite, Bar: "that rule has no `org-scope`", Endpoint: q(no, handler.PutView(deps))},
		{Method: http.MethodDelete, Mount: view, Path: "/", Params: tenantID(handler.View), Gate: gatePlatformWrite, Bar: "that rule has no `org-scope`", Endpoint: q(no, handler.DeleteView(deps))},

		// Task polling (async batch operations).
		{Method: http.MethodGet, Path: "/tasks/{id}", Params: tenantID(handler.Opaque), Gate: gateAnyTenantRead, Bar: "only the caller who submitted the task", Endpoint: q(no, handler.GetTask(deps))},

		// PR/MR tracking (ADR-301), GitHub PRs and GitLab MRs alike.
		{Method: http.MethodGet, Path: "/prs", Gate: gateAnyTenantRead, Endpoint: q(handler.PRQuery, handler.ListPRs(deps)), Only: withPRTracker},

		// Federation 2-tier policy — platform whitelist (ADR-404), registered
		// whether or not tokens are signed. GET is the metric whitelist a
		// tenant admin needs to choose its subset — platform config naming no
		// tenant — so any tenant reader may read it. PUT's bar, a
		// non-org-scoped platform admin (PlatformAdminNonOrgScoped), is in
		// the handler; its route keeps the "*" gate, which every such admin
		// passes anyway.
		{Method: http.MethodGet, Mount: "/federation/policy", Path: "/", Gate: gateAnyTenantRead, Endpoint: q(no, federation.GetFederationPolicy(deps))},
		{Method: http.MethodPut, Mount: "/federation/policy", Path: "/", Gate: gatePlatformRead, Bar: "admin on `*` by a rule with no `org-scope`", Endpoint: q(no, federation.PutFederationPolicy(deps))},

		// Reverse access-report audit (ADR-305 §7). /audit is its own
		// top-level segment, not under /tenants/{id}, so it does not take the
		// read-by-id org gate (an org-scoped reader must never unlock the
		// platform-wide access map). The bar — PlatformAdminNonOrgScoped,
		// answered with a constant 403 (no tenant-enumeration oracle) — runs
		// before {id} and the query are looked at. The dry-run POST carries a
		// candidate _rbac.yaml, computes reports and commits nothing.
		{Method: http.MethodGet, Path: "/audit/tenants/{id}/access-report", Params: tenantID(handler.TenantRead), Gate: gateAudit, GateFirst: true, Endpoint: q(handler.AccessReportQuery, handler.GetTenantAccessReport(deps))},
		{Method: http.MethodPost, Path: "/audit/tenants/{id}/access-report/dry-run", Params: tenantID(handler.TenantRead), Gate: gateAudit, GateFirst: true, Endpoint: q(handler.AccessReportQuery, handler.DryRunTenantAccessReport(deps))},

		// Federation tokens (ADR-404 §Token), only with a signing key. The
		// gate checks read on some tenant; per-tenant admin permission is in
		// each handler, because the tenant ID is in the body / query / token
		// record, not the path. /history lists ended (revoked / expired)
		// tokens, best effort, behind the live listing's gate and bar.
		{Method: http.MethodPost, Mount: "/federation/tokens", Path: "/", Gate: gateAnyTenantRead, Bar: "admin on the token's tenant", Endpoint: q(no, federation.CreateFederationToken(deps)), Only: withFederationTokens},
		{Method: http.MethodGet, Mount: "/federation/tokens", Path: "/", Gate: gateAnyTenantRead, Bar: "admin on the token's tenant", Endpoint: q(federation.ListTokensQuery, federation.ListFederationTokens(deps)), Only: withFederationTokens},
		{Method: http.MethodGet, Mount: "/federation/tokens", Path: "/history", Gate: gateAnyTenantRead, Bar: "admin on the token's tenant", Endpoint: q(federation.HistoryQuery, federation.ListFederationTokenHistory(deps)), Only: withFederationTokens},
		{Method: http.MethodDelete, Mount: "/federation/tokens", Path: "/{id}", Params: tenantID(handler.Opaque), Gate: gateAnyTenantRead, Bar: "admin on the token's tenant", Endpoint: q(no, federation.DeleteFederationToken(deps)), Only: withFederationTokens},
		// ADR-405: one-shot AccountID backfill for the existing fleet. The
		// gate checks read on "*"; the handler holds the whole-fleet bar, a
		// non-org-scoped platform admin (PlatformAdminNonOrgScoped).
		{Method: http.MethodPost, Path: "/federation/accounts/backfill", Gate: gatePlatformRead, Bar: "admin on `*` by a rule with no `org-scope`", Endpoint: q(no, federation.BackfillAccounts(deps)), Only: withFederationTokens},
	}
}

// checkAPIRoute is what registerAPIRoutes refuses: a row without a gate, a
// path parameter of Mount+Path declared not exactly once, a declaration of a
// name the path does not have, a * parameter (no declaration can name it),
// and a gate placed where it cannot work.
func checkAPIRoute(rt apiRoute) error {
	key := rt.Method + " " + rt.Mount + rt.Path
	if rt.Gate <= 0 || rt.Gate >= gateCount {
		return fmt.Errorf("%s: no gate (Gate %d); say which, gateAuthenticated if any signed-in caller may", key, rt.Gate)
	}
	if rt.Endpoint == nil {
		return fmt.Errorf("%s: no endpoint", key)
	}
	pattern := rt.Mount + rt.Path
	for i := 0; i < len(pattern); i++ {
		if pattern[i] == '*' {
			return fmt.Errorf("%s: a * parameter is no name a declaration can check", key)
		}
	}
	inPattern := map[string]bool{}
	for _, m := range patternParam.FindAllStringSubmatch(pattern, -1) {
		inPattern[m[1]] = true
	}
	declared := map[string]int{}
	for _, p := range rt.Params {
		d, ok := p(http.NotFoundHandler()).(*handler.PathParamDecl)
		if !ok {
			return fmt.Errorf("%s: Params holds a middleware that declares no path parameter", key)
		}
		declared[d.Name]++
	}
	var bad []string
	for name := range inPattern {
		if declared[name] != 1 {
			bad = append(bad, fmt.Sprintf("{%s} declared %d times", name, declared[name]))
		}
	}
	for name := range declared {
		if !inPattern[name] {
			bad = append(bad, fmt.Sprintf("declares {%s}, which the path does not have", name))
		}
	}
	sort.Strings(bad)
	if len(bad) > 0 {
		return fmt.Errorf("%s: %v", key, bad)
	}
	if rt.Gate.readsPath() && declared["id"] != 1 {
		return fmt.Errorf("%s: the gate reads {id} (handler.PathID), but the path declares no {id}", key)
	}
	if rt.GateFirst && rt.Gate.readsPath() {
		return fmt.Errorf("%s: GateFirst with a gate that reads {id} before it is checked", key)
	}
	if rt.Gate == gateAudit && !rt.GateFirst {
		return fmt.Errorf("%s: gateAudit must run first (GateFirst), or {id} and the query answer before its constant 403", key)
	}
	return nil
}

// registerAPIRoutes registers the routes deps calls for (apiRoute.Only), in
// table order; a mount's sub-router is created where its first route sits. A
// row checkAPIRoute refuses panics: the server does not start with a route
// whose gate or path parameters were left out.
func registerAPIRoutes(r chi.Router, m *rbac.Manager, routes []apiRoute, deps *handler.Deps) {
	var kept []apiRoute
	byMount := map[string][]apiRoute{}
	for _, rt := range routes {
		if err := checkAPIRoute(rt); err != nil {
			panic("route table: " + err.Error())
		}
		if rt.Only != nil && !rt.Only(deps) {
			continue
		}
		kept = append(kept, rt)
		if rt.Mount != "" {
			byMount[rt.Mount] = append(byMount[rt.Mount], rt)
		}
	}
	mounted := map[string]bool{}
	for _, rt := range kept {
		switch {
		case rt.Mount == "":
			registerAPIRoute(r, m, rt)
		case !mounted[rt.Mount]:
			mounted[rt.Mount] = true
			r.Route(rt.Mount, func(sub chi.Router) {
				for _, in := range byMount[rt.Mount] {
					registerAPIRoute(sub, m, in)
				}
			})
		}
	}
}

// registerAPIRoute registers one row: its path parameter declarations, then
// its gate — or, with GateFirst, the gate first.
func registerAPIRoute(r chi.Router, m *rbac.Manager, rt apiRoute) {
	gateMW := rt.Gate.middlewares(m)
	mws := append(append([]func(http.Handler) http.Handler{}, rt.Params...), gateMW...)
	if rt.GateFirst {
		mws = append(gateMW, rt.Params...)
	}
	r.With(mws...).Method(rt.Method, rt.Path, rt.Endpoint)
}
