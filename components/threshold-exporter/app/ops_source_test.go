package main

// Readers of this package's own source that several doc tests share: the
// route table, the flags with their bound variable and default, and the
// environment variables with the flag each one overrides. The flags and
// variables are read with go/ast over the package's non-test files:
//   - flags: flag.<Type>Var(&v, "<name>", <default>, _), the default a
//     literal, N*time.<Unit>, or a constant defined that way;
//   - env vars: the string literal passed to os.Getenv / os.LookupEnv. One
//     shaped `if v := os.Getenv("X"); v != "" { <var> = v }` is paired with
//     the flag bound to <var>; any other read has no flag.
//
// reference_doc_test.go writes REFERENCE.md from them.

import (
	"go/ast"
	"go/parser"
	"go/token"
	"path/filepath"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/vencil/threshold-exporter/pkg/metricdecl"
)

type opsFlag struct {
	bound string // name of the variable passed as &v
	def   string // normalized default; see opsStrLit
	isDur bool
	dur   time.Duration
	pos   string
}

type opsEnv struct {
	flagVar string // variable the value is assigned to; "" when not paired
	pos     string
}

var opsTimeUnits = map[string]time.Duration{
	"Nanosecond": time.Nanosecond, "Microsecond": time.Microsecond, "Millisecond": time.Millisecond,
	"Second": time.Second, "Minute": time.Minute, "Hour": time.Hour,
}

func opsStrLit(e ast.Expr) (string, bool) {
	bl, ok := e.(*ast.BasicLit)
	if !ok || bl.Kind != token.STRING {
		return "", false
	}
	s, err := strconv.Unquote(bl.Value)
	return s, err == nil
}

// opsDuration evaluates N*time.<Unit>.
func opsDuration(e ast.Expr) (time.Duration, bool) {
	be, ok := e.(*ast.BinaryExpr)
	if !ok || be.Op != token.MUL {
		return 0, false
	}
	bl, ok := be.X.(*ast.BasicLit)
	if !ok || bl.Kind != token.INT {
		return 0, false
	}
	n, err := strconv.ParseInt(bl.Value, 0, 64)
	if err != nil {
		return 0, false
	}
	sel, ok := be.Y.(*ast.SelectorExpr)
	if !ok {
		return 0, false
	}
	if pkg, ok := sel.X.(*ast.Ident); !ok || pkg.Name != "time" {
		return 0, false
	}
	unit, ok := opsTimeUnits[sel.Sel.Name]
	if !ok {
		return 0, false
	}
	return time.Duration(n) * unit, true
}

func opsSelectorCall(call *ast.CallExpr) (pkg, name string) {
	sel, ok := call.Fun.(*ast.SelectorExpr)
	if !ok {
		return "", ""
	}
	id, ok := sel.X.(*ast.Ident)
	if !ok {
		return "", sel.Sel.Name
	}
	return id.Name, sel.Sel.Name
}

func opsParsePackage(t *testing.T) (*token.FileSet, []*ast.File) {
	t.Helper()
	paths, err := filepath.Glob("*.go")
	if err != nil {
		t.Fatal(err)
	}
	fset := token.NewFileSet()
	var files []*ast.File
	for _, p := range paths {
		if strings.HasSuffix(p, "_test.go") {
			continue
		}
		f, err := parser.ParseFile(fset, p, nil, 0)
		if err != nil {
			t.Fatal(err)
		}
		files = append(files, f)
	}
	return fset, files
}

// opsSourceRoutes is the paths routes() registers, method stripped, each with
// where it is declared.
func opsSourceRoutes(t *testing.T) map[string]string {
	t.Helper()
	m := newTestManager(nil)
	out := map[string]string{}
	for _, rt := range routes(m, NewThresholdCollector(m)) {
		path := rt.pattern
		if _, p, ok := strings.Cut(rt.pattern, " "); ok { // "GET /path"
			path = p
		}
		out[path] = "routes.go (" + rt.pattern + ")"
	}
	if len(out) == 0 {
		t.Fatal("routes() is empty; the endpoint half of this test reads the route table")
	}
	return out
}

