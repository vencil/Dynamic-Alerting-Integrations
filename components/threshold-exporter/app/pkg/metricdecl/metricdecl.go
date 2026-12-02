// Package metricdecl reads, from Go source, which metric families a component
// serves on /metrics and the label names of each (#4387).
//
// It is read with go/ast, never by scraping: most series appear only under a
// config that triggers them, so one scrape cannot enumerate them (the README
// parity tests of threshold-exporter and tenant-api read their families
// through this package for that reason).
//
// Two ways of declaring a family are read:
//
//   - ClientGolang: prometheus.NewDesc("<name>", _, labels, constLabels) and
//     prometheus.New{Counter,Gauge,Histogram,Summary}[Vec](prometheus.XxxOpts{
//     Name: "<name>"}, labels).
//   - Exposition: hand-written text format, "# TYPE <name> <type>\n" for the
//     family and "<name>{<label>=%q,...} ..." for its series.
//
// ⛔ A family whose label set cannot be read off literals is Dynamic, with no
// Labels — never "no labels". A reader asking "does this family carry label
// X" must take Dynamic as "it may". A family whose name is not a literal is
// not listed at all, which a reader must take the same way.
package metricdecl

import (
	"fmt"
	"go/ast"
	"go/parser"
	"go/token"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strconv"
	"strings"
)

// Metric is one family as its source declares it.
type Metric struct {
	Name string
	// Labels: the family's label names, sorted (empty when it has none).
	// nil when Dynamic.
	Labels []string
	// Dynamic: the label set is built at run time, or written in a form this
	// package does not read; Labels is nil.
	Dynamic bool
	// Type: the family's type: its "# TYPE" line's (Exposition), or the
	// constructor's kind (ClientGolang: counter, gauge, histogram, summary;
	// empty for a NewDesc, whose kind its collector decides).
	Type string
	// Pos: where it is declared (file:line:col).
	Pos string
}

// goFiles lists root's non-test .go files, depth-first, skipping testdata,
// dot directories and the directories named in skip (by base name).
func goFiles(root string, skip []string) ([]string, error) {
	var out []string
	err := filepath.WalkDir(root, func(path string, d os.DirEntry, err error) error {
		if err != nil {
			return err
		}
		if d.IsDir() {
			if path == root {
				return nil
			}
			name := d.Name()
			if name == "testdata" || strings.HasPrefix(name, ".") {
				return filepath.SkipDir
			}
			for _, s := range skip {
				if name == s {
					return filepath.SkipDir
				}
			}
			return nil
		}
		if strings.HasSuffix(path, ".go") && !strings.HasSuffix(path, "_test.go") {
			out = append(out, path)
		}
		return nil
	})
	return out, err
}

// collector gathers families and refuses a name declared twice.
type collector struct {
	out map[string]Metric
}

func (c *collector) add(m Metric) error {
	if prev, dup := c.out[m.Name]; dup {
		return fmt.Errorf("%s declared twice (%s, %s)", m.Name, prev.Pos, m.Pos)
	}
	c.out[m.Name] = m
	return nil
}

func stringLits(e ast.Expr) ([]string, bool) {
	if id, ok := e.(*ast.Ident); ok && id.Name == "nil" {
		return []string{}, true
	}
	cl, ok := e.(*ast.CompositeLit)
	if !ok {
		return nil, false
	}
	out := []string{}
	for _, el := range cl.Elts {
		bl, ok := el.(*ast.BasicLit)
		if !ok || bl.Kind != token.STRING {
			return nil, false
		}
		s, err := strconv.Unquote(bl.Value)
		if err != nil {
			return nil, false
		}
		out = append(out, s)
	}
	sort.Strings(out)
	return out, true
}

func isNil(e ast.Expr) bool {
	id, ok := e.(*ast.Ident)
	return ok && id.Name == "nil"
}

