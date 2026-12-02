package main

// go/ast guard against the #4411 time bomb (#4436): a test that compares at a
// fixed instant but loads the config with a wall-clock loader. The merge
// decides `expires:` at load, so once the real clock passes an `expires:` of
// the fixture lying between the compared instant and today, the two sides
// stop agreeing — on every run from that day on.
//
// The rule, per top-level function of every _test.go file in this module
// outside pkg/config (closures included in their enclosing function): a call to a wall-clock
// loader (wallClockLoaders) is refused when the same function also names a
// fixed instant:
//   - a parameter of type time.Time;
//   - a call to time.Date;
//   - a string literal that is wholly an RFC 3339 instant, or "--at";
//   - a call to a function or method whose name ends in "At" (LoadDirAt,
//     ResolveAt, OperationalStatesAt, ...): the function reasons at an instant;
//   - an identifier naming a package-level const/var initialised by one of the
//     above (fixedNow, scheduleAt, ...), declared in any file of the package.
//
// It reads syntax, not text: comments and the contents of YAML fixtures are
// never a match. Fix a finding with the `...At` loader at the compared
// instant; a function whose wall-clock load is right (its comparand is itself
// loaded at the wall clock) goes in wallClockLoadAllowed with the reason.
//
// ⚠️ NOT GUARDED: pkg/config's own tests (wallClockExempt); a fixed instant reaching the function only through a helper
// defined elsewhere (it passes no marker this function can see), wall-clock
// loads outside this module (tenant-api), and ConfigManager.Load at the
// manager's real clock. The run of #4436 with the clock moved to 2030 covers
// those by measurement, not by this test.

import (
	"go/ast"
	"go/parser"
	"go/token"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"testing"
	"time"
)

// wallClockLoaders are the pkg/config loaders that build the config for
// time.Now() (each has an `...At` twin taking the instant).
var wallClockLoaders = map[string]string{
	"LoadDir":              "LoadDirAt",
	"LoadDirReport":        "LoadDirReportWrittenAt",
	"LoadDirReportWritten": "LoadDirReportWrittenAt",
	"LoadDirFromScan":      "LoadDirFromScanAt",
}

// wallClockExempt: module-relative package directories not scanned. In
// pkg/config the wall-clock loaders are the functions under test (unreadable
// roots, parse failures, reports), so its tests call them by design; the
// ones that also resolve at a fixed instant are left to the time-shift
// measurement (#4436), which found none of them failing with the clock at
// 2030.
var wallClockExempt = map[string]bool{"pkg/config": true}

// wallClockLoadAllowed: "module-relative file:Function" → why the wall-clock
// load is right there. An entry that no longer matches a finding fails the
// guard, so the list cannot outlive its reasons.
// Empty: every finding so far had a fixed instant to load at.
var wallClockLoadAllowed = map[string]string{}

type wallClockFinding struct {
	key, pos, loader string
}

func TestWallClockLoadIsNotComparedAtAFixedInstant(t *testing.T) {
	t.Parallel()
	root := exporterModuleRoot(t)
	findings, files, err := scanWallClockLoads(root)
	if err != nil {
		t.Fatal(err)
	}
	if files == 0 {
		t.Fatal("no _test.go file read; the guard would pass on nothing")
	}
	matched := map[string]bool{}
	var bad []string
	for _, f := range findings {
		if _, ok := wallClockLoadAllowed[f.key]; ok {
			matched[f.key] = true
			continue
		}
		bad = append(bad, f.pos+": "+f.loader+" loads at the wall clock in a function that "+
			"compares at a fixed instant; use "+wallClockLoaders[f.loader]+" at that instant (#4411)")
	}
	for key := range wallClockLoadAllowed {
		if !matched[key] {
			bad = append(bad, "wallClockLoadAllowed entry "+key+" matches no finding; drop it")
		}
	}
	sort.Strings(bad)
	if len(bad) > 0 {
		t.Errorf("wall-clock config loads next to a fixed instant:\n  %s", strings.Join(bad, "\n  "))
	}
}

