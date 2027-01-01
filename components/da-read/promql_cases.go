package main

// `promql-cases`: data that makes an alert's expression return something, and
// data that makes it return nothing, worked out backwards from its parse tree
// (ADR-112 §5). The series are the ones the caller lists; one that is missing
// is made up when the request says so, and named in the answer.
//
// ⛔ The data is a suggestion, never a verdict: whoever asks runs it through
// Prometheus (scripts/tools/ops/_rule_verify.py does, with promtool). A
// guess that is wrong here leaves a rule unproved; it cannot prove one.

import (
	"encoding/json"
	"fmt"
	"maps"
	"math"
	"regexp/syntax"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/prometheus/common/model"
	"github.com/prometheus/prometheus/model/labels"
	"github.com/prometheus/prometheus/promql/parser"
)

// casesRequest: *Label* tells the tenants apart, an expression's Value is its
// tenant's, and only Series with that value are its data.
type casesRequest struct {
	Label       string              `json:"label"`
	Series      []map[string]string `json:"series"`
	Synth       bool                `json:"synth"`
	Expressions []casesExpr         `json:"expressions"`
}

// casesExpr: Beside is the expression that is to stand for Expr, "" for none.
type casesExpr struct {
	Expr   string `json:"expr"`
	Value  string `json:"value"`
	Beside string `json:"beside"`
}

// gen is how one series' samples go.
type gen struct {
	Kind string  `json:"kind"` // const, slope (per minute), clock (now - v), stuck (as clock, and it does not move), toggle (v changes per window), absent
	V    float64 `json:"v"`
	W    float64 `json:"w,omitempty"`
}

const absentKind = "absent"

// assign is one choice of data: by series, how its samples go.
type assign struct {
	m      map[string]gen
	absent bool
	branch string
}

type caseSeries struct {
	Labels map[string]string `json:"labels"`
	gen
}

// caseOut: Want is "fire" or "quiet"; Absent says a metric was left out to get
// it; Branch is the side of the expression's `or`s that alone returns; Extra
// are the series made for this case beside the listed ones.
type caseOut struct {
	Want   string       `json:"want"`
	Absent bool         `json:"absent"`
	Branch string       `json:"branch"`
	Extra  []string     `json:"extra"`
	Series []caseSeries `json:"series"`
}

// casesAnswer: Synth are the series made up, NoData the selectors nothing
// matches, Window the minutes the expression looks back, Why what could not
// be worked out, Branches the sides of its `or`s (one, "", without). Beside
// are listed series the other expression reads and this one does not: they
// must not change its answer. Partly says which selectors match more series
// than were given data.
type casesAnswer struct {
	Cases    []caseOut    `json:"cases"`
	Synth    []string     `json:"synth"`
	NoData   []string     `json:"no_data"`
	Window   float64      `json:"window"`
	Why      []string     `json:"why"`
	Branches []caseBranch `json:"branches"`

	Beside []map[string]string `json:"beside"`
	Partly []string            `json:"partly"`
}
type caseBranch struct {
	ID   string `json:"id"`
	Expr string `json:"expr"`
}

const (
	capAlts   = 16 // choices kept at every step
	capSeries = 40 // series a selector is given data for

	// madeUpLabel sets made-up series apart where nothing else can.
	madeUpLabel = "verify_series"
)

type goal func(labels.Labels) float64

func same(v float64) goal { return func(labels.Labels) float64 { return v } }

type caser struct {
	label, value string
	byNS         []labels.Labels
	synth        bool
	refs         []string
	matched      map[string][]labels.Labels
	keys         map[string]labels.Labels
	synthed      []string
	made         []labels.Labels
	les          []float64
	nodata       []string
	partly       []string
	extra        map[string]bool // true: another() made it; false: it is listed
	why          map[string]bool
	plain        int // >0: one way to split a sum is enough
	done         map[asked][]assign
	lone         map[string]bool // selectors a second series would break a match of
}

// asked is one question to some or none: nested `and`s and `or`s ask the same
// ones over and over, twice as often at each level.
type asked struct {
	e     parser.Expr
	some  bool
	plain bool
}

func (c *caser) once(e parser.Expr, some bool, of func(parser.Expr) []assign) []assign {
	k := asked{e, some, c.plain > 0}
	got, ok := c.done[k]
	if !ok {
		got = of(e)
		c.done[k] = got
	}
	return got
}

func (c *caser) key(l labels.Labels) string { k := l.String(); c.keys[k] = l; return k }
func (c *caser) no(f string, a ...any) []assign {
	c.why[fmt.Sprintf(f, a...)] = true
	return nil
}

func (c *caser) sel(vs *parser.VectorSelector) []labels.Labels {
	k := vs.String()
	if got, ok := c.matched[k]; ok {
		return got
	}
	var out []labels.Labels
	for _, l := range c.byNS {
		if matchAll(vs.LabelMatchers, l) {
			out = append(out, l)
		}
	}
	if len(out) > capSeries {
		c.partly = append(c.partly, fmt.Sprintf("%d of the %d series of %s", capSeries, len(out), k))
		out = spread(out)
	}
	if len(out) == 0 && c.synth {
		for _, l := range c.made {
			if matchAll(vs.LabelMatchers, l) {
				out = append(out, l)
			}
		}
		for _, l := range c.inventAll(vs) {
			out = append(out, l)
			c.made = append(c.made, l)
			c.synthed = append(c.synthed, l.String())
		}
	}
	if len(out) == 0 {
		c.nodata = append(c.nodata, k)
	}
	c.matched[k] = out
	return out
}

