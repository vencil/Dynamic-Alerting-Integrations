package main

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"testing"
)

// TestRouters_RequestIDIsNeverTheCallers (#4798): through each router as
// built — the API router and the TCP probe/metrics router — a caller's
// X-Request-ID is neither the id the response names nor the request_id in
// its error envelope, and the two name one id. This holds whatever mounts
// the id, so it holds a hand-written middleware to the rule as well as
// chi's middleware.RequestID (which forbidigo also refuses).
func TestRouters_RequestIDIsNeverTheCallers(t *testing.T) {
	t.Parallel()
	const probe = "probe-4798"
	for name, r := range map[string]http.Handler{
		"api": buildRouterAllRoutes(t),
		"tcp": newTCPRouter(t),
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			req := httptest.NewRequest(http.MethodGet, "/no-such-route-4798", nil)
			req.Header.Set("X-Request-ID", probe)
			rec := httptest.NewRecorder()
			r.ServeHTTP(rec, req)
			var env struct {
				RequestID string `json:"request_id"`
			}
			if err := json.Unmarshal(rec.Body.Bytes(), &env); err != nil {
				t.Fatalf("status %d: not an error envelope: %v: %s", rec.Code, err, rec.Body.String())
			}
			hdr := rec.Header().Get("X-Request-ID")
			if hdr == "" || hdr == probe || env.RequestID != hdr {
				t.Errorf("X-Request-ID %q, envelope request_id %q; want one fresh id in both, never %q", hdr, env.RequestID, probe)
			}
		})
	}
}
