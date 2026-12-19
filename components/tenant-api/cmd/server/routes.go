package main

// Router construction (ADR-027 §7).
//
// main() shows the wiring shape (flag-parse → managers → middleware config →
// buildRouter → servers); the router lives here, where the route-manifest
// test (routes_test.go) can build it with stubbed conditional dependencies and
// chi.Walk every route against the hand-maintained org-gate manifests. The
// API routes are one table (routes_table.go): each row names its method,
// path, path parameters, gate and endpoint, and registerAPIRoutes turns the
// rows into chi routes.

import (
	"net/http"
	"time"

	"github.com/go-chi/chi/v5"
	"github.com/vencil/tenant-api/internal/handler"
	"github.com/vencil/tenant-api/internal/rbac"
)

// routerDeps bundles everything buildRouter needs beyond the handler Deps
// container — mirroring prBackendFlags so the call site in main.go stays a
// single readable literal.
type routerDeps struct {
	Deps *handler.Deps // handler dependency container (also drives the
	// conditional registrations: Deps.PRTracker / Deps.Federation)
	RBAC *rbac.Manager // route-level RBAC middleware factory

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

	// RequestTimeout bounds every request (handler.Timeout). Zero means
	// defaultRequestTimeout; tests inject a short one.
	RequestTimeout time.Duration
}

// defaultRequestTimeout is the per-request deadline (handler.Timeout).
const defaultRequestTimeout = 30 * time.Second

// apiV1Prefix is the prefix every API route is registered under.
const apiV1Prefix = "/api/v1"

// buildRouter assembles the chi router: the standard middleware chain, the
// unauthenticated probes and every API route of apiRoutes. Conditional routes
// key off rd.Deps (apiRoute.Only) — PR tracking (/prs) registers only with a
// Tracker, federation token routes only with a token signer.
func buildRouter(rd routerDeps) *chi.Mux {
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
	r.Use(handler.Timeout(timeout))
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
	r.Method(http.MethodGet, "/ready", handler.WithQuery(handler.NoQuery, handler.Ready(rd.Deps)))
	r.Method(http.MethodGet, "/metrics", handler.WithQuery(handler.NoQuery, http.HandlerFunc(handler.MetricsHandler)))

	// API v1: the route table (apiRoutes), every route behind its gate.
	r.Route(apiV1Prefix, func(r chi.Router) {
		registerAPIRoutes(r, rd.RBAC, apiRoutes(rd.Deps), rd.Deps)
	})

	return r
}