// spread is capSeries of *ls*, from all over it: its end has other names.
func spread(ls []labels.Labels) []labels.Labels {
	if len(ls) <= capSeries {
		return ls
	}
	out := make([]labels.Labels, capSeries)
	for i := range out {
		out[i] = ls[i*(len(ls)-1)/(capSeries-1)]
	}
	return out
}

// beside is the listed series a selector of *other* matches and none of *e*.
func (c *caser) beside(e, other parser.Expr) []map[string]string {
	mine, others := parser.ExtractSelectors(e), parser.ExtractSelectors(other)
	takes := func(of [][]*labels.Matcher, l labels.Labels) bool {
		return slices.ContainsFunc(of, func(ms []*labels.Matcher) bool { return matchAll(ms, l) })
	}
	var found []labels.Labels
	for _, l := range c.byNS {
		if takes(others, l) && !takes(mine, l) {
			found = append(found, l)
		}
	}
	out := []map[string]string{}
	for _, l := range spread(found) {
		out = append(out, l.Map())
	}
	return out
}

func (c *caser) inventAll(vs *parser.VectorSelector) []labels.Labels {
	l, ok := c.invent(vs)
	if !ok {
		return nil
	}
	if !slices.Contains(c.refs, "le") && !strings.HasSuffix(selectorName(vs), "_bucket") {
		if c.lone[vs.String()] {
			return []labels.Labels{l}
		}
		if second, ok := c.sibling(vs, l); ok {
			return []labels.Labels{l, second} // one series cannot tell max() from sum()
		}
		return []labels.Labels{l}
	}
	var out []labels.Labels
	for _, le := range c.les {
		b := labels.NewBuilder(l)
		b.Set("le", strconv.FormatFloat(le, 'g', -1, 64))
		if o := b.Labels(); matchAll(vs.LabelMatchers, o) {
			out = append(out, o)
		}
	}
	return out
}

// sibling is *l* of another pod: the same groups, one more series in each.
func (c *caser) sibling(vs *parser.VectorSelector, l labels.Labels) (labels.Labels, bool) {
	for _, name := range append(slices.Clone(targetLabels), madeUpLabel) {
		if slices.Contains(c.refs, name) || name == "job" || l.Get(name) == "" && name != madeUpLabel {
			continue
		}
		for _, v := range []string{l.Get(name) + "-2", sampleOf(vs, name) + "2", l.Get(name) + "2"} {
			b := labels.NewBuilder(l)
			b.Set(name, v)
			if o := b.Labels(); matchAll(vs.LabelMatchers, o) && v != l.Get(name) {
				return o, true
			}
		}
	}
	return l, false
}

// loneSelectors are the selectors below a match of two sides with no
// aggregation in between: there, a second series is a second match.
func loneSelectors(e parser.Expr) map[string]bool {
	out := map[string]bool{}
	parser.Inspect(e, func(x parser.Node, path []parser.Node) error {
		vs, ok := x.(*parser.VectorSelector)
		if !ok {
			return nil
		}
		for i := len(path) - 1; i >= 0; i-- {
			if _, ok := path[i].(*parser.AggregateExpr); ok {
				break
			}
			if b, ok := path[i].(*parser.BinaryExpr); ok && b.VectorMatching != nil && !b.Op.IsSetOperator() &&
				b.LHS.Type() == parser.ValueTypeVector && b.RHS.Type() == parser.ValueTypeVector {
				out[vs.String()] = true
				break
			}
		}
		return nil
	})
	return out
}

// sampleOf is a value the regular expression *vs* has for *name* takes.
func sampleOf(vs *parser.VectorSelector, name string) string {
	for _, m := range vs.LabelMatchers {
		if m.Name == name && m.Type == labels.MatchRegexp {
			if re, err := syntax.Parse(m.Value, syntax.Perl); err == nil {
				return sample(re.Simplify())
			}
		}
	}
	return ""
}

func matchAll(ms []*labels.Matcher, l labels.Labels) bool {
	for _, m := range ms {
		if !m.Matches(l.Get(m.Name)) {
			return false
		}
	}
	return true
}

var targetLabels = []string{"job", "instance", "pod", "container", "endpoint", "service", "node"}

