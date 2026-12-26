package main

// Every route declares what each of its path parameters names
// (handler.AcceptPathParam), so a value is decoded once and checked once,
// before the gate and the handler — not by whichever check each handler
// picked, or none.

import (
	"fmt"
	"net/http"
	"regexp"
	"sort"
	"strings"
	"testing"

	"github.com/go-chi/chi/v5"

	"github.com/vencil/tenant-api/internal/handler"
)

// runBeforeTheirDeclarations lists the routes whose path parameters are
// declared after other middlewares, and how many run first: the platform
// read gate and the /audit bar, which answers an unauthorized caller one
// constant 403 whatever {id} is — valid, malformed or naming nothing — so
// the endpoint is no tenant-enumeration oracle (audit_reverse.go). Neither
// reads the path. A middleware added before these declarations, or one
// taken away, fails the guard until this table says so. The table pins a
// count, not which middlewares: Go names a closure after where the compiler
// inlined it, so a name is no stable identity. One that reads the path
// there is caught anyway — PathParam panics, and TestPathIDThroughTheRouter
// sends these routes through the router.
var runBeforeTheirDeclarations = map[string]int{
	"GET /api/v1/audit/tenants/{id}/access-report":          2,
	"POST /api/v1/audit/tenants/{id}/access-report/dry-run": 2,
}

// pathParamDeclarations maps "METHOD route {name}" to the kind each path
// parameter was declared with. A declaration is a handler.PathParamDecl —
// what handler.AcceptPathParam wraps the rest of the route in — so the
// guard reads it instead of guessing from behaviour. It fails on a
// parameter of the pattern declared not once, a declaration of a name the
// pattern does not have, a route whose declarations do not all come before
// its other middlewares (bar runBeforeTheirDeclarations), and a route with a
// * parameter, which no declaration can name. Only the route's own
// middlewares count (see queryDeclarations); the router's run before any
// route matched and read no parameter.
func pathParamDeclarations(t *testing.T, r chi.Routes) map[string]handler.IDKind {
	t.Helper()
	shared := len(r.Middlewares())
	out := map[string]handler.IDKind{}
	var bad []string
	walkErr := chi.Walk(r, func(method, route string, _ http.Handler, mws ...func(http.Handler) http.Handler) error {
		key := method + " " + route
		if strings.Contains(route, "*") {
			bad = append(bad, fmt.Sprintf("%s: a * parameter is no name a declaration can check", key))
		}
		declared := map[string][]handler.IDKind{}
		before := 0 // the middlewares ahead of the first declaration
		lastDecl, firstOther := -1, -1
		for i, mw := range mws[shared:] {
			if d, ok := mw(http.NotFoundHandler()).(*handler.PathParamDecl); ok {
				declared[d.Name] = append(declared[d.Name], d.Kind)
				lastDecl = i
				continue
			}
			if len(declared) == 0 {
				before++
			} else if firstOther < 0 {
				firstOther = i
			}
		}
		if firstOther >= 0 && firstOther < lastDecl {
			bad = append(bad, fmt.Sprintf("%s: a middleware runs between its declarations", key))
		}
		if len(declared) > 0 {
			if want := runBeforeTheirDeclarations[key]; before != want {
				bad = append(bad, fmt.Sprintf("%s: %d middlewares run before its declarations, want %d", key, before, want))
			}
		}
		inPattern := map[string]bool{}
		for _, m := range patternParam.FindAllStringSubmatch(route, -1) {
			inPattern[m[1]] = true
		}
		for name := range inPattern {
			switch kinds := declared[name]; len(kinds) {
			case 0:
				bad = append(bad, fmt.Sprintf("%s: {%s} not declared", key, name))
			case 1:
				out[key+" {"+name+"}"] = kinds[0]
			default:
				bad = append(bad, fmt.Sprintf("%s: {%s} declared %d times", key, name, len(kinds)))
			}
		}
		for name := range declared {
			if !inPattern[name] {
				bad = append(bad, fmt.Sprintf("%s: declares {%s}, which the pattern does not have", key, name))
			}
		}
		return nil
	})
	if walkErr != nil {
		t.Fatalf("chi.Walk: %v", walkErr)
	}
	sort.Strings(bad)
	if len(bad) > 0 {
		t.Errorf("declare what each path parameter names, once, where the route is registered "+
			"(handler.AcceptPathParam):\n  %s", strings.Join(bad, "\n  "))
	}
	return out
}

