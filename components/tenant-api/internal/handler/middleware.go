package handler

// ============================================================
// HTTP middleware for the tenant-api request chain:
//
//   * RequestID — gives each request a fresh random id, in the
//                       context (chi's key) and in the `X-Request-ID`
//                       response header, so callers can correlate to logs.
//   * SlogRequestLogger — one structured slog line per request
//                       (method, path, status, latency, request_id).
//
// The per-caller sliding-window rate limiter (RateLimit / rateLimiter)
// lives in rate_limiter.go; the request-body size config
// (DefaultMaxBodyBytes / MaxBodyBytesFromEnv) is at the bottom of this
// file. Both are deliberately homegrown (no new module dependency) so
// the tenant-api go.mod surface stays minimal.
// ============================================================

import (
	"context"
	"crypto/rand"
	"log/slog"
	"net/http"
	"strconv"
	"strings"
	"time"

	"github.com/go-chi/chi/v5/middleware"
	"github.com/vencil/tenant-api/internal/rbac"
)

// ─────────────────────────────────────────────────────────────────
// Request ID echoing
// ─────────────────────────────────────────────────────────────────

// RequestID gives each request its id (#4798): a fresh random value, put in
// the context under chi's middleware.RequestIDKey — so middleware.GetReqID,
// the request log and every error envelope's request_id read it — and in the
// `X-Request-ID` response header, so a caller can quote it in a support
// request.
//
// ⛔ It never reads the request's X-Request-ID. chi's middleware.RequestID
// adopted that header as the id — the first of two lines, of any length,
// whatever it held — so a caller chose the id under which its requests were
// logged, and could reuse another request's. Its own ids carried the pod's
// hostname besides. It is not mounted (forbidigo refuses it), and a caller's
// correlation id belongs in its own log beside the id this answers with.
func RequestID(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		id := rand.Text()
		w.Header().Set("X-Request-ID", id)
		next.ServeHTTP(w, r.WithContext(context.WithValue(r.Context(), middleware.RequestIDKey, id)))
	})
}

// SlogRequestLogger emits one structured slog line per request, in
// the same shape chi's text-based middleware.Logger does (method,
// path, status, latency) but as JSON with the request_id
// RequestID minted attached. PR-10/11: replaces middleware.Logger so request lines
// land on the same structured pipeline as gitops / config / tracker
// logs.
//
// 5xx responses are logged at WARN; everything else at INFO.
// Mount AFTER RequestID so request_id is available in
// the context.
func SlogRequestLogger(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		start := time.Now()
		ww := middleware.NewWrapResponseWriter(w, r.ProtoMajor)
		next.ServeHTTP(ww, r)

		latencyMs := float64(time.Since(start).Microseconds()) / 1000.0
		attrs := []any{
			"request_id", middleware.GetReqID(r.Context()),
			"method", r.Method,
			"path", RoutingPath(r),
			"status", ww.Status(),
			"bytes", ww.BytesWritten(),
			"latency_ms", latencyMs,
			"remote", r.RemoteAddr,
		}
		// The caller ResolveIdentity attached (UDS plane only; ADR-027 §2) —
		// never a header, which on the TCP plane anyone could set.
		if p := rbac.RequestPrincipal(r); p != nil && p.Email != "" {
			attrs = append(attrs, "caller", p.Email)
		}

		switch {
		case ww.Status() >= 500:
			slog.Warn("request", attrs...)
		default:
			slog.Info("request", attrs...)
		}
	})
}

// ─────────────────────────────────────────────────────────────────
// Request body size limit (issue #144)
// ─────────────────────────────────────────────────────────────────

// DefaultMaxBodyBytes is the request-body cap (d.MaxBody()) for the
// non-batch write handlers. Every handler, federation included, reads
// its body through the request_body helpers, which answer a body over
// its cap with 413 PAYLOAD_TOO_LARGE and never act on a truncated
// prefix (#2778): readLimitedBody / ReadLimitedBody under this cap,
// the batch endpoints readBodyWithin under their own, tighter cap
// (below), recipe preview readBodyCapped under
// recipepreview.MaxRequestBytes. forbidigo keeps any other read of
// r.Body out of internal/handler (.golangci.yml, #2778). 1 MiB
// fits even the largest realistic tenant YAML (deeply-nested rule
// pack with hundreds of thresholds) with order-of-magnitude
// headroom, while keeping a single oversize POST from holding
// 100 MB in memory long enough to OOM the pod. Operators tuning
// for atypical payloads override via `TA_MAX_BODY_BYTES`.
const DefaultMaxBodyBytes int64 = 1 << 20