func (c *caser) invent(vs *parser.VectorSelector) (labels.Labels, bool) {
	name := selectorName(vs)
	best, n := labels.EmptyLabels(), -1
	for _, l := range c.byNS {
		o, i := l.Get(model.MetricNameLabel), 0
		for i < len(o) && i < len(name) && o[i] == name[i] {
			i++
		}
		if i > n {
			best, n = l, i
		}
	}
	b := labels.NewBuilder(labels.EmptyLabels())
	for _, t := range targetLabels {
		if v := best.Get(t); v != "" {
			b.Set(t, v)
		}
	}
	for _, r := range c.refs {
		if b.Get(r) == "" {
			b.Set(r, "x")
		}
	}
	if name != "" {
		b.Set(model.MetricNameLabel, name)
	}
	b.Set(c.label, c.value)
	for _, m := range vs.LabelMatchers {
		if m.Matches(b.Get(m.Name)) {
			continue
		}
		cands := []string{m.Value, "x"}
		if m.Type == labels.MatchRegexp { // `a_.*` matches itself, and is no name
			cands = []string{sampleOf(vs, m.Name), "x"}
		}
		for _, l := range c.byNS {
			cands = append(cands, l.Get(m.Name))
		}
		i := slices.IndexFunc(cands, m.Matches)
		if i < 0 {
			return best, false
		}
		b.Set(m.Name, cands[i])
	}
	l := b.Labels()
	return l, l.Get(model.MetricNameLabel) != "" && matchAll(vs.LabelMatchers, l)
}

func sample(re *syntax.Regexp) string {
	switch re.Op {
	case syntax.OpLiteral:
		return string(re.Rune)
	case syntax.OpCharClass:
		if len(re.Rune) > 0 {
			return string(re.Rune[0])
		}
	case syntax.OpAnyChar, syntax.OpAnyCharNotNL:
		return "x"
	case syntax.OpCapture, syntax.OpPlus:
		return sample(re.Sub[0])
	case syntax.OpConcat:
		s := ""
		for _, x := range re.Sub {
			s += sample(x)
		}
		return s
	case syntax.OpAlternate:
		return sample(re.Sub[0])
	}
	return ""
}

// cross is both of them at once; the branch is the first one's.
func cross(as, bs []assign) []assign {
	var hard, soft []assign
	for _, b := range bs { // every one of the first before the next of the second
		for _, a := range as {
			m, ok := maps.Clone(a.m), true
			for k, g := range b.m {
				if h, in := m[k]; in && h != g {
					ok = false // what the first asks may do for the second: the judge says
					continue
				}
				m[k] = g
			}
			x := assign{m, a.absent || b.absent, a.branch}
			if ok {
				hard = append(hard, x)
			} else {
				soft = append(soft, x)
			}
		}
	}
	return more(hard, soft)
}
func empty() []assign { return []assign{{m: map[string]gen{}}} }
func more(xs ...[]assign) []assign {
	var out []assign
	for i := 0; len(out) < capAlts; i++ { // one of each in turn: the cap drops no side
		any := false
		for _, x := range xs {
			if i < len(x) {
				out, any = append(out, x[i]), true
			}
		}
		if !any {
			break
		}
	}
	return out
}

// tag marks *as* as what one side of an `or` returns alone; side says which
// branches that side has itself.
func tag(as []assign, of []side, t string) []assign {
	var out []assign
	for _, a := range as {
		if slices.ContainsFunc(of, func(b side) bool { return b.id == a.branch }) {
			a.branch += t
			out = append(out, a)
		}
	}
	return out
}

func untagged(as []assign) []assign {
	out := slices.Clone(as)
	for i := range out {
		out[i].branch = "?" // both sides, or not known which
	}
	return out
}

// branches are the sides of the `or`s an alert's expression ends in, each with
// the `and`s and `unless`es around the `or`.
func branches(e parser.Expr) []caseBranch {
	out := []caseBranch{}
	for _, b := range sides(e) {
		out = append(out, caseBranch{b.id, b.e.String()})
	}
	return out
}

type side struct {
	id string
	e  parser.Expr
}

func sides(e parser.Expr) []side {
	if n, ok := unparen(e).(*parser.BinaryExpr); ok {
		switch n.Op {
		case parser.LOR:
			var out []side
			for _, of := range []side{{"L", n.LHS}, {"R", n.RHS}} {
				for _, b := range sides(of.e) {
					out = append(out, side{b.id + of.id, b.e})
				}
			}
			return out
		case parser.LAND, parser.LUNLESS:
			out := sides(n.LHS)
			if len(out) == 1 {
				break
			}
			for i := range out {
				whole := *n
				whole.LHS = &parser.ParenExpr{Expr: out[i].e}
				out[i].e = &whole
			}
			return out
		}
	}
	return []side{{"", e}}
}

func constant(e parser.Expr) (float64, bool) {
	e = unparen(e)
	if n, ok := numberOf(e); ok {
		return n, true
	}
	b, ok := e.(*parser.BinaryExpr)
	if !ok {
		return 0, false
	}
	l, ok1 := constant(b.LHS)
	r, ok2 := constant(b.RHS)
	if !ok1 || !ok2 {
		return 0, false
	}
	switch b.Op {
	case parser.ADD:
		return l + r, true
	case parser.SUB:
		return l - r, true
	case parser.MUL:
		return l * r, true
	case parser.DIV:
		return l / r, true
	case parser.POW:
		return math.Pow(l, r), true
	}
	return 0, false
}

