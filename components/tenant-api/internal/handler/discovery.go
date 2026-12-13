package handler

// ============================================================
// GET /api/v1/tenants/{id}/metrics — v2.9.0 (ADR-024 §3, #741)
// ============================================================
//
// Metric discovery catalog: lists the metric NAMES that have at least
// one series carrying {tenant="<id>"} in the last 24h, optionally
// filtered by a name prefix (`?q=`). Backs the portal recipe-authoring
// UX so a tenant can pick a metric to write a custom-alert recipe
// against without knowing PromQL.
//
// Stateless proxy (ADR-024 §3, metric autocomplete): every
// call re-queries Prometheus; no catalog state is held. Cross-tenant
// isolation is two-layered — route middleware enforces the caller's
// RBAC read permission on {id}, and the discoverer force-builds a
// `{tenant="<id>"}` matcher so the result can only ever contain that
// tenant's own metrics.
//
// Rate limiting: this endpoint hits Prometheus (more expensive than the
// disk-backed reads), but it is already covered by the global per-caller
// sliding-window limiter (TA_RATE_LIMIT_PER_MIN, default 100/min → 429),
// and every backend call is triple-bounded (timeout + io.LimitReader +
// `limit=`). A dedicated, stricter per-endpoint limit is not built:
// ADR-024 §3 bounds this endpoint by the existing per-caller limiter. Add it
// only if discovery-specific abuse is observed; building a second limiter subsystem
// now would be redundant against the abuse vector the global limiter
// already bounds.

import (
	"log/slog"
	"net/http"
	"regexp"

	"github.com/go-chi/chi/v5/middleware"
	"github.com/vencil/tenant-api/internal/errkind"
)

// msgDiscoveryUpstream is the 502 text when the upstream Prometheus query
// fails; the error itself (with the upstream URL) is logged (#1700).
const msgDiscoveryUpstream = "metric discovery upstream error; the server log has the details under this request_id"

// metricNameQueryPattern bounds the `?q=` prefix to the Prometheus
// metric-name charset. Validating (not escaping) the input is the
// injection boundary: a value that matches this pattern contains no
// regex metacharacter and no quote, so embedding it into the
// `__name__=~"^<q>.*"` selector cannot break out of the literal or
// alter the match semantics (ADR-024 §3 security decision).
var metricNameQueryPattern = regexp.MustCompile(`^[a-zA-Z0-9_:]*$`)

// maxQueryPrefixLen caps the ?q= prefix. Real metric names are well
// under this; the bound just stops a pathological multi-KB prefix from
// building an oversized selector string (cheap hygiene — RE2 is linear,
// so this is not a ReDoS guard).
const maxQueryPrefixLen = 256

// DiscoverMetricsResponse is the body of GET /api/v1/tenants/{id}/metrics.
type DiscoverMetricsResponse struct {
	// Metrics is the sorted list of metric names visible to this tenant.
	Metrics []string `json:"metrics"`
	// Truncated is true when the result hit the server-side cap; the
	// caller should narrow with a longer prefix.
	Truncated bool `json:"truncated"`
}

// DiscoverQuery is the query DiscoverMetrics reads (?q=, the metric-name
// prefix); its route declares it.
var DiscoverQuery = []string{"q"}

// DiscoverMetrics handles GET /api/v1/tenants/{id}/metrics.
//
// @Summary     Discover a tenant's metric names
// @Description Lists the metric names that have at least one series
// @Description carrying {tenant="<id>"} in the last 24h, optionally
// @Description filtered by a name prefix. Backs the portal recipe-
// @Description authoring UX (ADR-024 Capability B). Stateless proxy over
// @Description Prometheus; the result can only contain the tenant's own
// @Description metrics.
// @Tags        tenants
// @Produce     json
// @Param       id  path     string true  "Tenant ID"
// @Param       q   query    string false "Metric-name prefix filter ([a-zA-Z0-9_:]*)"
// @Success     200 {object} DiscoverMetricsResponse
// @Failure     400 {object} ErrorResponse "The tenant id is not a tenant (the same check as GET /tenants/{id}), or q is not a metric-name prefix"
// @Failure     502 {object} ErrorResponse
// @Failure     503 {object} ErrorResponse
// @Router      /api/v1/tenants/{id}/metrics [get]
//
// NB: a 429 (rate-limited) is possible via the global per-caller limiter
// middleware, but is deliberately NOT declared here. It is a cross-
// cutting middleware response whose body is the rich ErrorResponse
// envelope (integer retry_after_s) — no fuzzed GET endpoint declares it,
// and declaring it as map[string]string makes the schemathesis contract
// test reject the real integer-bearing 429 body (#761 CI). The behaviour
// is documented in the handler doc comment + CHANGELOG instead.
func DiscoverMetrics(d *Deps) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		// Discovery disabled when --federation-prometheus-url is unset.
		if d.MetricDiscoverer == nil {
			WriteKind(w, r, errkind.FederationNotConfigured,
				"metric discovery is disabled — set --federation-prometheus-url to enable")
			return
		}

		tenantID := PathID(r)
		// AcceptPathID checked tenantID at the route and the RBAC read gate
		// authorised the caller for exactly this tenant.

		q := Query(r).Get("q")
		if len(q) > maxQueryPrefixLen {
			WriteJSONError(w, r, http.StatusBadRequest,
				"invalid q: prefix too long")
			return
		}
		if !metricNameQueryPattern.MatchString(q) {
			WriteJSONError(w, r, http.StatusBadRequest,
				"invalid q: only metric-name characters [a-zA-Z0-9_:] are allowed")
			return
		}

		names, truncated, err := d.MetricDiscoverer.Discover(
			r.Context(), tenantID, q, 0 /* default limit */)
		if err != nil {
			// Upstream Prometheus failure (unreachable / timeout / bad
			// response). 502 = we are a healthy proxy but the backend
			// failed, distinct from the 503 "feature disabled" above.
			// The error is usually a *url.Error naming the internal
			// Prometheus URL, host and IP (#1700): logged, not returned.
			slog.Error("metric discovery upstream error", "tenant", tenantID,
				"request_id", middleware.GetReqID(r.Context()), "error", err)
			WriteJSONError(w, r, http.StatusBadGateway, msgDiscoveryUpstream)
			return
		}

		resp := DiscoverMetricsResponse{Metrics: names, Truncated: truncated}
		writeJSON(w, http.StatusOK, resp)
	}
}
