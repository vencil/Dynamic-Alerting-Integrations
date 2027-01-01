package main

import (
	"regexp"
	"regexp/syntax"
	"strings"
	"unicode"

	"github.com/prometheus/common/model"
	"github.com/prometheus/prometheus/model/labels"
	"github.com/prometheus/prometheus/promql/parser"
)

// The name a chart was installed under, taken out of an expression (ADR-112):
// `pod=~"shop-db-[0-9]+"` is another condition in every tenant that chose
// another name. The enrolled metric carries each tenant's name as a label;
// the shared expression reads the name off the series and keeps those whose
// name is their tenant's:
//
//	label_replace(
//	  label_replace(x{pod=~".+?-[0-9]+"}, "<install>", "$1", "pod", "(.+?)-[0-9]+")
//	    and on (namespace, <install>) enrolled,
//	  "<install>", "", "", "")
//
// A condition the name cannot be read back from for certain is left as it is:
// its tenant's expression then stays its own, which is not wrong.

// nameTaken is one condition with the name taken out: *label*'s value is
// *before*, the name, *after*, all three regular expressions.
type nameTaken struct{ label, before, after string }

func (t nameTaken) matcher() (*labels.Matcher, error) {
	return labels.NewMatcher(labels.MatchRegexp, t.label, t.before+".+?"+t.after)
}

// takeName is *m* without *name*; false when it has none, or when a value the
// condition takes could be read as another, shorter name.
func takeName(m *labels.Matcher, name string) (nameTaken, bool) {
	if name == "" || m.Name == model.MetricNameLabel || (m.Type != labels.MatchEqual && m.Type != labels.MatchRegexp) {
		return nameTaken{}, false
	}
	at := wordIndex(m.Value, name)
	if at < 0 {
		return nameTaken{}, false
	}
	t := nameTaken{m.Name, m.Value[:at], m.Value[at+len(name):]}
	if m.Type == labels.MatchEqual {
		t.before, t.after = regexp.QuoteMeta(t.before), regexp.QuoteMeta(t.after)
	} else if !isLiteral(t.before) || !standsAlone(t.after) {
		return nameTaken{}, false
	}
	after, err := syntax.Parse("(?s:"+t.after+")", syntax.Perl)
	if err != nil {
		return nameTaken{}, false
	}
	prog, err := syntax.Compile(after.Simplify())
	if err != nil {
		return nameTaken{}, false
	}
	for i := 1; i < len(name); i++ {
		if overlaps(prog, name[i:]) {
			return nameTaken{}, false
		}
	}
	return t, true
}

// wordIndex is where *name* is in *s* with no letter or digit beside it.
func wordIndex(s, name string) int {
	word := func(i int) bool {
		return i >= 0 && i < len(s) && (unicode.IsLetter(rune(s[i])) || unicode.IsDigit(rune(s[i])) || s[i] == '_')
	}
	for from := 0; ; {
		i := strings.Index(s[from:], name)
		if i < 0 {
			return -1
		}
		i += from
		if !word(i-1) && !word(i+len(name)) {
			return i
		}
		from = i + 1
	}
}

// isLiteral is whether *re* is plain text, escaped where it has to be. What
// acts on the text after it (`(?i)`, `\Q`, the `{` of a repeat) is not.
func isLiteral(re string) bool {
	if re == "" {
		return true
	}
	p, err := syntax.Parse(re, syntax.Perl)
	return err == nil && p.Op == syntax.OpLiteral && regexp.QuoteMeta(string(p.Rune)) == re
}

// standsAlone is whether *re*, the rest of a regular expression, means the
// same by itself: no `|` of it reaches over what was before it.
func standsAlone(re string) bool {
	if re == "" {
		return true
	}
	if _, err := syntax.Parse(re, syntax.Perl); err != nil {
		return false
	}
	bare, err := syntax.Parse(re+"(y)", syntax.Perl)
	if err != nil {
		return false
	}
	grouped, err := syntax.Parse("(?:"+re+")(y)", syntax.Perl)
	return err == nil && bare.Equal(grouped)
}