func holds(op parser.ItemType, x, c float64) bool {
	switch op {
	case parser.GTR:
		return x > c
	case parser.GTE:
		return x >= c
	case parser.LSS:
		return x < c
	case parser.LTE:
		return x <= c
	case parser.EQLC:
		return x == c
	case parser.NEQ:
		return x != c
	}
	return false
}
func flip(op parser.ItemType) parser.ItemType {
	switch op {
	case parser.GTR:
		return parser.LSS
	case parser.GTE:
		return parser.LTE
	case parser.LSS:
		return parser.GTR
	case parser.LTE:
		return parser.GTE
	}
	return op
}

// around is the values near c where `x op c` is *want*, nearest first.
func around(op parser.ItemType, c float64, want bool) []float64 {
	d := math.Abs(c) * 0.01
	if d == 0 {
		d = 0.01
	}
	var out []float64
	for _, v := range []float64{c, c + d, 0, c - d, 2*math.Abs(c) + 2, math.Floor(c) + 1, math.Ceil(c) - 1} {
		if holds(op, v, c) == want && !slices.Contains(out, v) {
			out = append(out, v)
		}
	}
	return out
}

func project(l labels.Labels, n *parser.AggregateExpr) labels.Labels {
	b := labels.NewBuilder(l)
	b.Del(model.MetricNameLabel)
	if n.Without {
		b.Del(n.Grouping...)
	} else {
		b.Keep(n.Grouping...)
	}
	return b.Labels()
}

// outs is the series *e* has when all it reads is there.
func (c *caser) outs(e parser.Expr) []labels.Labels {
	var in []labels.Labels
	var f func(labels.Labels) labels.Labels
	switch n := e.(type) {
	case *parser.ParenExpr:
		return c.outs(n.Expr)
	case *parser.UnaryExpr:
		return c.outs(n.Expr)
	case *parser.SubqueryExpr:
		return c.outs(n.Expr)
	case *parser.MatrixSelector:
		return c.sel(n.VectorSelector.(*parser.VectorSelector))
	case *parser.VectorSelector:
		return c.sel(n)
	case *parser.AggregateExpr:
		in, f = c.outs(n.Expr), func(l labels.Labels) labels.Labels { return project(l, n) }
	case *parser.Call:
		for _, a := range n.Args {
			if t := a.Type(); t == parser.ValueTypeVector || t == parser.ValueTypeMatrix {
				return c.outs(a)
			}
		}
		return []labels.Labels{labels.EmptyLabels()}
	case *parser.BinaryExpr:
		if n.LHS.Type() != parser.ValueTypeVector {
			return c.outs(n.RHS)
		}
		m := n.VectorMatching
		if m == nil || n.RHS.Type() != parser.ValueTypeVector {
			return c.outs(n.LHS)
		}
		if m.Card == parser.CardOneToMany {
			return c.outs(n.RHS)
		}
		in = c.outs(n.LHS)
		if m.Card != parser.CardOneToOne || !m.On {
			return in
		}
		f = func(l labels.Labels) labels.Labels { return l.MatchLabels(true, m.MatchingLabels...) }
	default:
		return nil
	}
	var out []labels.Labels
	seen := map[string]bool{}
	for _, l := range in {
		l = f(l)
		if !seen[l.String()] {
			seen[l.String()] = true
			out = append(out, l)
		}
	}
	return out
}

func (c *caser) fill(ls []labels.Labels, f func(labels.Labels) gen) []assign {
	if len(ls) == 0 {
		return nil
	}
	a := assign{m: map[string]gen{}}
	for _, l := range ls {
		a.m[c.key(l)] = f(l)
	}
	return []assign{a}
}

// orElse is *first*, and *second* worked out with one way at every step: the
// terms of a long sum would double the work each.
func (c *caser) orElse(first []assign, second func() []assign) []assign {
	if c.plain > 0 {
		return first
	}
	c.plain++
	defer func() { c.plain-- }()
	return more(first, second())
}

// val is data for which every series of *e* has the value *g* says.
func (c *caser) val(e parser.Expr, g goal) []assign {
	switch n := e.(type) {
	case *parser.ParenExpr:
		return c.val(n.Expr, g)
	case *parser.SubqueryExpr:
		return c.val(n.Expr, g)
	case *parser.UnaryExpr:
		if n.Op == parser.SUB {
			return c.val(n.Expr, func(l labels.Labels) float64 { return -g(l) })
		}
		return c.val(n.Expr, g)
	case *parser.MatrixSelector:
		return c.val(n.VectorSelector, g)
	case *parser.VectorSelector:
		return c.fill(c.sel(n), func(l labels.Labels) gen { return gen{Kind: "const", V: g(l)} })
	case *parser.AggregateExpr:
		in := func(l labels.Labels) float64 { return g(project(l, n)) }
		switch n.Op {
		case parser.MAX, parser.MIN:
			return c.orElse(c.val(n.Expr, c.apart(n, in)), func() []assign { return c.val(n.Expr, in) })
		case parser.AVG, parser.QUANTILE, parser.TOPK, parser.BOTTOMK:
			return c.val(n.Expr, in)
		case parser.SUM:
			size := map[string]float64{}
			for _, l := range c.outs(n.Expr) {
				size[project(l, n).String()]++
			}
			return c.val(n.Expr, func(l labels.Labels) float64 { return in(l) / max(1, size[project(l, n).String()]) })
		case parser.COUNT:
			return c.count(n, g)
		}
		return c.no("aggregation %s", n.Op)
	case *parser.Call:
		return c.callVal(n, g)
	case *parser.BinaryExpr:
		return c.binVal(n, g)
	}
	return c.no("%T", e)
}

