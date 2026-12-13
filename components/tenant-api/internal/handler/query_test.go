package handler

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"testing"
)

// TestWithQuery: what WithQuery accepts is what the handler reads, typed; what
// it refuses is a 400 in the error envelope, before the handler runs.
func TestWithQuery(t *testing.T) {
	t.Parallel()
	var got string
	reached := false
	h := WithQuery(AccessReportQuery, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		reached = true
		got = viewParam.Get(QueryValues(r))
	}))
	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/x?view=redacted", nil))
	if rec.Code != http.StatusOK || got != "redacted" {
		t.Fatalf("got %d, view=%q; want 200, view=redacted", rec.Code, got)
	}

	for raw, want := range map[string]string{
		"view=":         `query parameter "view" is empty; give a value or leave it out`,
		"view=Redacted": `query parameter "view" must be one of full, redacted (got "Redacted")`,
		"include=":      `query parameter "include" is empty; give a value or leave it out`,
	} {
		reached = false
		rec := httptest.NewRecorder()
		h.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/x?"+raw, nil))
		var body ErrorResponse
		_ = json.Unmarshal(rec.Body.Bytes(), &body)
		if reached || rec.Code != http.StatusBadRequest || body.Error != want {
			t.Errorf("?%s: reached=%v %d %q, want 400 %q", raw, reached, rec.Code, body.Error, want)
		}
	}

	// 63 ASCII bytes then "é" (2 bytes): a cut at byte 64 would split it.
	split := strings.Repeat("n", 63) + "é" + strings.Repeat("n", 10)
	rec = httptest.NewRecorder()
	h.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/x?"+url.QueryEscape(split)+"=1", nil))
	if want := `\"` + strings.Repeat("n", 63) + `…\"`; rec.Code != http.StatusBadRequest || !strings.Contains(rec.Body.String(), want) {
		t.Fatalf("a name cut inside a character: %d %s; want 400 echoing %s", rec.Code, rec.Body, want)
	}
}

func TestAsyncParam(t *testing.T) {
	t.Parallel()
	for q, want := range map[string]string{
		"":            "false",
		"async=false": "false",
		"async=true":  "true",
		"async=":      `query parameter "async" is empty; give a value or leave it out`,
		"async=1":     `query parameter "async" must be true or false (got "1")`,
		"async=TRUE":  `query parameter "async" must be true or false (got "TRUE")`,
	} {
		got := ""
		rec := httptest.NewRecorder()
		WithQuery(BatchQuery, http.HandlerFunc(func(_ http.ResponseWriter, r *http.Request) {
			got = map[bool]string{true: "true", false: "false"}[asyncParam.Get(QueryValues(r))]
		})).ServeHTTP(rec, httptest.NewRequest(http.MethodPost, "/x?"+q, nil))
		if rec.Code == http.StatusBadRequest {
			var body ErrorResponse
			_ = json.Unmarshal(rec.Body.Bytes(), &body)
			got = body.Error
		}
		if got != want {
			t.Errorf("?%s: %s, want %s", q, got, want)
		}
	}
}

// A request that did not come through WithQuery has no query: it reads as
// none given, never the raw one read unchecked.
func TestQueryValuesWithoutTheRouteReadsNothing(t *testing.T) {
	t.Parallel()
	r := httptest.NewRequest(http.MethodGet, "/x?view=redacted&include=org_values", nil)
	if inc, red := accessReportProjection(r); inc || red {
		t.Fatalf("without WithQuery: include=%v redacted=%v, want neither", inc, red)
	}
}
