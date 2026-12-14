package handler

// The route's request body and X-DA-Base-Hash, declared where the handler is
// built (#4821; the body's counterpart of the query's WithQuery).
//
// A handler that takes a body is built by one of:
//
//	JSONBody(d.WriteBodyCap(), func(w http.ResponseWriter, r *http.Request, req *T) { … })
//	RawBody("application/yaml", d.WriteBodyCap(), func(w http.ResponseWriter, r *http.Request, raw []byte) { … })
//	IgnoredBody(h)
//	NoBody(h)           // no body, but X-DA-Base-Hash declared (WithBaseHash)
//
// JSONBody's T is the type of the handler's own argument, so the type the
// OpenAPI document names and the type the body is decoded into are one type
// by construction. The route reads the body under its cap (413 over it),
// requires Content-Type: application/json for a JSON body (415), decodes it
// with strictjson.DecodeDeclared — no unknown, duplicate or miscased name, a
// `binding:"required"` field present, null only in an `extensions:"x-nullable"`
// field — and only then runs the handler. RawBody hands the handler the bytes,
// whatever their Content-Type (#4768: the tenant YAML routes read their body
// as PUT reads it). IgnoredBody does not read it: POST /tenants/simulate
// answers 501 whatever is sent (the portal widget sends a body and reads the
// 501).
//
// A route whose endpoint is none of these takes no body: WithQuery refuses a
// non-empty one with 400 — `{}`, `null` and whitespace included. The same
// holds for X-DA-Base-Hash: a route takes it only when its BodyRoute declares
// it (WithBaseHash); everywhere else it is a 400, so a caller never believes a
// precondition was judged that was not.
//
// The declaration is data a route walk reads (*BodyRoute's exported fields),
// and the OpenAPI document's body parameter, consumes and X-DA-Base-Hash
// parameter are written from it (cmd/server, `make api-docs`): there is no
// body @Param, @Accept or X-DA-Base-Hash @Param annotation to keep beside it.
//
// ⛔ Reading r.Body outside read_body_capped.go, or decoding JSON with
// encoding/json, is refused by forbidigo in internal/handler (rules tagged
// #2778 and #4714): a handler that reads its body itself reads it unchecked.

import (
	"context"
	"fmt"
	"mime"
	"net/http"
	"reflect"

	"github.com/vencil/tenant-api/internal/httphdr"
	"github.com/vencil/threshold-exporter/pkg/strictjson"
)

// BodyCap reads a route's body under the route's byte cap, answering a body
// over it with 413 (see readBodyCapped).
type BodyCap func(w http.ResponseWriter, r *http.Request) ([]byte, bool)

// WriteBodyCap is the cap of the write routes: d.MaxBody(), named by
// TA_MAX_BODY_BYTES in the 413.
func (d *Deps) WriteBodyCap() BodyCap {
	return func(w http.ResponseWriter, r *http.Request) ([]byte, bool) { return readLimitedBody(w, r, d) }
}

// BatchBodyCap is the batch routes' tighter cap (d.BatchBodyLimit()).
func (d *Deps) BatchBodyCap() BodyCap {
	return func(w http.ResponseWriter, r *http.Request) ([]byte, bool) {
		limit, knob := d.BatchBodyLimit()
		return readBodyWithin(w, r, limit, knob)
	}
}

// BodyKind is what a route does with a request body.
type BodyKind int

const (
	// BodyNone: the route takes no body (any non-empty body is a 400).
	BodyNone BodyKind = iota
	// BodyJSON: a JSON object decoded into BodyRoute.Type.
	BodyJSON
	// BodyRaw: the bytes, of BodyRoute.MediaType, handed to the handler.
	BodyRaw
	// BodyIgnored: whatever is sent is not read (POST /tenants/simulate).
	BodyIgnored
)

// Presence is whether a route takes a request header.
type Presence int

const (
	// NotAccepted: the header is refused with 400.
	NotAccepted Presence = iota
	// Optional: the header may be left out.
	Optional
	// Required: the header must be sent.
	Required
)

// jsonMediaType is the one Content-Type a JSON body is accepted with.
const jsonMediaType = "application/json"

// BodyRoute is a handler with the request body and X-DA-Base-Hash it takes.
type BodyRoute struct {
	Kind BodyKind
	// Type is the struct a BodyJSON body is decoded into.
	Type reflect.Type
	// MediaType is the body's Content-Type as documented (consumes).
	MediaType string
	// BaseHash is whether the route takes X-DA-Base-Hash, and BaseHashDoc
	// what it means there (the OpenAPI parameter's description).
	BaseHash    Presence
	BaseHashDoc string

	read  BodyCap
	serve func(w http.ResponseWriter, r *http.Request, raw []byte)
}