// apart is *g* with the series of a group that max() or min() does not take
// further off, so that the group's other aggregations come out different.
func (c *caser) apart(n *parser.AggregateExpr, g goal) goal {
	first := map[string]string{}
	for _, l := range c.outs(n.Expr) {
		if k := project(l, n).String(); first[k] == "" {
			first[k] = l.String()
		}
	}
	return func(l labels.Labels) float64 {
		v := g(l)
		if v <= 0 || first[project(l, n).String()] == l.String() {
			return v
		}
		if n.Op == parser.MAX {
			return v / 2
		}
		return v * 2
	}
}

// count is data for which each group of *n* has as many series as *g* says:
// some of those there are left out, or more are made from them.
func (c *caser) count(n *parser.AggregateExpr, g goal) []assign {
	var leaf *parser.VectorSelector
	leaves := 0
	parser.Inspect(n.Expr, func(x parser.Node, _ []parser.Node) error {
		if vs, ok := x.(*parser.VectorSelector); ok {
			leaf, leaves = vs, leaves+1
		}
		return nil
	})
	base := c.some(n.Expr)
	if len(base) == 0 {
		return nil
	}
	if leaves != 1 {
		groups := map[string]float64{}
		for _, l := range c.outs(n.Expr) {
			groups[project(l, n).String()]++
		}
		for _, l := range c.outs(n.Expr) {
			if p := project(l, n); groups[p.String()] != g(p) {
				return c.no("count of more than one metric")
			}
		}
		return base
	}
	a := base[0]
	a.m = maps.Clone(a.m)
	groups := map[string][]labels.Labels{}
	for _, l := range c.sel(leaf) {
		k := project(l, n).String()
		groups[k] = append(groups[k], l)
	}
	for _, ls := range groups {
		want := g(project(ls[0], n))
		if want != math.Trunc(want) || want < 1 || want > 50 {
			return nil
		}
		for i, l := range ls {
			if float64(i) >= want {
				a.m[c.key(l)] = gen{Kind: absentKind}
			}
		}
		if float64(len(ls)) < want && !c.synth {
			return c.no("fewer series than the count compares with")
		}
		for i := len(ls); float64(i) < want; i++ {
			l, ok := c.another(leaf, ls[0], n, i)
			if !ok {
				return c.no("no other series for count")
			}
			a.m[c.key(l)] = a.m[c.key(ls[0])]
			if _, listed := c.extra[c.key(l)]; !listed {
				c.extra[c.key(l)] = true
			}
		}
	}
	return []assign{a}
}

func (c *caser) another(vs *parser.VectorSelector, l labels.Labels, n *parser.AggregateExpr, i int) (labels.Labels, bool) {
	group := project(l, n).String()
	try := []string{"pod", "instance", "container", "uid", "name"}
	l.Range(func(x labels.Label) { try = append(try, x.Name) })
	try = append(try, madeUpLabel)
	for _, name := range try {
		v := l.Get(name)
		if v == "" && name != madeUpLabel || name == model.MetricNameLabel || name == c.label {
			continue
		}
		for _, w := range []string{fmt.Sprintf("%s%d", strings.TrimRight(v, "0123456789"), 90+i), fmt.Sprintf("%s-%d", v, 90+i)} {
			b := labels.NewBuilder(l)
			b.Set(name, w)
			if o := b.Labels(); matchAll(vs.LabelMatchers, o) && project(o, n).String() == group {
				return o, true
			}
		}
	}
	return l, false
}

