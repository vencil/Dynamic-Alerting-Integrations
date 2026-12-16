package handler

// ============================================================
// GET /api/v1/tenants/{id}/versions — ADR-024 §1–§2 (#716)
// ============================================================
//
// Version reconciliation for one tenant: which version thresholds the
// exporter serves for it, which versions its pods actually run, and whether
// the version data exists at all. The probe and the reasons are
// fedpolicy.VersionProber's; this handler only maps them onto the wire.
//
// Its own route, not a field of /effective: /effective is a disk read, and
// folding a Prometheus dependency into it would make a monitoring outage
// fail (or slow) the config read. Authorization, the server-built tenant
// matcher and rate limiting are /metrics': the route's RBAC read gate on
// {id}, the escaped `tenant="<id>"` selector, the global per-caller limiter.
//
// A Prometheus failure is not a 502 here: the answer to "are my version
// thresholds in effect" is then "unknown", which is version_data
// "prometheus_unavailable" on a 200, so a caller tells it apart from every
// real verdict without parsing an error body.

import (
	"log/slog"
	"net/http"

	"github.com/go-chi/chi/v5/middleware"

	"github.com/vencil/tenant-api/internal/errkind"
	"github.com/vencil/tenant-api/internal/federation/fedpolicy"
)

// TenantVersionsResponse is the body of GET /api/v1/tenants/{id}/versions.
type TenantVersionsResponse struct {
	// Metrics are the threshold keys (<component>_<metric>, e.g.
	// container_cpu) the exporter serves at least one version threshold of
	// for this tenant. Empty: the tenant uses no version threshold.
	Metrics []string `json:"metrics" binding:"required"`
	// Declared are the versions of those thresholds (the `version` label of
	// the tenant's served user_threshold rows). A key written in conf.d that
	// the exporter does not serve is not here; /effective's not_served says why.
	Declared []string `json:"declared" binding:"required"`
	// Observed are the versions the tenant's pods carry right now, as the
	// version-aware alert sees them (pods without a version label are left
	// out: they use the default threshold).
	Observed []string `json:"observed" binding:"required"`
	// Orphaned are declared versions no pod runs. Only computed when
	// version_data is "present"; otherwise [] (not judged).
	Orphaned []string `json:"orphaned" binding:"required"`
	// Missing are running versions without a threshold of their own (they
	// fall back to the default). Only computed when version_data is
	// "present" and declared is not empty; otherwise [].
	Missing []string `json:"missing" binding:"required"`
	// VersionData says whether observed can be judged: present (some pod
	// carries a version), no_pods, pod_labels_absent (kube-state-metrics
	// sends no pod labels: its --metric-labels-allowlist is off),
	// pods_unversioned (no pod carries app.kubernetes.io/version, or the
	// allowlist leaves that label out), prometheus_unavailable (a query
	// failed; every list is then empty and means nothing).
	VersionData string `json:"version_data" binding:"required" enums:"present,no_pods,pod_labels_absent,pods_unversioned,prometheus_unavailable"`
	// Truncated is true when a list hit the server-side cap (100 values).
	Truncated bool `json:"truncated"`
}

// TenantVersions handles GET /api/v1/tenants/{id}/versions.
//
// @Summary     Reconcile a tenant's version-aware thresholds with its running versions
// @Description Read-only (ADR-024, #716). Reports the version thresholds the
// @Description exporter serves for the tenant (declared), the versions its
// @Description pods run (observed), declared versions no pod runs (orphaned)
// @Description and running versions without a threshold of their own
// @Description (missing), plus version_data: whether the version data exists
// @Description at all. declared is read from Prometheus (the user_threshold
// @Description rows threshold-exporter actually serves), not from the conf.d
// @Description files on disk: a key the exporter does not serve is not in
// @Description effect and is not listed (GET /tenants/{id}/effective's
// @Description not_served says why). version_data is one of: present (some
// @Description pod carries a version label), no_pods (no pod series for the
// @Description tenant), pod_labels_absent (pods run, kube-state-metrics sends
// @Description no pod labels: its --metric-labels-allowlist is off),
// @Description pods_unversioned (pod labels arrive, no pod carries
// @Description app.kubernetes.io/version), prometheus_unavailable (a query
// @Description failed; every list is empty and means nothing).
// @Description orphaned and missing are judged only when
// @Description version_data is present. A Prometheus failure answers 200
// @Description with version_data prometheus_unavailable, not 502; no
// @Description --federation-prometheus-url answers 503. Only booleans and
// @Description label values are returned, never samples.
// @Tags        tenants
// @Produce     json
// @Param       id  path     string true  "Tenant ID"
// @Success     200 {object} TenantVersionsResponse
// @Failure     400 {object} ErrorResponse "The tenant id is not a tenant (the same check as GET /tenants/{id})"
// @Failure     503 {object} ErrorResponse
// @Router      /api/v1/tenants/{id}/versions [get]
//
// NB: a 429 from the global per-caller limiter is possible and, as on
// /metrics, deliberately not declared (see DiscoverMetrics).
func TenantVersions(d *Deps) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		if d.VersionProber == nil {
			WriteKind(w, r, errkind.FederationNotConfigured,
				"version reconciliation is disabled — set --federation-prometheus-url to enable")
			return
		}
		tenantID := PathID(r)
		// AcceptPathID checked tenantID at the route and the RBAC read gate
		// authorised the caller for exactly this tenant.

		rep, err := d.VersionProber.Probe(r.Context(), tenantID)
		if err != nil {
			// The error can name the internal Prometheus URL (#1700):
			// logged, not returned.
			slog.Warn("version reconciliation: prometheus unavailable", "tenant", tenantID,
				"request_id", middleware.GetReqID(r.Context()), "error", err)
			writeJSON(w, http.StatusOK, TenantVersionsResponse{
				Metrics: []string{}, Declared: []string{}, Observed: []string{},
				Orphaned: []string{}, Missing: []string{},
				VersionData: string(fedpolicy.VersionDataPrometheusUnavailable),
			})
			return
		}
		writeJSON(w, http.StatusOK, TenantVersionsResponse{
			Metrics:     rep.Metrics,
			Declared:    rep.Declared,
			Observed:    rep.Observed,
			Orphaned:    rep.Orphaned,
			Missing:     rep.Missing,
			VersionData: string(rep.VersionData),
			Truncated:   rep.Truncated,
		})
	}
}
