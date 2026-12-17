package main

// Router construction (ADR-027 §7).
//
// Extracted verbatim from main() — wire.go::wirePRBackend precedent: main()
// shows the wiring shape (flag-parse → managers → middleware config →
// buildRouter → servers) while the full route table lives here, where the
// route-manifest test (routes_test.go) can build it with stubbed conditional
// dependencies and chi.Walk every write-method route against the
// hand-maintained org-gate manifest. ZERO behavior change: middleware order,
// route patterns, and the two conditional registrations (PR tracking,
// federation tokens) are byte-identical to the pre-P4b inline block.

import (
	"net/http"
	"time"

	"github.com/go-chi/chi/v5"
	"github.com/vencil/tenant-api/internal/handler"
	"github.com/vencil/tenant-api/internal/handler/federation"
	"github.com/vencil/tenant-api/internal/rbac"
)

// routerDeps bundles everything buildRouter needs beyond the handler Deps
// container — mirroring prBackendFlags so the call site in main.go stays a
// single readable literal.
type routerDeps struct {
	Deps *handler.Deps // handler dependency container (also drives the
	// conditional registrations: Deps.PRTracker / Deps.Federation)
	RBAC   *rbac.Manager    // route-level RBAC middleware factory
	Events http.HandlerFunc // SSE endpoint (handler.EventStream: hub filtered per subscriber, #3123)

	// Identity resolves the caller from the identity headers the same pod's
	// oauth2-proxy injects (ADR-027 §2). This router is served only on the
	// UDS listener; the TCP listener has buildTCPRouter.
	Identity rbac.HeaderResolver

	// dev-auth-bypass (ADR-022, Layer 1 = default off): injects an identity
	// object on this (UDS) router when the request carried none.
	DevBypass       bool
	DevBypassEmail  string
	DevBypassGroups string

	// RateLimit is the per-caller rate-limit middleware, built in main()
	// (handler.RateLimit) because its sweeper goroutine is tied to the
	// server-lifetime stopCh.
	RateLimit func(http.Handler) http.Handler

	// RequestTimeout bounds every request except the SSE stream (see
	// timeoutExceptStream). Zero means defaultRequestTimeout; tests inject a
	// short one.
	RequestTimeout time.Duration
}

// defaultRequestTimeout is the per-request deadline (handler.Timeout).
const defaultRequestTimeout = 30 * time.Second

// eventsPath is the SSE stream, the one long-lived route. Registered below as
// apiV1Prefix + eventsRoute; timeoutExceptStream exempts exactly that path.
const (
	apiV1Prefix = "/api/v1"
	eventsRoute = "/events"
	eventsPath  = apiV1Prefix + eventsRoute
)

// timeoutExceptStream is the request deadline (handler.Timeout, chi's
// middleware.Timeout with an envelope 504, #3226) for every request except
// GET eventsPath. Under the timeout a stream is cut at the deadline (its
// context is cancelled and the handler returns). The stream is bounded instead by the hub: a heartbeat and
// a per-write deadline drop a dead client, and an optional max lifetime ends
// any connection. It sits where middleware.Timeout sat, so every other request
// keeps the same chain in the same order.
//
// The path is handler.RoutingPath — the one chi routes on — so the exemption
// applies exactly to the requests chi hands the events handler.
func timeoutExceptStream(d time.Duration) func(http.Handler) http.Handler {
	return func(next http.Handler) http.Handler {
		timed := handler.Timeout(d)(next)
		return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			if r.Method == http.MethodGet && handler.RoutingPath(r) == eventsPath {
				next.ServeHTTP(w, r)
				return
			}
			timed.ServeHTTP(w, r)
		})
	}
}

