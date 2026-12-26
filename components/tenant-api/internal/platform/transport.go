package platform

import (
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"log/slog"
	"net/http"
	"strings"
	"time"
)

// NewHTTPClient builds an outbound HTTP client with the given timeout over an
// ISOLATED transport. Used by the GitHub/GitLab forge clients and the
// federation fedpolicy queriers — anything that talks to an external endpoint
// and runs alongside httptest-based parallel tests.
//
// The transport is a clone of http.DefaultTransport rather than the shared
// singleton (the previous `&http.Client{Timeout: ...}` left Transport nil,
// which falls back to http.DefaultTransport). Sharing the default lets any
// other code path that flushes its idle-connection pool reach in under an
// in-flight request — notably httptest.Server.Close(), which calls
// http.DefaultTransport.CloseIdleConnections(). Under the nightly
// `-race -count=10` run that surfaced as a flaky
// "transport connection broken: CloseIdleConnections called" error when
// parallel subtests closed their servers concurrently (#932). A per-client
// pool removes that cross-talk and lets each caller own its connection-reuse
// policy.
//
// WARNING: each call allocates a fresh *http.Transport, which owns a
// connection pool and background goroutines that live until IdleConnTimeout
// (~90s). Construct ONE per long-lived dependency at startup (as the forge
// clients and fedpolicy validators do) — never per-request/per-tenant in a hot
// path, or idle connections and goroutines accumulate into FD/goroutine leaks.
// A short-lived caller must call c.Transport.(*http.Transport).CloseIdleConnections()
// when done.
func NewHTTPClient(timeout time.Duration) *http.Client {
	return &http.Client{
		Timeout:   timeout,
		Transport: http.DefaultTransport.(*http.Transport).Clone(),
	}
}

// MaxListPages caps how many pages a forge client's open-PR/MR listing
// fetches (× per_page=100 → at most 1000 entries), so a misbehaving forge
// that keeps advertising another page cannot spin the loop indefinitely.
// Both forge clients read this one constant.
const MaxListPages = 10

// forgeRequestTimeout is the per-request timeout of a forge transport's HTTP
// client.
const forgeRequestTimeout = 30 * time.Second

// ForgeTransport is the HTTP chokepoint of a forge (GitHub/GitLab) REST
// client: every request goes through Breaker, then through one authenticated
// JSON round-trip (see jsonRoundTrip for the error contract).
//
// Name is the canonical provider name ("GitHub"/"GitLab") carried on APIError
// and lowercased into the non-2xx log message. Auth sets the provider's
// auth/Accept headers on each request. BaseURL has no trailing slash; request
// paths start with "/".
type ForgeTransport struct {
	HTTP    *http.Client
	Name    string
	BaseURL string
	Breaker *CircuitBreaker
	Auth    func(http.Header)
}

// NewForgeTransport builds the transport a forge client uses: an isolated HTTP
// client (NewHTTPClient) with a 30s timeout, and a circuit breaker registered
// under strings.ToLower(name). The breaker's provider label must be the
// lowercase tag the PollingTracker for the same forge uses ("github" /
// "gitlab"), so the tenant_api_forge_circuit_state and
// tenant_api_forge_pr_conflicts metrics carry the same {provider} value.
func NewForgeTransport(name, baseURL string, auth func(http.Header)) *ForgeTransport {
	return &ForgeTransport{
		HTTP:    NewHTTPClient(forgeRequestTimeout),
		Name:    name,
		BaseURL: baseURL,
		Breaker: NewCircuitBreaker(strings.ToLower(name)),
		Auth:    auth,
	}
}

// Do performs one request through the circuit breaker and returns the
// response body and headers. When the breaker is open it returns
// ErrCircuitOpen without dialing the forge, so a degraded forge yields an
// immediate 503 instead of a 30s hang per request. A non-2xx response is a
// *APIError carrying only the status code; 4xx responses (except a flagged
// rate limit) do not trip the breaker (see isForgeDegradation). The body and
// headers of a non-2xx response are returned alongside its error, for the forge
// client to tell refusals apart; it must not put the body in what it returns.
func (t *ForgeTransport) Do(method, path string, body any) ([]byte, http.Header, error) {
	return t.Breaker.Execute(func() ([]byte, http.Header, error) {
		return jsonRoundTrip(t.HTTP, t.Name, t.BaseURL, method, path, body, t.Auth)
	})
}

// jsonRoundTrip performs one authenticated JSON request against a forge REST
// API and returns the response body and headers:
//
//   - JSON body marshaling (nil body → no body, no Content-Type).
//   - The no-leak error contract: a non-2xx response becomes a *APIError carrying
//     ONLY the status code; the full upstream body is logged for debugging but is
//     never part of the error, so forge error details don't leak through the API. The
//     body itself is returned next to the error, for the forge client only.
//   - TRK-319 rate-limit detection (a 403/429 secondary rate limit is flagged so
//     the circuit breaker treats it as forge degradation, not a permission error).
//
// setAuth applies the provider-specific auth/Accept headers; provider is the
// canonical forge name ("GitHub"/"GitLab") used in the APIError and the log line.
// ForgeTransport.Do wraps this call in the circuit breaker, so the breaker sees
// ErrCircuitOpen vs APIError as returned here.
func jsonRoundTrip(httpClient *http.Client, provider, baseURL, method, path string, body any, setAuth func(http.Header)) ([]byte, http.Header, error) {
	var bodyReader io.Reader
	if body != nil {
		jsonBody, err := json.Marshal(body)
		if err != nil {
			return nil, nil, fmt.Errorf("marshal body: %w", err)
		}
		bodyReader = bytes.NewReader(jsonBody)
	}

	req, err := http.NewRequest(method, baseURL+path, bodyReader)
	if err != nil {
		return nil, nil, fmt.Errorf("create request: %w", err)
	}

	setAuth(req.Header)
	if body != nil {
		req.Header.Set("Content-Type", "application/json")
	}

	resp, err := httpClient.Do(req)
	if err != nil {
		return nil, nil, fmt.Errorf("http request: %w", err)
	}
	defer func() { _ = resp.Body.Close() }()

	respBody, err := io.ReadAll(resp.Body)
	if err != nil {
		return nil, nil, fmt.Errorf("read response: %w", err)
	}

	if resp.StatusCode >= 400 {
		// Sanitize: log the full response for debugging but expose only the status
		// code to callers, so internal forge error details never leak to API consumers.
		slog.Warn(strings.ToLower(provider)+" API non-2xx",
			"method", method, "path", path, "status", resp.StatusCode, "body", string(respBody))
		apiErr := &APIError{
			Provider: provider, Method: method, Path: path, StatusCode: resp.StatusCode,
		}
		if limited, retryAfter := DetectRateLimit(resp.StatusCode, resp.Header, respBody); limited {
			apiErr.RateLimited = true
			apiErr.RetryAfter = retryAfter
		}
		return respBody, resp.Header, apiErr
	}
	return respBody, resp.Header, nil
}
