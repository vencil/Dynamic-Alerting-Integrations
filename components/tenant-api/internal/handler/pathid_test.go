package handler

import (
	"context"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"testing"

	"github.com/go-chi/chi/v5"
)

// servePathID routes GET /t/<raw> through chi to AcceptPathID(kind), as the
// production router does, and returns the response and the id the handler
// got. raw is the path segment as the client escaped it.
func servePathID(t *testing.T, kind IDKind, raw string) (*httptest.ResponseRecorder, string, bool) {
	t.Helper()
	var got string
	reached := false
	r := chi.NewRouter()
	r.With(AcceptPathID(kind)).Get("/t/{id}", func(_ http.ResponseWriter, req *http.Request) {
		reached, got = true, PathID(req)
	})
	var req *http.Request
	if _, err := url.PathUnescape(raw); err == nil {
		req = httptest.NewRequest(http.MethodGet, "/t/"+raw, nil)
	} else { // net/http refuses to parse it; build what a lenient front could pass on
		req = httptest.NewRequest(http.MethodGet, "/t/x", nil)
		req.URL.Path, req.URL.RawPath = "/t/"+raw, "/t/"+raw
	}
	rec := httptest.NewRecorder()
	r.ServeHTTP(rec, req)
	return rec, got, reached
}

func TestAcceptPathID(t *testing.T) {
	t.Parallel()
	cases := []struct {
		kind    IDKind
		raw     string // as chi matched it
		want    string // the id the handler reads; "" = refused
		wantErr string // part of the 400 message
	}{
		// chi leaves a non-canonical escape as written; it is the same id.
		{TenantRead, "db-a", "db-a", ""},
		{TenantRead, "%64b-a", "db-a", ""},
		{TenantRead, "..", "", "must not contain '..'"},
		{TenantRead, "%2E%2E", "", "must not contain '..'"},
		{TenantRead, "_defaults", "", "reserved control file"},
		{TenantRead, "%5Fdefaults", "", "reserved control file"},
		{TenantRead, "a%2Fb", "", "path separators"},
		{TenantRead, "%zz", "", "path parameter {id}: does not decode: invalid URL escape"},
		// Reads keep ids that predate the grammar; writes do not.
		{TenantRead, "A_B", "A_B", ""},
		{TenantWrite, "A_B", "", "is not valid"},
		{TenantWrite, "%64b-a", "db-a", ""},
		{TenantWrite, "batch", "", "is reserved"},
		{Group, "ops-1", "ops-1", ""},
		{Group, "Ops", "", "group ID contains invalid character"},
		{View, "my_view", "my_view", ""},
		{View, "a.b", "", "view ID contains invalid character"},
		{Opaque, "task-%31", "task-1", ""},
		// Decoded once: chi matched on the decoded path, so "%2531" is "%31".
		{Opaque, "task%2531", "task%31", ""},
		{Opaque, "task%2531%5F", "task%31_", ""},
		{Opaque, "%zz", "", "path parameter {id}: does not decode"},
	}
	for _, c := range cases {
		rec, got, reached := servePathID(t, c.kind, c.raw)
		if c.wantErr == "" {
			if !reached || got != c.want {
				t.Errorf("kind %d id %q: reached=%v got %q (%d %s), want %q", c.kind, c.raw, reached, got, rec.Code, rec.Body, c.want)
			}
			continue
		}
		if reached || rec.Code != http.StatusBadRequest || !strings.Contains(rec.Body.String(), c.wantErr) {
			t.Errorf("kind %d id %q: reached=%v %d %s, want 400 containing %q", c.kind, c.raw, reached, rec.Code, rec.Body, c.wantErr)
		}
	}
}

// TestAcceptPathID_Empty: an empty {id} cannot be routed, but a gate that
// authorises "" (a "*" grant) must not be the only thing standing.
func TestAcceptPathID_Empty(t *testing.T) {
	t.Parallel()
	for _, kind := range []IDKind{TenantRead, TenantWrite, Group, View, Opaque} {
		rctx := chi.NewRouteContext()
		rctx.URLParams.Add("id", "")
		req := httptest.NewRequest(http.MethodGet, "/x", nil)
		req = req.WithContext(context.WithValue(req.Context(), chi.RouteCtxKey, rctx))
		rec := httptest.NewRecorder()
		reached := false
		AcceptPathID(kind)(http.HandlerFunc(func(http.ResponseWriter, *http.Request) { reached = true })).ServeHTTP(rec, req)
		if reached || rec.Code != http.StatusBadRequest || !strings.Contains(rec.Body.String(), "must not be empty") {
			t.Errorf("kind %d: empty id reached=%v %d %s, want 400", kind, reached, rec.Code, rec.Body)
		}
	}
}

func TestAcceptPathParam_BadDeclarationPanicsAtRegistration(t *testing.T) {
	t.Parallel()
	for name, declare := range map[string]func(){
		"unknown kind":   func() { AcceptPathID(0) },
		"empty name":     func() { AcceptPathParam("", Opaque) },
		"braced name":    func() { AcceptPathParam("{id}", Opaque) },
		"regex in name":  func() { AcceptPathParam("id:[a-z]+", Opaque) },
		"name with path": func() { AcceptPathParam("a/b", Opaque) },
	} {
		func() {
			defer func() {
				if recover() == nil {
					t.Errorf("%s: did not panic", name)
				}
			}()
			declare()
		}()
	}
}

