//config:layer value

package config

// A control character or a line break in a conf.d key or value.
//
// Every report, log line and PR comment that prints a tenant's key or value
// would show a line its author forged. It is refused where it is written —
// da-guard's control_character, tenant-api's write gate, the conf.d schema
// lint — instead of being escaped at each place that prints it. The exporter
// loads such a file as before and WARNs.
//
// The exceptions (notification templates, inline PEM blocks) are the fields
// docs/schemas/tenant-config.schema.json marks `x-multiline`, generated into
// multilineFieldPaths. The same judgement for Python is
// scripts/tools/_lib_multiline.py, and the two are held together by
// tests/shared/test_control_chars_go_python_parity.py.

import (
	"fmt"
	"regexp"
	"strconv"
	"strings"
	"unicode/utf8"

	"gopkg.in/yaml.v3"
)

// ControlChar is one key or value of a conf.d file holding a character its
// field refuses.
type ControlChar struct {
	// File is the file, root-relative and slash-separated; "" when one
	// document was judged alone.
	File string
	// Path is where in the document, refused characters written `\uXXXX`.
	Path string
	// Tenant is the id of the `tenants:` entry it is in; "" elsewhere, and
	// for an id that itself holds such a character.
	Tenant string
	// Char is the first refused character.
	Char rune
	// InKey: the key at Path holds it, not the value.
	InKey bool

	// value is the text judged. ⛔ Never printed: it may be a credential.
	value string
}

// Problem says what is wrong, on one line, without the value.
func (c ControlChar) Problem() string {
	what := "its value"
	if c.InKey {
		what = "the key itself"
	}
	return fmt.Sprintf("%s: %s holds U+%04X — a control character or a line break is not accepted here (#4682); "+
		"write it on one line without it", c.Path, what, c.Char)
}

// skippedTopLevelKey is a top-level key whose content another schema
// (domain-policy) owns and no mark covers: not judged here.
const skippedTopLevelKey = "domain_policies"

// multilineField is one step of multilineFieldPaths as a tree. nil is every
// place outside it. At one step the names are either "*" alone or spelled
// out, never both (sync_schema.py refuses the mix).
type multilineField struct {
	marked bool
	next   map[string]*multilineField
}

var multilineFields = func() *multilineField {
	root := &multilineField{}
	for _, p := range multilineFieldPaths {
		at := root
		for _, name := range strings.Split(p, "/") {
			child := at.next[name]
			if child == nil {
				child = &multilineField{}
				if at.next == nil {
					at.next = map[string]*multilineField{}
				}
				at.next[name] = child
			}
			at = child
		}
		at.marked = true
	}
	return root
}()

func (f *multilineField) key(name string) *multilineField {
	if f == nil {
		return nil
	}
	if child := f.next[name]; child != nil && name != "[]" {
		return child
	}
	return f.next["*"]
}

func (f *multilineField) item() *multilineField {
	if f == nil {
		return nil
	}
	return f.next["[]"]
}

// refusedChar is the first character of s its field refuses: C0 (tab, LF and
// CR included), DEL, C1, U+2028 and U+2029. A multiline field takes the line
// breaks (LF, CR, U+0085, U+2028, U+2029) and the tab.
func refusedChar(s string, multiline bool) (rune, bool) {
	for i := 0; i < len(s); {
		b := s[i]
		if b >= 0x20 && b < 0x7f {
			i++
			continue
		}
		r, n := utf8.DecodeRuneInString(s[i:])
		i += n
		switch {
		case r == '\t' || r == '\n' || r == '\r' || r == 0x85 || r == 0x2028 || r == 0x2029:
			if !multiline {
				return r, true
			}
		case r < 0x20 || (r >= 0x7f && r <= 0x9f):
			return r, true
		}
	}
	return 0, false
}

// escapeRefused is s with every character refusedChar names written `\uXXXX`.
func escapeRefused(s string) string {
	if _, bad := refusedChar(s, false); !bad {
		return s
	}
	var b strings.Builder
	for _, r := range s {
		if _, bad := refusedChar(string(r), false); bad {
			fmt.Fprintf(&b, "\\u%04x", r)
		} else {
			b.WriteRune(r)
		}
	}
	return b.String()
}

// docStep is one step of the walk's place in the document: a mapping key, or
// a list index when list.
type docStep struct {
	key  string
	item int
	list bool
}

// placeString is the place at as ControlChar.Path writes it.
func placeString(at []docStep) string {
	var b strings.Builder
	for i, s := range at {
		if s.list {
			b.WriteString("[" + strconv.Itoa(s.item) + "]")
			continue
		}
		if i > 0 {
			b.WriteByte('.')
		}
		b.WriteString(escapeRefused(s.key))
	}
	return b.String()
}

// placeTenant is ControlChar.Tenant for the place at.
func placeTenant(at []docStep) string {
	if len(at) < 2 || at[0].key != "tenants" || at[1].list {
		return ""
	}
	if _, bad := refusedChar(at[1].key, false); bad {
		return ""
	}
	return at[1].key
}

// aliasAt is one alias target read as one field.
type aliasAt struct {
	target *yaml.Node
	field  *multilineField
}

