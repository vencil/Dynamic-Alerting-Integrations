package handler

import (
	"fmt"
	"net/http"
	"sort"
	"sync/atomic"
	"time"

	cfg "github.com/vencil/threshold-exporter/pkg/config"

	"github.com/vencil/tenant-api/internal/federation/orphan"
	"github.com/vencil/tenant-api/internal/platform"
	"github.com/vencil/tenant-api/internal/ws"
)

// Metrics tracks basic request counters exposed at /metrics.
// Uses atomic counters — no external dependency (no prometheus/client_golang).
var Metrics = &metricsState{}

type metricsState struct {
	requestsTotal atomic.Int64
	errorsTotal   atomic.Int64
	startTime     time.Time
}

func init() {
	Metrics.startTime = time.Now()
}

// IncRequests increments the total request counter.
func (m *metricsState) IncRequests() { m.requestsTotal.Add(1) }

// IncErrors increments the total error counter.
func (m *metricsState) IncErrors() { m.errorsTotal.Add(1) }

// devBypassActive records whether --dev-bypass-auth is enabled, surfaced at
// /metrics as the Layer-2 tripwire gauge so the dangerous local-dev mode is
// detectable by monitoring in ANY environment (ADR-022).
var devBypassActive atomic.Bool

// SetDevBypassActive records the dev-auth-bypass state for /metrics. Called
// once at startup from main when the flag is parsed.
func SetDevBypassActive(on bool) { devBypassActive.Store(on) }

// humanSocketConfigured records whether --human-socket is set (ADR-027 §2),
// and humanSocketUp holds the latest readiness self-dial result (1=up, 0=down).
// When the socket is NOT configured the gauge is omitted from /metrics entirely
// (rather than reported as a misleading 0), so an alert on it only fires for
// deployments that opted in. Both are process-global, mirroring devBypassActive.
var (
	humanSocketConfigured atomic.Bool
	humanSocketUp         atomic.Bool
)

// SetHumanSocketConfigured marks the human-plane socket as enabled so /metrics
// emits the tenant_api_human_socket_up gauge. Called once at startup from main.
func SetHumanSocketConfigured(on bool) { humanSocketConfigured.Store(on) }

// SetHumanSocketUp records the latest human-socket readiness self-dial outcome
// (Ready calls this each probe when the socket is configured). Surfaced at
// /metrics as tenant_api_human_socket_up so a dead human plane is alertable
// independently of the pod's TCP readiness (defense-in-depth for ADR-027 §2).
func SetHumanSocketUp(up bool) { humanSocketUp.Store(up) }

// MetricsMiddleware is a chi middleware that increments request/error counters.
func MetricsMiddleware(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		Metrics.IncRequests()
		ww := &statusWriter{ResponseWriter: w}
		next.ServeHTTP(ww, r)
		if ww.status >= 400 {
			Metrics.IncErrors()
		}
	})
}

type statusWriter struct {
	http.ResponseWriter
	status int
}

func (w *statusWriter) WriteHeader(code int) {
	w.status = code
	w.ResponseWriter.WriteHeader(code)
}

// Flush passes a flush through to the wrapped writer. Embedding the
// http.ResponseWriter interface promotes only its three methods, so without
// this every handler behind MetricsMiddleware saw a writer that is not an
// http.Flusher — and GET /api/v1/events, which requires one, answered every
// subscriber 500 "streaming not supported" in the production router.
func (w *statusWriter) Flush() {
	if f, ok := w.ResponseWriter.(http.Flusher); ok {
		f.Flush()
	}
}

// FlushError is what http.ResponseController.Flush calls first: without it
// the controller would stop at Flush above and report nil, so the SSE stream
// could not see that the flush to a dead connection failed.
func (w *statusWriter) FlushError() error {
	return http.NewResponseController(w.ResponseWriter).Flush()
}

// Unwrap exposes the wrapped writer to http.ResponseController, so the SSE
// stream's per-write deadlines (#143) reach the connection.
func (w *statusWriter) Unwrap() http.ResponseWriter { return w.ResponseWriter }