// clientGolangPath is the import path of client_golang's prometheus package.
const clientGolangPath = "github.com/prometheus/client_golang/prometheus"

// promNames are the names *f* calls client_golang's prometheus package by:
// "prometheus", and the alias of each import of it. dot is true when the file
// imports it with ".", so its calls name no package at all.
func promNames(f *ast.File) (names map[string]bool, dot bool) {
	names = map[string]bool{"prometheus": true}
	for _, imp := range f.Imports {
		path, err := strconv.Unquote(imp.Path.Value)
		if err != nil || path != clientGolangPath || imp.Name == nil {
			continue
		}
		switch imp.Name.Name {
		case ".":
			dot = true
		case "_":
		default:
			names[imp.Name.Name] = true
		}
	}
	return names, dot
}

func promCall(call *ast.CallExpr, pkgs map[string]bool, names ...string) (string, bool) {
	sel, ok := call.Fun.(*ast.SelectorExpr)
	if !ok {
		return "", false
	}
	pkg, ok := sel.X.(*ast.Ident)
	if !ok || !pkgs[pkg.Name] {
		return "", false
	}
	for _, n := range names {
		if sel.Sel.Name == n {
			return n, true
		}
	}
	return "", false
}

// opts reads a prometheus.XxxOpts literal: its Name, and whether it sets
// ConstLabels (a label this package does not read off the Vec's list). A
// literal setting Namespace or Subsystem is not read (ok false): the served
// name is not the Name written.
func opts(e ast.Expr) (name string, ok, constLabels bool) {
	cl, isLit := e.(*ast.CompositeLit)
	if !isLit {
		return "", false, false
	}
	for _, el := range cl.Elts {
		kv, isKV := el.(*ast.KeyValueExpr)
		if !isKV {
			continue
		}
		k, isIdent := kv.Key.(*ast.Ident)
		if !isIdent {
			continue
		}
		switch k.Name {
		case "Name":
			if bl, isBL := kv.Value.(*ast.BasicLit); isBL && bl.Kind == token.STRING {
				s, err := strconv.Unquote(bl.Value)
				name, ok = s, err == nil
			}
		case "ConstLabels":
			constLabels = !isNil(kv.Value)
		case "Namespace", "Subsystem":
			if bl, isBL := kv.Value.(*ast.BasicLit); !isBL || bl.Value != `""` {
				return "", false, false
			}
		}
	}
	return name, ok, constLabels
}

// ClientGolang reads the client_golang declarations in root's non-test Go
// files (see the package doc), skipping the directories named in skip.
func ClientGolang(root string, skip ...string) (map[string]Metric, error) {
	files, err := goFiles(root, skip)
	if err != nil {
		return nil, err
	}
	c := &collector{out: map[string]Metric{}}
	// wrapped: a Registerer wrapped with labels adds them to every family
	// registered through it, which no declaration shows. A file importing the
	// package with "." calls it by no name this reader can see: the same.
	wrapped := false
	fset := token.NewFileSet()
	for _, path := range files {
		f, err := parser.ParseFile(fset, path, nil, 0)
		if err != nil {
			return nil, err
		}
		pkgs, dot := promNames(f)
		if dot {
			wrapped = true
		}
		var addErr error
		ast.Inspect(f, func(n ast.Node) bool {
			call, ok := n.(*ast.CallExpr)
			if !ok || addErr != nil {
				return addErr == nil
			}
			if _, ok := promCall(call, pkgs, "WrapRegistererWith", "WrapRegistererWithPrefix", "WrapCollectorWith", "WrapCollectorWithPrefix"); ok {
				wrapped = true
			}
			pos := fset.Position(call.Pos()).String()
			if _, ok := promCall(call, pkgs, "NewDesc"); ok && len(call.Args) >= 3 {
				bl, ok := call.Args[0].(*ast.BasicLit)
				if !ok || bl.Kind != token.STRING {
					return true
				}
				name, _ := strconv.Unquote(bl.Value)
				labels, static := stringLits(call.Args[2])
				if len(call.Args) >= 4 && !isNil(call.Args[3]) {
					static = false
				}
				addErr = c.add(metric(name, labels, static, pos))
				return true
			}
			fn, ok := promCall(call, pkgs, "NewCounter", "NewGauge", "NewHistogram", "NewSummary",
				"NewCounterVec", "NewGaugeVec", "NewHistogramVec", "NewSummaryVec")
			if !ok || len(call.Args) == 0 {
				return true
			}
			name, ok, constLabels := opts(call.Args[0])
			if !ok {
				return true
			}
			labels, static := []string{}, true
			if strings.HasSuffix(fn, "Vec") {
				if len(call.Args) < 2 {
					static = false
				} else {
					labels, static = stringLits(call.Args[1])
				}
			}
			m := metric(name, labels, static && !constLabels, pos)
			m.Type = strings.ToLower(strings.TrimSuffix(strings.TrimPrefix(fn, "New"), "Vec"))
			addErr = c.add(m)
			return true
		})
		if addErr != nil {
			return nil, addErr
		}
	}
	if wrapped {
		for name, m := range c.out {
			c.out[name] = Metric{Name: name, Dynamic: true, Type: m.Type, Pos: m.Pos}
		}
	}
	return c.out, nil
}

