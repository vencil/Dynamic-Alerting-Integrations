package main

import (
	"reflect"
	"testing"
)

type utf8Inner struct {
	Name string            `json:"name"`
	Tags map[string]string `json:"tags"`
}

type utf8Embedded struct{ Promoted string }

type utf8Doc struct {
	utf8Embedded
	Items  []utf8Inner           `json:"items"`
	ByKey  map[string][]string   `json:"by_key"`
	Any    any                   `json:"any"`
	Ptr    *utf8Inner            `json:"ptr"`
	hidden string                // not walked: JSON does not carry it
	Nested map[string]*utf8Inner `json:"nested"`
}

// checkOutputUTF8 answers what its naming walk answers: nil when every
// string the walk visits is valid, and otherwise the walk's own error (the
// pre-check only decides whether the walk runs).
func TestCheckOutputUTF8MatchesItsWalk(t *testing.T) {
	t.Parallel()
	bad := "a\xffb"
	valid := func() utf8Doc {
		return utf8Doc{
			utf8Embedded: utf8Embedded{Promoted: "p"},
			Items:        []utf8Inner{{Name: "x", Tags: map[string]string{"k": "v"}}},
			ByKey:        map[string][]string{"z": {"1"}, "a": {"2"}},
			Any:          map[string]any{"s": []any{"t"}},
			Ptr:          &utf8Inner{Name: "y"},
			Nested:       map[string]*utf8Inner{"n": {Name: "m"}},
		}
	}
	cases := map[string]func(d *utf8Doc){
		"valid":          func(d *utf8Doc) {},
		"unexported":     func(d *utf8Doc) { d.hidden = bad },
		"embedded":       func(d *utf8Doc) { d.Promoted = bad },
		"slice field":    func(d *utf8Doc) { d.Items[0].Name = bad },
		"map key":        func(d *utf8Doc) { d.Items[0].Tags[bad] = "v" },
		"map value":      func(d *utf8Doc) { d.Items[0].Tags["k"] = bad },
		"slice in map":   func(d *utf8Doc) { d.ByKey["a"] = []string{"ok", bad} },
		"interface":      func(d *utf8Doc) { d.Any = map[string]any{"s": []any{bad}} },
		"pointer":        func(d *utf8Doc) { d.Ptr.Name = bad },
		"pointer in map": func(d *utf8Doc) { d.Nested[bad] = &utf8Inner{Name: bad} },
		"two of them":    func(d *utf8Doc) { d.ByKey["a"] = []string{bad}; d.ByKey["z"] = []string{bad} },
	}
	for name, mutate := range cases {
		d := valid()
		mutate(&d)
		v := reflect.ValueOf(d)
		got, want := checkOutputUTF8("", v), checkOutputUTF8Walk("", v)
		if (got == nil) != (want == nil) || (got != nil && got.Error() != want.Error()) {
			t.Errorf("%s: checkOutputUTF8 = %v, its walk = %v", name, got, want)
		}
		if wantErr := name != "valid" && name != "unexported"; (want != nil) != wantErr {
			t.Errorf("%s: walk error %v, want one: %v", name, want, wantErr)
		}
	}
}
