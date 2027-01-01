package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math"
	"slices"
	"strconv"

	"github.com/prometheus/common/model"
	"github.com/prometheus/prometheus/model/labels"
	"github.com/prometheus/prometheus/promql/parser"
)

// `da-read promql-share -`: each PromQL expression that is about one tenant,
// rewritten into the one that answers for every tenant at once (ADR-112,
// share-rules) — on Prometheus' own parse tree, printed by its own printer.
//
// Standard input is one JSON object:
//
//	{"label": "namespace", "enrolled": "<metric>",
//	 "install": "<label>",
//	 "expressions": [{"expr": "…", "value": "shop-001", "name": "pg"}, …]}
//
// "install" and "name" are optional and go together: *name* is what the
// expression's chart was installed as, *install* the label *enrolled* has it
// in, and conditions on the name become one on that (promql_install.go).
// *label* is what tells the tenants apart, and *value* the one the
// expression is about. *enrolled* is a metric with one series of value 1 per
// tenant, carrying *label*. The rewrite:
//
//   - `label="<value>"` becomes `label!=""`; a selector without a condition
//     on *label* gets it, and the answer says so ("unlimited");
//   - *label* joins every `by (…)` and every `on (…)`;
//   - `… or vector(N)` becomes `… or N * max by (label) (enrolled)`: one
//     default per tenant.
//
// Every series the result yields carries *label*, and those of one tenant are
// what the expression yields for it. An expression the rewrite cannot say
// that of is a "conflict", never a guess. The engine-backed test
// (promql_share_test.go) holds the two against each other.
//
// Stdout is {"documents": [[<answer>, …]]}, one per expression in input
// order: {"expr", "unlimited", "left", "op", "number"} or {"conflict"}.
// "left", "op" and "number" are there when the whole expression is
// `<left> <op> <number>` for an ordering comparison: the number is then a
// threshold a tenant can have its own of. An expression Prometheus' parser
// refuses refuses the input, as in promql-pin.
type shareRequest struct {
	Label       string      `json:"label"`
	Enrolled    string      `json:"enrolled"`
	Install     string      `json:"install,omitempty"`
	Expressions []shareExpr `json:"expressions"`
}

type shareExpr struct {
	Expr  string `json:"expr"`
	Value string `json:"value"`
	Name  string `json:"name,omitempty"`
}

type shareAnswer struct {
	Expr      *string  `json:"expr,omitempty"`
	Unlimited []string `json:"unlimited,omitempty"`
	Left      string   `json:"left,omitempty"`
	Op        string   `json:"op,omitempty"`
	Number    string   `json:"number,omitempty"`
	Conflict  *string  `json:"conflict,omitempty"`
}

func shareRequestOf(data []byte) (shareRequest, error) {
	var req shareRequest
	dec := json.NewDecoder(bytes.NewReader(data))
	dec.DisallowUnknownFields()
	if err := dec.Decode(&req); err != nil {
		return req, err
	}
	if _, err := dec.Token(); !errors.Is(err, io.EOF) {
		return req, errors.New("more than one JSON value")
	}
	if req.Label == "" || req.Enrolled == "" {
		return req, errors.New(`"label" or "enrolled" is missing or empty`)
	}
	if req.Expressions == nil {
		return req, errors.New(`"expressions" is missing`)
	}
	for i, e := range req.Expressions {
		if e.Value == "" {
			return req, fmt.Errorf(`expression %d has no "value"`, i)
		}
		if e.Name != "" && req.Install == "" {
			return req, fmt.Errorf(`expression %d has a "name" and the request no "install"`, i)
		}
	}
	return req, nil
}

func readPromQLShare(req shareRequest) ([]byte, error) {
	out := make([]shareAnswer, 0, len(req.Expressions))
	for i, e := range req.Expressions {
		node, err := parseExpr(e.Expr)
		if err != nil {
			return nil, fmt.Errorf("expression %d: %w", i, err)
		}
		s := sharer{label: req.Label, value: e.Value, enrolled: req.Enrolled, install: req.Install, name: e.Name}
		_, unequal := s.carries(node) // of the original: vector changes it
		if node.Type() != parser.ValueTypeVector {
			err = fmt.Errorf("`%s` is one number, without labels", node)
		} else if node, err = s.vector(node); err == nil {
			err = unequal
		}
		if err != nil {
			why := err.Error()
			out = append(out, shareAnswer{Conflict: &why})
			continue
		}
		text := node.String()
		a := shareAnswer{Expr: &text, Unlimited: s.unlimited}
		a.Left, a.Op, a.Number = thresholdOf(node)
		out = append(out, a)
	}
	return json.Marshal(struct {
		Documents [][]shareAnswer `json:"documents"`
	}{Documents: [][]shareAnswer{out}})
}

