package strictquery

import (
	"strings"
	"testing"
	"time"
)

var (
	view     = Enum("view", "full", "redacted").Default("full")
	include  = Enum("include", "org_values")
	pageSize = Int("page_size", 1, 500).Default(50)
	offset   = Int("offset", 0, 1000)
	async    = Bool("async")
	tag      = Text("tag")
	prefix   = Pattern("q", `^[a-z_]*$`, 8)
	at       = Time("at")

	report = Declare(include, view)
	search = Declare(pageSize, offset, async, tag, prefix, at,
		Removed("db_type", "use expected_exporters=<kind>"))
)

func TestParse_Refusals(t *testing.T) {
	t.Parallel()
	for _, c := range []struct {
		raw     string
		spec    Spec
		wantErr string
	}{
		{"veiw=redacted", report, `query parameter "veiw" is not a parameter here (parameters: include, view)`},
		{"View=redacted", report, `query parameter "View" is not a parameter here (names match case: did you mean "view"?)`},
		{"view=full&view=redacted", report, `query parameter "view" given 2 times; give it once`},
		{"view=redacted;view=full", report, `query string does not parse: invalid semicolon separator in query`},
		{"view=redacted&x=%zz", report, `query string does not parse: invalid URL escape "%zz"`},
		{"x=1", Declare(), `query parameter "x" is not a parameter here (this endpoint takes no query parameters)`},
		// Sorted: the same query, the same refusal, whatever map order.
		{"zz=1&aa=1", report, `query parameter "aa" is not a parameter here`},
		// A removed name is refused with its message, and not offered.
		{"db_type=mysql", search, `query parameter "db_type" was removed: use expected_exporters=<kind>`},
		{"db_type=", search, `query parameter "db_type" was removed: use expected_exporters=<kind>`},
		// Not by a case-insensitive match either: that would point at it.
		{"DB_TYPE=x", search, `query parameter "DB_TYPE" is not a parameter here (parameters: async, at, offset, page_size, q, tag)`},
		{"dbtype=x", search, `query parameter "dbtype" is not a parameter here (parameters: async, at, offset, page_size, q, tag)`},
		// An empty value is refused, whatever the type.
		{"view=", report, `query parameter "view" is empty; give a value or leave it out`},
		{"page_size=", search, `query parameter "page_size" is empty`},
		{"async=", search, `query parameter "async" is empty`},
		{"tag=", search, `query parameter "tag" is empty`},
		{"q=", search, `query parameter "q" is empty`},
		{"at=", search, `query parameter "at" is empty`},
		// Integers: one way to write each.
		{"page_size=%2B10", search, `query parameter "page_size" must be an integer from 1 to 500, without a sign or leading zeros (got "+10")`},
		{"page_size=007", search, `query parameter "page_size" must be an integer`},
		{"offset=-0", search, `query parameter "offset" must be an integer`},
		{"page_size=0", search, `query parameter "page_size" must be an integer from 1 to 500`},
		{"page_size=501", search, `query parameter "page_size" must be an integer from 1 to 500`},
		{"page_size=%2010", search, `query parameter "page_size" must be an integer`},
		{"page_size=99999999999999999999", search, `query parameter "page_size" must be an integer`},
		// Enums and booleans match case.
		{"view=Full", report, `query parameter "view" must be one of full, redacted (got "Full")`},
		{"async=TRUE", search, `query parameter "async" must be true or false (got "TRUE")`},
		{"async=1", search, `query parameter "async" must be true or false`},
		{"q=A", search, `query parameter "q" must match ^[a-z_]*$ (got "A")`},
		{"q=abcdefghi", search, `query parameter "q" must be at most 8 bytes (got 9)`},
		{"at=2026-01-02T3:04:05Z", search, `query parameter "at" must be an RFC 3339 time`},
		{"", Declare(Text("tenant_id").Required()), `query parameter "tenant_id" is required`},
		{"x=1", Declare(Text("tenant_id").Required()), `query parameter "x" is not a parameter here (parameters: tenant_id)`},
	} {
		_, err := Parse(c.raw, c.spec)
		if err == nil || !strings.HasPrefix(err.Error(), c.wantErr) {
			t.Errorf("?%s: %v, want %s", c.raw, err, c.wantErr)
		}
	}
}

