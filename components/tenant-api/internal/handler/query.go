package handler

// One reading of a URL query (#4733), the query's counterpart of the request
// body's decodeBody (#4714).
//
// net/url reads a query four ways at once, and r.URL.Query() is all of them:
// a name given twice keeps the first value and drops the rest, a name in
// another case ("View") is a name not given, a name nobody reads is ignored,
// and a pair that does not parse (a ";" separator, a "%zz" escape) is dropped
// with its error. So "?view=redacted;view=full", "?veiw=redacted" and
// "?view=full&view=redacted" each asked for the redacted access report and
// got the full one, and "?enviroment=prod" searched every tenant.
//
// Every route says which names it takes, where it is registered:
//
//	r.With(gate, handler.AcceptQuery("view", "include")).Get(...)
//
// and AcceptQuery answers anything else with 400 before the handler runs. A
// route that reads nothing declares AcceptQuery() and refuses every
// parameter. TestEveryRouteDeclaresItsQuery (cmd/server) walks both routers
// and fails on a route without exactly one declaration.
//
// ⛔ The handler then reads through Query(r) — never r.URL.Query(),
// r.URL.RawQuery or url.ParseQuery, which forbidigo refuses in
// internal/handler outside this file (rule text '#4733').

import (
	"context"
	"fmt"
	"net/http"
	"net/url"
	"sort"
	"strings"
	"unicode/utf8"
)

type queryKey struct{}

// maxEchoedName is how much of a refused parameter name the 400 repeats.
const maxEchoedName = 64

// AcceptQuery is the route middleware that declares the query parameters a
// route takes. A request is refused with 400 when its query does not parse,
// names one parameter twice, or names one not in names. What it accepts,
// Query(r) returns.
func AcceptQuery(names ...string) func(http.Handler) http.Handler {
	accepted := make(map[string]bool, len(names))
	for _, n := range names {
		accepted[n] = true
	}
	return func(next http.Handler) http.Handler {
		return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			values, err := readQuery(r.URL.RawQuery, accepted)
			if err != nil {
				WriteJSONError(w, r, http.StatusBadRequest, err.Error())
				return
			}
			next.ServeHTTP(w, r.WithContext(context.WithValue(r.Context(), queryKey{}, values)))
		})
	}
}

// Query returns the query AcceptQuery accepted for this request. Every route
// declares one (TestEveryRouteDeclaresItsQuery); a handler called without the
// route — a unit test calling it directly — reads the raw query as net/url
// does, unchecked.
func Query(r *http.Request) url.Values {
	if v, ok := r.Context().Value(queryKey{}).(url.Values); ok {
		return v
	}
	v, _ := url.ParseQuery(r.URL.RawQuery)
	return v
}

// readQuery is AcceptQuery's check, apart from HTTP.
func readQuery(raw string, accepted map[string]bool) (url.Values, error) {
	values, err := url.ParseQuery(raw)
	if err != nil {
		return nil, fmt.Errorf("query string does not parse: %v", err)
	}
	names := make([]string, 0, len(values))
	for n := range values {
		names = append(names, n)
	}
	sort.Strings(names) // the same request, the same answer
	for _, n := range names {
		if !accepted[n] {
			return nil, fmt.Errorf("query parameter %q is not a parameter here (%s)", echo(n), takes(n, accepted))
		}
		if len(values[n]) > 1 {
			return nil, fmt.Errorf("query parameter %q given %d times; give it once", n, len(values[n]))
		}
	}
	return values, nil
}

// takes says what a route accepts instead of name.
func takes(name string, accepted map[string]bool) string {
	if len(accepted) == 0 {
		return "this endpoint takes no query parameters"
	}
	list := make([]string, 0, len(accepted))
	for a := range accepted {
		if strings.EqualFold(a, name) {
			return fmt.Sprintf("names match case: did you mean %q?", a)
		}
		list = append(list, a)
	}
	sort.Strings(list)
	return "parameters: " + strings.Join(list, ", ")
}

// echo bounds a caller-chosen name before a 400 repeats it.
func echo(name string) string {
	if len(name) <= maxEchoedName {
		return name
	}
	cut := maxEchoedName
	for cut > 0 && !utf8.RuneStart(name[cut]) { // do not split a character
		cut--
	}
	return name[:cut] + "…"
}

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
		return false, fmt.Errorf("query parameter \"async\" must be true or false (got %q)", echo(v))
	}
}