// thresholdOf is *e* as `<left> <op> <number>`, or three empty strings.
func thresholdOf(e parser.Expr) (left, op, number string) {
	b, ok := unparen(e).(*parser.BinaryExpr)
	if !ok || b.ReturnBool || b.LHS.Type() != parser.ValueTypeVector {
		return "", "", ""
	}
	switch b.Op {
	case parser.GTR, parser.GTE, parser.LSS, parser.LTE:
	default:
		return "", "", ""
	}
	n, ok := numberOf(b.RHS)
	if !ok {
		return "", "", ""
	}
	return b.LHS.String(), b.Op.String(), strconv.FormatFloat(n, 'f', -1, 64)
}

func unparen(e parser.Expr) parser.Expr {
	for {
		p, ok := e.(*parser.ParenExpr)
		if !ok {
			return e
		}
		e = p.Expr
	}
}

// numberOf is the finite number *e* is written as.
func numberOf(e parser.Expr) (float64, bool) {
	sign := 1.0
	e = unparen(e)
	if u, ok := e.(*parser.UnaryExpr); ok {
		if u.Op == parser.SUB {
			sign = -1
		}
		e = unparen(u.Expr)
	}
	n, ok := e.(*parser.NumberLiteral)
	if !ok || math.IsNaN(n.Val) || math.IsInf(n.Val, 0) {
		return 0, false
	}
	return sign * n.Val, true
}

// sharer rewrites one expression.
type sharer struct {
	label, value, enrolled string
	install, name          string      // the chart's name, and the label it is in
	past                   bool        // inside a subquery
	unlimited              []string    // the metrics read without a condition on label
	taken                  []nameTaken // of the selector just rewritten
}

// carry is whether the series of an expression have the label before the
// rewrite; after it all of them do.
type carry int

const (
	none carry = iota
	all
	some
)

// carries is the carry of *e*, as written. An error is a place where it
// matters: series that were told apart only by having the label or not
// (`max by (namespace) (x) unless max(y)` never drops anything) would match,
// or be one group, once both have it.
func (s *sharer) carries(e parser.Expr) (carry, error) {
	switch n := e.(type) {
	case *parser.ParenExpr:
		return s.carries(n.Expr)
	case *parser.UnaryExpr:
		return s.carries(n.Expr)
	case *parser.StepInvariantExpr:
		return s.carries(n.Expr)
	case *parser.SubqueryExpr:
		return s.carries(n.Expr)
	case *parser.MatrixSelector, *parser.VectorSelector:
		return all, nil // limited to one tenant, or reported as unlimited
	case *parser.AggregateExpr:
		in, err := s.carries(n.Expr)
		if err != nil {
			return in, err
		}
		if n.Param != nil {
			if _, err := s.carries(n.Param); err != nil {
				return in, err
			}
		}
		grouped := n.Without != slices.Contains(n.Grouping, s.label)
		if grouped && in == some {
			return in, fmt.Errorf("only some of the series `%s` groups have `%s`", n.Op, s.label)
		}
		if grouped || n.Op == parser.TOPK || n.Op == parser.BOTTOMK {
			return in, nil
		}
		return none, nil
	case *parser.Call:
		out := none
		for _, a := range n.Args {
			c, err := s.carries(a)
			if err != nil {
				return c, err
			}
			if t := a.Type(); t == parser.ValueTypeVector || t == parser.ValueTypeMatrix {
				out = c
			}
		}
		if n.Func.ReturnType == parser.ValueTypeScalar {
			return none, nil
		}
		// The labels it reads: one that was missing would be there now.
		var reads parser.Expressions
		switch n.Func.Name {
		case "label_replace":
			reads = n.Args[3:4]
		case "label_join":
			reads = n.Args[3:]
		}
		if out != all {
			for _, a := range reads {
				if src, ok := unparen(a).(*parser.StringLiteral); !ok || src.Val == s.label {
					return out, fmt.Errorf("`%s()` reads `%s` where the series does not have it", n.Func.Name, s.label)
				}
			}
		}
		return out, nil
	case *parser.BinaryExpr:
		return s.carriesBinary(n)
	}
	return none, nil
}

