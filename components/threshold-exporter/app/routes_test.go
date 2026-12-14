package main

import (
	"fmt"
	"go/ast"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

// exporterMux is the served mux over m: a test reaches a handler through its
// route, which judges the method and the query the handler then reads.
func exporterMux(m *ConfigManager) http.Handler {
	return buildMux(m, NewThresholdCollector(m))
}

// Every route either declares the query it takes or says it reads none —
// never both, never neither.
func TestRoutesDeclareTheirQuery(t *testing.T) {
	t.Parallel()
	m := newTestManager(&ThresholdConfig{})
	seen := map[string]bool{}
	for _, rt := range routes(m, NewThresholdCollector(m)) {
		if seen[rt.pattern] {
			t.Errorf("%s: registered twice", rt.pattern)
		}
		seen[rt.pattern] = true
		if (rt.query == nil) != rt.queryIgnored {
			t.Errorf("%s: query %v, queryIgnored %v; declare the names it takes, or queryIgnored, exactly one", rt.pattern, rt.query, rt.queryIgnored)
		}
		if rt.serve == nil {
			t.Errorf("%s: no handler", rt.pattern)
		}
	}
	if len(seen) == 0 {
		t.Fatal("routes is empty")
	}
}

// The route judges the query before the handler writes anything: a refused
// one is a 400 text/plain naming it, whatever the config state.
func TestRoutesRefuseAQueryTheyDoNotTake(t *testing.T) {
	t.Parallel()
	for _, c := range []struct {
		name   string
		cfg    *ThresholdConfig
		method string
		target string
		status int
		want   string // in the body
	}{
		{"at, RFC 3339", &ThresholdConfig{}, "GET", "/api/v1/config?at=2026-01-02T03:04:05Z", 200, "(overridden)"},
		{"at, not a time", &ThresholdConfig{}, "GET", "/api/v1/config?at=invalid-time", 400, `query parameter "at" must be an RFC 3339 time`},
		{"at, empty", &ThresholdConfig{}, "GET", "/api/v1/config?at=", 400, `query parameter "at" is empty`},
		{"at, a comma before the fraction", &ThresholdConfig{}, "GET", "/api/v1/config?at=2026-01-02T03:04:05%2C1Z", 400, `(got "2026-01-02T03:04:05,1Z")`},
		{"at, a point before the fraction", &ThresholdConfig{}, "GET", "/api/v1/config?at=2026-01-02T03:04:05.1Z", 200, "(overridden)"},
		{"at, no config loaded", nil, "GET", "/api/v1/config?at=bad", 400, `query parameter "at"`},
		{"at twice", &ThresholdConfig{}, "GET", "/api/v1/config?at=2026-01-02T03:04:05Z&at=2027-01-02T03:04:05Z", 400, `query parameter "at" given 2 times; give it once`},
		{"a name in another case", &ThresholdConfig{}, "GET", "/api/v1/config?At=2026-01-02T03:04:05Z", 400, `did you mean "at"?`},
		{"a name not taken", &ThresholdConfig{}, "GET", "/api/v1/config?tenant=x", 400, `query parameter "tenant" is not a parameter here (parameters: at)`},
		{"a query that does not parse", &ThresholdConfig{}, "GET", "/api/v1/config?at=x;at=y", 400, "query string does not parse"},
		{"config, HEAD", &ThresholdConfig{}, "HEAD", "/api/v1/config", 200, ""},
		{"simulate takes none", nil, "POST", "/api/v1/tenants/simulate?dry=1", 400, "this endpoint takes no query parameters"},
		{"config is GET", &ThresholdConfig{}, "POST", "/api/v1/config", 405, ""},
		{"simulate is POST", nil, "GET", "/api/v1/tenants/simulate", 405, ""},
		{"probes read no query", &ThresholdConfig{}, "GET", "/health?anything=1;x", 200, "ok"},
		{"scrape reads no query", &ThresholdConfig{}, "GET", "/metrics?x=1", 200, ""},
	} {
		t.Run(c.name, func(t *testing.T) {
			t.Parallel()
			rec := httptest.NewRecorder()
			body := "" // only simulate takes one (TestRoutesRefuseABodyTheyDoNotTake)
			if strings.HasPrefix(c.target, "/api/v1/tenants/simulate") {
				body = "{}"
			}
			exporterMux(newTestManager(c.cfg)).ServeHTTP(rec, httptest.NewRequest(c.method, c.target, strings.NewReader(body)))
			if rec.Code != c.status || !strings.Contains(rec.Body.String(), c.want) {
				t.Fatalf("%s %s: %d %q; want %d containing %q", c.method, c.target, rec.Code, rec.Body.String(), c.status, c.want)
			}
			if c.status == http.StatusBadRequest && !strings.HasPrefix(rec.Header().Get("Content-Type"), "text/plain") {
				t.Errorf("400 Content-Type %q, want text/plain", rec.Header().Get("Content-Type"))
			}
			if c.status == http.StatusMethodNotAllowed && rec.Header().Get("Allow") == "" {
				t.Error("405 without an Allow header")
			}
		})
	}
}

// A route that does not declare takesBody refuses a non-empty body — `{}`,
// `null` and whitespace included — with 400 before its handler runs; an
// empty one is the request as before. /simulate reads its own.
func TestRoutesRefuseABodyTheyDoNotTake(t *testing.T) {
	t.Parallel()
	const refused = "this endpoint takes no request body"
	for _, target := range []string{"/metrics", "/health", "/ready", "/api/v1/config"} {
		for _, method := range []string{"GET", "POST"} {
			if target == "/api/v1/config" && method == "POST" {
				continue // 405 before the body (the method is in the pattern)
			}
			for _, body := range []string{"{}", "null", " \n"} {
				rec := httptest.NewRecorder()
				exporterMux(newTestManager(&ThresholdConfig{})).ServeHTTP(rec, httptest.NewRequest(method, target, strings.NewReader(body)))
				if rec.Code != http.StatusBadRequest || !strings.Contains(rec.Body.String(), refused) {
					t.Errorf("%s %s with %q: %d %q; want 400 %q", method, target, body, rec.Code, rec.Body.String(), refused)
				}
			}
		}
		rec := httptest.NewRecorder()
		exporterMux(newTestManager(&ThresholdConfig{})).ServeHTTP(rec, httptest.NewRequest("GET", target, nil))
		if rec.Code == http.StatusBadRequest {
			t.Errorf("GET %s without a body: 400 %q", target, rec.Body.String())
		}
	}
	m := newTestManager(nil)
	for _, rt := range routes(m, NewThresholdCollector(m)) {
		if rt.takesBody != (rt.pattern == "POST /api/v1/tenants/simulate") {
			t.Errorf("%s: takesBody %v; only /simulate reads a body", rt.pattern, rt.takesBody)
		}
	}
	rec := httptest.NewRecorder()
	exporterMux(newTestManager(nil)).ServeHTTP(rec, httptest.NewRequest("POST", "/api/v1/tenants/simulate", strings.NewReader("{}")))
	if strings.Contains(rec.Body.String(), refused) {
		t.Errorf("/simulate refused its body: %d %q", rec.Code, rec.Body.String())
	}
}

// buildMux registers the table and nothing else: one Handle call, inside the
// loop over routes(). A route registered beside the table would skip the
// query judgement and every parity test that reads routes().
func TestBuildMuxRegistersOnlyTheTable(t *testing.T) {
	t.Parallel()
	_, files := opsParsePackage(t)
	var calls, inLoop int
	for _, f := range files {
		for _, decl := range f.Decls {
			fn, ok := decl.(*ast.FuncDecl)
			if !ok || fn.Name.Name != "buildMux" {
				continue
			}
			ast.Inspect(fn.Body, func(n ast.Node) bool {
				if rng, ok := n.(*ast.RangeStmt); ok {
					if c, ok := rng.X.(*ast.CallExpr); !ok || fmt.Sprint(c.Fun) != "routes" {
						return true
					}
					ast.Inspect(rng.Body, func(n ast.Node) bool {
						if c, ok := n.(*ast.CallExpr); ok {
							if _, name := opsSelectorCall(c); name == "Handle" || name == "HandleFunc" {
								inLoop++
							}
						}
						return true
					})
				}
				if c, ok := n.(*ast.CallExpr); ok {
					if _, name := opsSelectorCall(c); name == "Handle" || name == "HandleFunc" {
						calls++
					}
				}
				return true
			})
		}
	}
	if calls != 1 || inLoop != 1 {
		t.Fatalf("buildMux makes %d Handle/HandleFunc calls, %d inside the range over routes(); want exactly one, in that loop", calls, inLoop)
	}
}