func opsSourceFlagsAndEnv(t *testing.T, fset *token.FileSet, files []*ast.File) (map[string]opsFlag, map[string]opsEnv) {
	t.Helper()
	consts := map[string]time.Duration{}
	for _, f := range files {
		for _, decl := range f.Decls {
			gd, ok := decl.(*ast.GenDecl)
			if !ok || gd.Tok != token.CONST {
				continue
			}
			for _, spec := range gd.Specs {
				vs := spec.(*ast.ValueSpec)
				if len(vs.Names) == 1 && len(vs.Values) == 1 {
					if d, ok := opsDuration(vs.Values[0]); ok {
						consts[vs.Names[0].Name] = d
					}
				}
			}
		}
	}

	flags := map[string]opsFlag{}
	env := map[string]opsEnv{}
	addEnv := func(name string, e opsEnv) {
		if prev, dup := env[name]; dup && prev.flagVar != e.flagVar {
			t.Fatalf("%s read at %s and %s with different flag pairings", name, prev.pos, e.pos)
		}
		env[name] = e
	}
	for _, f := range files {
		paired := map[*ast.CallExpr]bool{}
		ast.Inspect(f, func(n ast.Node) bool {
			switch x := n.(type) {
			case *ast.IfStmt:
				// if v := os.Getenv("X"); v != "" { target = v }
				as, ok := x.Init.(*ast.AssignStmt)
				if !ok || len(as.Lhs) != 1 || len(as.Rhs) != 1 {
					return true
				}
				call, ok := as.Rhs[0].(*ast.CallExpr)
				if !ok {
					return true
				}
				if pkg, name := opsSelectorCall(call); pkg != "os" || name != "Getenv" {
					return true
				}
				v, ok := as.Lhs[0].(*ast.Ident)
				name, ok2 := opsStrLit(call.Args[0])
				if !ok || !ok2 || len(x.Body.List) != 1 {
					return true
				}
				body, ok := x.Body.List[0].(*ast.AssignStmt)
				if !ok || len(body.Lhs) != 1 || len(body.Rhs) != 1 {
					return true
				}
				target, ok := body.Lhs[0].(*ast.Ident)
				rhs, ok2 := body.Rhs[0].(*ast.Ident)
				if !ok || !ok2 || rhs.Name != v.Name {
					return true
				}
				paired[call] = true
				addEnv(name, opsEnv{flagVar: target.Name, pos: fset.Position(call.Pos()).String()})
			case *ast.CallExpr:
				pkg, fn := opsSelectorCall(x)
				pos := fset.Position(x.Pos()).String()
				switch {
				case pkg == "os" && (fn == "Getenv" || fn == "LookupEnv"):
					if paired[x] {
						return true
					}
					name, ok := opsStrLit(x.Args[0])
					if !ok {
						t.Fatalf("%s: environment variable name is not a string literal", pos)
					}
					addEnv(name, opsEnv{pos: pos})
				case pkg == "flag" && strings.HasSuffix(fn, "Var") && len(x.Args) == 4:
					ue, ok := x.Args[0].(*ast.UnaryExpr)
					if !ok || ue.Op != token.AND {
						t.Fatalf("%s: flag.%s first argument is not &<var>", pos, fn)
					}
					bound, ok := ue.X.(*ast.Ident)
					name, ok2 := opsStrLit(x.Args[1])
					if !ok || !ok2 {
						t.Fatalf("%s: flag.%s name or target is not a literal", pos, fn)
					}
					fl := opsFlag{bound: bound.Name, pos: pos}
					switch d := x.Args[2].(type) {
					case *ast.BasicLit:
						s, ok := opsStrLit(d)
						if !ok {
							s = d.Value
						}
						fl.def = s
					case *ast.Ident:
						if c, ok := consts[d.Name]; ok {
							fl.isDur, fl.dur = true, c
						} else {
							fl.def = d.Name // true / false
						}
					default:
						dur, ok := opsDuration(d)
						if !ok {
							t.Fatalf("%s: cannot evaluate the default of -%s; extend this test", pos, name)
						}
						fl.isDur, fl.dur = true, dur
					}
					if _, dup := flags[name]; dup {
						t.Fatalf("flag -%s defined twice", name)
					}
					flags[name] = fl
				case pkg == "flag" && fn != "Parse" && fn != "Usage" && fn != "Args" && fn != "NArg" && fn != "Arg":
					t.Fatalf("%s: flag.%s is not a shape this test reads; extend it", pos, fn)
				}
			}
			return true
		})
	}
	return flags, env
}

// opsTableRows yields the body rows of the markdown tables in a section,
// skipping each table's header and separator.
func opsTableRows(lines []string, firstLine int) (rows [][]string, lineNos []int) {
	inTable := false
	for i, l := range lines {
		if !strings.HasPrefix(l, "|") {
			inTable = false
			continue
		}
		if !inTable {
			inTable = true // header row
			continue
		}
		if strings.HasPrefix(l, "|--") || strings.HasPrefix(l, "| --") {
			continue
		}
		cells := strings.Split(strings.Trim(l, "|"), " | ")
		for j := range cells {
			cells[j] = strings.TrimSpace(cells[j])
		}
		rows = append(rows, cells)
		lineNos = append(lineNos, firstLine+i)
	}
	return rows, lineNos
}

// collectSourceMetrics: every family this module serves, read by
// pkg/metricdecl (the one reader of Go metric declarations; its doc says why
// it reads go/ast, not a scrape). cmd/ is skipped: its binaries are CLIs that
// serve no /metrics.
func collectSourceMetrics(t *testing.T) map[string]metricdecl.Metric {
	t.Helper()
	out, err := metricdecl.ClientGolang(".", "cmd")
	if err != nil {
		t.Fatal(err)
	}
	return out
}
