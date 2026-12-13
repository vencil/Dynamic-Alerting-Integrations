// Package strictquery is the one reading of a URL query that threshold-exporter
// and tenant-api share: the query's counterpart of pkg/strictjson.
//
// net/url reads a query four ways at once, and url.URL.Query() is all of
// them: a name given twice keeps the first value and drops the rest, a name
// in another case ("View") is a name not given, a name nobody reads is
// ignored, and a pair that does not parse (a ";" separator, a "%zz" escape)
// is dropped with its error. So "?view=redacted;view=full" asked for one
// thing and got another, and "?enviroment=prod" quietly searched everything.
//
// A route declares each parameter it takes, with its type (Declare: Int,
// Enum, Bool, Text, Pattern, Time, Custom, and Removed for a name that is
// gone), and Parse judges the query against the declaration once: it refuses
// the four above, an empty value ("?sort=": give a value or leave the name
// out), and a value its parameter does not take. The route's handler
// then gets Values — the judged, typed values, read through the declarations
// themselves (p.From, p.Get) — never the raw query: there is no string left
// to re-read, trim or default a second way.
//
// The declarations are data (Spec.Decls, Decl.Doc), so a route table can
// document them: tenant-api writes the query parameters of its OpenAPI
// document from them.
//
// The package is pure logic over net/url (no net/http), so a CLI can import it.
package strictquery

import (
	"fmt"
	"net/url"
	"regexp"
	"slices"
	"sort"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"
)

// MaxEchoedName is how much of a caller-chosen name or value an error repeats.
const MaxEchoedName = 64

// Doc is what a parameter's declaration says about it, in the terms of an
// OpenAPI (Swagger 2.0) query parameter. Type is "string", "integer" or
// "boolean"; the other fields are set when the declaration says them.
type Doc struct {
	Type        string
	Format      string // "date-time" for Time
	Pattern     string // Pattern's regular expression
	MaxLength   *int   // Pattern's bound
	MinLength   *int   // 1 for Text and Custom: an empty value is refused
	Enum        []string
	Minimum     *int
	Maximum     *int
	Default     any  // set by Default
	Required    bool // set by Required
	Description string
}

// Decl is one declared parameter. Only this package declares parameters (the
// interface has an unexported method), so every one is judged the way Parse
// judges.
type Decl interface {
	// Name is the parameter's name, matched with its case.
	Name() string
	// Doc documents it; ok is false for a Removed name, which is declared
	// only to refuse it with its message and is not documented.
	Doc() (d Doc, ok bool)
	read(s string) (any, error)
}

// Param is a declared parameter whose value is a T.
type Param[T any] struct {
	name       string
	doc        Doc
	parse      func(string) (T, error)
	def        T
	hasDefault bool
}

// Name is the parameter's name.
func (p *Param[T]) Name() string { return p.name }

// Doc documents the parameter.
func (p *Param[T]) Doc() (Doc, bool) { return p.doc, true }

func (p *Param[T]) read(s string) (any, error) { return p.parse(s) }

// Describe sets the parameter's description and returns p.
func (p *Param[T]) Describe(text string) *Param[T] {
	p.doc.Description = text
	return p
}

// Default sets the value Get returns when the parameter is absent, documents
// it, and returns p.
func (p *Param[T]) Default(v T) *Param[T] {
	p.def, p.hasDefault = v, true
	p.doc.Default = v
	return p
}

// Required makes the parameter one the request must give, documents it, and
// returns p.
func (p *Param[T]) Required() *Param[T] {
	p.doc.Required = true
	return p
}

// From is the parameter's value in v, and whether the request gave it. The
// zero Values (a handler called without its route) gives nothing. It panics
// when v was judged against a Spec that does not hold p: a handler reading a
// parameter its route does not declare is a bug of the route table, not of
// the request.
func (p *Param[T]) From(v Values) (T, bool) {
	if d, ok := v.decls[p.name]; v.decls != nil && (!ok || d != Decl(p)) {
		panic(fmt.Sprintf("strictquery: parameter %q is read but its route does not declare it", p.name))
	}
	x, ok := v.vals[p.name]
	if !ok {
		var zero T
		return zero, false
	}
	return x.(T), true
}

// Get is the parameter's value in v, or its Default when absent. It panics
// as From does, and when p has no Default (read it with From).
func (p *Param[T]) Get(v Values) T {
	if !p.hasDefault {
		panic(fmt.Sprintf("strictquery: parameter %q has no default; read it with From", p.name))
	}
	if x, ok := p.From(v); ok {
		return x
	}
	return p.def
}

