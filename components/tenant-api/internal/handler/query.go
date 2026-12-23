package handler

// The route's query, judged once by pkg/strictquery (shared with
// threshold-exporter; the query's counterpart of the request body's
// declaration, body.go).
//
// Every route says which parameters it takes, with their types, where it is
// registered — the endpoint is wrapped in WithQuery:
//
//	r.With(gate).Method(http.MethodGet, "/x", handler.WithQuery(handler.AccessReportQuery, h))
//
// and WithQuery answers anything strictquery.Parse refuses — a query that does
// not parse, a name given twice, a name not declared, an empty value, a value
// its parameter does not take, a required one missing — with 400 before the
// handler runs. A route that reads nothing declares NoQuery and refuses every
// parameter.
//
// The declaration is data a route walk can read: chi.Walk hands over each
// route's endpoint, and the endpoint is the *QueryRoute holding the Spec.
// TestEveryRouteDeclaresItsQuery (cmd/server) fails on a route whose endpoint
// is not one, and the same walk writes the query parameters of the OpenAPI
// document (cmd/server, `make api-docs`) — there is no query @Param
// annotation to keep beside it.
//
// The handler then reads the judged, typed values through the declarations
// (p.From(QueryValues(r)), p.Get(...)): it never holds the raw query. Reading
// r.URL.Query(), r.URL.RawQuery or url.ParseQuery is refused by forbidigo in
// internal/handler outside this file as well (rule text '#4733').

import (
	"context"
	"net/http"

	"github.com/vencil/threshold-exporter/pkg/strictquery"
)

type queryKey struct{}

// hasQuery reports whether r carries a query string at all; the rate
// limiter's probe exemption (#4799) asks it: a probe route takes no
// parameters, and "?&&" names none but is still charged.
func hasQuery(r *http.Request) bool {
	return r.URL.RawQuery != ""
}

// NoQuery is the query of a route that takes no parameters.
var NoQuery = strictquery.Declare()

// QueryRoute is a route's endpoint with the query parameters it takes.
type QueryRoute struct {
	// Spec is the parameters the route takes.
	Spec strictquery.Spec
	// Body is the body the route takes; nil when it takes none (body.go).
	Body *BodyRoute
	next http.Handler
}

// WithQuery wraps a route's endpoint h with the query it takes: a request is
// refused with 400 when strictquery.Parse refuses its query; what it accepts,
// QueryValues returns to h.
func WithQuery(spec strictquery.Spec, h http.Handler) *QueryRoute {
	body, _ := h.(*BodyRoute)
	return &QueryRoute{Spec: spec, Body: body, next: h}
}

func (q *QueryRoute) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	values, err := strictquery.Parse(r.URL.RawQuery, q.Spec)
	if err != nil {
		WriteJSONError(w, r, http.StatusBadRequest, err.Error())
		return
	}
	if q.Body == nil && !refuseBodyAndBaseHash(w, r) {
		return
	}
	q.next.ServeHTTP(w, r.WithContext(context.WithValue(r.Context(), queryKey{}, values)))
}

// QueryValues is the query WithQuery accepted for this request, to read
// through the route's declarations. A request that did not come through
// WithQuery has none — never the raw query read unchecked. Every route
// declares one (TestEveryRouteDeclaresItsQuery); a unit test that calls a
// handler directly wraps it in WithQuery to send a query.
func QueryValues(r *http.Request) strictquery.Values {
	v, _ := r.Context().Value(queryKey{}).(strictquery.Values)
	return v
}

// asyncParam is ?async= of the two batch routes. PR write-back mode reads it
// too and runs synchronously whatever it says (ADR-301), so a bad value is
// refused there as well.
var asyncParam = strictquery.Bool("async").Default(false).
	Describe("Run asynchronously: answer 202 with a task to poll (ignored in PR write-back mode, which runs synchronously).")

// BatchQuery is the query the two batch routes take.
var BatchQuery = strictquery.Declare(asyncParam)
