// Package apidoc writes the query parameters of tenant-api's OpenAPI document
// from the routes' declarations (#4802).
//
// Each route declares the query parameters it takes where it is registered
// (handler.WithQuery, pkg/strictquery) — the same declaration the route judges
// requests by. swag cannot read it (swag reads @Param comments), so swag's
// output carries no query parameter, and this package adds them: for every
// operation of the document, its parameters are the ones swag wrote (path,
// body) followed by the route's declared query parameters, in declaration
// order. cmd/server walks the router and calls it (`make api-docs`, after swag
// and gen-error-contract); its test fails while the committed docs differ.
//
// The pass works on the "paths" object of both JSON files swag writes —
// docs/swagger.json and docs/docs.go (the same JSON as a Go template, whose
// info block is not JSON) — keeping every key's order and re-indenting the way
// swag indents, so it is exact and idempotent: query parameters already there
// are replaced, not added twice.
//
// Fail-closed: an operation of the document with no route, a route that
// declares query parameters with no operation, and a "paths" object that is
// not where swag writes it, are errors.
package apidoc

import (
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"slices"
	"strings"

	"github.com/vencil/threshold-exporter/pkg/strictquery"
)

// Op names one operation: its method in lower case, as the document keys it,
// and its path.
type Op struct {
	Method string
	Path   string
}

func (o Op) String() string { return strings.ToUpper(o.Method) + " " + o.Path }

// param is a Swagger 2.0 query parameter, its keys in the order swag
// (go-openapi) writes them: validations, then the simple schema, then the
// parameter's own properties.
type param struct {
	Maximum     *int     `json:"maximum,omitempty"`
	Minimum     *int     `json:"minimum,omitempty"`
	MaxLength   *int     `json:"maxLength,omitempty"`
	MinLength   *int     `json:"minLength,omitempty"`
	Pattern     string   `json:"pattern,omitempty"`
	Enum        []string `json:"enum,omitempty"`
	Type        string   `json:"type"`
	Format      string   `json:"format,omitempty"`
	Default     any      `json:"default,omitempty"`
	Description string   `json:"description,omitempty"`
	Name        string   `json:"name"`
	In          string   `json:"in"`
	Required    bool     `json:"required,omitempty"`
}

// queryParams is the documented parameters of spec, in declaration order; a
// Removed name is not documented.
func queryParams(spec strictquery.Spec) []param {
	var out []param
	for _, d := range spec.Decls() {
		doc, ok := d.Doc()
		if !ok {
			continue
		}
		out = append(out, param{
			Maximum: doc.Maximum, Minimum: doc.Minimum, MaxLength: doc.MaxLength, MinLength: doc.MinLength,
			Pattern: doc.Pattern, Enum: doc.Enum, Type: doc.Type, Format: doc.Format,
			Default: doc.Default, Description: doc.Description,
			Name: d.Name(), In: "query", Required: doc.Required,
		})
	}
	return out
}

// pathsMarker opens the "paths" object in both files, 4 spaces in; pathsEnd
// closes it — the first line after it indented as little.
const (
	pathsMarker = "\n    \"paths\": "
	pathsEnd    = "\n    }"
)

// goBacktick is a backtick inside docs.go's template: a Go raw string cannot
// hold one, so swag closes the string, adds one and opens it again.
const goBacktick = "` + \"`\" + `"

