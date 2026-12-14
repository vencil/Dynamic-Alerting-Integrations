package main

// #4831: a browser's cross-origin request with an unsafe method is refused
// before anything reads it (handler.CrossOriginProtection, net/http's
// CrossOriginProtection). These tests drive the production router.

import (
	"bytes"
	"encoding/json"
	"log"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"regexp"
	"strings"
	"sync/atomic"
	"testing"

	"github.com/go-chi/chi/v5"
	"github.com/vencil/tenant-api/internal/errcode"
	"github.com/vencil/tenant-api/internal/federation/token"
	"github.com/vencil/tenant-api/internal/handler"
	"github.com/vencil/tenant-api/internal/rbac"
)

// crossSiteHeaders are the two ways a browser says a request is not from the
// page's own origin: Sec-Fetch-Site (every current browser), and, without
// it, an Origin whose host is not the request's.
var crossSiteHeaders = map[string]map[string]string{
	"Sec-Fetch-Site: cross-site": {"Sec-Fetch-Site": "cross-site", "Origin": "https://evil.example"},
	// A sibling subdomain: SameSite=lax still sends the session cookie.
	"Sec-Fetch-Site: same-site": {"Sec-Fetch-Site": "same-site", "Origin": "https://other.example.com"},
	"Origin of another host":    {"Origin": "https://evil.example"},
	// A value net/http does not know is refused too.
	"Sec-Fetch-Site: unknown": {"Sec-Fetch-Site": "cross-origin"},
}

// wantCrossOriginRefused requires the 403 envelope with CROSS_ORIGIN_REFUSED.
func wantCrossOriginRefused(t *testing.T, what string, w *httptest.ResponseRecorder) {
	t.Helper()
	var env struct {
		Code      string `json:"code"`
		RequestID string `json:"request_id"`
	}
	_ = json.Unmarshal(w.Body.Bytes(), &env)
	if w.Code != http.StatusForbidden || env.Code != string(errcode.CrossOriginRefused) || env.RequestID == "" {
		t.Errorf("%s: %d %s, want 403 %s with a request_id", what, w.Code, w.Body.String(), errcode.CrossOriginRefused)
	}
}

var routeParam = regexp.MustCompile(`\{[^}]*\}`)

// Every route with an unsafe method is behind the refusal — read from the
// route table, so a route added later is covered without being listed — on
// the router as deployed and on the dev-bypass router (try-local, where no
// cookie is needed at all).
func TestCrossOrigin_EveryUnsafeRouteRefusesABrowsersCrossOriginRequest(t *testing.T) {
	t.Parallel()
	for _, devBypass := range []bool{false, true} {
		rbacMgr, err := rbac.NewManager("", nil)
		if err != nil {
			t.Fatal(err)
		}
		r := buildRouter(routerDeps{
			Deps:            &handler.Deps{RBAC: rbacMgr, Federation: &token.Manager{}, PRTracker: routeStubTracker{}},
			RBAC:            rbacMgr,
			Events:          func(http.ResponseWriter, *http.Request) {},
			RateLimit:       func(next http.Handler) http.Handler { return next },
			DevBypass:       devBypass,
			DevBypassEmail:  "dev@example.com",
			DevBypassGroups: "admins",
		})
		n := 0
		walkErr := chi.Walk(r, func(method, route string, _ http.Handler, _ ...func(http.Handler) http.Handler) error {
			switch method {
			case http.MethodGet, http.MethodHead, http.MethodOptions:
				return nil
			}
			n++
			path := strings.ReplaceAll(routeParam.ReplaceAllString(route, "x"), "*", "x")
			for name, hdr := range crossSiteHeaders {
				req := httptest.NewRequest(method, path, strings.NewReader(`{}`))
				req.Header.Set("Content-Type", "application/json")
				for k, v := range hdr {
					req.Header.Set(k, v)
				}
				w := httptest.NewRecorder()
				r.ServeHTTP(w, req)
				wantCrossOriginRefused(t, method+" "+route+" ("+name+", dev bypass "+map[bool]string{true: "on", false: "off"}[devBypass]+")", w)
			}
			return nil
		})
		if walkErr != nil {
			t.Fatalf("chi.Walk: %v", walkErr)
		}
		if n == 0 {
			t.Fatal("chi.Walk found no unsafe-method route")
		}
	}
}

