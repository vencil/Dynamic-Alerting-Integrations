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

// MetricsHandler handles GET /metrics in Prometheus exposition format.
//
// PR-11/11 added two rate-limiter metrics (`rejections_total` counter
// + `active_callers` gauge) sourced from the package-level
// activeLimiter pointer. When no limiter is installed (cfg
// disabled or pre-wiring) both render as 0.
func MetricsHandler(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
	uptime := time.Since(Metrics.startTime).Seconds()
	rejections, activeCallers := RateLimitMetrics()
	_, _ = fmt.Fprintf(w, "# HELP tenant_api_up Whether the tenant-api is up.\n")
	_, _ = fmt.Fprintf(w, "# TYPE tenant_api_up gauge\n")
	_, _ = fmt.Fprintf(w, "tenant_api_up 1\n")
	_, _ = fmt.Fprintf(w, "# HELP tenant_api_uptime_seconds Seconds since tenant-api started.\n")
	_, _ = fmt.Fprintf(w, "# TYPE tenant_api_uptime_seconds gauge\n")
	_, _ = fmt.Fprintf(w, "tenant_api_uptime_seconds %.1f\n", uptime)
	_, _ = fmt.Fprintf(w, "# HELP tenant_api_requests_total Total API requests.\n")
	_, _ = fmt.Fprintf(w, "# TYPE tenant_api_requests_total counter\n")
	_, _ = fmt.Fprintf(w, "tenant_api_requests_total %d\n", Metrics.requestsTotal.Load())
	_, _ = fmt.Fprintf(w, "# HELP tenant_api_errors_total Total API errors.\n")
	_, _ = fmt.Fprintf(w, "# TYPE tenant_api_errors_total counter\n")
	_, _ = fmt.Fprintf(w, "tenant_api_errors_total %d\n", Metrics.errorsTotal.Load())
	// #3054: conf.d write attempts by result (write_metrics.go).
	writeWriteResultMetrics(w)
	_, _ = fmt.Fprintf(w, "# HELP tenant_api_rate_limit_rejections_total Total requests denied by the per-caller rate limiter.\n")
	_, _ = fmt.Fprintf(w, "# TYPE tenant_api_rate_limit_rejections_total counter\n")
	_, _ = fmt.Fprintf(w, "tenant_api_rate_limit_rejections_total %d\n", rejections)
	_, _ = fmt.Fprintf(w, "# HELP tenant_api_rate_limit_active_callers Number of callers with at least one request inside the rolling window.\n")
	_, _ = fmt.Fprintf(w, "# TYPE tenant_api_rate_limit_active_callers gauge\n")
	_, _ = fmt.Fprintf(w, "tenant_api_rate_limit_active_callers %d\n", activeCallers)

	// ADR-020 #521: federation artifacts left by an incomplete tenant
	// offboarding. Non-zero ⇒ work docs/internal/tenant-offboarding-runbook.md.
	// The subset gauge's NAME says "files" but it has always been computed
	// per tenant id; since #1698 that is also true when one tenant's subset
	// is stored under two spellings, so the HELP says tenants. The name is
	// kept — renaming a published series breaks every query on it.
	orphanTokens, orphanSubsets := orphan.OrphanCounts()
	_, _ = fmt.Fprintf(w, "# HELP tenant_api_federation_orphaned_tokens Live federation token records whose tenant is no longer in conf.d.\n")
	_, _ = fmt.Fprintf(w, "# TYPE tenant_api_federation_orphaned_tokens gauge\n")
	_, _ = fmt.Fprintf(w, "tenant_api_federation_orphaned_tokens %d\n", orphanTokens)
	_, _ = fmt.Fprintf(w, "# HELP tenant_api_federation_orphaned_subset_files Tenants no longer in conf.d that still have a federation subset record in the tenant-api state store (name kept from when subsets were conf.d/_federation/ files).\n")
	_, _ = fmt.Fprintf(w, "# TYPE tenant_api_federation_orphaned_subset_files gauge\n")
	_, _ = fmt.Fprintf(w, "tenant_api_federation_orphaned_subset_files %d\n", orphanSubsets)
	_, _ = fmt.Fprintf(w, "# HELP tenant_api_federation_orphan_unread_files conf.d files the orphan detector's latest pass that read conf.d could not read for their tenants; non-zero means that pass judged nothing and the orphan gauges are older than it (0 if no pass has judged yet).\n")
	_, _ = fmt.Fprintf(w, "# TYPE tenant_api_federation_orphan_unread_files gauge\n")
	_, _ = fmt.Fprintf(w, "tenant_api_federation_orphan_unread_files %d\n", orphan.UnreadFiles())

	// #4828: the best-effort federation token history.
	writeFederationHistoryMetrics(w)

	// ADR-027 §7: decisions a scope axis denied, by axis.
	writeScopeDeniedMetrics(w)

	// Gemini #1056 disposition 3a: per-config-manager reload-failure counters.
	// Non-zero ⇒ a manager hit a parse error on reload — either a periodic
	// WatchLoop tick or a post-write Reload whose error the handler discarded —
	// and is now serving stale last-good config; alert on a sustained increase().
	writeConfigReloadFailureMetrics(w)

	// Companion current-state gauge (0 ⇒ that manager's LAST reload failed and it
	// is serving stale config right now). It does not depend on the retry
	// cadence the counter's rate threshold does; alert on == 0.
	writeConfigReloadStateMetrics(w)

	// ADR-036 §5 (#2903): whether the generator container can judge writes
	// (every content-changing write answers 503 while it is 0).
	writePolicyAvailabilityMetrics(r.Context(), w)

	// #2913: async batch tasks whose work panicked (recovered, marked failed).
	writeAsyncTaskMetrics(w)

	// #2939 D3c: entries of tenant-api's conf.d copy the server cannot read
	// (every write answers 500 TENANT_STORE_FAULT while one is there).
	writeStoreUnreadableMetrics(w)

	// #3831 (#3832 decision 8): the built-in defaults table this binary's
	// write check and /effective were compiled with — the threshold-exporter
	// serves its own digest too, and the platform rule pack's
	// BuiltinDefaultsDigestMismatch compares both with the digest the pack
	// was generated from.
	writeBuiltinDefaultsInfo(w)

	// ADR-022 Layer 2 tripwire: 1 ⇒ --dev-bypass-auth is ON (LOCAL DEV ONLY).
	// MUST be 0 in production; alert if 1 outside a dev/compose environment.
	devBypass := 0
	if devBypassActive.Load() {
		devBypass = 1
	}
	_, _ = fmt.Fprintf(w, "# HELP tenant_api_dev_auth_bypass_active 1 if --dev-bypass-auth is enabled (LOCAL DEV ONLY; must be 0 in production).\n")
	_, _ = fmt.Fprintf(w, "# TYPE tenant_api_dev_auth_bypass_active gauge\n")
	_, _ = fmt.Fprintf(w, "tenant_api_dev_auth_bypass_active %d\n", devBypass)

	// ADR-027 §2: human-plane Unix socket liveness. Emitted ONLY when
	// --human-socket is configured (else the human plane doesn't exist and a 0
	// would be a false alarm). Updated by the Ready self-dial each probe: 1=the
	// UDS answered GET /health, 0=it did not. Alert on 0 (or absence-while-
	// expected) to catch a dead human plane the TCP-only kubelet probe can't see.
	if humanSocketConfigured.Load() {
		up := 0
		if humanSocketUp.Load() {
			up = 1
		}
		_, _ = fmt.Fprintf(w, "# HELP tenant_api_human_socket_up 1 if the human-plane Unix socket answered the readiness self-dial (ADR-027 §2; only present when --human-socket is set).\n")
		_, _ = fmt.Fprintf(w, "# TYPE tenant_api_human_socket_up gauge\n")
		_, _ = fmt.Fprintf(w, "tenant_api_human_socket_up %d\n", up)
	}

	// #632/#645: forge circuit breaker state per provider. 0=closed (healthy),
	// 1=half-open (probing recovery), 2=open (fast-failing — forge degraded).
	// Empty (no line emitted) in direct write mode where no forge client exists.
	// Alert: state == 2 for >2m ⇒ the forge (GitHub/GitLab) is down and writes
	// are being rejected with 503 FORGE_UNAVAILABLE.
	circuits := platform.CircuitSnapshot()
	if len(circuits) > 0 {
		_, _ = fmt.Fprintf(w, "# HELP tenant_api_forge_circuit_state Forge circuit breaker state (0=closed, 1=half-open, 2=open).\n")
		_, _ = fmt.Fprintf(w, "# TYPE tenant_api_forge_circuit_state gauge\n")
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

	// #646: count of tracked PRs/MRs in merge conflict at the last tracker
	// sync, per provider. Near-zero by construction (see platform
	// MergeableConflict docs); non-zero ⇒ an out-of-band edit broke a
	// tenant-api PR. Empty in direct write mode (no tracker).
	conflicts := platform.ConflictSnapshot()
	if len(conflicts) > 0 {
		_, _ = fmt.Fprintf(w, "# HELP tenant_api_forge_pr_conflicts Tracked PRs/MRs in merge conflict at the last tracker sync.\n")
		_, _ = fmt.Fprintf(w, "# TYPE tenant_api_forge_pr_conflicts gauge\n")
		cprov := make([]string, 0, len(conflicts))
		for p := range conflicts {
			cprov = append(cprov, p)
		}
		sort.Strings(cprov)
		for _, provider := range cprov {
			_, _ = fmt.Fprintf(w, "tenant_api_forge_pr_conflicts{provider=%q} %d\n", provider, conflicts[provider])
		}
	}

	// #143: number of currently-connected SSE (/api/v1/events) clients. Each is
	// one serving goroutine; a steadily-climbing value under steady client
	// count signals the goroutine leak this gauge exists to detect. Omitted
	// when no hub has been constructed (ok=false).
	if sseClients, ok := ws.ClientCountSnapshot(); ok {
		_, _ = fmt.Fprintf(w, "# HELP tenant_api_sse_clients Currently-connected SSE (/api/v1/events) clients.\n")
		_, _ = fmt.Fprintf(w, "# TYPE tenant_api_sse_clients gauge\n")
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
	_, _ = fmt.Fprintf(w, "# HELP tenant_api_builtin_defaults_info The built-in defaults table this tenant-api was compiled with (#3832): the default-armed thresholds and their platform values its write check and /effective lay under the root _defaults.yaml. Info metric, always 1; digest names the table. The threshold-exporter serves its own as da_config_builtin_defaults_info; the platform rule pack fires BuiltinDefaultsDigestMismatch while it differs from the pack's.\n")
	_, _ = fmt.Fprintf(w, "# TYPE tenant_api_builtin_defaults_info gauge\n")
	_, _ = fmt.Fprintf(w, "tenant_api_builtin_defaults_info{digest=%q} 1\n", cfg.BuiltinDefaultsDigest())
}
