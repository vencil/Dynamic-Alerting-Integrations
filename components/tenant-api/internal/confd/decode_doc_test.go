package confd

import (
	"testing"

	cfg "github.com/vencil/threshold-exporter/pkg/config"
)

type decodeDocTarget struct {
	A string `yaml:"a"`
}

// TestDecodeDoc pins the one verdict-then-decode the management-file parsers
// share: parse-tree's refusal comes first, the strict mode refuses an unknown
// key the lenient one ignores, and an empty or comment-only document decodes
// to nothing in both modes.
func TestDecodeDoc(t *testing.T) {
	t.Parallel()
	for _, strict := range []bool{false, true} {
		for _, empty := range []string{"", "\n", "# nothing yet\n"} {
			out := decodeDocTarget{A: "kept"}
			if err := DecodeDoc([]byte(empty), &out, strict); err != nil || out.A != "kept" {
				t.Errorf("strict=%v, %q: err=%v out=%+v, want nil and out untouched", strict, empty, err, out)
			}
		}
		var out decodeDocTarget
		err := DecodeDoc([]byte("a: x\n---\na: y\n"), &out, strict)
		if _, ok := cfg.UnreadableKindOf(err); !ok {
			t.Errorf("strict=%v, two documents: err=%v, want parse-tree's refusal", strict, err)
		}
		if out.A != "" {
			t.Errorf("strict=%v: a refused document was decoded: %+v", strict, out)
		}
	}
	var lenient, strict decodeDocTarget
	if err := DecodeDoc([]byte("a: x\nb: y\n"), &lenient, false); err != nil || lenient.A != "x" {
		t.Errorf("lenient unknown key: err=%v out=%+v, want nil and a=x", err, lenient)
	}
	if err := DecodeDoc([]byte("a: x\nb: y\n"), &strict, true); err == nil {
		t.Errorf("strict unknown key: err=nil, want a decode error")
	}
}
