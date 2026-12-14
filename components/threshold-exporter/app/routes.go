package main

// The HTTP routes of threshold-exporter, one table: each entry names its
// method, its path, and the query it takes, and buildMux registers exactly
// these. A route either declares the query parameters it reads, with their
// types — the request's query goes through strictquery.Parse, and anything it
// refuses (a pair that does not parse, a name given twice, a name not
// declared, an empty value, a value of the wrong type) is a 400 before the
// handler writes anything — or says queryIgnored: the probes and the scrape
// read no query, so none is judged.
//
// ⛔ A handler gets strictquery.Values — the judged, typed values, read
// through the declarations — never the raw query; r.URL.Query(),
// r.URL.RawQuery, url.ParseQuery and r.Form* are refused by golangci
// forbidigo outside this file and pkg/strictquery as well.
//
// The body is declared the same way: a route that reads one says
// takesBody (only /simulate, which reads and judges it itself); every other
// route answers a non-empty body — `{}` and whitespace included — with 400
// before its handler runs, so a body a caller believes was read is never
// dropped unread (tenant-api's routes hold the same rule).
//
// The method is part of the pattern (Go 1.22 ServeMux): "GET" also answers
// HEAD, and another method gets the mux's 405 with an Allow header, before
// the query is read.

import (
	"io"
	"net/http"

	"github.com/vencil/threshold-exporter/pkg/strictquery"
)

// route is one entry of the table.
type route struct {
	// pattern is the ServeMux pattern: "GET /path", or a bare path for a
	// route that answers every method (the probes and the scrape).
	pattern string
	// query is the parameters the route takes; nil exactly when queryIgnored.
	query *strictquery.Spec
	// queryIgnored: the route reads no query and judges none.
	queryIgnored bool
	// takesBody: the route reads a request body; without it, a non-empty
	// one is a 400.
	takesBody bool
	serve     func(w http.ResponseWriter, r *http.Request, q strictquery.Values)
}

// takesNoQuery adapts a handler that reads no query.
func takesNoQuery(h http.Handler) func(http.ResponseWriter, *http.Request, strictquery.Values) {
	return func(w http.ResponseWriter, r *http.Request, _ strictquery.Values) { h.ServeHTTP(w, r) }
}

// noQuery is the query of a route that takes no parameters.
var noQuery = strictquery.Declare()

// routes is the table.
func routes(manager *ConfigManager, collector *ThresholdCollector) []route {
	return []route{
		{pattern: "/metrics", queryIgnored: true, serve: takesNoQuery(collector.MetricsHandler())},
		{pattern: "/health", queryIgnored: true, serve: takesNoQuery(http.HandlerFunc(healthHandler))},
		{pattern: "/ready", queryIgnored: true, serve: takesNoQuery(readyHandler(manager))},
		{pattern: "GET /api/v1/config", query: &configViewQuery, serve: configViewHandler(manager)},
		// Ephemeral simulate primitive. Stateless — no shared writer to
		// manager, no disk IO; safe to colocate with the read-only API.
		{pattern: "POST /api/v1/tenants/simulate", query: &noQuery, takesBody: true, serve: takesNoQuery(simulateHandler())},
	}
}

// handler is the route as an http.Handler: the query and the body judged,
// then serve.
func (rt route) handler() http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if !rt.takesBody && !bodyIsEmpty(r) {
			http.Error(w, "this endpoint takes no request body; send the request without one", http.StatusBadRequest)
			return
		}
		if rt.queryIgnored {
			rt.serve(w, r, strictquery.Values{})
			return
		}
		q, err := strictquery.Parse(r.URL.RawQuery, *rt.query)
		if err != nil {
			http.Error(w, err.Error(), http.StatusBadRequest)
			return
		}
		rt.serve(w, r, q)
	})
}

// bodyIsEmpty reports whether r carries no body: it reads at most one byte
// (a body that cannot be read counts as one).
func bodyIsEmpty(r *http.Request) bool {
	if r.Body == nil || r.Body == http.NoBody {
		return true
	}
	_, err := io.ReadAtLeast(r.Body, make([]byte, 1), 1)
	return err == io.EOF
}

// buildMux wires the routing table for the read-only API + simulate
// primitive + Prometheus scrape endpoint. Kept separate from
// buildServer so tests can construct a mux without binding a port.
func buildMux(manager *ConfigManager, collector *ThresholdCollector) *http.ServeMux {
	mux := http.NewServeMux()
	for _, rt := range routes(manager, collector) {
		mux.Handle(rt.pattern, rt.handler())
	}
	return mux
}
