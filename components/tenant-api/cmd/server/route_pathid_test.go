package main

// Every route with {id} declares what the id names (handler.AcceptPathID),
// so the id is decoded once and checked once, before the gate and the
// handler — not by whichever check each handler picked, or none.

import (
	"context"
	"net/http"
	"net/http/httptest"
	"regexp"
	"sort"
	"strings"
	"testing"

	"github.com/go-chi/chi/v5"

	"github.com/vencil/tenant-api/internal/handler"
)

// runWithID runs one middleware alone, with chi having matched {id} as raw on
// the escaped path (RawPath set), as it does for a path Go would escape
// otherwise.
func runWithID(mw func(http.Handler) http.Handler, raw string) (reached bool, rec *httptest.ResponseRecorder) {
	rctx := chi.NewRouteContext()
	rctx.URLParams.Add("id", raw)
	req := httptest.NewRequest(http.MethodGet, "/x", nil)
	req.URL.RawPath = "/x/" + raw
	req = req.WithContext(context.WithValue(req.Context(), chi.RouteCtxKey, rctx))
	rec = httptest.NewRecorder()
	mw(http.HandlerFunc(func(http.ResponseWriter, *http.Request) { reached = true })).ServeHTTP(rec, req)
	return reached, rec
}

// pathIDKind tells AcceptPathID by what it does — its closures carry no
// identity chi.Walk could compare — and which kind it was given. ok is false
// for any other middleware: only AcceptPathID refuses an id that does not
// decode, with its own message.
func pathIDKind(mw func(http.Handler) http.Handler) (kind handler.IDKind, ok bool) {
	if reached, rec := runWithID(mw, "%zz"); reached || !strings.Contains(rec.Body.String(), "path id does not decode") {
		return 0, false
	}
	reached, rec := runWithID(mw, "A_B")
	switch {
	case reached:
		if other, _ := runWithID(mw, "_defaults"); other {
			return handler.Opaque, true
		}
		return handler.TenantRead, true
	case strings.Contains(rec.Body.String(), "group ID"):
		return handler.Group, true
	case strings.Contains(rec.Body.String(), "view ID"):
		return handler.View, true
	default:
		return handler.TenantWrite, true
	}
}

// pathIDDeclarations maps "METHOD route" to the kind its {id} was declared
// with, failing on an {id} route with no declaration or two, and on a route
// without {id} that declares one. Only the route's own middlewares run (see
// queryDeclarations).
func pathIDDeclarations(t *testing.T, r chi.Routes) map[string]handler.IDKind {
	t.Helper()
	shared := len(r.Middlewares())
	out := map[string]handler.IDKind{}
	var bad []string
	walkErr := chi.Walk(r, func(method, route string, _ http.Handler, mws ...func(http.Handler) http.Handler) error {
		key := method + " " + route
		var kinds []handler.IDKind
		for _, mw := range mws[shared:] {
			if k, ok := pathIDKind(mw); ok {
				kinds = append(kinds, k)
			}
		}
		hasID := strings.Contains(route, "{id}")
		switch {
		case hasID && len(kinds) == 0:
			bad = append(bad, key+": {id} route without handler.AcceptPathID")
		case len(kinds) > 1:
			bad = append(bad, key+": more than one handler.AcceptPathID")
		case !hasID && len(kinds) == 1:
			bad = append(bad, key+": handler.AcceptPathID on a route without {id}")
		case hasID:
			out[key] = kinds[0]
		}
		return nil
	})
	if walkErr != nil {
		t.Fatalf("chi.Walk: %v", walkErr)
	}
	sort.Strings(bad)
	if len(bad) > 0 {
		t.Errorf("declare what each {id} names, once, where the route is registered:\n  %s", strings.Join(bad, "\n  "))
	}
	return out
}