// Custom declares a string parameter read by parse into a T. An error of
// parse is the reason in the 400, after `query parameter "<name>" `.
func Custom[T any](name string, parse func(string) (T, error)) *Param[T] {
	return &Param[T]{name: name, doc: Doc{Type: "string", MinLength: one()}, parse: parse}
}

func one() *int { n := 1; return &n }

// decimal is a non-negative integer written one way: no sign, no leading
// zero, no space (strconv.Atoi takes "+10", "007" and "-0").
var decimal = regexp.MustCompile(`^(0|[1-9][0-9]*)$`)

// Int declares an integer from min to max.
func Int(name string, min, max int) *Param[int] {
	lo, hi := min, max
	return &Param[int]{name: name, doc: Doc{Type: "integer", Minimum: &lo, Maximum: &hi},
		parse: func(s string) (int, error) {
			n, err := strconv.Atoi(s)
			if !decimal.MatchString(s) || err != nil || n < min || n > max {
				return 0, fmt.Errorf("must be an integer from %d to %d, without a sign or leading zeros (got %q)", min, max, Echo(s))
			}
			return n, nil
		}}
}

// Enum declares a string that is one of values, matched with its case.
func Enum(name string, values ...string) *Param[string] {
	vs := slices.Clone(values)
	return &Param[string]{name: name, doc: Doc{Type: "string", Enum: vs},
		parse: func(s string) (string, error) {
			if slices.Contains(vs, s) {
				return s, nil
			}
			return "", fmt.Errorf("must be one of %s (got %q)", strings.Join(vs, ", "), Echo(s))
		}}
}

// Bool declares true or false, in lower case.
func Bool(name string) *Param[bool] {
	return &Param[bool]{name: name, doc: Doc{Type: "boolean"},
		parse: func(s string) (bool, error) {
			switch s {
			case "true":
				return true, nil
			case "false":
				return false, nil
			}
			return false, fmt.Errorf("must be true or false (got %q)", Echo(s))
		}}
}

// Text declares a string, taken as given: not trimmed, not folded.
func Text(name string) *Param[string] {
	return &Param[string]{name: name, doc: Doc{Type: "string", MinLength: one()},
		parse: func(s string) (string, error) { return s, nil }}
}

// Pattern declares a string of at most maxLen bytes that expr matches whole.
// expr must be anchored (^…$): what is documented is what is judged.
func Pattern(name, expr string, maxLen int) *Param[string] {
	if !strings.HasPrefix(expr, "^") || !strings.HasSuffix(expr, "$") {
		panic(fmt.Sprintf("strictquery: the pattern of %q must be anchored ^…$ (got %s)", name, expr))
	}
	re := regexp.MustCompile(expr)
	n := maxLen
	return &Param[string]{name: name, doc: Doc{Type: "string", Pattern: expr, MaxLength: &n},
		parse: func(s string) (string, error) {
			if len(s) > maxLen {
				return "", fmt.Errorf("must be at most %d bytes (got %d)", maxLen, len(s))
			}
			if !re.MatchString(s) {
				return "", fmt.Errorf("must match %s (got %q)", expr, Echo(s))
			}
			return s, nil
		}}
}

// rfc3339DateTime is RFC 3339 §5.6 date-time, letter for letter. The shape
// is judged here because time.Parse(time.RFC3339, ...) is wider than the
// RFC: it takes a one-digit hour, a comma before the fraction of a second,
// and a +24:00 offset.
var rfc3339DateTime = regexp.MustCompile(`^\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}:\d{2}(\.\d+)?([Zz]|[+-]([01]\d|2[0-3]):[0-5]\d)$`)

// ParseRFC3339 reads an RFC 3339 date-time. The shape is the regexp's; the
// ranges (month 13, hour 24, second 60) are time.Parse's. time.Time cannot
// hold a leap second, so :60 is refused too.
func ParseRFC3339(s string) (time.Time, error) {
	if !rfc3339DateTime.MatchString(s) {
		return time.Time{}, fmt.Errorf("%q is not an RFC 3339 date-time", Echo(s))
	}
	// RFC 3339 lets T and Z be lower case; time.Parse does not.
	return time.Parse(time.RFC3339, strings.ToUpper(s))
}