// overlaps is whether *prog* takes some text both with and without *u* in
// front: then a value has two readings, and the shorter name is read. What
// stands between characters (`$`, `\b`) is taken to hold, so the answer may
// be a yes too many, never one too few.
func overlaps(prog *syntax.Prog, u string) bool {
	with := reach(prog, uint32(prog.Start))
	for _, r := range u {
		next := map[uint32]bool{}
		for pc := range with {
			if in := &prog.Inst[pc]; isRune(in) && in.MatchRune(r) {
				for to := range reach(prog, in.Out) {
					next[to] = true
				}
			}
		}
		with = next
	}
	type pair struct{ a, b uint32 }
	seen, todo := map[pair]bool{}, []pair{}
	add := func(as, bs map[uint32]bool) {
		for a := range as {
			for b := range bs {
				if p := (pair{a, b}); !seen[p] {
					seen[p] = true
					todo = append(todo, p)
				}
			}
		}
	}
	add(with, reach(prog, uint32(prog.Start)))
	for len(todo) > 0 {
		p := todo[len(todo)-1]
		todo = todo[:len(todo)-1]
		a, b := &prog.Inst[p.a], &prog.Inst[p.b]
		if a.Op == syntax.InstMatch && b.Op == syntax.InstMatch {
			return true
		}
		if isRune(a) && isRune(b) && shareRune(a, b) {
			add(reach(prog, a.Out), reach(prog, b.Out))
		}
	}
	return false
}

func isRune(in *syntax.Inst) bool {
	switch in.Op {
	case syntax.InstRune, syntax.InstRune1, syntax.InstRuneAny, syntax.InstRuneAnyNotNL:
		return true
	}
	return false
}

// reach is every instruction *pc* leads to without reading a character.
func reach(prog *syntax.Prog, pc uint32) map[uint32]bool {
	seen, todo := map[uint32]bool{}, []uint32{pc}
	for len(todo) > 0 {
		pc, todo = todo[len(todo)-1], todo[:len(todo)-1]
		if seen[pc] {
			continue
		}
		seen[pc] = true
		switch in := &prog.Inst[pc]; in.Op {
		case syntax.InstAlt, syntax.InstAltMatch:
			todo = append(todo, in.Out, in.Arg)
		case syntax.InstCapture, syntax.InstNop, syntax.InstEmptyWidth:
			todo = append(todo, in.Out)
		}
	}
	return seen
}

// shareRune is whether one character is in both: two sets of ranges that
// overlap do so at the start of one of them.
func shareRune(a, b *syntax.Inst) bool {
	for _, in := range []*syntax.Inst{a, b} {
		for i := 0; i < len(in.Rune); i += 2 {
			r := in.Rune[i]
			for {
				if a.MatchRune(r) && b.MatchRune(r) {
					return true
				}
				if r = unicode.SimpleFold(r); r == in.Rune[i] {
					break
				}
			}
		}
	}
	return false
}

// ofInstall keeps the series of *e* whose name is their tenant's, for every
// condition the selector under it had the name taken out of.
func (s *sharer) ofInstall(e parser.Expr) parser.Expr {
	for _, t := range s.taken {
		e = replaceLabel(&parser.BinaryExpr{
			Op:  parser.LAND,
			LHS: replaceLabel(e, s.install, "$1", t.label, t.before+"(.+?)"+t.after),
			RHS: metricSelector(s.enrolled),
			VectorMatching: &parser.VectorMatching{Card: parser.CardManyToMany, On: true,
				MatchingLabels: []string{s.label, s.install}},
		}, s.install, "", "", "")
	}
	s.taken = nil
	return e
}

func replaceLabel(e parser.Expr, args ...string) parser.Expr {
	call := &parser.Call{Func: parser.Functions["label_replace"], Args: parser.Expressions{e}}
	for _, a := range args {
		call.Args = append(call.Args, &parser.StringLiteral{Val: a})
	}
	return call
}

func metricSelector(name string) *parser.VectorSelector {
	return &parser.VectorSelector{Name: name, LabelMatchers: []*labels.Matcher{
		labels.MustNewMatcher(labels.MatchEqual, model.MetricNameLabel, name)}}
}
