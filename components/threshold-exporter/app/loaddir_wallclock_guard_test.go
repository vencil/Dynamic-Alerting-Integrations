package main

// go/ast guard against the #4411 time bomb (#4436): a test that compares at a
// fixed instant but builds the config at the wall clock. The merge decides
// `expires:` at load, so once the real clock passes an `expires:` of the
// fixture lying between the compared instant and today, the two sides stop
// agreeing — on every run from that day on.
//
// The rule, per top-level function of every _test.go file in this module
// outside pkg/config (closures included in their enclosing function). When
// the function names a fixed instant, each of these is a finding:
//   - a call to a wall-clock loader (wallClockLoaders);
//   - a call to a helper of the same package that itself calls a wall-clock
//     loader and returns a ThresholdConfig (one level of passing only).
// And the scrape side (#4436's differential test): a ConfigManager built
// (NewConfigManager*) and scraped (NewThresholdCollector / MetricsHandler /
// Gather) in a function that never calls SetClock loads and scrapes at the
// real clock. That is a finding where it happens, or at the call of that
// helper, when the function — or a package function it calls, one level —
// names a fixed instant.
//
// A fixed instant is, resolving `time` and `clockwork` by the file's import
// names (an aliased import counts):
//   - a parameter of type time.Time, *time.Time, []time.Time or ...time.Time;
//   - a call to time.Date, time.Unix or time.Parse (any layout), or to
//     clockwork.NewFakeClock*;
//   - a string literal that is wholly an RFC 3339 instant, or "--at";
//   - a call to a function or method whose name ends in "At" (LoadDirAt,
//     ResolveAt, OperationalStatesAt, ...): the function reasons at an instant;
//   - an identifier naming a package-level const/var initialised by one of the
//     above (fixedNow, scheduleAt, ...), declared in any file of the package.
//
// It reads syntax, not text: comments and the contents of YAML fixtures are
// never a match. Fix a finding with the `...At` loader (or SetClock) at the
// compared instant; a function whose wall-clock load is right goes in
// wallClockLoadAllowed with the reason.
//
// ⚠️ NOT GUARDED:
//   - pkg/config (wallClockExempt): not scanned. Since #4458 it is held by
//     other means: the wall-clock loaders are gone, a zero instant panics
//     (mustAt), and forbidigo forbids time.Now/Since/Until there, tests
//     included.
//   - a fixed instant the function never names: a helper that loads and also
//     compares, called with an instant computed elsewhere; and passing through
//     more than one helper level, or a helper returning anything but the
//     ThresholdConfig (a manager, a scrape body).
//   - SetClock called somewhere other than the function building the manager.
//   - a real-clock manager read through GetConfig() at a fixed instant rather
//     than scraped (about 24 such functions in package main, e.g.
//     `mgr.GetConfig().ResolveAt(fixedNow)`): the same class as the pkg/config
//     helpers, held only by the time-shift measurement.
//   - wall-clock loads outside this module (tenant-api).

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

// wallClockLoaders were the pkg/config loaders that built the config for
// time.Now() (each with an `...At` twin taking the instant). #4458 deleted
// them: a call to one no longer compiles, which is the stronger guard, so this
// half of the rule can no longer fire on the module's own code. The names stay
// so the rule's self-tests (synthetic sources) keep describing it until the
// guard retires; what still fires here is the scrape-side half (a
// ConfigManager keeps its wall-clock default, #4458 decision M2).
var wallClockLoaders = map[string]string{
	"LoadDir":              "LoadDirAt",
	"LoadDirReport":        "LoadDirReportAt",
	"LoadDirReportWritten": "LoadDirReportWrittenAt",
	"LoadDirFromScan":      "LoadDirFromScanAt",
}

// wallClockExempt: module-relative package directories not scanned. In
// pkg/config the wall-clock loaders are also the functions under test
// (unreadable roots, parse failures, reports); its fixed-instant helpers of the
// same shape are left to the time-shift measurement (see NOT GUARDED above).
var wallClockExempt = map[string]bool{"pkg/config": true}

// wallClockLoadAllowed: "module-relative file:Function" → why the wall-clock
// load is right there. An entry that no longer matches a finding fails the
// guard, so the list cannot outlive its reasons.
var wallClockLoadAllowed = map[string]string{}