// TestEveryIDRouteDeclaresItsKind pins the kind of every {id} route. The
// table is written per route on purpose, not derived from the method or the
// gate: /diff and /validate are POSTs that check a write; the federation
// PUTs sit behind a read gate (their admin check is in the handler) and
// write; /recipe-preview is a POST that reads.
func TestEveryIDRouteDeclaresItsKind(t *testing.T) {
	t.Parallel()
	const tn = "/api/v1/tenants/{id}"
	want := map[string]handler.IDKind{
		"GET " + tn + "/":                                       handler.TenantRead,
		"PUT " + tn + "/":                                       handler.TenantWrite,
		"POST " + tn + "/diff":                                  handler.TenantWrite,
		"POST " + tn + "/validate":                              handler.TenantWrite,
		"GET " + tn + "/effective":                              handler.TenantRead,
		"GET " + tn + "/metrics":                                handler.TenantRead,
		"POST " + tn + "/recipe-preview":                        handler.TenantRead,
		"PUT " + tn + "/custom-alerts":                          handler.TenantWrite,
		"GET " + tn + "/federation":                             handler.TenantRead,
		"PUT " + tn + "/federation":                             handler.TenantWrite,
		"GET " + tn + "/federation/log-visibility":              handler.TenantRead,
		"PUT " + tn + "/federation/log-visibility":              handler.TenantWrite,
		"GET /api/v1/groups/{id}/":                              handler.Group,
		"PUT /api/v1/groups/{id}/":                              handler.Group,
		"DELETE /api/v1/groups/{id}/":                           handler.Group,
		"POST /api/v1/groups/{id}/batch":                        handler.Group,
		"PUT /api/v1/groups/{id}/members/{tenant}":              handler.Group,
		"DELETE /api/v1/groups/{id}/members/{tenant}":           handler.Group,
		"GET /api/v1/views/{id}/":                               handler.View,
		"PUT /api/v1/views/{id}/":                               handler.View,
		"DELETE /api/v1/views/{id}/":                            handler.View,
		"GET /api/v1/tasks/{id}":                                handler.Opaque,
		"DELETE /api/v1/federation/tokens/{id}":                 handler.Opaque,
		"GET /api/v1/audit/tenants/{id}/access-report":          handler.TenantRead,
		"POST /api/v1/audit/tenants/{id}/access-report/dry-run": handler.TenantRead,
	}
	got := pathIDDeclarations(t, buildRouterAllRoutes(t))
	for route, k := range want {
		if g, ok := got[route]; !ok {
			t.Errorf("%s: no such {id} route", route)
		} else if g != k {
			t.Errorf("%s: declared kind %d, want %d", route, g, k)
		}
	}
	for route := range got {
		if _, ok := want[route]; !ok {
			t.Errorf("%s: an {id} route this table does not pin — add it with its kind", route)
		}
	}
	if tcp := pathIDDeclarations(t, newTCPRouter(t)); len(tcp) != 0 {
		t.Errorf("TCP router: unexpected {id} routes %v", tcp)
	}
}

// TestPathIDThroughTheRouter sends ids through the production router as a
// platform admin, so neither gate nor handler stops the request first: an
// id the route's kind refuses is the same 400 on every route of that kind,
// in either spelling, and two spellings of one id get one answer.
func TestPathIDThroughTheRouter(t *testing.T) {
	t.Parallel()
	f := newGateFixture(t, anyTenantRBACYAML)
	const tn = "/api/v1/tenants/"
	tenantRoutes := []struct{ method, path string }{
		{"GET", "%s"}, {"PUT", "%s"}, {"POST", "%s/diff"}, {"POST", "%s/validate"},
		{"GET", "%s/effective"}, {"GET", "%s/metrics"}, {"POST", "%s/recipe-preview"},
		{"PUT", "%s/custom-alerts"}, {"GET", "%s/federation"}, {"PUT", "%s/federation"},
		{"GET", "%s/federation/log-visibility"}, {"PUT", "%s/federation/log-visibility"},
		{"GET", "/api/v1/audit/tenants/%s/access-report"},
		{"POST", "/api/v1/audit/tenants/%s/access-report/dry-run"},
	}
	url := func(path, id string) string {
		if strings.HasPrefix(path, "/") {
			return strings.Replace(path, "%s", id, 1)
		}
		return tn + strings.Replace(path, "%s", id, 1)
	}
	refused := map[string]string{
		"..":          "must not contain '..'",
		"%2E%2E":      "must not contain '..'",
		"_defaults":   "reserved control file",
		"%5Fdefaults": "reserved control file",
	}
	for _, rt := range tenantRoutes {
		for id, msg := range refused {
			w := f.do(t, adminCaller, rt.method, url(rt.path, id), "{}")
			if w.Code != http.StatusBadRequest || !strings.Contains(w.Body.String(), msg) {
				t.Errorf("%s %s: %d %s, want 400 %q", rt.method, url(rt.path, id), w.Code, w.Body, msg)
			}
		}
	}

	// A read route keeps an id that predates the grammar; a write refuses it.
	for _, rt := range tenantRoutes {
		w := f.do(t, adminCaller, rt.method, url(rt.path, "A_B"), "{}")
		write := rt.method == "PUT" || strings.HasSuffix(rt.path, "/diff") || strings.HasSuffix(rt.path, "/validate")
		if got := strings.Contains(w.Body.String(), "is not valid"); got != write {
			t.Errorf("%s %s: %d %s — tenant-id grammar refusal %v, want %v", rt.method, url(rt.path, "A_B"), w.Code, w.Body, got, write)
		}
	}

	// One id, two spellings, one answer.
	for _, p := range [][2]string{
		{tn + "alpha-one", tn + "%61lpha-one"},
		{"/api/v1/groups/g-alpha-one", "/api/v1/groups/%67-alpha-one"},
		{"/api/v1/views/v-all", "/api/v1/views/v-%61ll"},
		{tn + "alpha-one", tn + "alpha%2Done"}, // Go writes "-" bare: RawPath set
	} {
		var plain, encoded struct {
			ID string `json:"id"`
		}
		f.getOK(t, adminCaller, p[0], &plain)
		f.getOK(t, adminCaller, p[1], &encoded)
		if plain.ID == "" || encoded.ID != plain.ID {
			t.Errorf("GET %s: id %q, GET %s: id %q — want the same", p[0], plain.ID, p[1], encoded.ID)
		}
	}
}

