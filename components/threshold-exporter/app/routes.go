package main

// The HTTP routes of threshold-exporter, one table: each entry names its
// method, its path, and the query it takes, and buildMux registers exactly
// these. A route either declares the query names it reads — the request's
// query goes through strictquery.Read, and anything it refuses (a pair that
// does not parse, a name given twice, a name not declared) is a 400 before
// the handler writes anything — or says queryIgnored: the probes and the
// scrape read no query, so none is judged.
//
// ⛔ A handler reads the values the table handed it, never r.URL.Query(),
// r.URL.RawQuery, url.ParseQuery or r.Form*: golangci forbidigo refuses those
// outside this file and pkg/strictquery.
//
// The method is part of the pattern (Go 1.22 ServeMux): "GET" also answers
// HEAD, and another method gets the mux's 405 with an Allow header, before
// the query is read.

import (
	"net/http"
	"net/url"

	"github.com/vencil/threshold-exporter/pkg/strictquery"
)

// route is one entry of the table.
type route struct {
	// pattern is the ServeMux pattern: "GET /path", or a bare path for a
	// route that answers every method (the probes and the scrape).
	pattern string
	// query is the names the route takes; nil exactly when queryIgnored.
	query strictquery.Names
	// queryIgnored: the route reads no query and judges none.
	queryIgnored bool
	serve        func(w http.ResponseWriter, r *http.Request, q url.Values)
}

// takesNoQuery adapts a handler that reads no query.
func takesNoQuery(h http.Handler) func(http.ResponseWriter, *http.Request, url.Values) {
	return func(w http.ResponseWriter, r *http.Request, _ url.Values) { h.ServeHTTP(w, r) }
}

// routes is the table.
func routes(manager *ConfigManager, collector *ThresholdCollector) []route {
	return []route{
		{pattern: "/metrics", queryIgnored: true, serve: takesNoQuery(collector.MetricsHandler())},
		{pattern: "/health", queryIgnored: true, serve: takesNoQuery(http.HandlerFunc(healthHandler))},
		{pattern: "/ready", queryIgnored: true, serve: takesNoQuery(readyHandler(manager))},
		{pattern: "GET /api/v1/config", query: strictquery.Accept("at"), serve: configViewHandler(manager)},
		// The machine-read identity of the installed config (composite
		// hash + parse-failed keys), for patch-config's post-write
		// verification.
		{pattern: "GET /api/v1/config/identity", query: strictquery.Accept(), serve: takesNoQuery(configIdentityHandler(manager))},
		// Ephemeral simulate primitive. Stateless — no shared writer to
		// manager, no disk IO; safe to colocate with the read-only API.
		{pattern: "POST /api/v1/tenants/simulate", query: strictquery.Accept(), serve: takesNoQuery(simulateHandler())},
	}
}

// handler is the route as an http.Handler: the query judged, then serve.
func (rt route) handler() http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if rt.queryIgnored {
			rt.serve(w, r, nil)
			return
		}
		q, err := strictquery.Read(r.URL.RawQuery, rt.query)
		if err != nil {
			http.Error(w, err.Error(), http.StatusBadRequest)
			return
		}
		rt.serve(w, r, q)
	})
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
