package main

import (
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/go-chi/chi/v5"
	"github.com/vencil/tenant-api/internal/errcode"
	"github.com/vencil/tenant-api/internal/federation/token"
	"github.com/vencil/tenant-api/internal/handler"
	"github.com/vencil/tenant-api/internal/rbac"
)

// devBypassRouter is the router try-local runs: the dev bypass on, its
// group allowed everything.
func devBypassRouter(t *testing.T) chi.Router {
	t.Helper()
	rbacMgr, err := rbac.NewManager("", nil)
	if err != nil {
		t.Fatal(err)
	}
	return buildRouter(routerDeps{
		Deps:            &handler.Deps{RBAC: rbacMgr, Federation: &token.Manager{}, PRTracker: routeStubTracker{}},
		RBAC:            rbacMgr,
		Events:          func(http.ResponseWriter, *http.Request) {},
		RateLimit:       func(next http.Handler) http.Handler { return next },
		DevBypass:       true,
		DevBypassEmail:  "dev@example.com",
		DevBypassGroups: "admins",
	})
}

// DNS rebinding against try-local: a page on a name the attacker re-points
// at 127.0.0.1 is same-origin with the API, and the dev bypass needs no
// cookie. Its requests name the attacker's host, and no route, read or
// write, answers them as the dev identity: each is turned away as a caller
// without one.
func TestDevBypass_EveryRouteRefusesANonLoopbackHost(t *testing.T) {
	t.Parallel()
	r := devBypassRouter(t)
	n := 0
	walkErr := chi.Walk(r, func(method, route string, _ http.Handler, _ ...func(http.Handler) http.Handler) error {
		if !strings.HasPrefix(route, "/api/v1/") {
			return nil
		}
		n++
		path := strings.ReplaceAll(routeParam.ReplaceAllString(route, "x"), "*", "x")
		for _, host := range []string{"rebind.attacker.example:8080", "127.0.0.1.nip.io:8080"} {
			req := httptest.NewRequest(method, path, strings.NewReader(`{}`))
			req.Host = host
			req.Header.Set("Content-Type", "application/json")
			// What a rebound page's fetch sends: it is same-origin.
			req.Header.Set("Sec-Fetch-Site", "same-origin")
			req.Header.Set("X-Forwarded-Host", "localhost")
			w := httptest.NewRecorder()
			r.ServeHTTP(w, req)
			if w.Code != http.StatusUnauthorized || !strings.Contains(w.Body.String(), string(errcode.Unauthorized)) {
				t.Errorf("%s %s, Host %s: %d %s, want 401 %s", method, route, host, w.Code, w.Body.String(), errcode.Unauthorized)
			}
		}
		return nil
	})
	if walkErr != nil {
		t.Fatalf("chi.Walk: %v", walkErr)
	}
	if n == 0 {
		t.Fatal("chi.Walk found no /api/v1 route")
	}
}

// The same router still serves its own machine: the bypass is what
// try-local is for.
func TestDevBypass_LoopbackHostGetsTheDevIdentity(t *testing.T) {
	t.Parallel()
	r := devBypassRouter(t)
	for _, host := range []string{"localhost:8080", "127.0.0.1:8080", "[::1]:8080"} {
		req := httptest.NewRequest(http.MethodGet, "/api/v1/me", nil)
		req.Host = host
		w := httptest.NewRecorder()
		r.ServeHTTP(w, req)
		if w.Code != http.StatusOK || !strings.Contains(w.Body.String(), "dev@example.com") {
			t.Errorf("GET /api/v1/me, Host %s: %d %s, want 200 as dev@example.com", host, w.Code, w.Body.String())
		}
	}
}