// maxAliasedHits bounds the walk over nested aliases, which could multiply
// one bad value without end: past it, a target is read once per field.
const maxAliasedHits = 1000

type controlCharWalk struct {
	// keepTenant, when non-nil, selects the `tenants:` entries by id.
	keepTenant func(id string) bool
	// at is the current place, one slice for the whole walk: a file with
	// nothing to report (every file of a load, usually) costs no allocation
	// per key.
	at []docStep
	// clean is the alias targets already read as that field with nothing to
	// report, or being read now (a target inside itself): not read again. One
	// with something to report is read at every use, each its own place, until
	// maxAliasedHits are found.
	clean map[aliasAt]bool
	out   []ControlChar
}

// controlCharsOf is every key and scalar of doc — a file's document node —
// that holds a character its field refuses, in document order. Aliases and
// merge keys are read where they are used; a merged key the mapping overrides
// counts too.
func controlCharsOf(doc *yaml.Node, keepTenant func(id string) bool) []ControlChar {
	if doc == nil || doc.Kind != yaml.DocumentNode || len(doc.Content) == 0 {
		return nil
	}
	w := controlCharWalk{keepTenant: keepTenant, at: make([]docStep, 0, 8)}
	w.node(doc.Content[0], multilineFields)
	return w.out
}

// node reads n, the value at w.at, as the field f.
func (w *controlCharWalk) node(n *yaml.Node, f *multilineField) {
	switch n.Kind {
	case yaml.AliasNode:
		k := aliasAt{n.Alias, f}
		if n.Alias == nil || w.clean[k] {
			return
		}
		if w.clean == nil {
			w.clean = map[aliasAt]bool{}
		}
		w.clean[k] = true
		before := len(w.out)
		w.node(n.Alias, f)
		w.clean[k] = len(w.out) == before || len(w.out) > maxAliasedHits
	case yaml.ScalarNode:
		if r, bad := refusedChar(n.Value, f != nil && f.marked); bad {
			w.add(r, false, n.Value)
		}
	case yaml.SequenceNode:
		for i, c := range n.Content {
			w.at = append(w.at, docStep{item: i, list: true})
			w.node(c, f.item())
			w.at = w.at[:len(w.at)-1]
		}
	case yaml.MappingNode:
		for i := 0; i+1 < len(n.Content); i += 2 {
			w.entry(n.Content[i], n.Content[i+1], f)
		}
	}
}

// entry reads one key and its value of the mapping at w.at, the field f.
func (w *controlCharWalk) entry(k, v *yaml.Node, f *multilineField) {
	if k.Kind == yaml.AliasNode && k.Alias != nil {
		k = k.Alias
	}
	if k.Value == "<<" && k.ShortTag() == "!!merge" {
		// The merged keys are this mapping's own; a list merges each item.
		if v.Kind == yaml.SequenceNode {
			for _, src := range v.Content {
				w.node(src, f)
			}
			return
		}
		w.node(v, f)
		return
	}
	if len(w.at) == 0 && k.Value == skippedTopLevelKey {
		return
	}
	if w.keepTenant != nil && len(w.at) == 1 && w.at[0].key == "tenants" && !w.keepTenant(k.Value) {
		return
	}
	w.at = append(w.at, docStep{key: k.Value})
	if r, bad := refusedChar(k.Value, false); bad {
		w.add(r, true, k.Value)
	}
	w.node(v, f.key(k.Value))
	w.at = w.at[:len(w.at)-1]
}

func (w *controlCharWalk) add(r rune, inKey bool, value string) {
	w.out = append(w.out, ControlChar{Path: placeString(w.at), Tenant: placeTenant(w.at), Char: r, InKey: inKey, value: value})
}

// listIndexInPath is a list index as placeString writes it.
var listIndexInPath = regexp.MustCompile(`\[\d+\]`)

// ControlCharWrites is every key and value of the conf.d document body that
// holds a character its field refuses, less those carried — the file the
// write is merged onto, nil for none — already holds at the same place with
// the same text: those are not this write's. The place is read without its
// list indexes, so an item moved by deleting one before it is still carried;
// one more copy of it is not. Bytes that do not parse give
// none (body: the caller's own verdict refuses them) or subtract nothing
// (carried).
func ControlCharWrites(body, carried []byte) []ControlChar {
	hits := controlCharsIn(body)
	if len(hits) == 0 || carried == nil {
		return hits
	}
	unindexed := func(c ControlChar) ControlChar {
		c.Path = listIndexInPath.ReplaceAllString(c.Path, "[]")
		return c
	}
	before := map[ControlChar]int{}
	for _, c := range controlCharsIn(carried) {
		before[unindexed(c)]++
	}
	var out []ControlChar
	for _, c := range hits {
		if k := unindexed(c); before[k] > 0 {
			before[k]--
			continue
		}
		out = append(out, c)
	}
	return out
}

func controlCharsIn(data []byte) []ControlChar {
	var doc yaml.Node
	if yaml.Unmarshal(data, &doc) != nil {
		return nil
	}
	return controlCharsOf(&doc, nil)
}
