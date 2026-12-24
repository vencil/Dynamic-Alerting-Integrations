package confd

import (
	"bytes"
	"log/slog"
	"strings"
	"testing"

	cfg "github.com/vencil/threshold-exporter/pkg/config"
)

type decodeDocTarget struct {
	A string `yaml:"a"`
}

// TestDecodeDoc pins the one verdict-then-decode the management-file parsers
// share: parse-tree's refusal comes first, DecodeDoc refuses an unknown key
// that DecodeRecord only names in a WARN (#5126), and an empty or comment-only
// document decodes to nothing, silently, in both.
func TestDecodeDoc(t *testing.T) {
	t.Parallel()
	for name, strict := range map[string]bool{"DecodeRecord": false, "DecodeDoc": true} {
		var logged bytes.Buffer
		decode := func(data string, out *decodeDocTarget) error {
			if strict {
				return DecodeDoc([]byte(data), out)
			}
			return DecodeRecord("_r.yaml", []byte(data), out, slog.New(slog.NewTextHandler(&logged, nil)))
		}
		for _, empty := range []string{"", "\n", "# nothing yet\n"} {
			out := decodeDocTarget{A: "kept"}
			if err := decode(empty, &out); err != nil || out.A != "kept" {
				t.Errorf("%s, %q: err=%v out=%+v, want nil and out untouched", name, empty, err, out)
			}
		}
		var out decodeDocTarget
		if _, ok := cfg.UnreadableKindOf(decode("a: x\n---\na: y\n", &out)); !ok || out.A != "" {
			t.Errorf("%s, two documents: refused=%v out=%+v, want parse-tree's refusal and nothing decoded", name, ok, out)
		}
		if err := decode("a: x\n", &out); err != nil || out.A != "x" || logged.Len() != 0 {
			t.Errorf("%s: err=%v out=%+v log=%q, want a=x and no log line", name, err, out, logged.String())
		}

		out = decodeDocTarget{}
		err := decode("a: x\nbb: y\ncc: z\n", &out)
		if strict {
			if err == nil {
				t.Errorf("%s, unknown keys: err=nil, want a decode error", name)
			}
			continue
		}
		if err != nil || out.A != "x" {
			t.Errorf("%s, unknown keys: err=%v out=%+v, want nil and a=x", name, err, out)
		}
		if l := logged.String(); strings.Count(l, "level=WARN") != 1 || !strings.Contains(l, "record=_r.yaml") || !strings.Contains(l, "field bb") || !strings.Contains(l, "field cc") {
			t.Errorf("%s, unknown keys: log = %q, want one WARN naming the record and both", name, l)
		}
	}
}
