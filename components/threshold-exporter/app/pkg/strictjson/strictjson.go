// Package strictjson is the one reading of a caller's JSON request body,
// shared by threshold-exporter's /simulate and every tenant-api handler.
//
// encoding/json reads one document three ways without saying so: a name it
// does not know is dropped, a name given twice keeps its last value, and a
// name matches a field whatever its case. Each lets the same bytes mean two
// things — `{"custom_alerts":[…],"CUSTOM_ALERTS":[]}` decoded as delete-all,
// with no error. Decode refuses all three, and anything after the value.
//
// What it checks, before encoding/json decodes the body:
//
//   - every object, at any depth, names each member once (RFC 7493 §2.3);
//   - an object read into a struct names only the struct's fields, spelled as
//     their json tag spells them — case included;
//   - the body is one JSON value, with nothing after it;
//   - the body is UTF-8, and every \u escape of a surrogate is half of a
//     valid pair (CheckText) — encoding/json would put U+FFFD in place of
//     either, so two different bodies would read as one value.
//
// A value read into a map, an interface or a json.Unmarshaler (json.RawMessage
// among them) is free-form: its names are not fields of anything, so only the
// duplicate check applies to it — at every depth, because a RawMessage is
// often handed on to a reader that resolves a duplicate its own way.
//
// DecodeDeclared adds what a request's declaration says beyond its shape
// (tenant-api): a field tagged `binding:"required"` must be present,
// and JSON null is refused wherever the value is read into a typed position —
// a struct field, an array element, a map value, the body itself — unless it
// is a field tagged `extensions:"x-nullable"`. Free-form values (map[string]any
// members, interfaces, json.Unmarshalers) are the reader's to judge, null
// included. The tags are swag's, so the OpenAPI document and the decode read
// the same declaration. Decode keeps encoding/json's reading of null as the
// zero value: da-guard and /simulate rely on it.
//
// Industry precedent: Kubernetes' Strict field validation (unknown and
// duplicate fields are a 400) and Go's encoding/json/v2, which rejects
// duplicate names and matches case-sensitively by default.
package strictjson

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"maps"
	"reflect"
	"slices"
	"strconv"
	"strings"
)

// maxDepth matches encoding/json's own nesting limit, so a body this walk
// accepts is not refused for depth by the decode that follows, and a deeply
// nested body cannot grow the walk's stack without bound.
const maxDepth = 10000

var tooDeep = fmt.Sprintf("nested deeper than %d", maxDepth)

// Error is a refusal that names where in the body it is: Path is a JSONPath
// such as `$.custom_alerts[0].name`.
type Error struct {
	Path   string
	Reason string
}

func (e *Error) Error() string { return e.Path + ": " + e.Reason }

var unmarshalerType = reflect.TypeFor[json.Unmarshaler]()

// Decode reads data, which must be exactly one JSON value, into v (a non-nil
// pointer). It refuses a duplicate name in any object, a name that is not a
// field of the struct it is read into (case included), and anything after the
// value, and text CheckText refuses. A refusal of the shape or the text is
// an *Error; a value encoding/json cannot store in its field is
// encoding/json's own error.
func Decode(data []byte, v any) error {
	return decode(data, v, false)
}

// DecodeDeclared is Decode that also refuses a missing `binding:"required"`
// field and a null in a typed position other than an `extensions:"x-nullable"`
// field (see the package comment).
func DecodeDeclared(data []byte, v any) error {
	return decode(data, v, true)
}

func decode(data []byte, v any, declared bool) error {
	rv := reflect.ValueOf(v)
	if rv.Kind() != reflect.Pointer || rv.IsNil() {
		return errors.New("strictjson: Decode needs a non-nil pointer")
	}
	if err := CheckText(data); err != nil {
		return &Error{Path: "$", Reason: err.Error()}
	}
	dec := json.NewDecoder(bytes.NewReader(data))
	// Numbers are only skipped here; UseNumber keeps Token from converting
	// them, so a number only a json.RawMessage can hold is not refused.
	dec.UseNumber()
	w := &walker{dec: dec, fields: map[reflect.Type]map[string]field{}, declared: declared}
	if err := w.value(rv.Type().Elem(), false); err != nil {
		return err
	}
	if _, err := dec.Token(); !errors.Is(err, io.EOF) {
		return &Error{Path: "$", Reason: "data after the JSON value"}
	}
	full := json.NewDecoder(bytes.NewReader(data))
	full.DisallowUnknownFields()
	return full.Decode(v)
}

