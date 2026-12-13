package rbac

import "net/http"

// headerLine is the one way this package reads an identity header: the value
// of its single line, and how many lines of that name arrived. The value is ""
// unless exactly one line arrived.
//
// oauth2-proxy strips the client's copy of every header it injects and joins
// any multi-valued header into one comma-separated line before forwarding, so
// a request it sent carries each identity header at most once. Two lines mean
// a hop appended its value instead of replacing it; Header.Get would then
// return the FIRST line, which may be the client's (first-value hijacking).
// RFC 9110 §5.3 allows several lines only for a field defined as a list.
// Callers refuse the value instead of picking one.
//
// golangci forbidigo keeps http.Header.Get/Values out of the rest of the
// package's non-test files.
func headerLine(r *http.Request, name string) (value string, lines int) {
	vals := r.Header.Values(name)
	if len(vals) != 1 {
		return "", len(vals)
	}
	return vals[0], 1
}
