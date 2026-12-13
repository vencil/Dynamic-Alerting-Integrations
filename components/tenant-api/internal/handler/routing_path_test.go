package handler

import (
	"bytes"
	"encoding/json"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"testing"
)

// TestRoutingPath pins the path chi routes on (#4799): the escaped spelling
// when net/http kept one, else the decoded path.
func TestRoutingPath(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct{ target, want string }{
		{"/metrics", "/metrics"},
		{"/metric%73", "/metric%73"},
		{"/api/v1/tenants/a%2Fb", "/api/v1/tenants/a%2Fb"},
		{"/api/v1/tenants/a%20b", "/api/v1/tenants/a b"},
	} {
		req := httptest.NewRequest(http.MethodGet, tc.target, nil)
		if got := RoutingPath(req); got != tc.want {
			t.Errorf("RoutingPath(%q) = %q, want %q", tc.target, got, tc.want)
		}
	}
}

// TestSkipsRateLimit: only a GET with no query whose routing path is a skip
// path is exempt (#4799).
func TestSkipsRateLimit(t *testing.T) {
	t.Parallel()
	cfg := DefaultRateLimit()
	for _, tc := range []struct {
		method, target string
		want           bool
	}{
		{http.MethodGet, "/metrics", true},
		{http.MethodGet, "/health", true},
		{http.MethodHead, "/health", false},
		{http.MethodGet, "/metrics?x=1", false},
		{http.MethodGet, "/metric%73", false},
		{http.MethodPost, "/metrics", false},
		{http.MethodPut, "/ready", false},
		{http.MethodGet, "/api/v1/tenants", false},
	} {
		req := httptest.NewRequest(tc.method, tc.target, nil)
		if got := skipsRateLimit(cfg, req); got != tc.want {
			t.Errorf("skipsRateLimit(%s %s) = %v, want %v", tc.method, tc.target, got, tc.want)
		}
	}
}

// TestSlogRequestLogger_PathIsTheRoutedPath: the request log names the path
// chi routed, so a 404 for "/metric%73" is not logged as "/metrics" (#4799).
func TestSlogRequestLogger_PathIsTheRoutedPath(t *testing.T) {
	// Not t.Parallel(): swaps the slog default (see
	// TestSlogRequestLogger_EmitsStructuredLine).
	orig := slog.Default()
	defer slog.SetDefault(orig)
	var buf bytes.Buffer
	slog.SetDefault(slog.New(slog.NewJSONHandler(&buf, &slog.HandlerOptions{Level: slog.LevelDebug})))

	h := SlogRequestLogger(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusNotFound)
	}))
	h.ServeHTTP(httptest.NewRecorder(), resolved(httptest.NewRequest(http.MethodGet, "/metric%73", nil)))

	var entry map[string]any
	if err := json.Unmarshal(buf.Bytes(), &entry); err != nil {
		t.Fatalf("log line not JSON: %v\n%s", err, buf.String())
	}
	if entry["path"] != "/metric%73" {
		t.Errorf("path = %v, want /metric%%73 (the path chi routed)", entry["path"])
	}
}

// TestPanicAndWithheldErrorLogs_PathIsTheRoutedPath: the panic log
// (Recoverer) and the withheld-error log name the routed path too (#4799).
func TestPanicAndWithheldErrorLogs_PathIsTheRoutedPath(t *testing.T) {
	// Not t.Parallel(): swaps the slog default.
	orig := slog.Default()
	defer slog.SetDefault(orig)
	for name, run := range map[string]func(*http.Request){
		"panic": func(r *http.Request) {
			Recoverer(http.HandlerFunc(func(http.ResponseWriter, *http.Request) {
				panic("boom")
			})).ServeHTTP(httptest.NewRecorder(), r)
		},
		"withheld error": func(r *http.Request) {
			logWithheldError(r, http.StatusInternalServerError, "rid", "detail")
		},
	} {
		var buf bytes.Buffer
		slog.SetDefault(slog.New(slog.NewJSONHandler(&buf, &slog.HandlerOptions{Level: slog.LevelDebug})))
		run(httptest.NewRequest(http.MethodGet, "/metric%73", nil))
		var entry map[string]any
		if err := json.Unmarshal(bytes.SplitN(buf.Bytes(), []byte("\n"), 2)[0], &entry); err != nil {
			t.Fatalf("%s: log line not JSON: %v\n%s", name, err, buf.String())
		}
		if entry["path"] != "/metric%73" {
			t.Errorf("%s: path = %v, want /metric%%73 (the path chi routed)", name, entry["path"])
		}
	}
}