func (c *caser) callVal(n *parser.Call, g goal) []assign {
	var arg parser.Expr
	for _, a := range n.Args {
		if t := a.Type(); t == parser.ValueTypeVector || t == parser.ValueTypeMatrix {
			arg = a
		}
	}
	w := 5.0
	var ms *parser.MatrixSelector
	if arg != nil {
		if m, ok := unparen(arg).(*parser.MatrixSelector); ok {
			ms, w = m, m.Range.Minutes()
		}
	}
	leaf := func(f func(v float64) gen) []assign {
		if ms == nil {
			return c.no("%s of a subquery", n.Func.Name)
		}
		return c.fill(c.sel(ms.VectorSelector.(*parser.VectorSelector)), func(l labels.Labels) gen { return f(g(l)) })
	}
	switch n.Func.Name {
	case "rate", "irate", "deriv":
		return leaf(func(v float64) gen { return gen{Kind: "slope", V: v * 60} })
	case "increase", "delta":
		return leaf(func(v float64) gen { return gen{Kind: "slope", V: v / w} })
	case "changes", "resets":
		return leaf(func(v float64) gen { return gen{Kind: "toggle", V: v, W: w} })
	case "max_over_time", "min_over_time", "avg_over_time", "last_over_time", "quantile_over_time", "predict_linear",
		"label_replace", "label_join", "sort", "sort_desc", "abs", "ceil", "floor", "round", "clamp", "clamp_min", "clamp_max":
		return c.val(arg, g)
	case "present_over_time":
		return c.some(arg)
	case "histogram_quantile":
		return c.val(n.Args[1], func(l labels.Labels) float64 {
			if le, err := strconv.ParseFloat(l.Get("le"), 64); err == nil && le < g(l) {
				return 0
			}
			return 1
		})
	case "sum_over_time":
		return c.val(arg, func(l labels.Labels) float64 { return g(l) / w })
	case "absent", "absent_over_time":
		if g(labels.EmptyLabels()) != 1 {
			return nil
		}
		return c.none(arg)
	case "vector":
		if v, ok := constant(n.Args[0]); ok && v == g(labels.EmptyLabels()) {
			return empty()
		}
		return nil
	}
	return c.no("function %s", n.Func.Name)
}

func compares(n *parser.BinaryExpr) bool { return n.Op.IsComparisonOperator() && !n.ReturnBool }

func isTime(e parser.Expr) bool {
	t, ok := unparen(e).(*parser.Call)
	return ok && t.Func.Name == "time"
}

// ago is data for which *e* is a time g seconds ago.
func (c *caser) ago(e parser.Expr, g goal) []assign {
	var sel *parser.VectorSelector
	parser.Inspect(e, func(x parser.Node, _ []parser.Node) error {
		if vs, ok := x.(*parser.VectorSelector); ok {
			sel = vs
		}
		return nil
	})
	if sel == nil {
		return c.no("time() less no metric")
	}
	var out []assign
	for _, kind := range []string{"clock", "stuck"} {
		out = append(out, c.fill(c.sel(sel), func(l labels.Labels) gen { return gen{Kind: kind, V: g(l)} })...)
	}
	return out
}

func (c *caser) binVal(n *parser.BinaryExpr, g goal) []assign {
	lv, rv := n.LHS.Type() == parser.ValueTypeVector, n.RHS.Type() == parser.ValueTypeVector
	each := func(f func(float64) float64) goal { return func(l labels.Labels) float64 { return f(g(l)) } }
	if compares(n) && lv != rv {
		x, k, op := n.LHS, n.RHS, n.Op
		if rv {
			x, k, op = n.RHS, n.LHS, flip(n.Op)
		}
		v, ok := constant(k)
		if !ok {
			return c.no("a threshold that is no number")
		}
		for _, l := range c.outs(x) {
			if !holds(op, g(l), v) {
				return nil
			}
		}
		return c.val(x, g)
	}
	if lv && !rv {
		if isTime(n.RHS) && n.Op == parser.SUB { // until it expires
			return c.ago(n.LHS, each(func(v float64) float64 { return -v }))
		}
		k, ok := constant(n.RHS)
		if !ok {
			return c.no("a scalar that is no number")
		}
		switch n.Op {
		case parser.ADD:
			return c.val(n.LHS, each(func(v float64) float64 { return v - k }))
		case parser.SUB:
			return c.val(n.LHS, each(func(v float64) float64 { return v + k }))
		case parser.MUL:
			return c.val(n.LHS, each(func(v float64) float64 { return v / k }))
		case parser.DIV:
			return c.val(n.LHS, each(func(v float64) float64 { return v * k }))
		}
		return c.no("operator %s", n.Op)
	}
	if rv && !lv {
		if isTime(n.LHS) && n.Op == parser.SUB {
			return c.ago(n.RHS, g)
		}
		k, ok := constant(n.LHS)
		if !ok {
			return c.no("a scalar that is no number")
		}
		switch n.Op {
		case parser.ADD:
			return c.val(n.RHS, each(func(v float64) float64 { return v - k }))
		case parser.SUB:
			return c.val(n.RHS, each(func(v float64) float64 { return k - v }))
		case parser.MUL:
			return c.val(n.RHS, each(func(v float64) float64 { return v / k }))
		case parser.DIV:
			return c.val(n.RHS, each(func(v float64) float64 { return k / v }))
		}
		return c.no("operator %s", n.Op)
	}
	with := func(r float64, f func(float64) float64) []assign {
		return cross(c.val(n.LHS, each(f)), c.val(n.RHS, same(r)))
	}
	switch n.Op {
	case parser.LOR:
		l := c.val(n.LHS, g)
		return more(cross(l, c.none(n.RHS)), cross(c.none(n.LHS), c.val(n.RHS, g)), l)
	case parser.LAND:
		return cross(c.val(n.LHS, g), c.some(n.RHS))
	case parser.LUNLESS:
		return cross(c.val(n.LHS, g), c.none(n.RHS))
	case parser.SUB:
		return c.orElse(with(0, func(v float64) float64 { return v }),
			func() []assign { return with(1, func(v float64) float64 { return v + 1 }) })
	case parser.ADD:
		return c.orElse(with(0, func(v float64) float64 { return v }),
			func() []assign { return cross(c.val(n.LHS, same(0)), c.val(n.RHS, g)) })
	case parser.MUL:
		return with(1, func(v float64) float64 { return v })
	case parser.DIV:
		return c.orElse(with(100, func(v float64) float64 { return v * 100 }),
			func() []assign { return with(1, func(v float64) float64 { return v }) })
	}
	if compares(n) {
		var out []assign
		for _, l := range c.outs(n.LHS)[:min(1, len(c.outs(n.LHS)))] {
			for _, r := range around(flip(n.Op), g(l), true) {
				out = append(out, with(r, func(v float64) float64 { return v })...)
			}
		}
		return out
	}
	return c.no("operator %s", n.Op)
}

