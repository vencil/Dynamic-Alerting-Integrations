package main

// #4733: every route declares the query parameters it takes
// (handler.WithQuery), so a name nobody reads, a name in the wrong case,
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

	"github.com/vencil/tenant-api/internal/handler"
	"github.com/vencil/threshold-exporter/pkg/strictquery"
)

// queryDeclarations maps "METHOD route" to the query each route was
// registered with: the endpoint chi.Walk hands over is the route's
// *handler.QueryRoute (handler.WithQuery), holding its Spec. It fails on a
// route whose endpoint is not one.
func queryDeclarations(t *testing.T, r chi.Routes) map[string]strictquery.Spec {
	t.Helper()
	out := map[string]strictquery.Spec{}
	var missing []string
	walkErr := chi.Walk(r, func(method, route string, h http.Handler, _ ...func(http.Handler) http.Handler) error {
		key := method + " " + route
		if q, ok := h.(*handler.QueryRoute); ok {
			out[key] = q.Spec
		} else {
			missing = append(missing, key)
		}
		return nil
	})
	if walkErr != nil {
		t.Fatalf("chi.Walk: %v", walkErr)
	}
	sort.Strings(missing)
	if len(missing) > 0 {
		t.Errorf("route(s) whose endpoint is not wrapped in handler.WithQuery — declare the query "+
			"parameters the route takes, handler.NoQuery for none:\n  %s",
			strings.Join(missing, "\n  "))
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

// TestRouteQueryDeclarations sends queries through the query each route was
// registered with: what it accepts reaches the handler, the rest is a 400
// naming the parameter.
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
		routes  map[string]strictquery.Spec
		route   string
		query   string
		wantErr string // "" = reaches the handler
	}{
		{socket, search, "environment=prod&page_size=10&sort=id", ""},
		{socket, search, "db_type=mysql", `query parameter "db_type" was removed: it went with _metadata.db_type; use expected_exporters=<kind> (the kinds a tenant declares in _expected_exporters)`},
		{socket, search, "enviroment=prod", `query parameter "enviroment" is not a parameter here (parameters: domain, environment, expected_exporters, offset, page_size, q, sort, tag, tier)`},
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
		// #4802: values are judged at the route too, by their declared type;
		// an empty value is a 400, never "not given".
		{socket, search, "page_size=", `query parameter "page_size" is empty; give a value or leave it out`},
		{socket, search, "sort=", `query parameter "sort" is empty; give a value or leave it out`},
		{socket, search, "page_size=%2B10", `query parameter "page_size" must be an integer from 1 to 500, without a sign or leading zeros (got "+10")`},
		{socket, search, "offset=007", `query parameter "offset" must be an integer from 0 to 2147483647, without a sign or leading zeros (got "007")`},
		{socket, search, "sort=ID", `query parameter "sort" must be one of id, environment, tier, domain (got "ID")`},
		{socket, report, "view=", `query parameter "view" is empty; give a value or leave it out`},
		{socket, report, "include=", `query parameter "include" is empty; give a value or leave it out`},
		{socket, "POST /api/v1/tenants/batch", "async=", `query parameter "async" is empty; give a value or leave it out`},
		{socket, "POST /api/v1/groups/{id}/batch", "async=1", `query parameter "async" must be true or false (got "1")`},
		{socket, "GET /api/v1/tenants/{id}/metrics", "q=", `query parameter "q" is empty; give a value or leave it out`},
		{socket, "GET /api/v1/tenants/{id}/metrics", "q=a.b", `query parameter "q" must match ^[a-zA-Z0-9_:]+$ (got "a.b")`},
		{socket, "GET /api/v1/prs", "tenant=", `query parameter "tenant" is empty; give a value or leave it out`},
		{socket, "GET /api/v1/prs", "tenant=..%2Fx", `query parameter "tenant" is not an id here: tenant ID must not contain path separators (got "../x")`},
		{socket, "GET /api/v1/federation/tokens/", "", `query parameter "tenant_id" is required`},
		{socket, "GET /api/v1/federation/tokens/", "tenant_id=", `query parameter "tenant_id" is empty; give a value or leave it out`},
		{socket, "GET /api/v1/federation/tokens/", "tenant_id=..", `query parameter "tenant_id" is not an id here: tenant ID must not contain '..' (got "..")`},
		{socket, "GET /health", "x=1", `query parameter "x" is not a parameter here (this endpoint takes no query parameters)`},
		{tcp, "GET /metrics", "x=1", `query parameter "x" is not a parameter here (this endpoint takes no query parameters)`},
	}
	for _, c := range cases {
		spec, ok := c.routes[c.route]
		if !ok {
			t.Errorf("%s: no such route", c.route)
			continue
		}
		reached := false
		h := handler.WithQuery(spec, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) { reached = true }))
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
