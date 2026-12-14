package apidoc

// The query parameters of an operation, from strictquery's declarations.

import (
	"bytes"
	"encoding/json"
	"fmt"
	"io"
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