func (s *sharer) carriesBinary(n *parser.BinaryExpr) (carry, error) {
	l, err := s.carries(n.LHS)
	if err != nil {
		return l, err
	}
	r, err := s.carries(n.RHS)
	if err != nil {
		return r, err
	}
	m := n.VectorMatching
	switch {
	case n.LHS.Type() != parser.ValueTypeVector:
		return r, nil
	case n.RHS.Type() != parser.ValueTypeVector || m == nil:
		return l, nil
	}
	matched := m.On == slices.Contains(m.MatchingLabels, s.label)
	if matched && (l != r || l == some) {
		return some, fmt.Errorf("one side of `%s` has `%s` and the other does not", n.Op, s.label)
	}
	switch {
	case n.Op == parser.LOR:
		if l != r {
			return some, nil
		}
		return l, nil
	case n.Op == parser.LAND || n.Op == parser.LUNLESS || m.Card == parser.CardManyToOne:
		return l, nil
	case m.Card == parser.CardOneToMany:
		return r, nil
	case !matched: // one to one, and the label is not among those kept
		return none, nil
	}
	return l, nil
}

// vector rewrites *e*, an instant or range vector, so that each of its series
// carries the label; an error says why it cannot.
func (s *sharer) vector(e parser.Expr) (parser.Expr, error) {
	var err error
	switch n := e.(type) {
	case *parser.ParenExpr:
		n.Expr, err = s.vector(n.Expr)
	case *parser.UnaryExpr:
		n.Expr, err = s.vector(n.Expr)
	case *parser.StepInvariantExpr:
		n.Expr, err = s.vector(n.Expr)
	case *parser.SubqueryExpr:
		outer := s.past
		s.past = true
		n.Expr, err = s.vector(n.Expr)
		s.past = outer
	case *parser.MatrixSelector:
		// The function that reads the range puts the condition on the name.
		err = s.selector(n.VectorSelector.(*parser.VectorSelector), true)
	case *parser.VectorSelector:
		if err = s.selector(n, false); err == nil {
			e = s.ofInstall(n)
		}
	case *parser.AggregateExpr:
		err = s.aggregate(n)
	case *parser.Call:
		if err = s.call(n); err == nil {
			e = s.ofInstall(n)
		}
	case *parser.BinaryExpr:
		err = s.binary(n)
	default: // a number, a string: no series
		err = fmt.Errorf("`%s` returns no series", e)
	}
	return e, err
}

// operand rewrites *e* if it is a vector; a scalar must read no series.
func (s *sharer) operand(e parser.Expr) (parser.Expr, error) {
	if t := e.Type(); t == parser.ValueTypeVector || t == parser.ValueTypeMatrix {
		return s.vector(e)
	}
	reads := false
	parser.Inspect(e, func(n parser.Node, _ []parser.Node) error {
		if _, ok := n.(*parser.VectorSelector); ok {
			reads = true
		}
		return nil
	})
	if reads {
		return e, fmt.Errorf("`%s` is one number read from the data: it drops the tenant", e)
	}
	return e, nil
}

// selector rewrites *vs*. *inside*: a function that drops the metric's name
// reads it before the condition on the install's name is put on. Two metrics of
// any one pod then have the same labels, which fails the rule for every
// tenant: a selector of more than one metric keeps the name in it.
func (s *sharer) selector(vs *parser.VectorSelector, inside bool) error {
	name := s.name
	if inside && !slices.ContainsFunc(vs.LabelMatchers, func(m *labels.Matcher) bool {
		return m.Name == model.MetricNameLabel && m.Type == labels.MatchEqual
	}) {
		name = ""
	}
	kept := make([]*labels.Matcher, 0, len(vs.LabelMatchers)+1)
	limited := false
	for _, m := range vs.LabelMatchers {
		if m.Name != s.label {
			// The enrollment has no past when it is first loaded.
			if t, ok := takeName(m, name); ok && !s.past {
				var err error
				if m, err = t.matcher(); err != nil {
					return err
				}
				s.taken = append(s.taken, t)
			}
			kept = append(kept, m)
			continue
		}
		// A regex that is the name alone says the same as the equality.
		if m.Value != s.value || (m.Type != labels.MatchEqual && m.Type != labels.MatchRegexp) {
			return fmt.Errorf("`%s` is not a condition on `%s` being %q", m, s.label, s.value)
		}
		limited = true
	}
	if !limited {
		if name := selectorName(vs); !slices.Contains(s.unlimited, name) {
			s.unlimited = append(s.unlimited, name)
		}
	}
	vs.LabelMatchers = append(kept, labels.MustNewMatcher(labels.MatchNotEqual, s.label, ""))
	return nil
}