// declaresPathMember tells handler.AcceptPathMember by what it does: it
// alone refuses a {tenant} that does not decode, with its own message.
func declaresPathMember(mw func(http.Handler) http.Handler) bool {
	rctx := chi.NewRouteContext()
	rctx.URLParams.Add(handler.MemberParam, "%zz")
	req := httptest.NewRequest(http.MethodGet, "/x", nil)
	req.URL.RawPath = "/x/%zz"
	req = req.WithContext(context.WithValue(req.Context(), chi.RouteCtxKey, rctx))
	rec := httptest.NewRecorder()
	reached := false
	mw(http.HandlerFunc(func(http.ResponseWriter, *http.Request) { reached = true })).ServeHTTP(rec, req)
	return !reached && strings.Contains(rec.Body.String(), "member tenant: path id does not decode")
}

// memberKindOf tells which tenant kind a handler.AcceptPathMember checks
// {tenant} for, by what it does with an id only the write rule refuses
// (ADR-035: outside the tenant-id grammar).
func memberKindOf(mw func(http.Handler) http.Handler) handler.IDKind {
	rctx := chi.NewRouteContext()
	rctx.URLParams.Add(handler.MemberParam, "A_B")
	req := httptest.NewRequest(http.MethodGet, "/x", nil)
	req = req.WithContext(context.WithValue(req.Context(), chi.RouteCtxKey, rctx))
	reached := false
	mw(http.HandlerFunc(func(http.ResponseWriter, *http.Request) { reached = true })).ServeHTTP(httptest.NewRecorder(), req)
	if reached {
		return handler.TenantRead
	}
	return handler.TenantWrite
}

// TestEveryMemberRouteDeclaresIt (#4839): a route with {tenant} declares
// handler.AcceptPathMember exactly once, and no other route declares it —
// so the member a handler reads through handler.PathMember was decoded once
// and checked before the gate and the handler. #4866: and with the kind
// pinned here — adding a member checks the write rule, removing one the read
// rule (a stored member may be an existing tenant the write rule refuses).
func TestEveryMemberRouteDeclaresIt(t *testing.T) {
	t.Parallel()
	r := buildRouterAllRoutes(t)
	shared := len(r.Middlewares())
	got := map[string]handler.IDKind{}
	err := chi.Walk(r, func(method, route string, _ http.Handler, mws ...func(http.Handler) http.Handler) error {
		n := 0
		var kind handler.IDKind
		for _, mw := range mws[shared:] {
			if declaresPathMember(mw) {
				n++
				kind = memberKindOf(mw)
			}
		}
		has := strings.Contains(route, "{"+handler.MemberParam+"}")
		switch {
		case has && n != 1:
			t.Errorf("%s %s: declares handler.AcceptPathMember %d times, want once", method, route, n)
		case !has && n != 0:
			t.Errorf("%s %s: handler.AcceptPathMember on a route without {%s}", method, route, handler.MemberParam)
		case has:
			got[method+" "+route] = kind
		}
		return nil
	})
	if err != nil {
		t.Fatalf("chi.Walk: %v", err)
	}
	want := map[string]handler.IDKind{
		"PUT /api/v1/groups/{id}/members/{tenant}":    handler.TenantWrite,
		"DELETE /api/v1/groups/{id}/members/{tenant}": handler.TenantRead,
	}
	for route, kind := range want {
		k, ok := got[route]
		switch {
		case !ok:
			t.Errorf("%s: no such member route", route)
		case k != kind:
			t.Errorf("%s: {tenant} checked as kind %d, want %d", route, k, kind)
		}
	}
	for route := range got {
		if _, ok := want[route]; !ok {
			t.Errorf("%s: a member route this table does not pin — add it with its kind", route)
		}
	}
}