// buildRouter assembles the chi router: the standard middleware chain and
// every tenant-api route. Conditional routes key off rd.Deps — PR tracking
// (/prs) registers only with a Tracker, federation token routes only with a
// token signer — exactly as main() previously keyed off the local variables
// those Deps fields are wired from.
func buildRouter(rd routerDeps) *chi.Mux {
	deps := rd.Deps
	rbacMgr := rd.RBAC

	// The two gates for routes whose URL names no tenant (#2520):
	//
	//   - anyTenantRead / anyTenantWrite (MiddlewareAnyTenant): the caller holds
	//     the permission on at least one tenant (rbac.GrantsSomeTenant). For
	//     routes whose HANDLER decides visibility per tenant — every one of
	//     them is listed with its filter in readRouteManifest /
	//     writeRouteManifest (routes_test.go). A caller granted only ["db-a"]
	//     or ["db-*"] passes and sees its own tenants; before #2520 these
	//     routes demanded a literal "*" rule.
	//   - platformRead / platformWrite (Middleware(perm, nil)): the permission
	//     on the platform wildcard "*", i.e. a rule listing "*". For routes
	//     whose handler bar is a NON-org-scoped "*" rule
	//     (rbac.PlatformNonOrgScoped): saved views — read for GET, write for
	//     PUT/DELETE — and, at admin level
	//     (PlatformAdminNonOrgScoped), federation policy PUT, account backfill
	//     and the /audit surface (#3160) — there the any-tenant gate would
	//     admit no caller the handler does not then refuse, so they keep the
	//     narrower gate. The route gate is only a coarse first layer: an
	//     org-scoped "*" rule passes it and is refused by the handler bar.
	//
	// Both deny everything when _rbac.yaml has no rules (ADR-027 §7).
	anyTenantRead := rbacMgr.MiddlewareAnyTenant(rbac.PermRead)
	anyTenantWrite := rbacMgr.MiddlewareAnyTenant(rbac.PermWrite)
	platformRead := rbacMgr.Middleware(rbac.PermRead, nil)
	platformWrite := rbacMgr.Middleware(rbac.PermWrite, nil)

	r := chi.NewRouter()
	// ADR-027 §5: every answer — error envelopes included — carries the
	// security headers the standalone portal's nginx used to add. First, so a
	// middleware added above the others later cannot answer without them.
	r.Use(handler.SecurityHeaders)
	r.Use(handler.RequestID) // #4798: a fresh id, never the caller's
	// ADR-027 §2: the caller is resolved once, here, from the oauth2-proxy
	// headers; everything below — request log, rate limiter, RBAC gate —
	// reads the principal from the context. The dev bypass (ADR-022) comes
	// right after, so its identity is the one they all see.
	r.Use(rbac.ResolveIdentity(rd.Identity))
	if rd.DevBypass {
		r.Use(rbac.DevBypassMiddleware(rd.DevBypassEmail, rd.DevBypassGroups))
	}
	// ADR-027: middleware.RealIP is deliberately NOT used. It unconditionally
	// overwrites r.RemoteAddr from the client-supplied X-Forwarded-For /
	// X-Real-IP headers, so anything keyed on RemoteAddr (rate limiting,
	// audit logs) would be forgeable by any caller. This router is served on
	// the pod-internal Unix socket behind the same pod's oauth2-proxy; nothing
	// in front of it is trusted to name a peer address, so RemoteAddr is
	// kept as the listener reports it.
	r.Use(handler.SlogRequestLogger) // PR-10/11: structured JSON request log w/ request_id
	// #3226: chi's Recoverer and Timeout answer a panic and the deadline with
	// a bare status; these answer in the error envelope (handler/http_exits.go).
	r.Use(handler.Recoverer)
	timeout := rd.RequestTimeout
	if timeout <= 0 {
		timeout = defaultRequestTimeout
	}
	r.Use(timeoutExceptStream(timeout)) // every route but the SSE stream
	r.Use(handler.MetricsMiddleware)
	// #4831: a browser's cross-origin request with an unsafe method is a 403
	// before anything else reads it. After the request log, Recoverer and
	// metrics, so a refusal is logged and counted like any answer; before
	// the rate limiter, so a cross-origin page cannot spend a caller's budget.
	r.Use(handler.CrossOriginProtection)

	// #3226: no route / no such method answer in the error envelope too
	// (chi's defaults: a plain-text 404, an empty 405). The 404 handler is
	// set before any route, so every sub-router inherits it; the 405 stays
	// chi's (it sets the Allow header) and is rewritten on its way out.
	r.Use(handler.MethodNotAllowedEnvelope)
	r.NotFound(handler.NotFound)

	// v2.8.0 B-6 PR-1: per-caller rate limiter, keyed on the principal
	// ResolveIdentity attached above.
	r.Use(rd.RateLimit)

	// Health / readiness / metrics (no auth). The TCP router serves the same
	// three; here /health is what the readiness self-dial asks over the socket.
	r.Method(http.MethodGet, "/health", handler.WithQuery(handler.NoQuery, http.HandlerFunc(handler.Health)))
	r.Method(http.MethodGet, "/ready", handler.WithQuery(handler.NoQuery, handler.Ready(deps)))
	r.Method(http.MethodGet, "/metrics", handler.WithQuery(handler.NoQuery, http.HandlerFunc(handler.MetricsHandler)))

	// API v1 — every route requires the caller ResolveIdentity attached
	r.Route(apiV1Prefix, func(r chi.Router) {
		// Identity endpoint: the caller's own rules (RulesMatching) and
		// nothing else — authentication only, like OIDC userinfo (#2520; it
		// used to demand read on "*"). A caller with no grant gets 200 with
		// empty grants, so it can tell "not configured for me" from an error.
		r.With(rbacMgr.MiddlewareAuthenticated()).
			Method(http.MethodGet, "/me", handler.WithQuery(handler.NoQuery, handler.Me(deps)))

		// Tenant list (read permission, no specific tenant ID)
		// v2.5.0: RBAC-filtered — only returns tenants the user can access
		r.With(anyTenantRead).
			Method(http.MethodGet, "/tenants", handler.WithQuery(handler.NoQuery, handler.ListTenants(deps)))

		// v2.8.0 Phase .c C-1: server-side search / filter / pagination.
		// Snapshot cache shared with /tenants via Deps.SearchCache.
		r.With(anyTenantRead).
			Method(http.MethodGet, "/tenants/search", handler.WithQuery(handler.SearchQuery, handler.SearchTenants(deps)))

		// ADR-027 §5: the portal's simulate-preview widget is answered here
		// now that every /api/ request reaches tenant-api (#2125). POST only,
		// so the other methods still address a tenant named "simulate".
		r.With(rbacMgr.MiddlewareAuthenticated()).
			Method(http.MethodPost, "/tenants/simulate", handler.WithQuery(handler.NoQuery, handler.IgnoredBody(http.HandlerFunc(handler.SimulateNotProvided))))

		// Per-tenant routes
		r.Route("/tenants/{id}", func(r chi.Router) {
			r.With(handler.AcceptPathID(handler.TenantRead), rbacMgr.Middleware(rbac.PermRead, handler.PathID)).
				Method(http.MethodGet, "/", handler.WithQuery(handler.NoQuery, handler.GetTenant(deps)))

			r.With(handler.AcceptPathID(handler.TenantWrite), rbacMgr.Middleware(rbac.PermRead, handler.PathID)).
				Method(http.MethodPost, "/diff", handler.WithQuery(handler.NoQuery, handler.DiffTenant(deps)))

			r.With(handler.AcceptPathID(handler.TenantWrite), rbacMgr.Middleware(rbac.PermWrite, handler.PathID)).
				Method(http.MethodPut, "/", handler.WithQuery(handler.NoQuery, handler.PutTenant(deps)))

			r.With(handler.AcceptPathID(handler.TenantWrite), rbacMgr.Middleware(rbac.PermRead, handler.PathID)).
				Method(http.MethodPost, "/validate", handler.WithQuery(handler.NoQuery, handler.ValidateTenant(deps)))

			// v2.7.0 B-3 (ADR-016/017): merged effective config + dual hashes.
			r.With(handler.AcceptPathID(handler.TenantRead), rbacMgr.Middleware(rbac.PermRead, handler.PathID)).
				Method(http.MethodGet, "/effective", handler.WithQuery(handler.NoQuery, handler.GetTenantEffective(deps)))

			// v2.9.0 ADR-024 §3 (#741): metric discovery catalog for the
			// portal recipe-authoring UX. Read-only Prometheus proxy;
			// route middleware enforces RBAC read on {id}.
			r.With(handler.AcceptPathID(handler.TenantRead), rbacMgr.Middleware(rbac.PermRead, handler.PathID)).
				Method(http.MethodGet, "/metrics", handler.WithQuery(handler.DiscoverQuery, handler.DiscoverMetrics(deps)))

			// ADR-024 §1–§2 (#716): version reconciliation — are this
			// tenant's version thresholds in effect, and which versions are
			// orphaned / missing. Read-only Prometheus probe on its own
			// route, so /effective's disk read gains no external dependency.
			r.With(handler.AcceptPathID(handler.TenantRead), rbacMgr.Middleware(rbac.PermRead, handler.PathID)).
				Method(http.MethodGet, "/versions", handler.WithQuery(handler.NoQuery, handler.TenantVersions(deps)))

			// ADR-027 §5: would-fire preview of one recipe. The read gate
			// authorizes the caller on {id}; only then does the handler ask
			// the recipe-preview container of this pod (it reads no
			// identity). POST: it carries the recipe; it writes nothing.
			r.With(handler.AcceptPathID(handler.TenantRead), rbacMgr.Middleware(rbac.PermRead, handler.PathID)).
				Method(http.MethodPost, "/recipe-preview", handler.WithQuery(handler.NoQuery, handler.PreviewRecipe(deps)))

			// v2.9.0 ADR-024 §3 (#741): comment-preserving write of a
			// tenant's _custom_alerts (RecipeBuilder modal). PermWrite —
			// this commits to GitOps.
			r.With(handler.AcceptPathID(handler.TenantWrite), rbacMgr.Middleware(rbac.PermWrite, handler.PathID)).
				Method(http.MethodPut, "/custom-alerts", handler.WithQuery(handler.NoQuery, handler.PutTenantCustomAlerts(deps)))

			// Federation metric subset (v2.9.0 — ADR-020 §隔離與治理的分界). PUT's
			// tenant-admin check is inside the handler (route middleware
			// only confirms authentication + read on the tenant).
			r.With(handler.AcceptPathID(handler.TenantRead), rbacMgr.Middleware(rbac.PermRead, handler.PathID)).
				Method(http.MethodGet, "/federation", handler.WithQuery(handler.NoQuery, federation.GetTenantFederation(deps)))
			r.With(handler.AcceptPathID(handler.TenantWrite), rbacMgr.Middleware(rbac.PermRead, handler.PathID)).
				Method(http.MethodPut, "/federation", handler.WithQuery(handler.NoQuery, federation.PutTenantFederation(deps)))

			// Tenant log visibility selection (ADR-021 §租戶自選的可見度子集).
			// Same split as the metric subset: PUT's tenant-admin check is
			// inside the handler.
			r.With(handler.AcceptPathID(handler.TenantRead), rbacMgr.Middleware(rbac.PermRead, handler.PathID)).
				Method(http.MethodGet, "/federation/log-visibility", handler.WithQuery(handler.NoQuery, federation.GetTenantLogVisibility(deps)))
			r.With(handler.AcceptPathID(handler.TenantWrite), rbacMgr.Middleware(rbac.PermRead, handler.PathID)).
				Method(http.MethodPut, "/federation/log-visibility", handler.WithQuery(handler.NoQuery, federation.PutTenantLogVisibility(deps)))
		})

		// Batch operations — route-level middleware checks read on some tenant;
		// per-tenant write permission is enforced inside the handler.
		r.With(anyTenantRead).
			Method(http.MethodPost, "/tenants/batch", handler.WithQuery(handler.BatchQuery, handler.BatchTenants(deps)))

		// Group management (v2.5.0) — RBAC-filtered list. Every group route
		// decides per member (groupVisible; DELETE needs write on every member,
		// a PUT edit on one, a member route on that member — #4839), so the
		// write routes take the any-tenant WRITE gate (#2520).
		r.With(anyTenantRead).
			Method(http.MethodGet, "/groups", handler.WithQuery(handler.NoQuery, handler.ListGroups(deps)))

		r.Route("/groups/{id}", func(r chi.Router) {
			r.With(handler.AcceptPathID(handler.Group), anyTenantRead).
				Method(http.MethodGet, "/", handler.WithQuery(handler.NoQuery, handler.GetGroup(deps)))

			r.With(handler.AcceptPathID(handler.Group), anyTenantWrite).
				Method(http.MethodPut, "/", handler.WithQuery(handler.NoQuery, handler.PutGroup(deps)))

			r.With(handler.AcceptPathID(handler.Group), anyTenantWrite).
				Method(http.MethodDelete, "/", handler.WithQuery(handler.NoQuery, handler.DeleteGroup(deps)))

			r.With(handler.AcceptPathID(handler.Group), anyTenantRead).
				Method(http.MethodPost, "/batch", handler.WithQuery(handler.BatchQuery, handler.GroupBatch(deps)))

			// Members one at a time (#4839): write on that tenant, inside the
			// handler; the group must be visible. A new member is held to the
			// write rule; removing one takes any id a read accepts, so a
			// stored member the write rule refuses (ADR-035) can be removed
			// (#4866).
			r.With(handler.AcceptPathID(handler.Group), handler.AcceptPathParam("tenant", handler.TenantWrite), anyTenantWrite).
				Method(http.MethodPut, "/members/{tenant}", handler.WithQuery(handler.NoQuery, handler.PutGroupMember(deps)))

			r.With(handler.AcceptPathID(handler.Group), handler.AcceptPathParam("tenant", handler.TenantRead), anyTenantWrite).
				Method(http.MethodDelete, "/members/{tenant}", handler.WithQuery(handler.NoQuery, handler.DeleteGroupMember(deps)))
		})

		// Saved Views (v2.5.0 Phase C). ⛔ Platform "*" gate on purpose (#2520):
		// a view has no owner, no org and no per-tenant filter — the handlers
		// return and overwrite every view as stored — so the any-tenant gate
		// would hand every tenant-scoped caller the whole set. The real bar is
		// in each handler (#3160): a "*" rule with NO org-scope
		// (rbac.PlatformNonOrgScoped) — read for GET, write for PUT/DELETE. An
		// org-scoped "*" rule passes this route gate and is refused there.
		r.With(platformRead).
			Method(http.MethodGet, "/views", handler.WithQuery(handler.NoQuery, handler.ListViews(deps)))

		r.Route("/views/{id}", func(r chi.Router) {
			r.With(handler.AcceptPathID(handler.View), platformRead).
				Method(http.MethodGet, "/", handler.WithQuery(handler.NoQuery, handler.GetView(deps)))

			r.With(handler.AcceptPathID(handler.View), platformWrite).
				Method(http.MethodPut, "/", handler.WithQuery(handler.NoQuery, handler.PutView(deps)))

			r.With(handler.AcceptPathID(handler.View), platformWrite).
				Method(http.MethodDelete, "/", handler.WithQuery(handler.NoQuery, handler.DeleteView(deps)))
		})

		// Task polling (v2.6.0 — async batch operations)
		r.With(handler.AcceptPathID(handler.Opaque), anyTenantRead).
			Method(http.MethodGet, "/tasks/{id}", handler.WithQuery(handler.NoQuery, handler.GetTask(deps)))

		// PR/MR tracking (v2.6.0 Phase C — ADR-011 PR-based write-back)
		// Works for both GitHub PRs and GitLab MRs via platform.Tracker
		if deps.PRTracker != nil {
			r.With(anyTenantRead).
				Method(http.MethodGet, "/prs", handler.WithQuery(handler.PRQuery, handler.ListPRs(deps)))
		}

		// Real-time event stream (v2.6.0 — SSE for config change notifications).
		// The only route outside the request timeout (timeoutExceptStream).
		r.With(anyTenantRead).
			Method(http.MethodGet, eventsRoute, handler.WithQuery(handler.NoQuery, http.HandlerFunc(rd.Events)))

		// Federation 2-tier policy — platform whitelist (v2.9.0 —
		// ADR-020 §隔離與治理的分界). Always registered: the policy is independent
		// of token signing. GET is the metric whitelist a tenant admin needs
		// to choose its subset (PUT /tenants/{id}/federation) — platform
		// config naming no tenant — so any tenant reader may read it. PUT's
		// bar — a non-org-scoped platform admin (PlatformAdminNonOrgScoped,
		// #3160) — is in the handler; its route keeps the "*" gate, which
		// every such admin passes anyway.
		r.Route("/federation/policy", func(r chi.Router) {
			r.With(anyTenantRead).
				Method(http.MethodGet, "/", handler.WithQuery(handler.NoQuery, federation.GetFederationPolicy(deps)))
			r.With(platformRead).
				Method(http.MethodPut, "/", handler.WithQuery(handler.NoQuery, federation.PutFederationPolicy(deps)))
		})

		// Reverse access-report audit endpoint (ADR-027 §7). /audit is
		// a deliberate NEW top-level segment — NOT under /tenants/{id} — so it
		// does not inherit the read-by-id org middleware (an org-scoped reader
		// must never unlock the platform-wide access map). Route middleware
		// checks read on "*" (federation-policy precedent above; #2520 left it
		// there — the handler bar below implies it, so a wider gate would admit
		// no one); the real bar — PlatformAdminNonOrgScoped, tightened vs the bare
		// platform-"*" admin check (the federation PUT and backfill bars were
		// tightened to it too, #3160) — lives at the top of the handler with a
		// constant 403 (no tenant-enumeration oracle).
		r.With(platformRead, handler.AuditBar(rbacMgr), handler.AcceptPathID(handler.TenantRead)).
			Method(http.MethodGet, "/audit/tenants/{id}/access-report", handler.WithQuery(handler.AccessReportQuery, handler.GetTenantAccessReport(deps)))

		// P7 what-if dry-run: same /audit segment, same route middleware, same in-handler bar with the byte-identical
		// constant 403. POST because it carries a candidate _rbac.yaml body —
		// it computes reports and commits NOTHING (see the write-route
		// manifest's gateWriteOpPlatformAdmin entry).
		r.With(platformRead, handler.AuditBar(rbacMgr), handler.AcceptPathID(handler.TenantRead)).
			Method(http.MethodPost, "/audit/tenants/{id}/access-report/dry-run", handler.WithQuery(handler.AccessReportQuery, handler.DryRunTenantAccessReport(deps)))

		// Federation token endpoint (v2.9.0 — ADR-020 §Token).
		// Registered only when a signing key is configured. Route-level
		// middleware checks read on some tenant; per-tenant admin permission
		// is enforced inside each handler because the tenant ID is in
		// the body / query / token record, not the URL path.
		if deps.Federation != nil {
			r.Route("/federation/tokens", func(r chi.Router) {
				r.With(anyTenantRead).
					Method(http.MethodPost, "/", handler.WithQuery(handler.NoQuery, federation.CreateFederationToken(deps)))
				r.With(anyTenantRead).
					Method(http.MethodGet, "/", handler.WithQuery(federation.ListTokensQuery, federation.ListFederationTokens(deps)))
				// #4828: ended (revoked / expired) tokens, best effort. Same
				// route gate and in-handler admin bar as the live listing.
				r.With(anyTenantRead).
					Method(http.MethodGet, "/history", handler.WithQuery(federation.HistoryQuery, federation.ListFederationTokenHistory(deps)))
				r.With(handler.AcceptPathID(handler.Opaque), anyTenantRead).
					Method(http.MethodDelete, "/{id}", handler.WithQuery(handler.NoQuery, federation.DeleteFederationToken(deps)))
			})

			// v2.10.0 ADR-021 (#609): one-shot AccountID backfill for the
			// existing fleet. Route middleware checks read on "*"; the
			// handler enforces the whole-fleet bar, a non-org-scoped platform
			// admin (PlatformAdminNonOrgScoped, #3160).
			r.With(platformRead).
				Method(http.MethodPost, "/federation/accounts/backfill", handler.WithQuery(handler.NoQuery, federation.BackfillAccounts(deps)))
		}
	})

	return r
}