// compared is data on one side (want) or the other of each comparison.
func (c *caser) compared(n *parser.BinaryExpr, want bool) []assign {
	lv, rv := n.LHS.Type() == parser.ValueTypeVector, n.RHS.Type() == parser.ValueTypeVector
	var out [][]assign
	if lv && rv {
		for _, b := range []float64{100, 1} {
			for _, v := range around(n.Op, b, want) {
				out = append(out, cross(c.val(n.LHS, same(v)), c.val(n.RHS, same(b))))
			}
		}
		return more(out...)
	}
	x, k, op := n.LHS, n.RHS, n.Op
	if rv {
		x, k, op = n.RHS, n.LHS, flip(n.Op)
	}
	v, ok := constant(k)
	if !ok {
		return c.no("a threshold that is no number")
	}
	yes, no := around(op, v, want), around(op, v, !want)
	if len(yes) == 0 {
		return c.no("a threshold every number is on one side of")
	}
	for _, u := range yes {
		out = append(out, c.val(x, same(u)))
	}
	if all := c.outs(x); want && len(all) > 1 && len(no) > 0 { // one series over, the others not
		first := all[0].String()
		out = append(out, c.val(x, func(l labels.Labels) float64 {
			if l.String() == first {
				return yes[0]
			}
			return no[0]
		}))
	}
	return more(out...)
}

// some is data for which *e* returns a series; none, for which it does not.
func (c *caser) some(e parser.Expr) []assign { return c.once(e, true, c.someOf) }
func (c *caser) none(e parser.Expr) []assign { return c.once(e, false, c.noneOf) }

func (c *caser) someOf(e parser.Expr) []assign {
	switch n := e.(type) {
	case *parser.ParenExpr:
		return c.some(n.Expr)
	case *parser.BinaryExpr:
		switch {
		case n.Op == parser.LOR:
			l, r := c.some(n.LHS), c.some(n.RHS)
			return more(tag(cross(l, c.none(n.RHS)), sides(n.LHS), "L"),
				tag(cross(r, c.none(n.LHS)), sides(n.RHS), "R"), untagged(l), untagged(r))
		case n.Op == parser.LAND:
			return cross(c.some(n.LHS), c.some(n.RHS))
		case n.Op == parser.LUNLESS:
			return cross(c.some(n.LHS), c.none(n.RHS))
		case compares(n):
			if in, ok := unparen(n.LHS).(*parser.BinaryExpr); ok && compares(in) { // 3 > x < 3
				if k, ok := constant(n.RHS); ok {
					var out [][]assign
					for _, u := range around(n.Op, k, true) {
						out = append(out, c.val(n.LHS, same(u)))
					}
					return more(out...)
				}
			}
			return c.compared(n, true)
		}
	case *parser.Call:
		if n.Func.Name == "label_replace" || n.Func.Name == "label_join" {
			return c.some(n.Args[0])
		}
	case *parser.AggregateExpr:
		return c.some(n.Expr)
	}
	return c.val(e, same(1))
}

func (c *caser) noneOf(e parser.Expr) []assign {
	switch n := e.(type) {
	case *parser.ParenExpr:
		return c.none(n.Expr)
	case *parser.SubqueryExpr:
		return c.none(n.Expr)
	case *parser.MatrixSelector:
		return c.none(n.VectorSelector)
	case *parser.VectorSelector:
		ls := c.sel(n)
		if len(ls) == 0 {
			return empty()
		}
		out := c.fill(ls, func(labels.Labels) gen { return gen{Kind: absentKind} })
		out[0].absent = true
		return out
	case *parser.AggregateExpr:
		return c.none(n.Expr)
	case *parser.Call:
		switch n.Func.Name {
		case "absent", "absent_over_time":
			return c.some(n.Args[0])
		case "vector", "time":
			return nil
		}
		for _, a := range n.Args {
			if t := a.Type(); t == parser.ValueTypeVector || t == parser.ValueTypeMatrix {
				return c.none(a)
			}
		}
	case *parser.BinaryExpr:
		lv, rv := n.LHS.Type() == parser.ValueTypeVector, n.RHS.Type() == parser.ValueTypeVector
		var l, r []assign
		if lv {
			l = c.none(n.LHS)
		}
		if rv {
			r = c.none(n.RHS)
		}
		switch {
		case n.Op == parser.LOR:
			return cross(l, r)
		case n.Op == parser.LAND:
			return more(cross(c.some(n.LHS), r), cross(l, c.some(n.RHS)), cross(l, r))
		case n.Op == parser.LUNLESS:
			return more(cross(c.some(n.LHS), c.some(n.RHS)), l)
		case compares(n):
			return more(c.compared(n, false), l, r)
		}
		return more(l, r)
	}
	return nil
}

