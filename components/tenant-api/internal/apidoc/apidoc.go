// Package apidoc writes what tenant-api's OpenAPI document says about each
// operation's request — its query parameters (#4802), its body, the body's
// Content-Type and the X-DA-Base-Hash header (#4821) — from the routes'
// declarations.
//
// Each route declares what it takes where it is built: the query by
// handler.WithQuery (pkg/strictquery), the body and X-DA-Base-Hash by
// handler.JSONBody / RawBody / IgnoredBody and WithBaseHash — the same
// declarations the route judges requests by. swag cannot read them (swag
// reads @Param comments), so there is no query, body or X-DA-Base-Hash @Param
// and no @Accept annotation: swag's output carries the path parameters and the schemas, and Patch
// adds the rest. cmd/server walks the router and calls it (`make api-docs`,
// after swag and gen-error-contract); its test fails while the committed docs
// differ.
//
// The body's schema is still swag's: swag writes a definition only for a type
// an annotation names, so `make api-docs` first writes an anchor file into the
// package of each body type (Anchors: one operation under AnchorPrefix, one
// body @Param per type), runs swag, and removes them; Patch drops the anchor
// operations and points each body parameter at its type's definition. Every
// named struct a JSON body reaches is marked additionalProperties: false —
// strictjson refuses an unknown name at every level of a struct — and a
// definition no body reaches is not.
//
// The pass works on the "paths" and "definitions" objects of both JSON files
// swag writes — docs/swagger.json and docs/docs.go (the same JSON as a Go
// template, whose info block is not JSON) — keeping every key's order and
// re-indenting the way swag indents, so it is exact and idempotent.
//
// Fail-closed: an operation of the document with no route, a route that takes
// a body or query parameters with no operation, a body type with no definition
// (or more than one that could be it), and objects that are not where swag
// writes them, are errors.
package apidoc

import (
	"bytes"
	"encoding/json"
	"fmt"
	"path"
	"reflect"
	"slices"
	"strings"

	"github.com/vencil/threshold-exporter/pkg/strictquery"
)

// BodyKind is what a route does with a request body (handler.BodyKind).
type BodyKind int

const (
	// NoBody: the route takes none.
	NoBody BodyKind = iota
	// JSONBody: a JSON body of Body.Type.
	JSONBody
	// RawBody: the bytes, of Body.MediaType.
	RawBody
	// IgnoredBody: whatever is sent is not read — documented as no body.
	IgnoredBody
)

// Presence is whether a route takes X-DA-Base-Hash (handler.Presence).
type Presence int

const (
	// NotAccepted: not documented.
	NotAccepted Presence = iota
	// Optional: documented, not required.
	Optional
	// Required: documented, required.
	Required
)

// Body is a route's request body and X-DA-Base-Hash, as it declares them.
type Body struct {
	Kind      BodyKind
	Type      reflect.Type
	MediaType string
	// BaseHash is whether the route takes the optimistic-concurrency header,
	// BaseHashName (handler.BaseHashHeader: the one place it is spelled)
	// and BaseHashDoc its name and what it means there.
	BaseHash     Presence
	BaseHashName string
	BaseHashDoc  string
}

// Route is what one route declares about its requests.
type Route struct {
	Query strictquery.Spec
	Body  Body
}

// AnchorPrefix is the path of Anchors' operations; Patch removes them.
const AnchorPrefix = "/x-body-anchor/"

// header is a header parameter, its keys in swag's order.
type header struct {
	Type        string `json:"type"`
	Description string `json:"description,omitempty"`
	Name        string `json:"name"`
	In          string `json:"in"`
	Required    bool   `json:"required,omitempty"`
}

// bodyParam is the body parameter, its keys in swag's order.
type bodyParam struct {
	Name     string          `json:"name"`
	In       string          `json:"in"`
	Required bool            `json:"required"`
	Schema   json.RawMessage `json:"schema"`
}

// Object markers: each top-level object opens 4 spaces in and closes at the
// first line after it indented as little.
const objEnd = "\n    }"

func objMarker(key string) string { return "\n    \"" + key + "\": " }

// goBacktick is a backtick inside docs.go's template: a Go raw string cannot
// hold one, so swag closes the string, adds one and opens it again.
const goBacktick = "` + \"`\" + `"

// region is where the top-level object key sits in doc.
func region(doc []byte, key, file string) (start, end int, err error) {
	m := []byte(objMarker(key))
	if bytes.Count(doc, m) != 1 {
		return 0, 0, fmt.Errorf("%s: the %s object is not where swag writes it", file, key)
	}
	start = bytes.Index(doc, m) + len(m)
	n := bytes.Index(doc[start:], []byte(objEnd))
	if n < 0 {
		return 0, 0, fmt.Errorf("%s: the %s object does not end where swag ends it", file, key)
	}
	return start, start + n + len(objEnd), nil
}