// scanWallClockLoads walks root's _test.go files as `./...` does and returns
// the wall-clock loader calls in functions that name a fixed instant.
func scanWallClockLoads(root string) ([]wallClockFinding, int, error) {
	type pkgFiles struct {
		fset  *token.FileSet
		tests map[string]*ast.File // module-relative path → file
		all   []*ast.File
	}
	pkgs := map[string]*pkgFiles{}
	err := filepath.WalkDir(root, func(path string, d os.DirEntry, err error) error {
		if err != nil {
			return err
		}
		if d.IsDir() {
			name := d.Name()
			if rel, rerr := filepath.Rel(root, path); rerr == nil && wallClockExempt[filepath.ToSlash(rel)] {
				return filepath.SkipDir
			}
			if path != root && (name == "testdata" || name == "vendor" ||
				strings.HasPrefix(name, ".") || strings.HasPrefix(name, "_")) {
				return filepath.SkipDir
			}
			return nil
		}
		if !strings.HasSuffix(path, ".go") {
			return nil
		}
		dir := filepath.Dir(path)
		p := pkgs[dir]
		if p == nil {
			p = &pkgFiles{fset: token.NewFileSet(), tests: map[string]*ast.File{}}
			pkgs[dir] = p
		}
		f, perr := parser.ParseFile(p.fset, path, nil, parser.SkipObjectResolution)
		if perr != nil {
			return perr
		}
		p.all = append(p.all, f)
		if strings.HasSuffix(path, "_test.go") {
			rel, rerr := filepath.Rel(root, path)
			if rerr != nil {
				return rerr
			}
			p.tests[filepath.ToSlash(rel)] = f
		}
		return nil
	})
	if err != nil {
		return nil, 0, err
	}
	var out []wallClockFinding
	files := 0
	for _, p := range pkgs {
		instants := fixedInstantNames(p.all)
		for rel, f := range p.tests {
			files++
			for _, decl := range f.Decls {
				fn, ok := decl.(*ast.FuncDecl)
				if !ok || fn.Body == nil {
					continue
				}
				calls := wallClockCalls(fn)
				if len(calls) == 0 || !namesFixedInstant(fn, instants) {
					continue
				}
				for _, c := range calls {
					out = append(out, wallClockFinding{
						key:    rel + ":" + fn.Name.Name,
						pos:    rel + ":" + strconv.Itoa(p.fset.Position(c.Pos()).Line),
						loader: calleeName(c),
					})
				}
			}
		}
	}
	sort.Slice(out, func(i, j int) bool { return out[i].pos < out[j].pos })
	return out, files, nil
}

func calleeName(c *ast.CallExpr) string {
	switch fun := c.Fun.(type) {
	case *ast.Ident:
		return fun.Name
	case *ast.SelectorExpr:
		return fun.Sel.Name
	}
	return ""
}

func wallClockCalls(fn *ast.FuncDecl) []*ast.CallExpr {
	var calls []*ast.CallExpr
	ast.Inspect(fn.Body, func(n ast.Node) bool {
		if c, ok := n.(*ast.CallExpr); ok {
			if _, hit := wallClockLoaders[calleeName(c)]; hit {
				calls = append(calls, c)
			}
		}
		return true
	})
	return calls
}

// isFixedInstantExpr: time.Date(...), an RFC 3339 string literal, "--at", or
// a call to a ...At function.
func isFixedInstantExpr(n ast.Node) bool {
	switch e := n.(type) {
	case *ast.BasicLit:
		if e.Kind != token.STRING {
			return false
		}
		s, err := strconv.Unquote(e.Value)
		if err != nil {
			return false
		}
		if s == "--at" {
			return true
		}
		_, perr := time.Parse(time.RFC3339Nano, s)
		return perr == nil
	case *ast.CallExpr:
		if sel, ok := e.Fun.(*ast.SelectorExpr); ok {
			if x, ok := sel.X.(*ast.Ident); ok && x.Name == "time" && sel.Sel.Name == "Date" {
				return true
			}
		}
		name := calleeName(e)
		return len(name) > 2 && strings.HasSuffix(name, "At") && len(e.Args) > 0
	}
	return false
}

func containsFixedInstant(n ast.Node) bool {
	found := false
	ast.Inspect(n, func(m ast.Node) bool {
		if found || m == nil {
			return false
		}
		if isFixedInstantExpr(m) {
			found = true
			return false
		}
		return true
	})
	return found
}