// DefaultMaxBatchBodyBytes is the request-body cap for the BATCH write endpoints
// (POST /tenants/batch, POST /groups/{id}/batch), which before #1722 read their
// body with a bare json.NewDecoder and so had no cap at all — DefaultMaxBodyBytes
// only ever reached handlers calling readLimitedBody, and there is no body-size
// middleware.
//
// It is tighter than DefaultMaxBodyBytes because the cost profile differs in
// kind: WritePRBatch takes the single-writer token FIRST and then validates every
// op TWICE inside it, and GroupBatch applies one patch to EVERY member — so an
// oversize batch body delays every OTHER tenant's write, not just its sender's.
//
// ⛔ NO CAP HERE BOUNDS THE PRODUCT. Cost is (ops) x (per-document parse cost);
// this bounds the first factor and TA_MAX_TENANT_DOC_BYTES the second, so a
// request at the 1000-op ceiling with each document just under that cap
// satisfies both and still occupies the write plane for minutes — tracked
// separately, and it needs a new policy number rather than a tighter byte cap.
//
// The pre-merge bound that byte caps genuinely could not express — patch key
// count, which mergePatchYAML is quadratic in, inside the lock, before either
// byte gate — IS closed: BatchOperation.Patch and GroupBatchRequest.Patch both
// carry `validate:"max=1000"`.
//
// ⚠️ No wall-clock figure is quoted here on purpose: it cannot be verified
// mechanically and rots. Run gitops' BenchmarkValidateAtCap for the per-document
// half. Sizing against real batches is asserted by
// TestRealisticBulkBatchFitsTheBudget — including the counter-example: the
// key-count and per-key length limits still leave a batch whose every field is
// legal free to exceed this budget and get a 413.
// Override via `TA_MAX_BATCH_BODY_BYTES`.
const DefaultMaxBatchBodyBytes int64 = 256 << 10

// MaxBatchBodyBytesFromEnv reads `TA_MAX_BATCH_BODY_BYTES`, mirroring
// MaxBodyBytesFromEnv exactly (strict full-string parse; "0"/negative/
// unparseable → default + malformed=true so the caller can WARN at startup).
func MaxBatchBodyBytesFromEnv(envValue string) (n int64, malformed bool) {
	v := strings.TrimSpace(envValue)
	if v == "" {
		return DefaultMaxBatchBodyBytes, false
	}
	parsed, err := strconv.ParseInt(v, 10, 64)
	if err != nil || parsed <= 0 {
		return DefaultMaxBatchBodyBytes, true
	}
	return parsed, false
}

// MaxBodyBytesFromEnv reads `TA_MAX_BODY_BYTES` and returns
// (bytes, malformed). Mirrors RateLimitConfigFromEnv: returns the
// default fallback on any out-of-range / unparseable input AND
// flags malformed so the caller can WARN at startup. Zero is NOT
// a valid value — a 0-byte cap would reject every write and is
// almost certainly a config error, so it's treated as malformed.
//
// Recognised values:
//   - empty / absent → 1<<20 (default), malformed=false
//   - any positive integer → that integer, malformed=false
//   - "0", negative, or unparseable → default, **malformed=true**
func MaxBodyBytesFromEnv(envValue string) (n int64, malformed bool) {
	v := strings.TrimSpace(envValue)
	if v == "" {
		return DefaultMaxBodyBytes, false
	}
	// #795 F4: strict full-string parse (see RateLimitConfigFromEnv) — Sscanf
	// accepted numeric prefixes like "1048576x", silently using a wrong cap.
	parsed, err := strconv.ParseInt(v, 10, 64)
	if err != nil || parsed <= 0 {
		return DefaultMaxBodyBytes, true
	}
	return parsed, false
}