// TestPathMemberThroughTheRouter: a member the route's rule refuses is a 400
// on the member routes, in either spelling, before any handler. An id only
// the write rule refuses is a 400 on PUT (add) and reaches the handler on
// DELETE (remove; #4866) — here the platform admin removing a tenant that is
// not a member, the idempotent 200.
func TestPathMemberThroughTheRouter(t *testing.T) {
	t.Parallel()
	f := newGateFixture(t, anyTenantRBACYAML)
	for _, method := range []string{"PUT", "DELETE"} {
		for id, msg := range map[string]string{
			"%2E%2E":      "must not contain '..'",
			"..%2Fx":      "path separators",
			"_defaults":   "reserved control file",
			"%5Fdefaults": "reserved control file",
		} {
			path := "/api/v1/groups/g-alpha-one/members/" + id
			w := f.do(t, adminCaller, method, path, "")
			if w.Code != http.StatusBadRequest || !strings.Contains(w.Body.String(), "member tenant: ") || !strings.Contains(w.Body.String(), msg) {
				t.Errorf("%s %s: %d %s, want 400 %q", method, path, w.Code, w.Body, msg)
			}
		}
	}
	const legacy = "/api/v1/groups/g-alpha-one/members/A_B"
	if w := f.do(t, adminCaller, "PUT", legacy, ""); w.Code != http.StatusBadRequest || !strings.Contains(w.Body.String(), "is not valid") {
		t.Errorf("PUT %s: %d %s, want 400 \"is not valid\"", legacy, w.Code, w.Body)
	}
	if w := f.do(t, adminCaller, "DELETE", legacy, ""); w.Code != http.StatusOK {
		t.Errorf("DELETE %s: %d %s, want 200 (not a member: nothing to remove)", legacy, w.Code, w.Body)
	}
}

// requestIDField is the one part of an error body that differs per request.
var requestIDField = regexp.MustCompile(`"request_id":"[^"]*"`)

// TestAuditBarPrecedesEverythingTheRequestCarries: the /audit routes answer a
// caller below the bar with one constant 403 — whatever {id} and the query
// say — because AuditBar runs before AcceptPathID and WithQuery. The
// org-scoped "*" caller passes the route's "*" read gate and stops at the bar.
func TestAuditBarPrecedesEverythingTheRequestCarries(t *testing.T) {
	t.Parallel()
	f := newGateFixture(t, anyTenantRBACYAML)
	orgAdmin := caller{group: "orgs", org: "ORG-A"}
	for _, route := range []struct{ method, path string }{
		{"GET", "/api/v1/audit/tenants/%s/access-report"},
		{"POST", "/api/v1/audit/tenants/%s/access-report/dry-run"},
	} {
		var first string
		for _, req := range []struct{ id, query string }{
			{"alpha-one", ""}, {"nobody", ""}, {"bad..id", ""}, {"%5Fdefaults", ""},
			{"alpha-one", "?veiw=x"}, {"alpha-one", "?view=a&view=b"},
		} {
			tail := req.id + req.query
			w := f.do(t, orgAdmin, route.method, strings.Replace(route.path, "%s", req.id, 1)+req.query, "{}")
			body := requestIDField.ReplaceAllString(w.Body.String(), "")
			if w.Code != http.StatusForbidden {
				t.Errorf("%s %s: %d %s, want the constant 403", route.method, tail, w.Code, body)
				continue
			}
			if first == "" {
				first = body
			} else if body != first {
				t.Errorf("%s %s: 403 body differs — enumeration oracle:\n%s\nvs\n%s", route.method, tail, body, first)
			}
		}
	}
}