func readRegion(doc []byte, start, end int, key, file string, goTemplate bool) ([]field, error) {
	raw := doc[start:end]
	if goTemplate {
		raw = bytes.ReplaceAll(raw, []byte(goBacktick), []byte("`"))
	}
	if !json.Valid(raw) {
		return nil, fmt.Errorf("%s: the %s object is not one JSON object", file, key)
	}
	f, err := decodeObject(raw)
	if err != nil {
		return nil, fmt.Errorf("%s: %s: %w", file, key, err)
	}
	return f, nil
}

func writeRegion(fields []field, goTemplate bool) ([]byte, error) {
	var indented bytes.Buffer
	if err := json.Indent(&indented, encodeObject(fields), "    ", "    "); err != nil {
		return nil, err
	}
	out := indented.Bytes()
	if goTemplate {
		out = bytes.ReplaceAll(out, []byte("`"), []byte(goBacktick))
	}
	return out, nil
}

// Patch is doc (the content of swagger.json, or of docs.go when goTemplate;
// file names it in errors) with every operation's request written from its
// route's declaration: routes maps each operation to its route.
func Patch(doc []byte, routes map[Op]Route, file string, goTemplate bool) ([]byte, error) {
	pStart, pEnd, err := region(doc, "paths", file)
	if err != nil {
		return nil, err
	}
	dStart, dEnd, err := region(doc, "definitions", file)
	if err != nil {
		return nil, err
	}
	if dStart < pEnd {
		return nil, fmt.Errorf("%s: definitions is not after paths, where swag writes it", file)
	}
	paths, err := readRegion(doc, pStart, pEnd, "paths", file, goTemplate)
	if err != nil {
		return nil, err
	}
	defs, err := readRegion(doc, dStart, dEnd, "definitions", file, goTemplate)
	if err != nil {
		return nil, err
	}
	names := map[string]bool{}
	for _, d := range defs {
		names[d.k] = true
	}

	var roots []string
	seen := map[Op]bool{}
	kept := paths[:0]
	for _, p := range paths {
		if strings.HasPrefix(p.k, AnchorPrefix) {
			continue
		}
		ops, err := decodeObject(p.v)
		if err != nil {
			return nil, fmt.Errorf("%s: %s: %w", file, p.k, err)
		}
		for j, o := range ops {
			op := Op{Method: o.k, Path: p.k}
			route, ok := routes[op]
			if !ok {
				return nil, fmt.Errorf("%s: operation %s has no route (its @Router names no registered route)", file, op)
			}
			seen[op] = true
			var schema json.RawMessage
			switch route.Body.Kind {
			case JSONBody:
				name, err := defName(route.Body.Type, names)
				if err != nil {
					return nil, fmt.Errorf("%s: %s: %w", file, op, err)
				}
				roots = append(roots, name)
				schema, _ = json.Marshal(map[string]string{"$ref": "#/definitions/" + name})
			case RawBody:
				schema = json.RawMessage(`{"type":"string"}`)
			}
			patched, err := setRequest(o.v, route, schema)
			if err != nil {
				return nil, fmt.Errorf("%s: %s: %w", file, op, err)
			}
			ops[j].v = patched
		}
		p.v = encodeObject(ops)
		kept = append(kept, p)
	}
	var undocumented []string
	for op, r := range routes {
		takes := len(queryParams(r.Query)) > 0 || r.Body.Kind == JSONBody || r.Body.Kind == RawBody
		if !seen[op] && takes {
			undocumented = append(undocumented, op.String())
		}
	}
	if len(undocumented) > 0 {
		slices.Sort(undocumented)
		return nil, fmt.Errorf("%s: route(s) taking a body or query parameters have no operation: %s", file, strings.Join(undocumented, ", "))
	}

	if err := closeObjects(defs, roots); err != nil {
		return nil, fmt.Errorf("%s: definitions: %w", file, err)
	}
	newDefs, err := writeRegion(defs, goTemplate)
	if err != nil {
		return nil, err
	}
	newPaths, err := writeRegion(kept, goTemplate)
	if err != nil {
		return nil, err
	}
	return slices.Concat(doc[:pStart], newPaths, doc[pEnd:dStart], newDefs, doc[dEnd:]), nil
}