// casesRequestOf reads the request; an error is the caller's framing, never
// an answer about the expressions.
func casesRequestOf(data []byte) (casesRequest, error) {
	var req casesRequest
	if err := json.Unmarshal(data, &req); err != nil {
		return req, err
	}
	if req.Label == "" || req.Expressions == nil {
		return req, fmt.Errorf("it needs \"label\" and \"expressions\"")
	}
	return req, nil
}

func readPromQLCases(req casesRequest) ([]byte, error) {
	all := map[string][]labels.Labels{}
	for _, s := range req.Series {
		all[s[req.Label]] = append(all[s[req.Label]], labels.FromMap(s))
	}
	for _, ls := range all {
		slices.SortFunc(ls, labels.Compare)
	}
	out := []casesAnswer{}
	for i, e := range req.Expressions {
		node, err := parseExpr(e.Expr)
		if err != nil {
			return nil, fmt.Errorf("expression %d: %w", i, err)
		}
		var other parser.Expr
		if e.Beside != "" {
			if other, err = parseExpr(e.Beside); err != nil {
				return nil, fmt.Errorf("expression %d, beside: %w", i, err)
			}
		}
		out = append(out, casesOf(node, other, req.Label, e.Value, all[e.Value], req.Synth))
	}
	return json.Marshal(map[string]any{"documents": [][]casesAnswer{out}})
}

func casesOf(node, other parser.Expr, label, value string, series []labels.Labels, synth bool) casesAnswer {
	c := &caser{label: label, value: value, synth: synth, byNS: series, lone: loneSelectors(node),
		matched: map[string][]labels.Labels{}, keys: map[string]labels.Labels{}, why: map[string]bool{},
		extra: map[string]bool{}, done: map[asked][]assign{}}
	for _, l := range series {
		c.extra[l.String()] = false
	}
	a := casesAnswer{Window: 5, Branches: branches(node), Cases: []caseOut{}}
	parser.Inspect(node, func(x parser.Node, path []parser.Node) error {
		switch n := x.(type) {
		case *parser.AggregateExpr:
			if !n.Without {
				c.refs = append(c.refs, n.Grouping...)
			}
		case *parser.BinaryExpr:
			if n.VectorMatching != nil && n.VectorMatching.On {
				c.refs = append(c.refs, n.VectorMatching.MatchingLabels...)
			}
		case *parser.NumberLiteral:
			for _, k := range []float64{0.25, 0.5, 1, 2, 4} {
				c.les = append(c.les, n.Val*k)
			}
		case *parser.VectorSelector:
			a.Window = max(a.Window, lookedBack(n, path))
		}
		return nil
	})
	c.refs = slices.DeleteFunc(c.refs, func(s string) bool { return s == c.label })
	slices.Sort(c.les)
	c.les = append(slices.Compact(c.les), math.Inf(1))
	seen := map[string]bool{}
	add := func(want string, as []assign) {
		for _, x := range as {
			o := caseOut{Want: want, Absent: x.absent, Branch: x.branch, Extra: []string{}, Series: []caseSeries{}}
			finite := true
			for _, k := range slices.Sorted(maps.Keys(x.m)) {
				if g := x.m[k]; g.Kind != absentKind {
					finite = finite && !math.IsNaN(g.V) && !math.IsInf(g.V, 0)
					o.Series = append(o.Series, caseSeries{c.keys[k].Map(), g})
					if c.extra[k] {
						o.Extra = append(o.Extra, k)
					}
				}
			}
			k := fmt.Sprintf("%+v", o)
			if finite && !seen[k] { // JSON has no other numbers
				seen[k] = true
				a.Cases = append(a.Cases, o)
			}
		}
	}
	add("fire", c.some(node))
	add("quiet", c.none(node))
	a.Synth, a.NoData = append([]string{}, c.synthed...), append([]string{}, c.nodata...)
	a.Partly, a.Beside = append([]string{}, c.partly...), []map[string]string{}
	if other != nil {
		a.Beside = c.beside(node, other)
	}
	a.Why = append([]string{}, slices.Sorted(maps.Keys(c.why))...)
	return a
}

// lookedBack is how many minutes from now *vs* reads at most, *path* the nodes
// above it: what each subquery, range and offset adds, one on another.
func lookedBack(vs *parser.VectorSelector, path []parser.Node) float64 {
	d, own := vs.OriginalOffset.Abs(), 5*time.Minute // Prometheus' lookback
	for _, p := range path {
		switch n := p.(type) {
		case *parser.MatrixSelector:
			own = n.Range
		case *parser.SubqueryExpr:
			d += n.Range + n.OriginalOffset.Abs()
		}
	}
	return (d + own).Minutes()
}
