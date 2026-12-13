package handler

import (
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"testing"
)

// TestAcceptQuery: what AcceptQuery lets through is what Query(r) returns.
func TestAcceptQuery(t *testing.T) {
	t.Parallel()
	var got string
	h := AcceptQuery("view")(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		got = Query(r).Get("view")
	}))
	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/x?view=redacted", nil))
	if rec.Code != http.StatusOK || got != "redacted" {
		t.Fatalf("got %d, view=%q; want 200, view=redacted", rec.Code, got)
	}

	// 63 ASCII bytes then "é" (2 bytes): a cut at byte 64 would split it.
	split := strings.Repeat("n", 63) + "é" + strings.Repeat("n", 10)
	rec = httptest.NewRecorder()
	h.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/x?"+url.QueryEscape(split)+"=1", nil))
	if want := `\"` + strings.Repeat("n", 63) + `…\"`; rec.Code != http.StatusBadRequest || !strings.Contains(rec.Body.String(), want) {
		t.Fatalf("a name cut inside a character: %d %s; want 400 echoing %s", rec.Code, rec.Body, want)
	}

	long := strings.Repeat("n", 100)
	rec = httptest.NewRecorder()
	h.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/x?"+long+"=1", nil))
	if rec.Code != http.StatusBadRequest || strings.Contains(rec.Body.String(), long) {
		t.Fatalf("a 100-byte name: %d %s; want 400 that does not repeat it whole", rec.Code, rec.Body)
	}
}

func TestAsyncRequested(t *testing.T) {
	t.Parallel()
	for q, want := range map[string]string{
		"":            "false",
		"async=false": "false",
		"async=true":  "true",
		"async=":      "false",
		"async=1":     `query parameter "async" must be true or false (got "1")`,
		"async=TRUE":  `query parameter "async" must be true or false (got "TRUE")`,
	} {
		var v bool
		var err error
		AcceptQuery(BatchQuery...)(http.HandlerFunc(func(_ http.ResponseWriter, r *http.Request) {
			v, err = asyncRequested(r)
		})).ServeHTTP(httptest.NewRecorder(), httptest.NewRequest(http.MethodPost, "/x?"+q, nil))
		got := map[bool]string{true: "true", false: "false"}[v]
		if err != nil {
			got = err.Error()
		}
		if got != want {
			t.Errorf("?%s: %s, want %s", q, got, want)
		}
	}
}

// A request that did not come through AcceptQuery has no query: Query(r)
// returns none, never the raw one read unchecked.
func TestQueryWithoutTheRouteReadsNothing(t *testing.T) {
	t.Parallel()
	r := httptest.NewRequest(http.MethodGet, "/x?view=redacted&view=full", nil)
	if got := Query(r); len(got) != 0 {
		t.Fatalf("Query without AcceptQuery = %v, want none", got)
	}
}