// defName is the definition swag wrote for t: swag names a type by its
// package — the package name, or its import path (whole or from some
// directory on) with "/" and "." as "_" — then ".", then the type's name.
// Exactly one of those must be a definition.
func defName(t reflect.Type, names map[string]bool) (string, error) {
	for t.Kind() == reflect.Pointer {
		t = t.Elem()
	}
	if t.Name() == "" || t.PkgPath() == "" {
		return "", fmt.Errorf("body type %s is not a named type", t)
	}
	cands := map[string]bool{t.String(): true}
	segs := strings.Split(t.PkgPath(), "/")
	under := strings.NewReplacer(".", "_")
	for i := range segs {
		cands[under.Replace(strings.Join(segs[i:], "_"))+"."+t.Name()] = true
	}
	var found []string
	for c := range cands {
		if names[c] {
			found = append(found, c)
		}
	}
	switch len(found) {
	case 1:
		return found[0], nil
	case 0:
		return "", fmt.Errorf("body type %s has no definition (run `make api-docs`: its anchor makes swag write one)", t)
	default:
		slices.Sort(found)
		return "", fmt.Errorf("body type %s could be any of the definitions %s", t, strings.Join(found, ", "))
	}
}

// setRequest is the operation op with its X-DA-Base-Hash, body and query
// parameters and its consumes set from route (schema: the body's, when it
// takes one); the other parameters swag wrote (the path's) come first.
func setRequest(op json.RawMessage, route Route, schema json.RawMessage) (json.RawMessage, error) {
	fields, err := decodeObject(op)
	if err != nil {
		return nil, err
	}
	var params []json.RawMessage
	if i := slices.IndexFunc(fields, func(f field) bool { return f.k == "parameters" }); i >= 0 {
		if err := json.Unmarshal(fields[i].v, &params); err != nil {
			return nil, err
		}
		fields = slices.Delete(fields, i, i+1)
	}
	var out []json.RawMessage
	for _, p := range params {
		var pr struct{ In, Name string }
		if err := json.Unmarshal(p, &pr); err != nil {
			return nil, err
		}
		if pr.In == "query" || pr.In == "body" || (pr.In == "header" && pr.Name == route.Body.BaseHashName) {
			continue
		}
		out = append(out, p)
	}
	add := func(v any) error {
		b, err := json.Marshal(v)
		out = append(out, b)
		return err
	}
	if route.Body.BaseHash != NotAccepted {
		if route.Body.BaseHashName == "" {
			return nil, fmt.Errorf("the route takes the base-hash header, but its name is not given")
		}
		if err := add(header{Type: "string", Description: route.Body.BaseHashDoc, Name: route.Body.BaseHashName,
			In: "header", Required: route.Body.BaseHash == Required}); err != nil {
			return nil, err
		}
	}
	if schema != nil {
		if err := add(bodyParam{Name: "body", In: "body", Required: true, Schema: schema}); err != nil {
			return nil, err
		}
	}
	for _, q := range queryParams(route.Query) {
		if err := add(q); err != nil {
			return nil, err
		}
	}

	if i := slices.IndexFunc(fields, func(f field) bool { return f.k == "consumes" }); i >= 0 {
		fields = slices.Delete(fields, i, i+1)
	}
	if schema != nil {
		mt := route.Body.MediaType
		if mt == "" {
			return nil, fmt.Errorf("the route's body has no media type")
		}
		c, _ := json.Marshal([]string{mt})
		at := slices.IndexFunc(fields, func(f field) bool {
			return slices.Contains([]string{"produces", "tags", "summary", "parameters", "responses"}, f.k)
		})
		if at < 0 {
			at = len(fields)
		}
		fields = slices.Insert(fields, at, field{k: "consumes", v: c})
	}

	if len(out) == 0 {
		return encodeObject(fields), nil
	}
	var arr bytes.Buffer
	arr.WriteByte('[')
	for i, p := range out {
		if i > 0 {
			arr.WriteByte(',')
		}
		if err := json.Compact(&arr, p); err != nil {
			return nil, err
		}
	}
	arr.WriteByte(']')
	pos := slices.IndexFunc(fields, func(f field) bool { return f.k == "responses" })
	if pos < 0 {
		return nil, fmt.Errorf("the operation has no responses to put its parameters before")
	}
	fields = slices.Insert(fields, pos, field{k: "parameters", v: arr.Bytes()})
	return encodeObject(fields), nil
}