// fixedInstantNames: package-level const/var names initialised with a fixed
// instant, across every file (test or not) of one package.
func fixedInstantNames(files []*ast.File) map[string]bool {
	names := map[string]bool{}
	for _, f := range files {
		for _, decl := range f.Decls {
			gd, ok := decl.(*ast.GenDecl)
			if !ok || (gd.Tok != token.CONST && gd.Tok != token.VAR) {
				continue
			}
			for _, spec := range gd.Specs {
				vs := spec.(*ast.ValueSpec)
				for i, name := range vs.Names {
					if i < len(vs.Values) && containsFixedInstant(vs.Values[i]) {
						names[name.Name] = true
					}
				}
			}
		}
	}
	return names
}

func isTimeTimeType(e ast.Expr) bool {
	sel, ok := e.(*ast.SelectorExpr)
	if !ok {
		return false
	}
	x, ok := sel.X.(*ast.Ident)
	return ok && x.Name == "time" && sel.Sel.Name == "Time"
}

func namesFixedInstant(fn *ast.FuncDecl, instants map[string]bool) bool {
	if fn.Type.Params != nil {
		for _, p := range fn.Type.Params.List {
			if isTimeTimeType(p.Type) {
				return true
			}
		}
	}
	if containsFixedInstant(fn.Body) {
		return true
	}
	found := false
	ast.Inspect(fn.Body, func(n ast.Node) bool {
		if found {
			return false
		}
		if id, ok := n.(*ast.Ident); ok && instants[id.Name] {
			found = true
		}
		return true
	})
	return found
}

// The scanner against synthetic trees, both directions: a guard that reports
// nothing passes the main test just as well as one that is right.
func TestScanWallClockLoadsReadsStructure(t *testing.T) {
	t.Parallel()
	const head = "package d\n\nimport (\n\t\"time\"\n\n\t\"x/config\"\n)\n\nvar _ = time.Now\n"
	cases := []struct {
		name string
		src  string
		want int
	}{
		{"#4418 shape: time.Date beside LoadDir",
			"func f() { config.LoadDir(\"d\", nil); _ = time.Date(2026, 7, 1, 0, 0, 0, 0, time.UTC) }\n", 1},
		{"#4418 shape: time.Time parameter",
			"func f(at time.Time) { config.LoadDir(\"d\", nil) }\n", 1},
		{"package-level instant named in the function",
			"const scheduleAt = \"2026-07-01T03:00:00Z\"\nfunc f() { config.LoadDir(\"d\", nil); _ = scheduleAt }\n", 1},
		{"--at flag literal",
			"func f() { _ = []string{\"--at\", x}; config.LoadDirReport(\"d\", nil) }\nvar x string\n", 1},
		{"resolve at an instant inside a closure",
			"func f() { g := func() { c, _, _ := config.LoadDir(\"d\", nil); c.ResolveAt(n) }; g() }\nvar n time.Time\n", 1},
		{"unqualified in-package call",
			"func LoadDir(string, any) {}\nfunc f() { LoadDir(\"d\", nil); _ = time.Date(1, 1, 1, 0, 0, 0, 0, time.UTC) }\n", 1},
		{"LoadDirAt is the fix",
			"func f() { config.LoadDirAt(\"d\", nil, time.Date(2026, 7, 1, 0, 0, 0, 0, time.UTC)) }\n", 0},
		{"wall-clock load with no instant",
			"func f() { config.LoadDir(\"d\", nil) }\n", 0},
		{"instant in a comment is not code",
			"func f() {\n\t// time.Date(2026, 1, 1, 0, 0, 0, 0, time.UTC), --at, 2026-07-01T00:00:00Z\n\tconfig.LoadDir(\"d\", nil)\n}\n", 0},
		{"expires: inside a YAML fixture is not an instant",
			"func f() { config.LoadDir(\"d\", nil); _ = \"expires: \\\"2026-06-01T00:00:00Z\\\"\\n\" }\n", 0},
		{"instant in another function",
			"func f() { config.LoadDir(\"d\", nil) }\nfunc g() { _ = time.Date(1, 1, 1, 0, 0, 0, 0, time.UTC) }\n", 0},
	}
	for _, tc := range cases {
		root := t.TempDir()
		if err := os.WriteFile(filepath.Join(root, "a_test.go"), []byte(head+tc.src), 0o644); err != nil {
			t.Fatal(err)
		}
		got, files, err := scanWallClockLoads(root)
		if err != nil {
			t.Fatalf("%s: %v", tc.name, err)
		}
		if files != 1 || len(got) != tc.want {
			t.Errorf("%s: %d findings over %d files, want %d over 1: %+v", tc.name, len(got), files, tc.want, got)
		}
	}
}
