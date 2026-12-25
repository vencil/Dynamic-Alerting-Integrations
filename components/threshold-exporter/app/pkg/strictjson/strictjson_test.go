package strictjson

import (
	"encoding/json"
	"errors"
	"fmt"
	"runtime"
	"strings"
	"testing"
	"time"
)

type inner struct {
	Name string `json:"name"`
}

type Embedded struct {
	Shared string `json:"shared"`
}

// selfDecoding reads an object its own way: its names are not Go fields.
type selfDecoding struct{ Only string }

func (s *selfDecoding) UnmarshalJSON(b []byte) error {
	var m map[string]string
	if err := json.Unmarshal(b, &m); err != nil {
		return err
	}
	s.Only = m["Anything"]
	return nil
}

type request struct {
	Embedded
	Self     *selfDecoding     `json:"self,omitempty"`
	Alerts   *[]map[string]any `json:"custom_alerts"`
	BaseHash string            `json:"base_hash"`
	Raw      json.RawMessage   `json:"raw,omitempty"`
	Inner    *inner            `json:"inner,omitempty"`
	List     []inner           `json:"list,omitempty"`
	Any      any               `json:"any,omitempty"`
	When     *time.Time        `json:"when,omitempty"`
	Skipped  string            `json:"-"`
	Untagged string
	hidden   string //nolint:unused // proves an unexported field is no JSON name
}

func TestDecode_Accepts(t *testing.T) {
	t.Parallel()
	for _, body := range []string{
		`{"custom_alerts":[{"name":"a","extra":{"x":1}}],"base_hash":"h"}`,
		`{"shared":"s","Untagged":"u"}`,
		`{"raw":{"a":{"b":1e400}}}`,
		`{"inner":{"name":"n"},"list":[{"name":"a"},{"name":"b"}]}`,
		`{"any":{"Whatever":[1,2,{"k":true}]}}`,
		`{"when":"2026-12-12T00:00:00Z"}`,
		`{"self":{"Anything":"x"}}`,
		`{"base_hash":"\ud83d\ude00 \uD83D\uDE00"}`, // a valid pair, either case
		`{"base_hash":"\\ud800"}`,                   // an escaped backslash, then text
		`{"base_hash":"\u00e9 é"}`,
		"  {}\n\t ",
	} {
		var got request
		if err := Decode([]byte(body), &got); err != nil {
			t.Errorf("Decode(%s) = %v, want nil", body, err)
		}
	}
}

func TestDecode_StoresTheValue(t *testing.T) {
	t.Parallel()
	var got request
	if err := Decode([]byte(`{"custom_alerts":[{"name":"a"}],"base_hash":"h"}`), &got); err != nil {
		t.Fatal(err)
	}
	if got.BaseHash != "h" || got.Alerts == nil || len(*got.Alerts) != 1 {
		t.Fatalf("decoded %+v", got)
	}
}