func (s *sharer) aggregate(n *parser.AggregateExpr) error {
	named := slices.Contains(n.Grouping, s.label)
	if n.Without && named {
		return fmt.Errorf("`without (%s)` drops the tenant", s.label)
	}
	if n.Op.IsExperimentalAggregator() {
		return fmt.Errorf("`%s` is experimental", n.Op)
	}
	if p, ok := unparen(n.Param).(*parser.StringLiteral); ok && n.Op == parser.COUNT_VALUES && p.Val == s.label {
		return fmt.Errorf("`count_values` writes `%s`", s.label)
	}
	if n.Param != nil {
		if _, err := s.operand(n.Param); err != nil {
			return err
		}
	}
	if !n.Without && !named {
		n.Grouping = append(n.Grouping, s.label)
	}
	var err error
	n.Expr, err = s.vector(n.Expr)
	return err
}

func (s *sharer) call(n *parser.Call) error {
	switch name := n.Func.Name; {
	case name == "absent" || name == "absent_over_time":
		return fmt.Errorf("`%s()` does not say which tenant is missing", name)
	case name == "vector" || len(n.Args) == 0: // hour(), minute(), …
		return fmt.Errorf("`%s()` returns a sample without labels", name)
	case n.Func.Experimental:
		return fmt.Errorf("`%s()` is experimental", name)
	case name == "label_replace" || name == "label_join":
		if to, ok := unparen(n.Args[1]).(*parser.StringLiteral); !ok || to.Val == s.label {
			return fmt.Errorf("`%s()` writes `%s`", name, s.label)
		}
	}
	for i := range n.Args {
		// timestamp() of a selector is the samples' time, of anything else the
		// evaluation's: the condition on the name goes around it.
		if vs, ok := unparen(n.Args[i]).(*parser.VectorSelector); ok && n.Func.Name == "timestamp" {
			if err := s.selector(vs, true); err != nil {
				return err
			}
			continue
		}
		var err error
		if n.Args[i], err = s.operand(n.Args[i]); err != nil {
			return err
		}
	}
	return nil
}

func (s *sharer) binary(n *parser.BinaryExpr) error {
	if m := n.VectorMatching; m != nil && n.LHS.Type() == parser.ValueTypeVector && n.RHS.Type() == parser.ValueTypeVector {
		if m.FillValues.LHS != nil || m.FillValues.RHS != nil {
			return errors.New("`fill` is experimental")
		}
		if slices.Contains(m.Include, s.label) {
			return fmt.Errorf("a matching copies `%s` from the other side", s.label)
		}
		if named := slices.Contains(m.MatchingLabels, s.label); m.On && !named {
			m.MatchingLabels = append(m.MatchingLabels, s.label)
		} else if !m.On && named {
			return fmt.Errorf("a matching ignores `%s`", s.label)
		}
		if n.Op == parser.LOR {
			if d := s.defaultPerTenant(n.RHS); d != nil {
				if s.past { // the enrollment has no past when it is first loaded
					return fmt.Errorf("`%s` inside a subquery is read back in time", n.RHS)
				}
				n.RHS = d
				var err error
				n.LHS, err = s.vector(n.LHS)
				return err
			}
		}
	}
	var err error
	if n.LHS, err = s.operand(n.LHS); err != nil {
		return err
	}
	n.RHS, err = s.operand(n.RHS)
	return err
}

// defaultPerTenant is `vector(N)`, *e*, as one sample of value N per enrolled
// tenant; nil when *e* is anything else.
func (s *sharer) defaultPerTenant(e parser.Expr) parser.Expr {
	c, ok := unparen(e).(*parser.Call)
	if !ok || c.Func.Name != "vector" {
		return nil
	}
	n, ok := numberOf(c.Args[0])
	if !ok {
		return nil
	}
	return &parser.ParenExpr{Expr: &parser.BinaryExpr{
		Op:  parser.MUL,
		LHS: &parser.NumberLiteral{Val: n},
		RHS: &parser.AggregateExpr{Op: parser.MAX, Grouping: []string{s.label},
			Expr: metricSelector(s.enrolled)},
	}}
}