// segment is one step of the path to the value being read: a member name,
// or an array index when isIndex.
type segment struct {
	name    string
	index   int
	isIndex bool
}

// walker reads the token stream once. The path to the current value is a
// stack of segments, made into text only for a refusal: a path string built
// at every level costs its length at every depth, quadratic in the nesting
// of one body.
type walker struct {
	dec      *json.Decoder
	path     []segment
	fields   map[reflect.Type]map[string]field
	declared bool // DecodeDeclared: required fields and null are judged
}

// field is a struct field as a JSON name reaches it: its type and what its
// tags declare.
type field struct {
	typ      reflect.Type
	required bool // binding:"required"
	nullable bool // extensions:"x-nullable"
}

func (w *walker) refuse(reason string) error {
	var b strings.Builder
	b.WriteString("$")
	for _, s := range w.path {
		if s.isIndex {
			b.WriteString("[" + strconv.Itoa(s.index) + "]")
		} else {
			b.WriteString(member(s.name))
		}
	}
	return &Error{Path: b.String(), Reason: reason}
}

// token reads the next token; the end of the input is "unexpected end". From
// Go 1.27 on the decoder refuses the bracket that opens one level too many
// itself; before that, value does, with the same path and reason.
func (w *walker) token() (json.Token, error) {
	tok, err := w.dec.Token()
	switch {
	case errors.Is(err, io.EOF), errors.Is(err, io.ErrUnexpectedEOF):
		return nil, w.refuse("unexpected end of JSON input")
	case err != nil && strings.Contains(err.Error(), "exceeded max depth"):
		return nil, w.refuse(tooDeep)
	case err != nil:
		return nil, w.refuse(err.Error())
	}
	return tok, nil
}

// value reads one value. t is the Go type it will be decoded into, or nil
// for a free-form value; nullable is whether its position takes null.
func (w *walker) value(t reflect.Type, nullable bool) error {
	tok, err := w.token()
	if err != nil {
		return err
	}
	if _, opens := tok.(json.Delim); opens && len(w.path) >= maxDepth {
		return w.refuse(tooDeep)
	}
	t = guide(t)
	if tok == nil && w.declared && t != nil && !nullable {
		return w.refuse("null is not accepted here")
	}
	switch tok {
	case json.Delim('{'):
		return w.object(t)
	case json.Delim('['):
		var elem reflect.Type
		if t != nil && (t.Kind() == reflect.Slice || t.Kind() == reflect.Array) {
			elem = t.Elem()
		}
		for i := 0; w.dec.More(); i++ {
			w.path = append(w.path, segment{index: i, isIndex: true})
			if err := w.value(elem, false); err != nil {
				return err
			}
			w.path = w.path[:len(w.path)-1]
		}
		if _, err := w.token(); err != nil { // ']'
			return err
		}
	}
	return nil
}

func (w *walker) object(t reflect.Type) error {
	var fields map[string]field
	var elem reflect.Type
	switch {
	case t != nil && t.Kind() == reflect.Struct:
		fields = w.fieldsOf(t)
	case t != nil && t.Kind() == reflect.Map:
		elem = t.Elem()
	}
	seen := map[string]bool{}
	for w.dec.More() {
		tok, err := w.token()
		if err != nil {
			return err
		}
		name, _ := tok.(string)
		w.path = append(w.path, segment{name: name})
		if seen[name] {
			return w.refuse("name given twice")
		}
		seen[name] = true
		f := field{typ: elem}
		if fields != nil {
			var ok bool
			if f, ok = fields[name]; !ok {
				return w.refuse(notAField(name, fields))
			}
		}
		if err := w.value(f.typ, f.nullable); err != nil {
			return err
		}
		w.path = w.path[:len(w.path)-1]
	}
	if w.declared {
		for _, name := range slices.Sorted(maps.Keys(fields)) {
			if fields[name].required && !seen[name] {
				w.path = append(w.path, segment{name: name})
				if fields[name].nullable {
					// Required and nullable: an explicit null is the
					// caller's way to say "none", so name it.
					return w.refuse("required, and not given; send null for none")
				}
				return w.refuse("required, and not given")
			}
		}
	}
	_, err := w.token() // '}'
	return err
}