// Each refusal names its path. Every row is a body plain encoding/json
// accepts without an error (TestDecode_RowsAreLaxForEncodingJSON), so each
// row turns green under a Decode that drops its check.
var refusals = []struct {
	name, body, path, reason string
}{
	{"case-only twin", `{"custom_alerts":[{"name":"a"}],"base_hash":"h","CUSTOM_ALERTS":[]}`,
		"$.CUSTOM_ALERTS", `did you mean "custom_alerts"`},
	{"top-level duplicate", `{"custom_alerts":[{"name":"a"}],"base_hash":"h","custom_alerts":[]}`,
		"$.custom_alerts", "name given twice"},
	{"duplicate inside a map", `{"custom_alerts":[{"name":"a","name":"b"}],"base_hash":"h"}`,
		"$.custom_alerts[0].name", "name given twice"},
	{"duplicate inside a RawMessage", `{"raw":{"a":1,"a":2}}`,
		"$.raw.a", "name given twice"},
	{"duplicate inside an interface", `{"any":[{"k":1,"k":2}]}`,
		"$.any[0].k", "name given twice"},
	{"unknown field", `{"custom_alerts":[],"base_hash":"h","basehash_typo":"x"}`,
		"$.basehash_typo", "not a field here"},
	{"unknown field of a nested struct", `{"inner":{"name":"n","nmae":"x"}}`,
		"$.inner.nmae", "not a field here (fields: name)"},
	{"case-only field of a struct in a list", `{"list":[{"Name":"n"}]}`,
		"$.list[0].Name", `did you mean "name"`},
	{"field of an embedded struct, wrong case", `{"Shared":"s"}`,
		"$.Shared", `did you mean "shared"`},
	{"json:\"-\" field", `{"Skipped":"x"}`, "$.Skipped", "not a field here"},
	{"unknown field, every field named", `{"base_hash":"h","x":1}`, "$.x",
		"not a field here (fields: Untagged, any, base_hash, custom_alerts, inner, list, raw, self, shared, when)"},
	{"unexported field", `{"hidden":"x"}`, "$.hidden", "not a field here"},
	{"duplicate inside a self-decoding value", `{"self":{"k":"1","k":"2"}}`,
		"$.self.k", "name given twice"},
	{"trailing value", `{"custom_alerts":[],"base_hash":"h"} {}`,
		"$", "data after the JSON value"},
	{"odd member name", `{"a b":1}`, `$["a b"]`, "not a field here"},
	// encoding/json reads each of these by putting U+FFFD in place of
	// part of the text, so two different bodies read as one value.
	{"bytes that are not UTF-8", "{\"base_hash\":\"a\xffb\"}", "$", "not valid UTF-8 (byte 15)"},
	{"lone high surrogate", `{"base_hash":"\ud800x"}`, "$", `unpaired surrogate escape \uD800 at byte 14`},
	{"high surrogate ending the string", `{"base_hash":"\uD800"}`, "$", `unpaired surrogate escape \uD800`},
	{"high surrogate before a non-surrogate escape", `{"base_hash":"\ud800\u0041"}`, "$", `unpaired surrogate escape \uD800`},
	{"lone low surrogate", `{"base_hash":"\udc00x"}`, "$", `unpaired surrogate escape \uDC00 at byte 14`},
	{"lone surrogate in a member name", `{"any":{"\udbff":1}}`, "$", `unpaired surrogate escape \uDBFF`},
}

func TestDecode_Refuses(t *testing.T) {
	t.Parallel()
	for _, tc := range refusals {
		var got request
		err := Decode([]byte(tc.body), &got)
		var se *Error
		if !errors.As(err, &se) {
			t.Errorf("%s: Decode = %v, want *Error", tc.name, err)
			continue
		}
		if se.Path != tc.path || !strings.Contains(se.Reason, tc.reason) {
			t.Errorf("%s: got %q, want path %q reason containing %q", tc.name, err, tc.path, tc.reason)
		}
	}
}

// The rows above are lax readings: plain encoding/json
// takes every one without an error (the unknown-field rows are covered by
// DisallowUnknownFields only up to case, so that is not used here). If one of
// them starts failing here, it no longer proves anything in TestDecode_Refuses.
func TestDecode_RowsAreLaxForEncodingJSON(t *testing.T) {
	t.Parallel()
	for _, tc := range refusals {
		var got request
		dec := json.NewDecoder(strings.NewReader(tc.body))
		if err := dec.Decode(&got); err != nil {
			t.Errorf("%s: encoding/json refuses it already (%v); the row proves nothing", tc.name, err)
		}
	}
}

func TestDecode_NotJSON(t *testing.T) {
	t.Parallel()
	for _, body := range []string{``, `   `, `{`, `{"base_hash":}`, `[1,`, `{"a" 1}`} {
		var got request
		if err := Decode([]byte(body), &got); err == nil {
			t.Errorf("Decode(%q) = nil, want an error", body)
		}
	}
}

func TestDecode_TypeMismatchIsEncodingJSONs(t *testing.T) {
	t.Parallel()
	var got request
	err := Decode([]byte(`{"base_hash":1}`), &got)
	var te *json.UnmarshalTypeError
	if !errors.As(err, &te) {
		t.Fatalf("Decode = %v, want *json.UnmarshalTypeError", err)
	}
}

