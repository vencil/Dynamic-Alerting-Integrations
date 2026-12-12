package main

// #4733: every route declares the query parameters it takes
// (handler.AcceptQuery), so a name nobody reads, a name in the wrong case,
// a name given twice and a query that does not parse are a 400 — not a
// search over every tenant or a full access report where a redacted one was
// asked for.

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"sort"
	"strings"
	"testing"

	"github.com/go-chi/chi/v5"
)

// probeName is a parameter no route declares. AcceptQuery is recognised by
// what it does with it — a 400 saying it is not a parameter here — because
// its closures carry no identity chi.Walk could compare: the compiler inlines
// AcceptQuery into each caller, one closure per call site.
const probeName = "zz-undeclared-4733"

// isAcceptQuery runs one middleware alone on a sentinel handler and reports
// whether it answered the probe parameter as AcceptQuery does.
func isAcceptQuery(mw func(http.Handler) http.Handler) bool {
	rec := httptest.NewRecorder()
	mw(http.HandlerFunc(func(http.ResponseWriter, *http.Request) {})).
		ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/x?"+probeName+"=1", nil))
	return rec.Code == http.StatusBadRequest &&
		strings.Contains(rec.Body.String(), `\"`+probeName+`\" is not a parameter here`)
}

// queryDeclarations maps "METHOD route" to the AcceptQuery middleware the
// route was registered with, failing on a route with none or with two.
//
// Only the route's own middlewares are run (r.With), not the router-wide
// ones (r.Use) chi.Walk lists first: those log and count requests into
// process-global state.
func queryDeclarations(t *testing.T, r chi.Routes) map[string]func(http.Handler) http.Handler {
	t.Helper()
	shared := len(r.Middlewares())
	out := map[string]func(http.Handler) http.Handler{}
	var missing, doubled []string
	walkErr := chi.Walk(r, func(method, route string, _ http.Handler, mws ...func(http.Handler) http.Handler) error {
		key := method + " " + route
		var found []func(http.Handler) http.Handler
		for _, mw := range mws[shared:] {
			if isAcceptQuery(mw) {
				found = append(found, mw)
			}
		}
		switch len(found) {
		case 0:
			missing = append(missing, key)
		case 1:
			out[key] = found[0]
		default:
			doubled = append(doubled, key)
		}
		return nil
	})
	if walkErr != nil {
		t.Fatalf("chi.Walk: %v", walkErr)
	}
	sort.Strings(missing)
	sort.Strings(doubled)
	if len(missing) > 0 {
		t.Errorf("route(s) registered without handler.AcceptQuery — declare the query "+
			"parameters the route takes, AcceptQuery() for none (#4733):\n  %s",
			strings.Join(missing, "\n  "))
	}
	if len(doubled) > 0 {
		t.Errorf("route(s) with more than one handler.AcceptQuery — declare once:\n  %s",
			strings.Join(doubled, "\n  "))
	}
	return out
}

func TestEveryRouteDeclaresItsQuery(t *testing.T) {
	t.Parallel()
	if n := len(queryDeclarations(t, buildRouterAllRoutes(t))); n == 0 {
		t.Fatal("socket router: chi.Walk found no route")
	}
	if n := len(queryDeclarations(t, newTCPRouter(t))); n == 0 {
		t.Fatal("TCP router: chi.Walk found no route")
	}
}

// TestRouteQueryDeclarations sends queries through the AcceptQuery each route
// was registered with: what it lets through reaches the handler, the rest is
// a 400 naming the parameter.
func TestRouteQueryDeclarations(t *testing.T) {
	t.Parallel()
	socket := queryDeclarations(t, buildRouterAllRoutes(t))
	tcp := queryDeclarations(t, newTCPRouter(t))

	const (
		search = "GET /api/v1/tenants/search"
		report = "GET /api/v1/audit/tenants/{id}/access-report"
		dryRun = "POST /api/v1/audit/tenants/{id}/access-report/dry-run"
	)
	cases := []struct {
		routes  map[string]func(http.Handler) http.Handler
		route   string
		query   string
		wantErr string // "" = reaches the handler
	}{
		{socket, search, "environment=prod&page_size=10&sort=id", ""},
		{socket, search, "db_type=mysql", ""}, // the handler names its replacement
		{socket, search, "enviroment=prod", `query parameter "enviroment" is not a parameter here (parameters: db_type, domain, environment, expected_exporters, offset, page_size, q, sort, tag, tier)`},
		{socket, search, "Environment=prod", `query parameter "Environment" is not a parameter here (names match case: did you mean "environment"?)`},
		{socket, search, "environment=prod&environment=staging", `query parameter "environment" given 2 times; give it once`},
		{socket, search, "page_size=10&page_size=abc", `query parameter "page_size" given 2 times; give it once`},

		{socket, report, "view=redacted&include=org_values", ""},
		{socket, report, "veiw=redacted", `query parameter "veiw" is not a parameter here (parameters: include, view)`},
		{socket, report, "View=redacted", `query parameter "View" is not a parameter here (names match case: did you mean "view"?)`},
		{socket, report, "view=full&view=redacted", `query parameter "view" given 2 times; give it once`},
		{socket, report, "view=redacted;view=full", `query string does not parse: invalid semicolon separator in query`},
		{socket, report, "view=redacted&x=%zz", `query string does not parse: invalid URL escape "%zz"`},
		{socket, dryRun, "view=redacted", ""},
		{socket, dryRun, "veiw=redacted", `query parameter "veiw" is not a parameter here (parameters: include, view)`},

		{socket, "GET /api/v1/tenants", "", ""},
		{socket, "GET /api/v1/tenants", "environment=prod", `query parameter "environment" is not a parameter here (this endpoint takes no query parameters)`},
		{socket, "GET /api/v1/tenants/{id}/metrics", "q=node_", ""},
		{socket, "POST /api/v1/tenants/batch", "async=true", ""},
		{socket, "POST /api/v1/groups/{id}/batch", "async=true", ""},
		{socket, "GET /api/v1/prs", "tenant=t1", ""},
		{socket, "GET /api/v1/federation/tokens/", "tenant_id=t1", ""},
		{socket, "GET /health", "x=1", `query parameter "x" is not a parameter here (this endpoint takes no query parameters)`},
		{tcp, "GET /metrics", "x=1", `query parameter "x" is not a parameter here (this endpoint takes no query parameters)`},
	}
	for _, c := range cases {
		mw, ok := c.routes[c.route]
		if !ok {
			t.Errorf("%s: no such route", c.route)
			continue
		}
		reached := false
		h := mw(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) { reached = true }))
		rec := httptest.NewRecorder()
		h.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/x?"+c.query, nil))
		if c.wantErr == "" {
			if !reached {
				t.Errorf("%s ?%s: refused (%d %s), want it to reach the handler", c.route, c.query, rec.Code, rec.Body)
			}
			continue
		}
		var body struct{ Error string }
		_ = json.Unmarshal(rec.Body.Bytes(), &body)
		if reached || rec.Code != http.StatusBadRequest || body.Error != c.wantErr {
			t.Errorf("%s ?%s: reached=%v %d %q\n  want 400 %q", c.route, c.query, reached, rec.Code, body.Error, c.wantErr)
		}
	}
}