func metric(name string, labels []string, static bool, pos string) Metric {
	if !static {
		return Metric{Name: name, Dynamic: true, Pos: pos}
	}
	return Metric{Name: name, Labels: labels, Pos: pos}
}

var (
	typeLineRe = regexp.MustCompile(`^# TYPE ([a-zA-Z_:][a-zA-Z0-9_:]*) (\w+)\n$`)
	// seriesRe: a line opening with a metric name, and what follows it.
	seriesRe = regexp.MustCompile(`^([a-zA-Z_:][a-zA-Z0-9_:]*)(.*)$`)
	// blockRe: a closed label block followed by the space before the value.
	blockRe = regexp.MustCompile(`^\{([^}]*)\} `)
	// labelPairRe: one `name=<value>` of a label block, the value a quoted
	// string or a %q / %s / %v verb.
	labelPairRe = regexp.MustCompile(`^([a-zA-Z_][a-zA-Z0-9_]*)=(?:"[^"]*"|%[qsv])$`)
	// verbSeriesRe: a line whose NAME is (or starts with) a format verb — a
	// series of a family the source does not name: the verb followed by
	// another verb, a name suffix, a label block, or a space and a value verb
	// (`%s%s`, `%s_count`, `%s{`, `%s %d`, `%s %s`). An error message such
	// as "%s is empty" is none of these.
	verbSeriesRe = regexp.MustCompile(`(?m)^%[-+ #0-9.]*[sv]([%_{]| %)`)
	// bareBlockRe: a literal that opens with a label block, glued at run
	// time to a name held elsewhere — again, the family cannot be told.
	bareBlockRe = regexp.MustCompile(`^\{[a-zA-Z_][a-zA-Z0-9_]*=`)
)

// exposedSuffixes: the series names a histogram or summary family writes
// besides its own (HasSeriesOf reads them for those two types only).
var exposedSuffixes = []string{"_bucket", "_sum", "_count", "_created"}

// HasSeriesOf reports whether the family *m* serves a series named *series*:
// its own name, or, for a histogram or summary, the name with one of their
// series suffixes.
func HasSeriesOf(m Metric, series string) bool {
	if series == m.Name {
		return true
	}
	if m.Type != "histogram" && m.Type != "summary" {
		return false
	}
	for _, suf := range exposedSuffixes {
		if series == m.Name+suf {
			return true
		}
	}
	return false
}