// TestEveryPathParamIsDeclaredOnce pins the kind of every path parameter of
// every route. The table is written per route on purpose, not derived from
// the method or the gate: /diff and /validate are POSTs that check a write;
// the federation PUTs sit behind a read gate (their admin check is in the
// handler) and write; /recipe-preview is a POST that reads.
func TestEveryPathParamIsDeclaredOnce(t *testing.T) {
	t.Parallel()
	const tn = "/api/v1/tenants/{id}"
	const id, member = " {id}", " {tenant}"
	want := map[string]handler.IDKind{
		"GET " + tn + "/" + id:                                       handler.TenantRead,
		"PUT " + tn + "/" + id:                                       handler.TenantWrite,
		"POST " + tn + "/diff" + id:                                  handler.TenantWrite,
		"POST " + tn + "/validate" + id:                              handler.TenantWrite,
		"GET " + tn + "/effective" + id:                              handler.TenantRead,
		"GET " + tn + "/metrics" + id:                                handler.TenantRead,
		"GET " + tn + "/versions" + id:                               handler.TenantRead,
		"POST " + tn + "/recipe-preview" + id:                        handler.TenantRead,
		"PUT " + tn + "/custom-alerts" + id:                          handler.TenantWrite,
		"GET " + tn + "/routing" + id:                                handler.TenantRead,
		"PUT " + tn + "/routing" + id:                                handler.TenantWrite,
		"GET " + tn + "/federation" + id:                             handler.TenantRead,
		"PUT " + tn + "/federation" + id:                             handler.TenantWrite,
		"GET " + tn + "/federation/log-visibility" + id:              handler.TenantRead,
		"PUT " + tn + "/federation/log-visibility" + id:              handler.TenantWrite,
		"GET /api/v1/groups/{id}/" + id:                              handler.Group,
		"PUT /api/v1/groups/{id}/" + id:                              handler.Group,
		"DELETE /api/v1/groups/{id}/" + id:                           handler.Group,
		"POST /api/v1/groups/{id}/batch" + id:                        handler.Group,
		"PUT /api/v1/groups/{id}/members/{tenant}" + id:              handler.Group,
		"PUT /api/v1/groups/{id}/members/{tenant}" + member:          handler.TenantWrite,
		"DELETE /api/v1/groups/{id}/members/{tenant}" + id:           handler.Group,
		"DELETE /api/v1/groups/{id}/members/{tenant}" + member:       handler.TenantRead,
		"GET /api/v1/views/{id}/" + id:                               handler.View,
		"PUT /api/v1/views/{id}/" + id:                               handler.View,
		"DELETE /api/v1/views/{id}/" + id:                            handler.View,
		"GET /api/v1/tasks/{id}" + id:                                handler.Opaque,
		"DELETE /api/v1/federation/tokens/{id}" + id:                 handler.Opaque,
		"GET /api/v1/audit/tenants/{id}/access-report" + id:          handler.TenantRead,
		"POST /api/v1/audit/tenants/{id}/access-report/dry-run" + id: handler.TenantRead,
	}
	got := pathParamDeclarations(t, buildRouterAllRoutes(t))
	for route := range runBeforeTheirDeclarations {
		if _, ok := got[route+" {id}"]; !ok {
			t.Errorf("runBeforeTheirDeclarations lists %s, which is no route with {id} — take it out", route)
		}
	}
	for param, k := range want {
		if g, ok := got[param]; !ok {
			t.Errorf("%s: no such path parameter", param)
		} else if g != k {
			t.Errorf("%s: declared kind %d, want %d", param, g, k)
		}
	}
	for param := range got {
		if _, ok := want[param]; !ok {
			t.Errorf("%s: a path parameter this table does not pin — add it with its kind", param)
		}
	}
	if tcp := pathParamDeclarations(t, newTCPRouter(t)); len(tcp) != 0 {
		t.Errorf("TCP router: unexpected path parameters %v", tcp)
	}
}

// TestPathIDThroughTheRouter sends path parameters through the production
// router as a platform admin, so neither gate nor handler stops the request
// first: a value the declared kind refuses is the same 400 naming the
// parameter on every route of that kind, in either spelling, and two
// spellings of one id get one answer.
func TestPathIDThroughTheRouter(t *testing.T) {
	t.Parallel()
	f := newGateFixture(t, anyTenantRBACYAML)
	const tn = "/api/v1/tenants/"
	tenantRoutes := []struct{ method, path string }{
		{"GET", "%s"}, {"PUT", "%s"}, {"POST", "%s/diff"}, {"POST", "%s/validate"},
		{"GET", "%s/effective"}, {"GET", "%s/metrics"}, {"GET", "%s/versions"}, {"POST", "%s/recipe-preview"},
		{"PUT", "%s/custom-alerts"}, {"GET", "%s/routing"}, {"PUT", "%s/routing"}, {"GET", "%s/federation"}, {"PUT", "%s/federation"},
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
			if w.Code != http.StatusBadRequest || !strings.Contains(w.Body.String(), "path parameter {id}: ") || !strings.Contains(w.Body.String(), msg) {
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

	// The member a group route adds or removes is refused by name — and
	// before the group is looked at, so a bad member of a group that exists
	// or not gets one answer. Adding one checks the write rule, removing one
	// the read rule (#4866): an id only the write rule refuses is a 400 on
	// PUT and reaches the handler on DELETE — here the platform admin
	// removing a tenant that is not a member, the idempotent 200.
	for _, method := range []string{"PUT", "DELETE"} {
		for _, group := range []string{"g-alpha-one", "g-none"} {
			for id, msg := range map[string]string{
				"%2E%2E":      "must not contain '..'",
				"..%2Fx":      "path separators",
				"_defaults":   "reserved control file",
				"%5Fdefaults": "reserved control file",
			} {
				path := "/api/v1/groups/" + group + "/members/" + id
				w := f.do(t, adminCaller, method, path, "")
				if w.Code != http.StatusBadRequest || !strings.Contains(w.Body.String(), "path parameter {tenant}: ") || !strings.Contains(w.Body.String(), msg) {
					t.Errorf("%s %s: %d %s, want 400 path parameter {tenant} %q", method, path, w.Code, w.Body, msg)
				}
			}
		}
	}

	const legacy = "/api/v1/groups/g-alpha-one/members/A_B"
	if w := f.do(t, adminCaller, "PUT", legacy, ""); w.Code != http.StatusBadRequest || !strings.Contains(w.Body.String(), "path parameter {tenant}: ") || !strings.Contains(w.Body.String(), "is not valid") {
		t.Errorf("PUT %s: %d %s, want 400 path parameter {tenant} \"is not valid\"", legacy, w.Code, w.Body)
	}
	if w := f.do(t, adminCaller, "DELETE", legacy, ""); w.Code != http.StatusOK {
		t.Errorf("DELETE %s: %d %s, want 200 (not a member: nothing to remove)", legacy, w.Code, w.Body)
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