// JSONBody is h taking a JSON body of type T, read under read's cap.
func JSONBody[T any](read BodyCap, h func(w http.ResponseWriter, r *http.Request, req *T)) *BodyRoute {
	return &BodyRoute{
		Kind: BodyJSON, Type: reflect.TypeFor[T](), MediaType: jsonMediaType, read: read,
		serve: func(w http.ResponseWriter, r *http.Request, raw []byte) {
			var req T
			if err := strictjson.DecodeDeclared(raw, &req); err != nil {
				WriteJSONError(w, r, http.StatusBadRequest, "invalid JSON: "+err.Error())
				return
			}
			h(w, r, &req)
		},
	}
}

// RawBody is h taking the body's bytes, documented as mediaType and read
// under read's cap whatever Content-Type is sent.
func RawBody(mediaType string, read BodyCap, h func(w http.ResponseWriter, r *http.Request, raw []byte)) *BodyRoute {
	return &BodyRoute{Kind: BodyRaw, MediaType: mediaType, read: read, serve: h}
}

// NoBody is h, which takes no body — a non-empty one is a 400, as on a
// route that declares nothing — but may declare X-DA-Base-Hash
// (DELETE /groups/{id}, #4828).
func NoBody(h http.Handler) *BodyRoute {
	return &BodyRoute{Kind: BodyNone, serve: func(w http.ResponseWriter, r *http.Request, _ []byte) { h.ServeHTTP(w, r) }}
}

// IgnoredBody is h, which answers without reading whatever body is sent.
func IgnoredBody(h http.Handler) *BodyRoute {
	return &BodyRoute{Kind: BodyIgnored, serve: func(w http.ResponseWriter, r *http.Request, _ []byte) { h.ServeHTTP(w, r) }}
}

// WithBaseHash declares that the route takes X-DA-Base-Hash, Optional or
// Required, with what it means there; the handler reads the judged value
// with RequestBaseHash.
func (b *BodyRoute) WithBaseHash(p Presence, doc string) *BodyRoute {
	b.BaseHash, b.BaseHashDoc = p, doc
	return b
}

type baseHashKey struct{}

// sentBaseHash is the X-DA-Base-Hash a route accepted: the value, and
// whether it was sent at all.
type sentBaseHash struct {
	value string
	sent  bool
}

func (b *BodyRoute) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	hash, ok := judgeBaseHash(w, r, b.BaseHash)
	if !ok {
		return
	}
	r = r.WithContext(context.WithValue(r.Context(), baseHashKey{}, hash))
	if b.Kind == BodyIgnored {
		b.serve(w, r, nil)
		return
	}
	if b.Kind == BodyNone {
		if refuseBody(w, r) {
			b.serve(w, r, nil)
		}
		return
	}
	if b.Kind == BodyJSON && !jsonContentType(w, r) {
		return
	}
	raw, ok := b.read(w, r)
	if !ok {
		return
	}
	b.serve(w, r, raw)
}

// RequestBaseHash is the X-DA-Base-Hash the route accepted ("" when none was
// sent) and whether one was sent. A route that does not declare the header
// refused it, so it reads ("", false).
func RequestBaseHash(r *http.Request) (string, bool) {
	h, _ := r.Context().Value(baseHashKey{}).(sentBaseHash)
	return h.value, h.sent
}

// jsonContentType refuses a JSON route's request whose Content-Type is not
// application/json (parameters such as charset are fine): 415, or 400 when
// the header is given on several lines.
func jsonContentType(w http.ResponseWriter, r *http.Request) bool {
	v, lines := httphdr.Line(r, "Content-Type")
	if lines > 1 {
		WriteJSONError(w, r, http.StatusBadRequest, fmt.Sprintf("Content-Type given on %d lines; give it once", lines))
		return false
	}
	mt, _, err := mime.ParseMediaType(v)
	if lines == 0 || err != nil || mt != jsonMediaType {
		WriteJSONError(w, r, http.StatusUnsupportedMediaType,
			"this endpoint takes a JSON body: send it with Content-Type: application/json")
		return false
	}
	return true
}

// refuseBodyAndBaseHash answers a request to a route that declares nothing:
// a non-empty body, or an X-DA-Base-Hash, is a 400.
func refuseBodyAndBaseHash(w http.ResponseWriter, r *http.Request) bool {
	if _, ok := judgeBaseHash(w, r, NotAccepted); !ok {
		return false
	}
	return refuseBody(w, r)
}

// refuseBody answers a non-empty body with 400; true when there is none.
func refuseBody(w http.ResponseWriter, r *http.Request) bool {
	empty, err := bodyIsEmpty(r)
	if err != nil {
		WriteJSONError(w, r, http.StatusBadRequest, "failed to read request body: "+err.Error())
		return false
	}
	if !empty {
		WriteJSONError(w, r, http.StatusBadRequest, "this endpoint takes no request body; send the request without one")
		return false
	}
	return true
}
