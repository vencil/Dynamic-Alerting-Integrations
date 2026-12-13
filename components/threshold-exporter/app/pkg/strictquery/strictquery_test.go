package strictquery

import (
	"strings"
	"testing"
)

func TestRead(t *testing.T) {
	t.Parallel()
	view := Accept("view", "include")
	for _, c := range []struct {
		raw     string
		names   Names
		want    string // the value of view, when accepted
		wantErr string // "" = accepted
	}{
		{"view=redacted", view, "redacted", ""},
		{"", view, "", ""},
		{"view=", view, "", ""}, // present and empty: the route judges the value
		{"veiw=redacted", view, "", `query parameter "veiw" is not a parameter here (parameters: include, view)`},
		{"View=redacted", view, "", `query parameter "View" is not a parameter here (names match case: did you mean "view"?)`},
		{"view=full&view=redacted", view, "", `query parameter "view" given 2 times; give it once`},
		{"view=redacted;view=full", view, "", `query string does not parse: invalid semicolon separator in query`},
		{"view=redacted&x=%zz", view, "", `query string does not parse: invalid URL escape "%zz"`},
		{"x=1", Accept(), "", `query parameter "x" is not a parameter here (this endpoint takes no query parameters)`},
		// Sorted: the same query, the same refusal, whatever map order.
		{"zz=1&aa=1", view, "", `query parameter "aa" is not a parameter here`},
	} {
		got, err := Read(c.raw, c.names)
		switch {
		case c.wantErr == "" && err != nil:
			t.Errorf("?%s: %v, want accepted", c.raw, err)
		case c.wantErr == "" && got.Get("view") != c.want:
			t.Errorf("?%s: view=%q, want %q", c.raw, got.Get("view"), c.want)
		case c.wantErr != "" && (err == nil || !strings.HasPrefix(err.Error(), c.wantErr)):
			t.Errorf("?%s: %v, want %s", c.raw, err, c.wantErr)
		}
	}
}

func TestEcho(t *testing.T) {
	t.Parallel()
	if got := Echo("short"); got != "short" {
		t.Errorf("Echo(short) = %q", got)
	}
	// 63 ASCII bytes then "é" (2 bytes): a cut at byte 64 would split it.
	split := strings.Repeat("n", 63) + "é" + strings.Repeat("n", 10)
	if got, want := Echo(split), strings.Repeat("n", 63)+"…"; got != want {
		t.Errorf("Echo cut inside a character: %q, want %q", got, want)
	}
	if got := Echo(strings.Repeat("n", 100)); len(got) != MaxEchoedName+len("…") {
		t.Errorf("Echo of 100 bytes = %d bytes", len(got))
	}
	// A refused name is echoed bounded.
	_, err := Read(strings.Repeat("n", 100)+"=1", Accept())
	if err == nil || strings.Contains(err.Error(), strings.Repeat("n", 100)) {
		t.Errorf("a 100-byte name: %v; want a refusal that does not repeat it whole", err)
	}
}