func TestDecode_Depth(t *testing.T) {
	t.Parallel()
	nest := func(open, in, shut string, n int) string {
		return strings.Repeat(open, n) + in + strings.Repeat(shut, n)
	}
	// The refusal is at the bracket that opens level maxDepth+1, whatever
	// stands inside it and whichever Go version's decoder counts too.
	inArrays, inObjects := "$"+strings.Repeat("[0]", maxDepth), "$"+strings.Repeat(".a", maxDepth)
	for name, tc := range map[string]struct{ body, path string }{
		"arrays, deepest allowed":  {nest("[", "", "]", maxDepth), ""},
		"objects, deepest allowed": {nest(`{"a":`, "1", "}", maxDepth), ""},
		"arrays, one more, empty":  {nest("[", "", "]", maxDepth+1), inArrays},
		"arrays, one more, scalar": {nest("[", "1", "]", maxDepth+1), inArrays},
		"arrays, two more":         {nest("[", "", "]", maxDepth+2), inArrays},
		"arrays, unclosed":         {strings.Repeat("[", maxDepth+1), inArrays},
		"objects, one more, empty": {nest(`{"a":`, "{}", "}", maxDepth), inObjects},
		"objects, one more":        {nest(`{"a":`, "1", "}", maxDepth+1), inObjects},
	} {
		var got any
		err := Decode([]byte(tc.body), &got)
		if tc.path == "" {
			if err != nil {
				t.Errorf("%s: refused (%.80s), want nil", name, err)
			}
			continue
		}
		var se *Error
		if !errors.As(err, &se) || se.Path != tc.path || !strings.Contains(se.Reason, "nested deeper") {
			t.Errorf("%s: Decode = %.80s…, want the depth refusal at the bracket too many", name, fmt.Sprint(err))
		}
	}
}

func TestDecode_NeedsAPointer(t *testing.T) {
	t.Parallel()
	var got request
	if err := Decode([]byte(`{}`), got); err == nil {
		t.Fatal("Decode into a non-pointer = nil, want an error")
	}
	if err := Decode([]byte(`{}`), (*request)(nil)); err == nil {
		t.Fatal("Decode into a nil pointer = nil, want an error")
	}
}

// The path to a value is text only in a refusal. A path string built at
// every level costs its length at every depth: this 1 MB body (9999 nested
// 95-byte names) allocated 4.6 GB that way. Not parallel: TotalAlloc is
// process-wide, and the parallel tests wait until this one is done.
func TestDecode_DeepBodyAllocatesLinearly(t *testing.T) {
	type req struct {
		Filters map[string]string `json:"filters"`
	}
	key := strings.Repeat("a", 95)
	body := `{"filters":` + strings.Repeat(`{"`+key+`":`, 9999) + `1` + strings.Repeat("}", 10000)
	var before, after runtime.MemStats
	runtime.GC()
	runtime.ReadMemStats(&before)
	var got req
	_ = Decode([]byte(body), &got)
	runtime.ReadMemStats(&after)
	if mb := (after.TotalAlloc - before.TotalAlloc) >> 20; mb > 100 {
		t.Fatalf("decoding a %d-byte body allocated %d MB, want under 100", len(body), mb)
	}
}

type recursive struct {
	*recursive     //nolint:unused // the recursive embedding is the shape under test
	N          int `json:"n"`
}

// encoding/json visits an embedded type once; so does the field walk.
func TestDecode_RecursiveEmbeddedType(t *testing.T) {
	t.Parallel()
	var got recursive
	if err := Decode([]byte(`{"n":1}`), &got); err != nil || got.N != 1 {
		t.Fatalf("Decode = %v (N=%d), want nil and N=1", err, got.N)
	}
}

type embB struct {
	X map[string]string
}
type embA struct{ embB }
type embC struct {
	X struct {
		Y string `json:"y"`
	}
}
type embT struct {
	embA
	embC
}
type embTwin1 struct{ Z string }
type embTwin2 struct{ Z string }
type embAmbiguous struct {
	embTwin1
	embTwin2 // Z a second time, at the same depth: the ambiguity under test
}