// closeObjects marks additionalProperties: false on every definition with
// properties (a struct) that the roots reach through $ref, and takes the mark
// off every other one — swag never writes it, so the mark is this pass's
// alone and follows the bodies as they are now.
func closeObjects(defs []field, roots []string) error {
	at := map[string]int{}
	for i, d := range defs {
		at[d.k] = i
	}
	reached := map[string]bool{}
	queue := slices.Clone(roots)
	for len(queue) > 0 {
		n := queue[0]
		queue = queue[1:]
		if reached[n] {
			continue
		}
		i, ok := at[n]
		if !ok {
			return fmt.Errorf("$ref to %s, which is not a definition", n)
		}
		reached[n] = true
		var v any
		if err := json.Unmarshal(defs[i].v, &v); err != nil {
			return err
		}
		queue = append(queue, refs(v)...)
	}
	for i, d := range defs {
		fields, err := decodeObject(d.v)
		if err != nil {
			return fmt.Errorf("%s: %w", d.k, err)
		}
		if !slices.ContainsFunc(fields, func(f field) bool { return f.k == "properties" }) {
			continue
		}
		ap := slices.IndexFunc(fields, func(f field) bool { return f.k == "additionalProperties" })
		switch {
		case reached[d.k] && ap < 0:
			fields = append(fields, field{k: "additionalProperties", v: json.RawMessage("false")})
		case reached[d.k]:
			fields[ap].v = json.RawMessage("false")
		case ap >= 0 && string(fields[ap].v) == "false":
			fields = slices.Delete(fields, ap, ap+1)
		}
		defs[i].v = encodeObject(fields)
	}
	return nil
}

// refs is every definition a schema names with a $ref, at any depth.
func refs(v any) []string {
	var out []string
	switch x := v.(type) {
	case map[string]any:
		for k, e := range x {
			if s, ok := e.(string); ok && k == "$ref" {
				out = append(out, strings.TrimPrefix(s, "#/definitions/"))
				continue
			}
			out = append(out, refs(e)...)
		}
	case []any:
		for _, e := range x {
			out = append(out, refs(e)...)
		}
	}
	return out
}

// Anchors is the anchor file to write for swag, keyed by the directory,
// relative to the module root (module: the module's path), of the package it
// goes into: one operation under AnchorPrefix per package, naming body types.
//
// Where a type is named decides the name swag gives its definition — from its
// own package, a name from the module root (internal_handler.PutViewRequest);
// from another, its whole import path (github_com_…_fedpolicy.Subset) — and an
// anchor must give the name the rest of the document already uses, or the type
// gets two definitions. So a type of a package that holds handlers (api: their
// import paths) is named from its own package, as its handlers name it, and
// any other type from home (the import path of the package holding swag's
// general API info, cmd/server), as a handler of another package names it.
// `make api-docs` removes the files once swag has run; they are never
// committed (AnchorFile is ignored by git).
func Anchors(types []reflect.Type, module, home string, api map[string]bool) (map[string][]byte, error) {
	byPkg := map[string][]reflect.Type{}
	for _, t := range types {
		for t.Kind() == reflect.Pointer {
			t = t.Elem()
		}
		if t.Name() == "" || !strings.HasPrefix(t.PkgPath(), module+"/") {
			return nil, fmt.Errorf("body type %s is not a named type of module %s", t, module)
		}
		at := t.PkgPath()
		if !api[at] {
			at = home
		}
		if !slices.Contains(byPkg[at], t) {
			byPkg[at] = append(byPkg[at], t)
		}
	}
	out := map[string][]byte{}
	for at, ts := range byPkg {
		rel, ok := strings.CutPrefix(at, module+"/")
		if !ok {
			return nil, fmt.Errorf("anchor package %s is not in module %s", at, module)
		}
		slices.SortFunc(ts, func(a, b reflect.Type) int { return strings.Compare(a.String(), b.String()) })
		var imports []string
		names := make([]string, len(ts))
		for i, t := range ts {
			names[i] = t.Name()
			if t.PkgPath() != at {
				names[i] = t.String()
				if !slices.Contains(imports, t.PkgPath()) {
					imports = append(imports, t.PkgPath())
				}
			}
		}
		pkg := path.Base(at)
		if at == home {
			pkg = "main"
		}
		var b bytes.Buffer
		fmt.Fprintf(&b, "package %s\n\n", pkg)
		b.WriteString("// Written by `make api-docs` for swag, and removed once swag has run (#4821).\n")
		b.WriteString("// Not committed: see internal/apidoc.\n\n")
		if len(imports) > 0 {
			slices.Sort(imports)
			b.WriteString("import (\n")
			for _, im := range imports {
				fmt.Fprintf(&b, "\t%q\n", im)
			}
			b.WriteString(")\n\n")
		}
		b.WriteString("// apidocBodyAnchor makes swag write the request bodies' definitions.\n")
		fmt.Fprintf(&b, "// @Router %s%s [post]\n", AnchorPrefix, strings.ReplaceAll(rel, "/", "-"))
		for i, n := range names {
			fmt.Fprintf(&b, "// @Param b%d body %s true \" \"\n", i, n)
		}
		b.WriteString("func apidocBodyAnchor() {}\n")
		for _, n := range names {
			if strings.Contains(n, ".") {
				fmt.Fprintf(&b, "\nvar _ %s\n", n)
			}
		}
		out[rel] = b.Bytes()
	}
	return out, nil
}

// AnchorFile is the name of Anchors' files.
const AnchorFile = "zz_apidoc_body_anchor.go"
