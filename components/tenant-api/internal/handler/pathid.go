package handler

// One reading of a route's path parameters, the path's counterpart of
// WithQuery (query.go) and the body declaration (body.go).
//
// Each handler used to read chi.URLParam(r, "id") itself and pick its own
// check, and one picked none: GET /tenants/{id}/metrics sent ".." on to
// Prometheus while every other tenant route refused it. chi also decodes a
// parameter only when the client encoded it the way Go would: "a%20b"
// arrives as "a b", but "%5Fdefaults" and "%2E%2E" arrive as written, so two
// spellings of one id got two answers (RFC 3986 §6.2.2.2 makes them the same
// id).
//
// Every route says what each parameter of its pattern names, where it is
// registered:
//
//	r.With(handler.AcceptPathID(handler.Group),
//		handler.AcceptPathParam("tenant", handler.TenantWrite), gate, ...).Put("/members/{tenant}", ...)
//
// and the declaration decodes the value once, checks it for that kind and
// answers 400 naming the parameter before the gate and the handler run.
// TestEveryPathParamIsDeclaredOnce (cmd/server) walks both routers and fails
// on a parameter of a pattern without exactly one declaration, a declaration
// of a name the pattern does not have, a declaration after another
// middleware (the /audit routes, whose bar must answer first, are listed
// there with what runs before theirs), and a route with a * parameter.
// Once chi has matched a route, reading a parameter no declaration accepted
// panics (PathParam; a root middleware runs before matching and reads ""): a declaration missing, or placed after the gate that reads
// it, is a 500 on every request, not an unchecked value.
//
// ⛔ The gate and the handler then read through PathParam(r, name) or
// PathID(r) — never chi.URLParam, which forbidigo refuses in internal/handler
// and internal/rbac outside this file.

import (
	"context"
	"fmt"
	"net/http"
	"net/url"
	"strings"

	"github.com/go-chi/chi/v5"
	"github.com/vencil/threshold-exporter/pkg/strictquery"

	"github.com/vencil/tenant-api/internal/confd"
	"github.com/vencil/tenant-api/internal/groups"
	"github.com/vencil/tenant-api/internal/views"
)

// IDKind is what a route's path parameter names, and so how it is checked.
type IDKind int

const (
	// TenantRead: a tenant to read — any id that names a tenant file
	// (confd.ValidateTenantID), so a tenant whose name predates the id grammar
	// can still be read.
	TenantRead IDKind = iota + 1
	// TenantWrite: a tenant to write, or a write to check or preview —
	// confd.ValidateWritableTenantID, the id grammar and the reserved names too.
	TenantWrite
	// Group: a group id (groups.ValidateGroupID).
	Group
	// View: a saved view id (views.ValidateViewID).
	View
	// Opaque: a key looked up as given (a task, a federation token); one that
	// is not there is the handler's 404.
	Opaque
)

type pathParamKey struct{ name string }

// PathParamDecl is the handler AcceptPathParam wraps a route in: the declaration
// of one path parameter. It is a type of its own, not a closure, so a guard
// walking the router (chi.Walk) reads which parameter a route declares and as
// what (TestEveryPathParamIsDeclaredOnce, cmd/server).
type PathParamDecl struct {
	Name string
	Kind IDKind
	next http.Handler
}

// AcceptPathParam declares, where a route is registered, what its path
// parameter name names. The value is percent-decoded exactly once
// (decodedParam) and checked for kind; one that does not decode or does not
// pass is a 400 naming the parameter. What it accepts, PathParam(r, name)
// returns.
func AcceptPathParam(name string, kind IDKind) func(http.Handler) http.Handler {
	if kind < TenantRead || kind > Opaque {
		panic(fmt.Sprintf("AcceptPathParam(%q): unknown IDKind %d", name, kind))
	}
	if name == "" || strings.ContainsAny(name, "{}/:") {
		panic(fmt.Sprintf("AcceptPathParam: %q is not a path parameter name", name))
	}
	return func(next http.Handler) http.Handler {
		return &PathParamDecl{Name: name, Kind: kind, next: next}
	}
}

// AcceptPathID is AcceptPathParam("id", kind).
func AcceptPathID(kind IDKind) func(http.Handler) http.Handler {
	return AcceptPathParam("id", kind)
}

func (p *PathParamDecl) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	v, err := decodedParam(r, p.Name)
	if err == nil {
		err = checkID(p.Kind, v)
	}
	if err != nil {
		WriteJSONError(w, r, http.StatusBadRequest, "path parameter {"+p.Name+"}: "+err.Error())
		return
	}
	p.next.ServeHTTP(w, r.WithContext(context.WithValue(r.Context(), pathParamKey{p.Name}, v)))
}

// PathParam returns the path parameter name AcceptPathParam accepted for
// this request. Read inside a router — chi matched a route pattern — before
// or without that declaration, it panics: the route is wrong, and "" would
// not do, since a rule granting "*" lets "" through. Only a handler called
// without a route — a unit test calling it directly — reads chi's value,
// decoded and not checked for any kind, but never one that could leave the
// directory it names a file in ("" instead).
func PathParam(r *http.Request, name string) string {
	if v, ok := r.Context().Value(pathParamKey{name}).(string); ok {
		return v
	}
	if rc := chi.RouteContext(r.Context()); rc != nil && len(rc.RoutePatterns) > 0 {
		panic(fmt.Sprintf("path parameter {%s} read on route %q before any handler.AcceptPathParam(%q, ...) accepted it",
			name, rc.RoutePattern(), name))
	}
	v, err := decodedParam(r, name)
	if err != nil || strings.Contains(v, "..") || strings.ContainsAny(v, `/\`) {
		return ""
	}
	return v
}

// PathID is PathParam(r, "id").
func PathID(r *http.Request) string {
	return PathParam(r, "id")
}

// decodedParam is chi's path parameter name decoded exactly once. chi
// matches on r.URL.RawPath when net/http set it — the client escaped the path
// otherwise than Go would — and leaves the value as escaped; otherwise it
// matches on r.URL.Path, which net/http already decoded, and decoding again
// would turn "%2541" into "A".
func decodedParam(r *http.Request, name string) (string, error) {
	raw := chi.URLParam(r, name)
	if !routedOnRawPath(r) {
		return raw, nil
	}
	v, err := url.PathUnescape(raw)
	if err != nil {
		return "", fmt.Errorf("does not decode: %v", err)
	}
	return v, nil
}

// IDParam declares a query parameter whose value is an id of kind, checked
// the way AcceptPathID checks a path {id} (checkID).
func IDParam(name string, kind IDKind) *strictquery.Param[string] {
	if kind < TenantRead || kind > Opaque {
		panic(fmt.Sprintf("IDParam: unknown IDKind %d", kind))
	}
	return strictquery.Custom(name, func(s string) (string, error) {
		if err := checkID(kind, s); err != nil {
			return "", fmt.Errorf("is not an id here: %v (got %q)", err, strictquery.Echo(s))
		}
		return s, nil
	})
}

// checkID calls each kind's check directly, not through a function value,
// so a static analyser (CodeQL's path-injection query) sees the guard
// between the id and the file it names.
func checkID(kind IDKind, id string) error {
	switch kind {
	case TenantRead:
		return confd.ValidateTenantID(id)
	case TenantWrite:
		return confd.ValidateWritableTenantID(id)
	case Group:
		return groups.ValidateGroupID(id)
	case View:
		return views.ValidateViewID(id)
	default: // Opaque
		if id == "" {
			return fmt.Errorf("id must not be empty")
		}
		return nil
	}
}