// Field names resolve as encoding/json's do: the shallower embedded field
// wins (embC.X at depth 1, not embA.embB.X at depth 2, so X is a struct and
// its "Y" is a case-only name), and a name two fields claim at one depth is
// no field at all.
func TestDecode_EmbeddedPrecedence(t *testing.T) {
	t.Parallel()
	var got embT
	err := Decode([]byte(`{"X":{"Y":"v"}}`), &got)
	var se *Error
	if !errors.As(err, &se) || se.Path != "$.X.Y" {
		t.Errorf("shallower field: Decode = %v, want a refusal at $.X.Y", err)
	}
	var amb embAmbiguous
	err = Decode([]byte(`{"Z":"v"}`), &amb)
	if !errors.As(err, &se) || se.Path != "$.Z" {
		t.Errorf("ambiguous name: Decode = %v, want a refusal at $.Z", err)
	}
}

func TestDecode_TruncatedBodyIsUnexpectedEnd(t *testing.T) {
	t.Parallel()
	for _, body := range []string{`{"base_hash":"a"`, `{"list":[{"name":"a"}`, `{"base_hash":`} {
		var got request
		err := Decode([]byte(body), &got)
		var se *Error
		if !errors.As(err, &se) || se.Reason != "unexpected end of JSON input" {
			t.Errorf("Decode(%s) = %v, want unexpected end of JSON input", body, err)
		}
	}
}

// declared is a request read by DecodeDeclared: one required field, one
// nullable field, and typed and free-form positions below them.
type declared struct {
	Metrics  []string          `json:"metrics" binding:"required"`
	ID       *string           `json:"id,omitempty" extensions:"x-nullable"`
	Label    string            `json:"label"`
	Inner    *inner            `json:"inner,omitempty"`
	Patch    map[string]string `json:"patch,omitempty"`
	Free     map[string]any    `json:"free,omitempty"`
	Raw      json.RawMessage   `json:"raw,omitempty"`
	Embedded `json:",inline"`
}

func TestDecodeDeclared(t *testing.T) {
	for _, tc := range []struct{ body, want string }{
		{`{"metrics":[]}`, ""},
		{`{"metrics":["a"],"id":null,"free":{"x":null},"raw":null}`, ""},
		{`{}`, "$.metrics: required, and not given"},
		{`{"label":"x"}`, "$.metrics: required, and not given"},
		{`{"metrics":null}`, "$.metrics: null is not accepted here"},
		{`{"metrics":["a",null]}`, "$.metrics[1]: null is not accepted here"},
		{`{"metrics":[],"label":null}`, "$.label: null is not accepted here"},
		{`{"metrics":[],"inner":null}`, "$.inner: null is not accepted here"},
		{`{"metrics":[],"inner":{"name":null}}`, "$.inner.name: null is not accepted here"},
		{`{"metrics":[],"patch":{"k":null}}`, `$.patch.k: null is not accepted here`},
		{`null`, "$: null is not accepted here"},
	} {
		var v declared
		err := DecodeDeclared([]byte(tc.body), &v)
		got := ""
		if err != nil {
			got = err.Error()
		}
		if got != tc.want {
			t.Errorf("DecodeDeclared(%s) = %q, want %q", tc.body, got, tc.want)
		}
	}
}

// A field both required and nullable must be sent, null included; the
// refusal for leaving it out names null as the way to say "none".
func TestDecodeDeclared_RequiredAndNullable(t *testing.T) {
	type sel struct {
		Fields []string `json:"fields" binding:"required" extensions:"x-nullable"`
	}
	for _, tc := range []struct{ body, want string }{
		{`{"fields":null}`, ""},
		{`{"fields":["a"]}`, ""},
		{`{}`, "$.fields: required, and not given; send null for none"},
	} {
		var v sel
		err := DecodeDeclared([]byte(tc.body), &v)
		got := ""
		if err != nil {
			got = err.Error()
		}
		if got != tc.want {
			t.Errorf("DecodeDeclared(%s) = %q, want %q", tc.body, got, tc.want)
		}
	}
}

// Decode itself keeps encoding/json's reading: a missing field is its zero
// value, and so is null.
func TestDecode_IgnoresDeclarations(t *testing.T) {
	for _, body := range []string{`{}`, `{"metrics":null,"label":null}`, `null`} {
		var v declared
		if err := Decode([]byte(body), &v); err != nil {
			t.Errorf("Decode(%s) = %v, want nil", body, err)
		}
	}
}