type wallClockFinding struct {
	key, pos, what, fix string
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
		bad = append(bad, f.pos+": "+f.what+" in a function that compares at a fixed instant; "+f.fix+" (#4411)")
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

// importNames is how one file spells the packages the rule reads.
type importNames struct {
	time, clockwork map[string]bool
}

func fileImportNames(f *ast.File) importNames {
	n := importNames{time: map[string]bool{}, clockwork: map[string]bool{}}
	for _, spec := range f.Imports {
		path, err := strconv.Unquote(spec.Path.Value)
		if err != nil {
			continue
		}
		var set map[string]bool
		var base string
		switch path {
		case "time":
			set, base = n.time, "time"
		case "github.com/jonboulle/clockwork":
			set, base = n.clockwork, "clockwork"
		default:
			continue
		}
		name := base
		if spec.Name != nil {
			name = spec.Name.Name
		}
		if name != "_" && name != "." {
			set[name] = true
		}
	}
	return n
}

type scannedFile struct {
	file  *ast.File
	names importNames
}

// scanWallClockLoads walks root's _test.go files as `./...` does and returns
// the findings of the rule above.
func scanWallClockLoads(root string) ([]wallClockFinding, int, error) {
	type pkgFiles struct {
		fset  *token.FileSet
		tests map[string]scannedFile // module-relative path → file
		all   []scannedFile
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
			p = &pkgFiles{fset: token.NewFileSet(), tests: map[string]scannedFile{}}
			pkgs[dir] = p
		}
		f, perr := parser.ParseFile(p.fset, path, nil, parser.SkipObjectResolution)
		if perr != nil {
			return perr
		}
		sf := scannedFile{file: f, names: fileImportNames(f)}
		p.all = append(p.all, sf)
		if strings.HasSuffix(path, "_test.go") {
			rel, rerr := filepath.Rel(root, path)
			if rerr != nil {
				return rerr
			}
			p.tests[filepath.ToSlash(rel)] = sf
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
		helpers := wallClockHelpers(p.all)
		// Package functions that name a fixed instant, and those that scrape
		// a manager left on the real clock: the two halves of #4436's
		// differential test lived in two helpers of one caller.
		instantFuncs, scrapeFuncs := map[string]bool{}, map[string]bool{}
		for _, sf := range p.all {
			for _, decl := range sf.file.Decls {
				if fn, ok := decl.(*ast.FuncDecl); ok && fn.Body != nil && fn.Recv == nil {
					if namesFixedInstant(fn, instants, sf.names) {
						instantFuncs[fn.Name.Name] = true
					}
					if _, ok := realClockScrape(fn); ok {
						scrapeFuncs[fn.Name.Name] = true
					}
				}
			}
		}
		for rel, sf := range p.tests {
			files++
			for _, decl := range sf.file.Decls {
				fn, ok := decl.(*ast.FuncDecl)
				if !ok || fn.Body == nil {
					continue
				}
				at := func(c *ast.CallExpr, what, fix string) {
					out = append(out, wallClockFinding{
						key:  rel + ":" + fn.Name.Name,
						pos:  rel + ":" + strconv.Itoa(p.fset.Position(c.Pos()).Line),
						what: what, fix: fix,
					})
				}
				const clockFix = "SetClock(clockwork.NewFakeClockAt(<that instant>)) before Load"
				if namesFixedInstant(fn, instants, sf.names) {
					ast.Inspect(fn.Body, func(n ast.Node) bool {
						c, ok := n.(*ast.CallExpr)
						if !ok {
							return true
						}
						if twin, hit := wallClockLoaders[calleeName(c)]; hit {
							at(c, calleeName(c)+" loads at the wall clock", "use "+twin+" at that instant")
						}
						if id, ok := c.Fun.(*ast.Ident); ok && helpers[id.Name] && id.Name != fn.Name.Name {
							at(c, id.Name+" returns a config loaded at the wall clock",
								"load at that instant in "+id.Name+" (pass it in)")
						}
						return true
					})
				}
				// The scrape side: a manager scraped at the real clock, here or
				// in a helper called here, beside a fixed instant named here or
				// in a helper called here.
				instantHere := namesFixedInstant(fn, instants, sf.names) || callsAny(fn, instantFuncs)
				if !instantHere {
					continue
				}
				if c, ok := realClockScrape(fn); ok {
					at(c, calleeName(c)+" builds a manager scraped at the real clock", clockFix)
				}
				ast.Inspect(fn.Body, func(n ast.Node) bool {
					if c, ok := n.(*ast.CallExpr); ok {
						if id, ok := c.Fun.(*ast.Ident); ok && scrapeFuncs[id.Name] && id.Name != fn.Name.Name {
							at(c, id.Name+" scrapes a manager on the real clock", clockFix+" in "+id.Name)
						}
					}
					return true
				})
			}
		}
	}
	sort.Slice(out, func(i, j int) bool { return out[i].pos < out[j].pos })
	return out, files, nil
}

// scrapeCalls read a manager's series, at the manager's clock.
var scrapeCalls = map[string]bool{"NewThresholdCollector": true, "MetricsHandler": true, "Gather": true}

// realClockScrape: fn builds a ConfigManager (NewConfigManager*), never calls
// SetClock, and scrapes; it returns the manager's construction.
func realClockScrape(fn *ast.FuncDecl) (*ast.CallExpr, bool) {
	var built *ast.CallExpr
	setsClock, scrapes := false, false
	ast.Inspect(fn.Body, func(n ast.Node) bool {
		if c, ok := n.(*ast.CallExpr); ok {
			name := calleeName(c)
			switch {
			case strings.HasPrefix(name, "NewConfigManager"):
				if built == nil {
					built = c
				}
			case name == "SetClock":
				setsClock = true
			case scrapeCalls[name]:
				scrapes = true
			}
		}
		return true
	})
	return built, built != nil && scrapes && !setsClock
}

// callsAny: fn calls (by bare name) a package function in set other than itself.
func callsAny(fn *ast.FuncDecl, set map[string]bool) bool {
	found := false
	ast.Inspect(fn.Body, func(n ast.Node) bool {
		if c, ok := n.(*ast.CallExpr); ok && !found {
			if id, ok := c.Fun.(*ast.Ident); ok && set[id.Name] && id.Name != fn.Name.Name {
				found = true
			}
		}
		return !found
	})
	return found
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

// wallClockHelpers: top-level functions of the package that call a
// wall-clock loader and return a ThresholdConfig (named in any spelling
// ending in ThresholdConfig) — a caller naming a fixed instant reads at it
// what was built for the wall clock.
func wallClockHelpers(files []scannedFile) map[string]bool {
	helpers := map[string]bool{}
	for _, sf := range files {
		for _, decl := range sf.file.Decls {
			fn, ok := decl.(*ast.FuncDecl)
			if !ok || fn.Body == nil || fn.Recv != nil || fn.Type.Results == nil {
				continue
			}
			returnsConfig := false
			for _, r := range fn.Type.Results.List {
				if strings.HasSuffix(typeName(r.Type), "ThresholdConfig") {
					returnsConfig = true
				}
			}
			if !returnsConfig {
				continue
			}
			loads := false
			ast.Inspect(fn.Body, func(n ast.Node) bool {
				if c, ok := n.(*ast.CallExpr); ok {
					if _, hit := wallClockLoaders[calleeName(c)]; hit {
						loads = true
					}
				}
				return !loads
			})
			if loads {
				helpers[fn.Name.Name] = true
			}
		}
	}
	return helpers
}

// typeName is the name a type expression ends in, through *, [] and ...
func typeName(e ast.Expr) string {
	switch t := e.(type) {
	case *ast.Ident:
		return t.Name
	case *ast.SelectorExpr:
		return t.Sel.Name
	case *ast.StarExpr:
		return typeName(t.X)
	case *ast.ArrayType:
		return typeName(t.Elt)
	case *ast.Ellipsis:
		return typeName(t.Elt)
	}
	return ""
}

func isPkgSel(e ast.Expr, pkgs map[string]bool) (string, bool) {
	sel, ok := e.(*ast.SelectorExpr)
	if !ok {
		return "", false
	}
	x, ok := sel.X.(*ast.Ident)
	if !ok || !pkgs[x.Name] {
		return "", false
	}
	return sel.Sel.Name, true
}

// isFixedInstantExpr: see the rule at the top of the file.
func isFixedInstantExpr(n ast.Node, names importNames) bool {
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
		if fn, ok := isPkgSel(e.Fun, names.time); ok && (fn == "Date" || fn == "Unix" || fn == "Parse") {
			return true
		}
		if fn, ok := isPkgSel(e.Fun, names.clockwork); ok && strings.HasPrefix(fn, "NewFakeClock") {
			return true
		}
		name := calleeName(e)
		return len(name) > 2 && strings.HasSuffix(name, "At") && len(e.Args) > 0
	}
	return false
}

func containsFixedInstant(n ast.Node, names importNames) bool {
	found := false
	ast.Inspect(n, func(m ast.Node) bool {
		if found || m == nil {
			return false
		}
		if isFixedInstantExpr(m, names) {
			found = true
			return false
		}
		return true
	})
	return found
}

// fixedInstantNames: package-level const/var names initialised with a fixed
// instant, across every file (test or not) of one package.
func fixedInstantNames(files []scannedFile) map[string]bool {
	names := map[string]bool{}
	for _, sf := range files {
		for _, decl := range sf.file.Decls {
			gd, ok := decl.(*ast.GenDecl)
			if !ok || (gd.Tok != token.CONST && gd.Tok != token.VAR) {
				continue
			}
			for _, spec := range gd.Specs {
				vs := spec.(*ast.ValueSpec)
				for i, name := range vs.Names {
					if i < len(vs.Values) && containsFixedInstant(vs.Values[i], sf.names) {
						names[name.Name] = true
					}
				}
			}
		}
	}
	return names
}

// isTimeType: time.Time behind any of *, [], ... .
func isTimeType(e ast.Expr, names importNames) bool {
	switch t := e.(type) {
	case *ast.StarExpr:
		return isTimeType(t.X, names)
	case *ast.ArrayType:
		return isTimeType(t.Elt, names)
	case *ast.Ellipsis:
		return isTimeType(t.Elt, names)
	}
	fn, ok := isPkgSel(e, names.time)
	return ok && fn == "Time"
}

func namesFixedInstant(fn *ast.FuncDecl, instants map[string]bool, names importNames) bool {
	if fn.Type.Params != nil {
		for _, p := range fn.Type.Params.List {
			if isTimeType(p.Type, names) {
				return true
			}
		}
	}
	if containsFixedInstant(fn.Body, names) {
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
	const head = "package d\n\nimport (\n\t\"time\"\n\n\t\"github.com/jonboulle/clockwork\"\n\t\"x/config\"\n)\n\nvar _ = time.Now\nvar _ = clockwork.NewRealClock\n"
	const fixedNowDecl = "var fixedNow = time.Date(2026, 8, 1, 0, 0, 0, 0, time.UTC)\n"
	cases := []struct {
		name string
		src  string
		want int
	}{
		{"#4418 shape: time.Date beside LoadDir",
			"func f() { config.LoadDir(\"d\", nil); _ = time.Date(2026, 7, 1, 0, 0, 0, 0, time.UTC) }\n", 1},
		{"#4418 shape: time.Time parameter",
			"func f(at time.Time) { config.LoadDir(\"d\", nil) }\n", 1},
		{"[]time.Time parameter",
			"func f(at []time.Time) { config.LoadDir(\"d\", nil) }\n", 1},
		{"...time.Time parameter",
			"func f(at ...time.Time) { config.LoadDir(\"d\", nil) }\n", 1},
		{"*time.Time parameter",
			"func f(at *time.Time) { config.LoadDir(\"d\", nil) }\n", 1},
		{"time.Unix",
			"func f() { config.LoadDir(\"d\", nil); _ = time.Unix(1, 0) }\n", 1},
		{"time.Parse of a built string, any layout",
			"func f(hm string) { config.LoadDir(\"d\", nil); _, _ = time.Parse(time.Kitchen, hm) }\n", 1},
		{"clockwork.NewFakeClock",
			"func f() { config.LoadDir(\"d\", nil); _ = clockwork.NewFakeClock() }\n", 1},
		{"package-level instant named in the function",
			"const scheduleAt = \"2026-07-01T03:00:00Z\"\nfunc f() { config.LoadDir(\"d\", nil); _ = scheduleAt }\n", 1},
		{"--at flag literal",
			"func f() { _ = []string{\"--at\", x}; config.LoadDirReport(\"d\", nil) }\nvar x string\n", 1},
		{"resolve at an instant inside a closure",
			"func f() { g := func() { c, _, _ := config.LoadDir(\"d\", nil); c.ResolveAt(n) }; g() }\nvar n time.Time\n", 1},
		{"unqualified in-package call",
			"func LoadDir(string, any) {}\nfunc f() { LoadDir(\"d\", nil); _ = time.Date(1, 1, 1, 0, 0, 0, 0, time.UTC) }\n", 1},
		{"scrape of a real-clock manager beside a fixed instant",
			"func f() { m := NewConfigManagerWithDebounce(\"d\", 0); m.Load(); NewThresholdCollector(m); _ = fixedNow }\n" + fixedNowDecl, 1},
		{"#4436 shape: scrape in one helper, fixed instant in another, one caller",
			"func scraped() { m := NewConfigManagerWithDebounce(\"d\", 0); m.Load(); reg.Gather() }\n" +
				"func shared() { c, _, _ := config.LoadDirAt(\"d\", nil, fixedNow); _ = c }\n" +
				"func TestX() { scraped(); shared() }\nvar reg interface{ Gather() }\n" + fixedNowDecl, 1},
		{"the same with the helper's clock set",
			"func scraped() { m := NewConfigManagerWithDebounce(\"d\", 0); m.SetClock(clockwork.NewFakeClockAt(fixedNow)); m.Load(); reg.Gather() }\n" +
				"func shared() { c, _, _ := config.LoadDirAt(\"d\", nil, fixedNow); _ = c }\n" +
				"func TestX() { scraped(); shared() }\nvar reg interface{ Gather() }\n" + fixedNowDecl, 0},
		{"real-clock manager scraped with no instant anywhere",
			"func f() { m := NewConfigManager(\"d\"); m.Load(); NewThresholdCollector(m) }\n", 0},
		{"real-clock manager never scraped (not guarded: read through GetConfig)",
			"func f() { m := NewConfigManager(\"d\"); m.Load(); _ = fixedNow }\n" + fixedNowDecl, 0},
		{"helper returning a wall-clock config, caller at an instant",
			"func load() (*config.ThresholdConfig, error) { c, _, err := config.LoadDir(\"d\", nil); return c, err }\n" +
				"func f() { c, _ := load(); c.ResolveAt(time.Unix(0, 0)) }\n", 1},
		{"helper returning a wall-clock config, caller with no instant",
			"func load() (*config.ThresholdConfig, error) { c, _, err := config.LoadDir(\"d\", nil); return c, err }\n" +
				"func f() { c, _ := load(); _ = c }\n", 0},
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
		{"time.Now is not a fixed instant",
			"func f() { config.LoadDir(\"d\", nil); _ = time.Now() }\n", 0},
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
	// An aliased import is read by its local name: `tm.Date` is time.Date,
	// and a package that merely happens to be called time is not.
	for _, tc := range []struct {
		name, src string
		want      int
	}{
		{"aliased time import",
			"package d\n\nimport (\n\ttm \"time\"\n\n\t\"x/config\"\n)\n\nfunc f() { config.LoadDir(\"d\", nil); _ = tm.Date(1, 1, 1, 0, 0, 0, 0, tm.UTC) }\n", 1},
		{"aliased time parameter",
			"package d\n\nimport (\n\ttm \"time\"\n\n\t\"x/config\"\n)\n\nfunc f(at tm.Time) { config.LoadDir(\"d\", nil) }\n", 1},
		{"a package named time that is not \"time\"",
			"package d\n\nimport (\n\ttime \"x/notime\"\n\n\t\"x/config\"\n)\n\nfunc f() { config.LoadDir(\"d\", nil); _ = time.Date(1) }\n", 0},
	} {
		root := t.TempDir()
		if err := os.WriteFile(filepath.Join(root, "a_test.go"), []byte(tc.src), 0o644); err != nil {
			t.Fatal(err)
		}
		got, _, err := scanWallClockLoads(root)
		if err != nil {
			t.Fatalf("%s: %v", tc.name, err)
		}
		if len(got) != tc.want {
			t.Errorf("%s: %d findings, want %d: %+v", tc.name, len(got), tc.want, got)
		}
	}
}