// TestAcceptPathParam_TwoParameters: each parameter of a route is declared,
// checked and read on its own, and a refusal names the parameter it refuses.
func TestAcceptPathParam_TwoParameters(t *testing.T) {
	t.Parallel()
	var gotID, gotTenant string
	reached := false
	r := chi.NewRouter()
	r.With(AcceptPathID(Group), AcceptPathParam("tenant", TenantWrite)).
		Put("/g/{id}/m/{tenant}", func(_ http.ResponseWriter, req *http.Request) {
			reached, gotID, gotTenant = true, PathID(req), PathParam(req, "tenant")
		})
	for _, c := range []struct{ path, wantID, wantTenant, wantErr string }{
		{"/g/ops-1/m/db-a", "ops-1", "db-a", ""},
		{"/g/ops-1/m/%64b-a", "ops-1", "db-a", ""},
		{"/g/Ops/m/db-a", "", "", "path parameter {id}: group ID contains invalid character"},
		{"/g/ops-1/m/%5Fdefaults", "", "", "path parameter {tenant}: tenant ID must not name a reserved control file"},
		{"/g/ops-1/m/A_B", "", "", "path parameter {tenant}: "},
	} {
		reached, gotID, gotTenant = false, "", ""
		rec := httptest.NewRecorder()
		r.ServeHTTP(rec, httptest.NewRequest(http.MethodPut, c.path, nil))
		if c.wantErr == "" {
			if !reached || gotID != c.wantID || gotTenant != c.wantTenant {
				t.Errorf("%s: reached=%v id %q tenant %q (%d %s), want %q %q", c.path, reached, gotID, gotTenant, rec.Code, rec.Body, c.wantID, c.wantTenant)
			}
			continue
		}
		if reached || rec.Code != http.StatusBadRequest || !strings.Contains(rec.Body.String(), c.wantErr) {
			t.Errorf("%s: reached=%v %d %s, want 400 containing %q", c.path, reached, rec.Code, rec.Body, c.wantErr)
		}
	}
}

// TestPathID_FallbackNeverLeavesTheDirectory: without AcceptPathID (a handler
// called directly), PathID still never returns an id that climbs out of or
// across directories.
func TestPathID_FallbackNeverLeavesTheDirectory(t *testing.T) {
	t.Parallel()
	for raw, want := range map[string]string{"db-a": "db-a", "..": "", "a..b": "", `a\b`: "", "x/y": ""} {
		rctx := chi.NewRouteContext()
		rctx.URLParams.Add("id", raw)
		req := httptest.NewRequest(http.MethodGet, "/x", nil)
		req = req.WithContext(context.WithValue(req.Context(), chi.RouteCtxKey, rctx))
		if got := PathID(req); got != want {
			t.Errorf("PathID(%q) without AcceptPathID = %q, want %q", raw, got, want)
		}
		rctx.URLParams.Add("tenant", raw)
		if got := PathParam(req, "tenant"); got != want {
			t.Errorf("PathParam({tenant} %q) without AcceptPathParam = %q, want %q", raw, got, want)
		}
	}
}

// TestPathParam_UndeclaredInsideARouterPanics: once chi matched a route, a
// parameter read before or without its declaration is a wrong route, not a
// value to fall back on — whether the declaration is missing, comes after
// the middleware that reads, or accepted another name.
func TestPathParam_UndeclaredInsideARouterPanics(t *testing.T) {
	t.Parallel()
	reads := func(name string) func(http.Handler) http.Handler {
		return func(next http.Handler) http.Handler {
			return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				_ = PathParam(r, name)
				next.ServeHTTP(w, r)
			})
		}
	}
	ok := func(http.ResponseWriter, *http.Request) {}
	for name, mws := range map[string][]func(http.Handler) http.Handler{
		"no declaration":          {reads("id")},
		"declared after the read": {reads("id"), AcceptPathID(TenantRead)},
		"another name declared":   {AcceptPathID(TenantRead), reads("tenant")},
	} {
		r := chi.NewRouter()
		r.With(mws...).Get("/t/{id}", ok)
		func() {
			defer func() {
				p := recover()
				msg, _ := p.(string) // another panic (a nil dereference) is reported, not re-panicked
				if !strings.Contains(msg, "before any handler.AcceptPathParam") {
					t.Errorf("%s: recovered %v, want the undeclared-read panic", name, p)
				}
			}()
			r.ServeHTTP(httptest.NewRecorder(), httptest.NewRequest(http.MethodGet, "/t/db-a", nil))
		}()
	}
	r := chi.NewRouter()
	r.With(AcceptPathID(TenantRead), reads("id")).Get("/t/{id}", ok)
	w := httptest.NewRecorder()
	r.ServeHTTP(w, httptest.NewRequest(http.MethodGet, "/t/db-a", nil))
	if w.Code != http.StatusOK {
		t.Errorf("declared, then read: %d, want 200", w.Code)
	}
}