// What passes: the same origin, a navigation the user started (none), a
// request with neither header (not a browser: curl, da-tools), an Origin of
// the request's own host, and a GET from anywhere. What a refused request
// would have done is not done.
func TestCrossOrigin_RefusesOnlyABrowsersCrossOriginWrite(t *testing.T) {
	t.Parallel()
	const group = "/api/v1/groups/g-alpha-one"
	for name := range crossSiteHeaders {
		f := newGateFixture(t, anyTenantRBACYAML)
		wantCrossOriginRefused(t, "DELETE a group, "+name, f.send(t, adminCaller, http.MethodDelete, group, "", crossSiteHeaders[name]))
		if w := f.do(t, adminCaller, http.MethodGet, group, ""); w.Code != http.StatusOK {
			t.Errorf("%s: the refused DELETE deleted the group: GET %d %s", name, w.Code, w.Body.String())
		}
	}
	// A cross-site GET is a read: CrossOriginProtection leaves it to the
	// same-origin policy (the answer is not readable without CORS).
	f := newGateFixture(t, anyTenantRBACYAML)
	if w := f.send(t, adminCaller, http.MethodGet, group, "", crossSiteHeaders["Sec-Fetch-Site: cross-site"]); w.Code != http.StatusOK {
		t.Errorf("cross-site GET: %d %s, want 200", w.Code, w.Body.String())
	}
	for name, hdr := range map[string]map[string]string{
		"same-origin":        {"Sec-Fetch-Site": "same-origin", "Origin": "https://example.com"},
		"none":               {"Sec-Fetch-Site": "none"},
		"neither header":     nil,
		"Origin of the host": {"Origin": "http://example.com"}, // httptest's Host is example.com
	} {
		f := newGateFixture(t, anyTenantRBACYAML)
		if w := f.send(t, adminCaller, http.MethodDelete, group, "", hdr); w.Code != http.StatusOK && w.Code != http.StatusNoContent {
			t.Errorf("DELETE a group, %s: %d %s, want it deleted", name, w.Code, w.Body.String())
		}
	}
}

// try-local's dev bypass needs no cookie: any page could drive it. The
// bypass identity reaches the handler when the request is not a browser's,
// and a browser's cross-origin request is refused all the same.
func TestCrossOrigin_DevBypassRouterRefusesToo(t *testing.T) {
	t.Parallel()
	const backfill = "/api/v1/federation/accounts/backfill"
	f := newGateFixtureWith(t, anyTenantRBACYAML, routerDeps{DevBypass: true, DevBypassEmail: "dev@example.com", DevBypassGroups: "admins"})
	nobody := func(method, path string, hdr map[string]string) *httptest.ResponseRecorder {
		req := httptest.NewRequest(method, path, nil)
		req.Host = "localhost:8080" // the dev bypass serves only a loopback Host (#4842)
		for k, v := range hdr {
			req.Header.Set(k, v)
		}
		w := httptest.NewRecorder()
		f.router.ServeHTTP(w, req)
		return w
	}
	wantCrossOriginRefused(t, "dev bypass, cross-site backfill", nobody(http.MethodPost, backfill, crossSiteHeaders["Sec-Fetch-Site: cross-site"]))
	// Past the route gate and the handler's platform-admin bar: the fixture
	// configures no logs federation.
	if w := nobody(http.MethodPost, backfill, nil); !strings.Contains(w.Body.String(), string(errcode.FederationNotConfigured)) {
		t.Errorf("dev bypass, backfill without browser headers: %d %s, want it to reach the handler (%s)",
			w.Code, w.Body.String(), errcode.FederationNotConfigured)
	}
}

// A refusal is an answer like any other: in the request log and counted as
// an error. It is answered before the rate limiter, so a cross-origin page
// cannot spend a caller's budget. Not parallel: it swaps the default logger
// and reads the process-wide counters, and the parallel tests wait until it
// is done.
func TestCrossOrigin_RefusalIsLoggedAndCounted(t *testing.T) { //nolint:paralleltest // see above
	var limited atomic.Int32
	f := newGateFixtureWith(t, anyTenantRBACYAML, routerDeps{RateLimit: func(next http.Handler) http.Handler {
		return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			limited.Add(1)
			next.ServeHTTP(w, r)
		})
	}})
	errorsTotal := func() string {
		w := f.do(t, adminCaller, http.MethodGet, "/metrics", "")
		return regexp.MustCompile(`(?m)^tenant_api_errors_total (\d+)$`).FindStringSubmatch(w.Body.String())[1]
	}
	before := errorsTotal()

	// slog.SetDefault also points the log package at the new handler, and
	// setting the previous default back does not undo that: restore both.
	var logged bytes.Buffer
	prev, prevOut, prevFlags := slog.Default(), log.Writer(), log.Flags()
	t.Cleanup(func() {
		slog.SetDefault(prev)
		log.SetOutput(prevOut)
		log.SetFlags(prevFlags)
	})
	slog.SetDefault(slog.New(slog.NewJSONHandler(&logged, nil)))
	w := f.send(t, adminCaller, http.MethodPost, "/api/v1/federation/accounts/backfill", "", crossSiteHeaders["Sec-Fetch-Site: cross-site"])
	wantCrossOriginRefused(t, "cross-site backfill", w)
	if n := limited.Load(); n != 1 { // the /metrics read above
		t.Errorf("the rate limiter saw %d requests, want 1: the refusal reached it", n)
	}

	if !strings.Contains(logged.String(), `"status":403`) || !strings.Contains(logged.String(), w.Header().Get("X-Request-ID")) {
		t.Errorf("the refusal is not in the request log under its request_id: %s", logged.String())
	}
	if after := errorsTotal(); after == before {
		t.Errorf("tenant_api_errors_total stayed %s: the refusal was not counted", after)
	}
}
