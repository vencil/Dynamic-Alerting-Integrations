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
		{TenantRead, "%zz", "", "path id does not decode: invalid URL escape"},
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
		{Opaque, "%zz", "", "path id does not decode"},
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

func TestAcceptPathID_UnknownKindPanicsAtRegistration(t *testing.T) {
	t.Parallel()
	defer func() {
		if recover() == nil {
			t.Error("AcceptPathID(0) did not panic")
		}
	}()
	AcceptPathID(0)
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
	}
}