// Time declares an RFC 3339 date-time (ParseRFC3339).
func Time(name string) *Param[time.Time] {
	return &Param[time.Time]{name: name, doc: Doc{Type: "string", Format: "date-time"},
		parse: func(s string) (time.Time, error) {
			t, err := ParseRFC3339(s)
			if err != nil {
				return time.Time{}, fmt.Errorf("must be an RFC 3339 time, e.g. 2006-01-02T15:04:05Z (got %q)", Echo(s))
			}
			return t, nil
		}}
}

// removed is a name that is no longer a parameter.
type removed struct{ name, message string }

func (r removed) Name() string             { return r.name }
func (r removed) Doc() (Doc, bool)         { return Doc{}, false }
func (r removed) read(string) (any, error) { return nil, fmt.Errorf("was removed: %s", r.message) }

// Removed declares a name that was a parameter and is not any more. Given,
// with any value, it is refused with message — which names what replaced it —
// rather than as a name never heard of.
func Removed(name, message string) Decl { return removed{name, message} }

// Spec is the parameters one route takes.
type Spec struct {
	decls  []Decl
	byName map[string]Decl
}

// Declare is the parameters a route takes; Declare() takes none. It panics
// on a name declared twice — a bug of the route table, found where it is
// written.
func Declare(decls ...Decl) Spec {
	s := Spec{decls: slices.Clone(decls), byName: make(map[string]Decl, len(decls))}
	for _, d := range decls {
		if _, dup := s.byName[d.Name()]; dup {
			panic(fmt.Sprintf("strictquery: parameter %q declared twice", d.Name()))
		}
		s.byName[d.Name()] = d
	}
	return s
}

// Decls is the declarations, in the order they were declared.
func (s Spec) Decls() []Decl { return slices.Clone(s.decls) }

// Values is a query judged against a Spec. Read it through the declarations
// (Param.From, Param.Get); it holds no raw string to read another way. The
// zero Values holds no parameter.
type Values struct {
	decls map[string]Decl
	vals  map[string]any
}

// Parse judges raw (a URL's RawQuery) against s. It refuses a query that
// does not parse, a name given twice, a name s does not declare, an empty
// value, and a value its parameter does not take. The error text is meant
// for the caller (a 400 body): a refused name or value is echoed bounded,
// and the same query always gets the same text.
func Parse(raw string, s Spec) (Values, error) {
	values, err := url.ParseQuery(raw)
	if err != nil {
		return Values{}, fmt.Errorf("query string does not parse: %v", err)
	}
	names := make([]string, 0, len(values))
	for n := range values {
		names = append(names, n)
	}
	sort.Strings(names) // the same request, the same answer
	out := Values{decls: s.byName, vals: make(map[string]any, len(names))}
	for _, n := range names {
		d, ok := s.byName[n]
		if !ok {
			return Values{}, fmt.Errorf("query parameter %q is not a parameter here (%s)", Echo(n), s.takes(n))
		}
		if len(values[n]) > 1 {
			return Values{}, fmt.Errorf("query parameter %q given %d times; give it once", n, len(values[n]))
		}
		v := values[n][0]
		if _, documented := d.Doc(); documented && v == "" {
			return Values{}, fmt.Errorf("query parameter %q is empty; give a value or leave it out", n)
		}
		x, err := d.read(v)
		if err != nil {
			return Values{}, fmt.Errorf("query parameter %q %v", n, err)
		}
		out.vals[n] = x
	}
	for _, d := range s.decls {
		if doc, _ := d.Doc(); doc.Required {
			if _, given := out.vals[d.Name()]; !given {
				return Values{}, fmt.Errorf("query parameter %q is required", d.Name())
			}
		}
	}
	return out, nil
}

// takes says what a route accepts instead of name. A Removed name is not
// offered.
func (s Spec) takes(name string) string {
	list := make([]string, 0, len(s.decls))
	for _, d := range s.decls {
		if _, documented := d.Doc(); !documented {
			continue
		}
		if strings.EqualFold(d.Name(), name) {
			return fmt.Sprintf("names match case: did you mean %q?", d.Name())
		}
		list = append(list, d.Name())
	}
	if len(list) == 0 {
		return "this endpoint takes no query parameters"
	}
	sort.Strings(list)
	return "parameters: " + strings.Join(list, ", ")
}

// Echo bounds a caller-chosen string before an error repeats it, without
// splitting a character.
func Echo(s string) string {
	if len(s) <= MaxEchoedName {
		return s
	}
	cut := MaxEchoedName
	for cut > 0 && !utf8.RuneStart(s[cut]) {
		cut--
	}
	return s[:cut] + "…"
}
