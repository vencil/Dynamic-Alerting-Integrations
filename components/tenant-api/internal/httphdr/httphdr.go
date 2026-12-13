// Package httphdr is how tenant-api reads a request header whose value it
// acts on: the identity headers oauth2-proxy injects (internal/rbac) and the
// X-DA-Base-Hash precondition (internal/handler).
package httphdr

import "net/http"

// Line returns the value of name's single line and how many lines of that
// name arrived. The value is "" unless exactly one line arrived; the caller
// refuses the request (or the header) instead of picking a line.
//
// Header.Get returns the FIRST of several lines and Header.Values leaves the
// pick to the caller, so a line a hop appended next to the client's — or a
// second line the client sent — could decide the answer. oauth2-proxy strips
// the client's copy of every header it injects and joins a multi-valued one
// into one comma-separated line, so a request it forwarded carries each
// identity header at most once. RFC 9110 §5.3 allows several lines only for a
// field defined as a list; none of the headers read here is one.
//
// golangci forbidigo keeps http.Header.Get/Values out of the non-test files
// of internal/rbac and internal/handler.
func Line(r *http.Request, name string) (value string, lines int) {
	vals := r.Header.Values(name)
	if len(vals) != 1 {
		return "", len(vals)
	}
	return vals[0], 1
}