// MetricsHandler handles GET /metrics in Prometheus exposition format: the
// families of metric_families.go. The rate-limiter pair reads the
// package-level activeLimiter and renders 0 when no limiter is installed.
func MetricsHandler(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
	uptime := time.Since(Metrics.startTime).Seconds()
	rejections, activeCallers := RateLimitMetrics()
	famUp.writeHeader(w)
	_, _ = fmt.Fprintf(w, "tenant_api_up 1\n")
	famUptimeSeconds.writeHeader(w)
	_, _ = fmt.Fprintf(w, "tenant_api_uptime_seconds %.1f\n", uptime)
	famRequestsTotal.writeHeader(w)
	_, _ = fmt.Fprintf(w, "tenant_api_requests_total %d\n", Metrics.requestsTotal.Load())
	famErrorsTotal.writeHeader(w)
	_, _ = fmt.Fprintf(w, "tenant_api_errors_total %d\n", Metrics.errorsTotal.Load())
	writeWriteResultMetrics(w)
	famRateLimitRejectionsTotal.writeHeader(w)
	_, _ = fmt.Fprintf(w, "tenant_api_rate_limit_rejections_total %d\n", rejections)
	famRateLimitActiveCallers.writeHeader(w)
	_, _ = fmt.Fprintf(w, "tenant_api_rate_limit_active_callers %d\n", activeCallers)

	// ADR-020 #521: non-zero ⇒ work docs/internal/tenant-offboarding-runbook.md.
	// The subset gauge counts tenant ids (#1698: one tenant's subset stored
	// under two spellings counts once); its name keeps "files" because
	// renaming a published series breaks every query on it.
	orphanTokens, orphanSubsets := orphan.OrphanCounts()
	famFederationOrphanedTokens.writeHeader(w)
	_, _ = fmt.Fprintf(w, "tenant_api_federation_orphaned_tokens %d\n", orphanTokens)
	famFederationOrphanedSubsetFiles.writeHeader(w)
	_, _ = fmt.Fprintf(w, "tenant_api_federation_orphaned_subset_files %d\n", orphanSubsets)
	famFederationOrphanUnreadFiles.writeHeader(w)
	_, _ = fmt.Fprintf(w, "tenant_api_federation_orphan_unread_files %d\n", orphan.UnreadFiles())

	writeFederationHistoryMetrics(w)
	writeScopeDeniedMetrics(w)
	writeConfigReloadFailureMetrics(w)
	writeConfigReloadStateMetrics(w)
	writePolicyAvailabilityMetrics(r.Context(), w)
	writeAsyncTaskMetrics(w)
	writeStoreUnreadableMetrics(w)
	writeBuiltinDefaultsInfo(w)

	// ADR-022 Layer 2 tripwire: alert if 1 outside a dev/compose environment.
	devBypass := 0
	if devBypassActive.Load() {
		devBypass = 1
	}
	famDevAuthBypassActive.writeHeader(w)
	_, _ = fmt.Fprintf(w, "tenant_api_dev_auth_bypass_active %d\n", devBypass)

	// ADR-027 §2: absent without --human-socket (there is no human plane, and
	// a 0 would be a false alarm). The Ready self-dial updates it each probe
	// (GET /health over the socket). Alert on 0, or on absence while
	// expected: the TCP-only kubelet probe cannot see a dead human plane.
	if humanSocketConfigured.Load() {
		up := 0
		if humanSocketUp.Load() {
			up = 1
		}
		famHumanSocketUp.writeHeader(w)
		_, _ = fmt.Fprintf(w, "tenant_api_human_socket_up %d\n", up)
	}

	// #632/#645: absent in direct write mode (no forge client). Alert:
	// state == 2 for >2m ⇒ the forge (GitHub/GitLab) is down and writes are
	// being rejected with 503 FORGE_UNAVAILABLE.
	circuits := platform.CircuitSnapshot()
	if len(circuits) > 0 {
		famForgeCircuitState.writeHeader(w)
		providers := make([]string, 0, len(circuits))
		for p := range circuits {
			providers = append(providers, p)
		}
		sort.Strings(providers) // deterministic exposition order
		for _, provider := range providers {
			_, _ = fmt.Fprintf(w, "tenant_api_forge_circuit_state{provider=%q} %d\n",
				provider, circuitStateValue(circuits[provider]))
		}
	}

	// #646: near-zero by construction (see platform MergeableConflict);
	// non-zero ⇒ an out-of-band edit broke a tenant-api PR. Absent in direct
	// write mode (no tracker).
	conflicts := platform.ConflictSnapshot()
	if len(conflicts) > 0 {
		famForgePrConflicts.writeHeader(w)
		cprov := make([]string, 0, len(conflicts))
		for p := range conflicts {
			cprov = append(cprov, p)
		}
		sort.Strings(cprov)
		for _, provider := range cprov {
			_, _ = fmt.Fprintf(w, "tenant_api_forge_pr_conflicts{provider=%q} %d\n", provider, conflicts[provider])
		}
	}

	// #143: each client is one serving goroutine; a value that climbs under a
	// steady client count is the goroutine leak this gauge exists to detect.
	// Absent when no hub has been constructed.
	if sseClients, ok := ws.ClientCountSnapshot(); ok {
		famSseClients.writeHeader(w)
		_, _ = fmt.Fprintf(w, "tenant_api_sse_clients %d\n", sseClients)
	}

	// #2903 (ADR-036 §3, §6): the generator container's refusals, and its own
	// /metrics appended — it has no port, tenant-api is its scrape path.
	// LAST, because the appended text is the container's.
	writeGeneratorMetrics(r.Context(), w)
}

// circuitStateValue maps the gobreaker state string to the gauge encoding.
// Unknown strings map to -1 so a future gobreaker rename surfaces as an
// obviously-wrong value rather than silently looking healthy.
func circuitStateValue(state string) int {
	switch state {
	case "closed":
		return 0
	case "half-open":
		return 1
	case "open":
		return 2
	default:
		return -1
	}
}

// writeBuiltinDefaultsInfo writes tenant_api_builtin_defaults_info{digest}
// (#3831), tenant-api's twin of the threshold-exporter's
// da_config_builtin_defaults_info: the same digest when both are built from
// the same registry.
func writeBuiltinDefaultsInfo(w http.ResponseWriter) {
	famBuiltinDefaultsInfo.writeHeader(w)
	_, _ = fmt.Fprintf(w, "tenant_api_builtin_defaults_info{digest=%q} 1\n", cfg.BuiltinDefaultsDigest())
}