// Exposition reads the hand-written text-format families in root's non-test
// Go files (see the package doc), skipping the directories named in skip.
// A family's labels are the union of the label names of every series literal
// naming it (a histogram's _bucket/_sum/_count lines count for it). A family
// is Dynamic when no literal writes a whole series line of it (its series
// are assembled elsewhere), or when one of its lines is not a name, a closed
// label block this package reads, and a space; every family of a Go package
// is Dynamic when a literal of that package writes a series whose name is a
// format verb, or a label block with no name before it.
//
// NOT COVERED: a family that also has series written, with a verb for the
// name, from a Go package other than the one holding its "# TYPE" line.
func Exposition(root string, skip ...string) (map[string]Metric, error) {
	files, err := goFiles(root, skip)
	if err != nil {
		return nil, err
	}
	c := &collector{out: map[string]Metric{}}
	labels := map[string]map[string]bool{}
	dynamic := map[string]bool{}
	// unnamedIn: the packages (directories) holding a series literal whose
	// name the source does not spell; every family declared there is Dynamic.
	unnamedIn := map[string]bool{}
	familyDir := map[string]string{}
	fset := token.NewFileSet()
	var lits []struct {
		s   string
		pos string
	}
	for _, path := range files {
		f, err := parser.ParseFile(fset, path, nil, 0)
		if err != nil {
			return nil, err
		}
		var addErr error
		ast.Inspect(f, func(n ast.Node) bool {
			bl, ok := n.(*ast.BasicLit)
			if !ok || bl.Kind != token.STRING || addErr != nil {
				return addErr == nil
			}
			s, err := strconv.Unquote(bl.Value)
			if err != nil {
				return true
			}
			pos := fset.Position(bl.Pos()).String()
			if m := typeLineRe.FindStringSubmatch(s); m != nil {
				addErr = c.add(Metric{Name: m[1], Type: m[2], Pos: pos})
				familyDir[m[1]] = filepath.Dir(path)
				return true
			}
			if verbSeriesRe.MatchString(s) || bareBlockRe.MatchString(s) {
				unnamedIn[filepath.Dir(path)] = true
			}
			lits = append(lits, struct {
				s   string
				pos string
			}{s, pos})
			return true
		})
		if addErr != nil {
			return nil, addErr
		}
	}
	family := func(series string) (string, bool) {
		if _, ok := c.out[series]; ok {
			return series, true
		}
		for _, suf := range exposedSuffixes {
			if base, ok := strings.CutSuffix(series, suf); ok {
				if m, ok := c.out[base]; ok && HasSeriesOf(m, series) {
					return base, true
				}
			}
		}
		return "", false
	}
	for _, lit := range lits {
		for _, line := range strings.Split(lit.s, "\n") {
			m := seriesRe.FindStringSubmatch(line)
			if m == nil {
				continue
			}
			name, ok := family(m[1])
			if !ok {
				continue
			}
			rest := m[2]
			if strings.HasPrefix(rest, " ") {
				if labels[name] == nil {
					labels[name] = map[string]bool{}
				}
				continue
			}
			bm := blockRe.FindStringSubmatch(rest)
			if bm == nil { // no block, an open one, or one glued to more of the name
				dynamic[name] = true
				continue
			}
			if labels[name] == nil {
				labels[name] = map[string]bool{}
			}
			block := bm[1]
			if block == "" {
				continue
			}
			for _, pair := range strings.Split(block, ",") {
				pm := labelPairRe.FindStringSubmatch(pair)
				if pm == nil {
					dynamic[name] = true
					break
				}
				labels[name][pm[1]] = true
			}
		}
	}
	for name, fam := range c.out {
		if unnamedIn[familyDir[name]] || dynamic[name] || labels[name] == nil {
			c.out[name] = Metric{Name: name, Dynamic: true, Type: fam.Type, Pos: fam.Pos}
			continue
		}
		fam.Labels = []string{}
		for l := range labels[name] {
			fam.Labels = append(fam.Labels, l)
		}
		sort.Strings(fam.Labels)
		c.out[name] = fam
	}
	return c.out, nil
}
