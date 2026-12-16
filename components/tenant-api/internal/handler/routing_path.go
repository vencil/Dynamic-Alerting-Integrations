package handler

import "net/http"

// RoutingPath is the path chi routes r on (#4799): r.URL.RawPath when
// net/http set it — the client escaped the path otherwise than Go would, as
// in "/metric%73" — else r.URL.Path. Whatever compares a request's path with
// a route (the rate limiter's probe exemption, the event stream's timeout
// exemption) or names it in a log reads this one, so it judges and records
// the request chi actually hands on: "/metric%73" is not "/metrics" to chi,
// which answers it 404, so it is not "/metrics" to anything else either.
//
// ⛔ golangci forbidigo refuses r.URL.Path and r.URL.RawPath in
// internal/handler, internal/rbac and cmd/server outside this file.
func RoutingPath(r *http.Request) string {
	if routedOnRawPath(r) {
		return r.URL.RawPath
	}
	return r.URL.Path
}

// routedOnRawPath reports whether chi matched r on its escaped path, so a
// path parameter it extracted is still escaped (see decodedParam).
func routedOnRawPath(r *http.Request) bool {
	return r.URL.RawPath != ""
}
