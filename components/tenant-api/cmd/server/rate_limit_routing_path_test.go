package main

import (
	"net/http"
	"net/http/httptest"
	"testing"

	"github.com/vencil/tenant-api/internal/handler"
	"github.com/vencil/tenant-api/internal/rbac"
)

// TestRateLimit_ProbeExemptionFollowsTheRoute is #4799 through the production
// router: the probe exemption covers only the requests a probe route answers —
// a GET with no query that chi routes to it. "/metric%73" decodes to
// "/metrics" but chi routes it on its escaped path and answers 404; another
// method is a 405 (HEAD included: the probes are GET routes); a query naming
// a parameter is a 400, and "?&&", naming none, is answered. Each is charged,
// so at one request a minute the second is a 429.
func TestRateLimit_ProbeExemptionFollowsTheRoute(t *testing.T) {
	t.Parallel()
	router := func(t *testing.T) http.Handler {
		t.Helper()
		rbacMgr, err := rbac.NewManager("", nil)
		if err != nil {
			t.Fatalf("rbac.NewManager: %v", err)
		}
		cfg := handler.DefaultRateLimit()
		cfg.RequestsPerMinute = 1
		stop := make(chan struct{})
		t.Cleanup(func() { close(stop) })
		rl, _ := handler.RateLimit(cfg, stop)
		return buildRouter(routerDeps{
			Deps:      &handler.Deps{RBAC: rbacMgr},
			RBAC:      rbacMgr,
			Events:    func(http.ResponseWriter, *http.Request) {},
			RateLimit: rl,
		})
	}
	send := func(h http.Handler, method, target string) int {
		req := httptest.NewRequest(method, target, nil)
		rec := httptest.NewRecorder()
		h.ServeHTTP(rec, req)
		return rec.Code
	}

	for _, tc := range []struct {
		method, target string
		first          int
	}{
		{http.MethodGet, "/metric%73", http.StatusNotFound},
		{http.MethodGet, "/heal%74h", http.StatusNotFound},
		{http.MethodPost, "/metrics", http.StatusMethodNotAllowed},
		{http.MethodDelete, "/health", http.StatusMethodNotAllowed},
		{http.MethodHead, "/health", http.StatusMethodNotAllowed},
		{http.MethodGet, "/metrics?x=1", http.StatusBadRequest},
		// A query that names no parameter is answered, and still counted:
		// the exemption is "no query", not "no parameter".
		{http.MethodGet, "/metrics?&&", http.StatusOK},
	} {
		t.Run(tc.method+" "+tc.target+" is charged", func(t *testing.T) {
			t.Parallel()
			h := router(t)
			if got := send(h, tc.method, tc.target); got != tc.first {
				t.Fatalf("first %s %s: status %d, want %d", tc.method, tc.target, got, tc.first)
			}
			if got := send(h, tc.method, tc.target); got != http.StatusTooManyRequests {
				t.Errorf("second %s %s: status %d, want 429 — the request was exempt from the limiter", tc.method, tc.target, got)
			}
		})
	}

	t.Run("probes stay exempt", func(t *testing.T) {
		t.Parallel()
		h := router(t)
		for i := 0; i < 3; i++ {
			for _, target := range []string{"/health", "/metrics"} {
				if got := send(h, http.MethodGet, target); got != http.StatusOK {
					t.Fatalf("GET %s #%d: status %d, want 200 — a probe was charged", target, i+1, got)
				}
			}
		}
	})
}
