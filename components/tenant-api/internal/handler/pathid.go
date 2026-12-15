package handler

// One reading of the {id} path parameter, the path's counterpart of
// WithQuery (query.go) and the body declaration (body.go).
//
// Each handler used to read chi.URLParam(r, "id") itself and pick its own
// check, and one picked none: GET /tenants/{id}/metrics sent ".." on to
// Prometheus while every other tenant route refused it. chi also decodes the
// id only when the client encoded it the way Go would: "a%20b" arrives as
// "a b", but "%5Fdefaults" and "%2E%2E" arrive as written, so two spellings
// of one id got two answers (RFC 3986 §6.2.2.2 makes them the same id).
//
// Every route with {id} says what the id names, where it is registered:
//
//	r.With(handler.AcceptPathID(handler.TenantWrite), gate, ...).Put(...)
//
// and AcceptPathID decodes the id once, checks it for that kind and answers
// 400 before the gate and the handler run. TestEveryIDRouteDeclaresItsKind
// (cmd/server) walks both routers and fails on an {id} route without exactly
// one declaration, or a route without {id} with one.
//
// ⛔ The gate and the handler then read through PathID(r) — never
// chi.URLParam, which forbidigo refuses in internal/handler and internal/rbac
// outside this file.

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

// IDKind is what a route's {id} names, and so how it is checked.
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

type pathIDKey struct{}

// AcceptPathID is the route middleware that declares what the route's {id}
// names. The id is percent-decoded exactly once (decodedID) and checked for
// kind; an id that does not decode or does not pass is a 400. What it
// accepts, PathID(r) returns.
func AcceptPathID(kind IDKind) func(http.Handler) http.Handler {
	if kind < TenantRead || kind > Opaque {
		panic(fmt.Sprintf("AcceptPathID: unknown IDKind %d", kind))
	}
	return func(next http.Handler) http.Handler {
		return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			id, err := decodedID(r)
			if err == nil {
				err = checkID(kind, id)
			}
			if err != nil {
				WriteJSONError(w, r, http.StatusBadRequest, err.Error())
				return
			}
			next.ServeHTTP(w, r.WithContext(context.WithValue(r.Context(), pathIDKey{}, id)))
		})
	}
}

// PathID returns the {id} AcceptPathID accepted for this request. Every {id}
// route declares one (TestEveryIDRouteDeclaresItsKind); a handler called
// without the route — a unit test calling it directly — reads chi's value,
// decoded and not checked for any kind, but never one that could leave the
// directory it names a file in ("" instead).
func PathID(r *http.Request) string {
	if id, ok := r.Context().Value(pathIDKey{}).(string); ok {
		return id
	}
	id, err := decodedID(r)
	if err != nil || strings.Contains(id, "..") || strings.ContainsAny(id, `/\`) {
		return ""
	}
	return id
}

type pathMemberKey struct{}

// MemberParam is the name of the second path parameter of
// /groups/{id}/members/{tenant} (#4839): the member tenant the request adds
// or removes.
const MemberParam = "tenant"

// AcceptPathMember is the route middleware of /groups/{id}/members/{tenant}
// (#4839): {tenant} decoded exactly once, as AcceptPathID decodes {id}, and
// checked for kind — TenantWrite or TenantRead, nothing else; otherwise 400.
// What it accepts, PathMember(r) returns. TestEveryMemberRouteDeclaresIt
// (cmd/server) fails on a {tenant} route without exactly one, and pins each
// route's kind.
//
// The two member routes ask different things (#4866). Adding a member
// (PUT) declares TenantWrite: the rule every new member of a group is held to
// (confd.ValidateWritableTenantID, as memberViolations). Removing one
// (DELETE) declares TenantRead (confd.ValidateTenantID): a stored member may
// be an existing tenant the write rule refuses — outside the id grammar
// (ADR-035: `Team_A`) or the reserved `batch` — and removing it must stay
// possible; it is the same rule groups.ParseConfig keeps a stored member by.
// The permission is unchanged: the handler still demands write on that
// tenant.
func AcceptPathMember(kind IDKind) func(http.Handler) http.Handler {
	if kind != TenantRead && kind != TenantWrite {
		panic(fmt.Sprintf("AcceptPathMember: IDKind %d is not a tenant kind", kind))
	}
	return func(next http.Handler) http.Handler {
		return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			id, err := decodedParam(r, MemberParam)
			if err == nil {
				err = checkID(kind, id)
			}
			if err != nil {
				WriteJSONError(w, r, http.StatusBadRequest, "member tenant: "+err.Error())
				return
			}
			next.ServeHTTP(w, r.WithContext(context.WithValue(r.Context(), pathMemberKey{}, id)))
		})
	}
}

// PathMember returns the {tenant} AcceptPathMember accepted for this
// request. A handler called without the route — a unit test calling it
// directly — reads chi's value, decoded and not checked, as PathID does, but
// never one that could leave a directory ("" instead).
func PathMember(r *http.Request) string {
	if id, ok := r.Context().Value(pathMemberKey{}).(string); ok {
		return id
	}
	id, err := decodedParam(r, MemberParam)
	if err != nil || strings.Contains(id, "..") || strings.ContainsAny(id, `/\`) {
		return ""
	}
	return id
}

// decodedID is chi's {id} decoded exactly once. chi matches on r.URL.RawPath
// when net/http set it — the client escaped the path otherwise than Go would
// — and leaves the id as escaped; otherwise it matches on r.URL.Path, which
// net/http already decoded, and decoding again would turn "%2541" into "A".
func decodedID(r *http.Request) (string, error) {
	return decodedParam(r, "id")
}

// decodedParam is chi's path parameter name decoded exactly once (see
// decodedID).
func decodedParam(r *http.Request, name string) (string, error) {
	raw := chi.URLParam(r, name)
	if !routedOnRawPath(r) {
		return raw, nil
	}
	id, err := url.PathUnescape(raw)
	if err != nil {
		return "", fmt.Errorf("path id does not decode: %v", err)
	}
	return id, nil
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