// guide is the type whose shape the walk checks a value against: t with its
// pointers removed, or nil when the value is free-form — an interface, or a
// type that decodes itself (json.RawMessage, time.Time, …).
func guide(t reflect.Type) reflect.Type {
	for t != nil {
		if t.Implements(unmarshalerType) || reflect.PointerTo(t).Implements(unmarshalerType) {
			return nil
		}
		switch t.Kind() {
		case reflect.Pointer:
			t = t.Elem()
		case reflect.Interface:
			return nil
		default:
			return t
		}
	}
	return nil
}

// candidate is one field a JSON name could mean: its type, how deep in the
// embedding it sits, and whether a json tag named it.
type candidate struct {
	field
	depth  int
	tagged bool
}

// fieldsOf is the JSON names of t's fields as encoding/json resolves them
// (its typeFields): the tag's name, else the Go field name; "-" is no field;
// an untagged embedded struct contributes its own fields, each embedded type
// visited once. Of several fields with one name, the shallowest wins; at the
// same depth a single tagged one wins; otherwise the name is ambiguous and is
// no field at all — encoding/json ignores it, so a body naming it is refused.
func (w *walker) fieldsOf(t reflect.Type) map[string]field {
	if f, ok := w.fields[t]; ok {
		return f
	}
	byName := map[string][]candidate{}
	visited := map[reflect.Type]bool{}
	level := []reflect.Type{t}
	for depth := 0; len(level) > 0; depth++ {
		var next []reflect.Type
		for _, st := range level {
			if visited[st] {
				continue
			}
			visited[st] = true
			for i := 0; i < st.NumField(); i++ {
				f := st.Field(i)
				tag := f.Tag.Get("json")
				if tag == "-" {
					continue
				}
				name, _, _ := strings.Cut(tag, ",")
				if f.Anonymous && name == "" {
					ft := f.Type
					if ft.Kind() == reflect.Pointer {
						ft = ft.Elem()
					}
					if ft.Kind() == reflect.Struct {
						next = append(next, ft)
						continue
					}
				}
				if !f.IsExported() {
					continue
				}
				tagged := name != ""
				if !tagged {
					name = f.Name
				}
				byName[name] = append(byName[name], candidate{field{
					typ:      f.Type,
					required: hasTagItem(f.Tag.Get("binding"), "required"),
					nullable: hasTagItem(f.Tag.Get("extensions"), "x-nullable"),
				}, depth, tagged})
			}
		}
		level = next
	}
	out := map[string]field{}
	for name, cs := range byName {
		if c, ok := dominant(cs); ok {
			out[name] = c.field
		}
	}
	w.fields[t] = out
	return out
}

// dominant is encoding/json's dominantField: the candidates at the
// shallowest depth, of which exactly one, or exactly one tagged, wins.
func dominant(cs []candidate) (candidate, bool) {
	shallowest := cs[0].depth
	for _, c := range cs {
		shallowest = min(shallowest, c.depth)
	}
	var top, tagged []candidate
	for _, c := range cs {
		if c.depth == shallowest {
			top = append(top, c)
			if c.tagged {
				tagged = append(tagged, c)
			}
		}
	}
	switch {
	case len(top) == 1:
		return top[0], true
	case len(tagged) == 1:
		return tagged[0], true
	}
	return candidate{}, false
}

// notAField is the reason for a name the struct has no field for. It names
// the fields there are — or the one the name differs from only in case —
// and says "here", not "request": the same reader serves CLI input.
func notAField(name string, fields map[string]field) string {
	names := slices.Sorted(maps.Keys(fields))
	for _, f := range names {
		if strings.EqualFold(f, name) {
			return fmt.Sprintf("not a field here (names match case: did you mean %q?)", f)
		}
	}
	if len(names) == 0 {
		return "not a field here (this object takes no fields)"
	}
	return "not a field here (fields: " + strings.Join(names, ", ") + ")"
}

// hasTagItem reports whether the comma-separated tag value lists item, alone
// or as item=true (swag's extensions syntax).
func hasTagItem(tag, item string) bool {
	for _, it := range strings.Split(tag, ",") {
		if it = strings.TrimSpace(it); it == item || it == item+"=true" {
			return true
		}
	}
	return false
}

// member is a member called name, as JSONPath writes it: `.name` when the
// name is a plain identifier, `["…"]` otherwise.
func member(name string) string {
	plain := name != "" && strings.IndexFunc(name, func(r rune) bool {
		return r != '_' && r != '-' && (r < 'a' || r > 'z') && (r < 'A' || r > 'Z') && (r < '0' || r > '9')
	}) < 0
	if plain {
		return "." + name
	}
	return "[" + strconv.Quote(name) + "]"
}
