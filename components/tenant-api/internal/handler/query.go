package handler

// The route's query, read once by pkg/strictquery (shared with
// threshold-exporter; the query's counterpart of the request body's
// decodeBody).
//
// Every route says which names it takes, where it is registered:
//
//	r.With(gate, handler.AcceptQuery("view", "include")).Get(...)
//
// and AcceptQuery answers anything strictquery.Read refuses — a query that
// does not parse, a name given twice, a name not declared — with 400 before
// the handler runs. A route that reads nothing declares AcceptQuery() and
// refuses every parameter. TestEveryRouteDeclaresItsQuery (cmd/server) walks
// both routers and fails on a route without exactly one declaration.
//
// ⛔ The handler then reads through Query(r) — never r.URL.Query(),
// r.URL.RawQuery or url.ParseQuery, which forbidigo refuses in
// internal/handler outside this file (rule text '#4733').

import (
	"context"
	"fmt"
	"net/http"
	"net/url"

	"github.com/vencil/threshold-exporter/pkg/strictquery"
)

type queryKey struct{}

// hasQuery reports whether r carries a query string at all; the rate
// limiter's probe exemption (#4799) asks it, since a probe route accepts none.
func hasQuery(r *http.Request) bool {
	return r.URL.RawQuery != ""
}

// AcceptQuery is the route middleware that declares the query parameters a
// route takes. A request is refused with 400 when strictquery.Read refuses
// its query. What it accepts, Query(r) returns.
func AcceptQuery(names ...string) func(http.Handler) http.Handler {
	accepted := strictquery.Accept(names...)
	return func(next http.Handler) http.Handler {
		return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			values, err := strictquery.Read(r.URL.RawQuery, accepted)
			if err != nil {
				WriteJSONError(w, r, http.StatusBadRequest, err.Error())
				return
			}
			next.ServeHTTP(w, r.WithContext(context.WithValue(r.Context(), queryKey{}, values)))
		})
	}
}

// Query returns the query AcceptQuery accepted for this request. A request
// that did not come through AcceptQuery has no query to read: Query returns
// none, never the raw one unchecked. Every route declares one
// (TestEveryRouteDeclaresItsQuery); a unit test that calls a handler
// directly wraps it in AcceptQuery to send a query.
func Query(r *http.Request) url.Values {
	if v, ok := r.Context().Value(queryKey{}).(url.Values); ok {
		return v
	}
	return url.Values{}
}

// BatchQuery is the query the two batch routes take: ?async=, read by
// asyncRequested.
var BatchQuery = []string{"async"}

// asyncRequested reads ?async= of the two batch routes: "true", "false",
// empty or absent — anything else (async=1, async=TRUE) is a 400, not a quiet
// synchronous run. PR write-back mode reads it too and runs synchronously
// whatever it says (ADR-009), so a bad value is refused there as well.
func asyncRequested(r *http.Request) (bool, error) {
	switch v := Query(r).Get("async"); v {
	case "", "false":
		return false, nil
	case "true":
		return true, nil
	default:
		return false, fmt.Errorf("query parameter \"async\" must be true or false (got %q)", strictquery.Echo(v))
	}
}