func TestParse_TypedValues(t *testing.T) {
	t.Parallel()
	v, err := Parse("page_size=10&offset=0&async=false&tag=%20critical%20&q=node_&at=2026-01-02t03:04:05z", search)
	if err != nil {
		t.Fatal(err)
	}
	if got := pageSize.Get(v); got != 10 {
		t.Errorf("page_size = %d", got)
	}
	if got, ok := offset.From(v); !ok || got != 0 {
		t.Errorf("offset = %d %v", got, ok)
	}
	if got, ok := async.From(v); !ok || got {
		t.Errorf("async = %v %v", got, ok)
	}
	if got, _ := tag.From(v); got != " critical " { // taken as given, not trimmed
		t.Errorf("tag = %q", got)
	}
	if got, _ := prefix.From(v); got != "node_" {
		t.Errorf("q = %q", got)
	}
	if got, _ := at.From(v); !got.Equal(time.Date(2026, 1, 2, 3, 4, 5, 0, time.UTC)) {
		t.Errorf("at = %v", got)
	}

	none, err := Parse("", report)
	if err != nil {
		t.Fatal(err)
	}
	if got := view.Get(none); got != "full" {
		t.Errorf("absent view = %q, want its default", got)
	}
	if _, ok := include.From(none); ok {
		t.Error("absent include reported as given")
	}
	// The zero Values — a handler called without its route — gives nothing.
	if _, ok := include.From(Values{}); ok || view.Get(Values{}) != "full" {
		t.Error("the zero Values gives a parameter")
	}
}

// A handler reading a parameter its route does not declare — or a same-named
// parameter of another route — is a route-table bug, and panics.
func TestFrom_UndeclaredPanics(t *testing.T) {
	t.Parallel()
	v, err := Parse("", report)
	if err != nil {
		t.Fatal(err)
	}
	for name, read := range map[string]func(){
		"not declared":     func() { pageSize.From(v) },
		"same name, other": func() { Enum("view", "x").From(v) },
		"get, no default":  func() { include.Get(v) },
	} {
		func() {
			defer func() {
				if recover() == nil {
					t.Errorf("%s: no panic", name)
				}
			}()
			read()
		}()
	}
}

func TestDeclare_Panics(t *testing.T) {
	t.Parallel()
	for name, f := range map[string]func(){
		"twice":      func() { Declare(Text("a"), Int("a", 0, 1)) },
		"unanchored": func() { Pattern("q", `[a-z]*`, 8) },
	} {
		func() {
			defer func() {
				if recover() == nil {
					t.Errorf("%s: no panic", name)
				}
			}()
			f()
		}()
	}
}

func TestDoc(t *testing.T) {
	t.Parallel()
	d, ok := pageSize.Doc()
	if !ok || d.Type != "integer" || *d.Minimum != 1 || *d.Maximum != 500 || d.Default != 50 {
		t.Errorf("page_size doc = %+v", d)
	}
	if d, _ := at.Doc(); d.Format != "date-time" {
		t.Errorf("at doc = %+v", d)
	}
	if _, ok := Removed("x", "m").Doc(); ok {
		t.Error("a removed name is documented")
	}
}

// ?at= promises RFC 3339 §5.6 date-time. time.Parse(time.RFC3339, ...) is
// wider; each "refused" row below is one it takes.
func TestParseRFC3339(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		in string
		ok bool
	}{
		{"2026-01-02T03:04:05Z", true},
		{"2026-01-02T03:04:05.123456789Z", true},
		{"2026-01-02T03:04:05+08:00", true},
		{"2026-01-02T03:04:05-23:59", true},
		{"2026-01-02t03:04:05z", true},       // RFC 3339 lets T and Z be lower case
		{"2026-01-02T3:04:05Z", false},       // one-digit hour: time.Parse takes it
		{"2026-01-02T03:04:05,1Z", false},    // comma fraction: time.Parse takes it
		{"2026-01-02T03:04:05+24:00", false}, // offset hour 24: time.Parse takes it
		{"2026-01-02T03:04:05+08:60", false},
		{"2026-01-02 03:04:05Z", false},
		{"2026-01-02T03:04:05", false},
		{"2026-13-02T03:04:05Z", false}, // shape right, range wrong
		{"2026-01-02T03:04:60Z", false}, // a leap second: time.Time cannot hold one
		{"", false},
		{"2026-01-02T03:04:05Z\n", false},
	} {
		_, err := ParseRFC3339(tc.in)
		if (err == nil) != tc.ok {
			t.Errorf("ParseRFC3339(%q): err=%v, want ok=%v", tc.in, err, tc.ok)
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
	// A refused name and a refused value are echoed bounded.
	for _, raw := range []string{strings.Repeat("n", 100) + "=1", "view=" + strings.Repeat("n", 100)} {
		_, err := Parse(raw, report)
		if err == nil || strings.Contains(err.Error(), strings.Repeat("n", 100)) {
			t.Errorf("?%.20s…: %v; want a refusal that does not repeat it whole", raw, err)
		}
	}
}
