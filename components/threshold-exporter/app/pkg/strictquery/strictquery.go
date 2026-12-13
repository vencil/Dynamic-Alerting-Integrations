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
// Read refuses all four. Each route says which names it takes where it is
// registered, and reads the values Read returned — never the raw query, which
// both modules' golangci forbidigo refuse outside the route layer.
//
// The package is pure logic over net/url (no net/http), so a CLI can import it.
package strictquery

import (
	"fmt"
	"net/url"
	"sort"
	"strings"
	"unicode/utf8"
)

// MaxEchoedName is how much of a caller-chosen name an error repeats.
const MaxEchoedName = 64

// Names is the set of query parameters a route takes.
type Names map[string]bool

// Accept is the set of names; Accept() takes none.
func Accept(names ...string) Names {
	n := make(Names, len(names))
	for _, name := range names {
		n[name] = true
	}
	return n
}

// Read parses raw (a URL's RawQuery) and refuses a query that does not parse,
// names one parameter twice, or names one not in accepted. The error text is
// meant for the caller (a 400 body): a refused name is echoed bounded, and
// the same query always gets the same text.
func Read(raw string, accepted Names) (url.Values, error) {
	values, err := url.ParseQuery(raw)
	if err != nil {
		return nil, fmt.Errorf("query string does not parse: %v", err)
	}
	names := make([]string, 0, len(values))
	for n := range values {
		names = append(names, n)
	}
	sort.Strings(names) // the same request, the same answer
	for _, n := range names {
		if !accepted[n] {
			return nil, fmt.Errorf("query parameter %q is not a parameter here (%s)", Echo(n), takes(n, accepted))
		}
		if len(values[n]) > 1 {
			return nil, fmt.Errorf("query parameter %q given %d times; give it once", n, len(values[n]))
		}
	}
	return values, nil
}

// takes says what a route accepts instead of name.
func takes(name string, accepted Names) string {
	if len(accepted) == 0 {
		return "this endpoint takes no query parameters"
	}
	list := make([]string, 0, len(accepted))
	for a := range accepted {
		if strings.EqualFold(a, name) {
			return fmt.Sprintf("names match case: did you mean %q?", a)
		}
		list = append(list, a)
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