// PatchQueryParams is doc (the content of swagger.json, or of docs.go when
// goTemplate; file names it in errors) with every operation's query
// parameters set to its route's: routes maps each operation to the query its
// route declares.
func PatchQueryParams(doc []byte, routes map[Op]strictquery.Spec, file string, goTemplate bool) ([]byte, error) {
	if bytes.Count(doc, []byte(pathsMarker)) != 1 {
		return nil, fmt.Errorf("%s: the paths object is not where swag writes it", file)
	}
	start := bytes.Index(doc, []byte(pathsMarker)) + len(pathsMarker)
	n := bytes.Index(doc[start:], []byte(pathsEnd))
	if n < 0 {
		return nil, fmt.Errorf("%s: the paths object does not end where swag ends it", file)
	}
	end := start + n + len(pathsEnd)
	raw := doc[start:end]
	if goTemplate {
		raw = bytes.ReplaceAll(raw, []byte(goBacktick), []byte("`"))
	}
	if !json.Valid(raw) {
		return nil, fmt.Errorf("%s: the paths object is not one JSON object", file)
	}

	paths, err := decodeObject(raw)
	if err != nil {
		return nil, fmt.Errorf("%s: paths: %w", file, err)
	}
	seen := map[Op]bool{}
	for i, p := range paths {
		ops, err := decodeObject(p.v)
		if err != nil {
			return nil, fmt.Errorf("%s: %s: %w", file, p.k, err)
		}
		for j, o := range ops {
			op := Op{Method: o.k, Path: p.k}
			spec, ok := routes[op]
			if !ok {
				return nil, fmt.Errorf("%s: operation %s has no route (its @Router names no registered route)", file, op)
			}
			seen[op] = true
			patched, err := setQueryParams(o.v, queryParams(spec))
			if err != nil {
				return nil, fmt.Errorf("%s: %s: %w", file, op, err)
			}
			ops[j].v = patched
		}
		paths[i].v = encodeObject(ops)
	}
	var undocumented []string
	for op, spec := range routes {
		if !seen[op] && len(queryParams(spec)) > 0 {
			undocumented = append(undocumented, op.String())
		}
	}
	if len(undocumented) > 0 {
		slices.Sort(undocumented)
		return nil, fmt.Errorf("%s: route(s) declaring query parameters have no operation: %s", file, strings.Join(undocumented, ", "))
	}

	var indented bytes.Buffer
	if err := json.Indent(&indented, encodeObject(paths), "    ", "    "); err != nil {
		return nil, err
	}
	patched := indented.Bytes()
	if goTemplate {
		patched = bytes.ReplaceAll(patched, []byte("`"), []byte(goBacktick))
	}
	out := make([]byte, 0, len(doc)+len(patched))
	out = append(out, doc[:start]...)
	out = append(out, patched...)
	out = append(out, doc[end:]...)
	return out, nil
}

// setQueryParams is the operation op with its query parameters set to query:
// the parameters swag wrote that are not in the query, then query. The
// parameters key goes before responses, where swag writes it, and is left out
// when there is none.
func setQueryParams(op json.RawMessage, query []param) (json.RawMessage, error) {
	fields, err := decodeObject(op)
	if err != nil {
		return nil, err
	}
	var params []json.RawMessage
	at := -1
	for i, f := range fields {
		if f.k != "parameters" {
			continue
		}
		at = i
		if err := json.Unmarshal(f.v, &params); err != nil {
			return nil, err
		}
	}
	kept := params[:0]
	for _, p := range params {
		var in struct{ In string }
		if err := json.Unmarshal(p, &in); err != nil {
			return nil, err
		}
		if in.In != "query" {
			kept = append(kept, p)
		}
	}
	for _, q := range query {
		b, err := json.Marshal(q)
		if err != nil {
			return nil, err
		}
		kept = append(kept, b)
	}
	if at >= 0 {
		fields = slices.Delete(fields, at, at+1)
	}
	if len(kept) == 0 {
		return encodeObject(fields), nil
	}
	var arr bytes.Buffer
	arr.WriteByte('[')
	for i, p := range kept {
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

// field is one key of a JSON object, with its value as written.
type field struct {
	k string
	v json.RawMessage
}

// decodeObject is a JSON object's fields in the order written.
func decodeObject(b []byte) ([]field, error) {
	dec := json.NewDecoder(bytes.NewReader(b))
	if t, err := dec.Token(); err != nil || t != json.Delim('{') {
		return nil, fmt.Errorf("not a JSON object")
	}
	var out []field
	for dec.More() {
		t, err := dec.Token()
		if err != nil {
			return nil, err
		}
		k, _ := t.(string)
		var v json.RawMessage
		if err := dec.Decode(&v); err != nil {
			return nil, err
		}
		out = append(out, field{k, v})
	}
	if _, err := dec.Token(); err != nil {
		return nil, err
	}
	if _, err := dec.Token(); err != io.EOF {
		return nil, fmt.Errorf("trailing data after the object")
	}
	return out, nil
}

// encodeObject is the fields as one compact JSON object.
func encodeObject(fields []field) []byte {
	var b bytes.Buffer
	b.WriteByte('{')
	for i, f := range fields {
		if i > 0 {
			b.WriteByte(',')
		}
		k, _ := json.Marshal(f.k)
		b.Write(k)
		b.WriteByte(':')
		_ = json.Compact(&b, f.v) // f.v was decoded from JSON
	}
	b.WriteByte('}')
	return b.Bytes()
}
