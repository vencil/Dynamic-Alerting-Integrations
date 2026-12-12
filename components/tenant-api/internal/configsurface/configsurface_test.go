// Package configsurface holds the list of the threshold-exporter pkg/config
// names tenant-api uses, and the test that keeps the list equal to the code
// (#4741).
package configsurface

// tenant-api reaches the exporter's pkg/config through go.mod's replace of
// ../threshold-exporter/app: every name it uses there is a name the exporter
// cannot rename, unexport or move without breaking this module. The list in
// testdata/pkgconfig_symbols.txt is that contract, written down:
//
//	[prod]  the package-level names production code uses
//	[test]  the names only tests use
//
// The test loads every package of the module, its tests and the forge_e2e
// files included, with go/packages and type information, and collects each
// use of a package-level object of pkg/config — by object, not by the
// spelling of a selector, so the import alias and a local variable that
// shadows it do not matter. It fails when the code uses a name the list does
// not hold (a new dependency on the exporter is a decision: add the line in
// the same change), and when the list holds a name the code no longer uses in
// that section (delete it, or move it between sections). Production and tests
// are listed apart because a test's use is cheaper to change: a name that
// moves from test-only to production use shows up as a change to [prod].

import (
	"bufio"
	"os"
	"sort"
	"strings"
	"testing"

	"golang.org/x/tools/go/packages"
)

const (
	pkgConfigPath   = "github.com/vencil/threshold-exporter/pkg/config"
	symbolsListFile = "testdata/pkgconfig_symbols.txt"
)

func TestPkgConfigSymbolsMatchList(t *testing.T) {
	prod, test := pkgConfigUses(t, "../..")
	listed := readSymbolList(t, symbolsListFile)

	testOnly := map[string]string{}
	for name, site := range test {
		if _, ok := prod[name]; !ok {
			testOnly[name] = site
		}
	}
	check := func(section string, used, other map[string]string) {
		for _, name := range sortedKeys(used) {
			if !listed[section][name] {
				t.Errorf("[%s] %s is used (%s) but not listed: tenant-api now depends on one more name of "+
					"pkg/config — add it under [%s] in %s, in the same change (#4741)",
					section, name, used[name], section, symbolsListFile)
			}
		}
		for _, name := range sortedKeys(listed[section]) {
			if _, ok := used[name]; ok {
				continue
			}
			hint := "no code of tenant-api uses it any more: delete the line"
			if _, ok := other[name]; ok {
				hint = "it is used only by the other section's code now: move the line"
			}
			t.Errorf("[%s] %s is listed but not used there: %s (%s)", section, name, hint, symbolsListFile)
		}
	}
	check("prod", prod, testOnly)
	check("test", testOnly, prod)
	t.Logf("tenant-api uses %d names of pkg/config in production code and %d more only in tests",
		len(prod), len(testOnly))
}

// pkgConfigUses returns, per name of a package-level object of pkg/config,
// the first place production code (prod) and test code (test) uses it.
func pkgConfigUses(t *testing.T, moduleDir string) (prod, test map[string]string) {
	t.Helper()
	cfg := &packages.Config{
		Mode: packages.NeedName | packages.NeedFiles | packages.NeedSyntax |
			packages.NeedTypes | packages.NeedTypesInfo,
		Dir:   moduleDir,
		Tests: true,
		// The tag tenant-api's .golangci.yml enrols, so its files are read too.
		BuildFlags: []string{"-tags=forge_e2e"},
	}
	pkgs, err := packages.Load(cfg, "./...")
	if err != nil {
		t.Fatalf("loading tenant-api: %v", err)
	}
	prod, test = map[string]string{}, map[string]string{}
	imported := false
	for _, p := range pkgs {
		for _, e := range p.Errors {
			t.Errorf("%s: %v", p.ID, e)
		}
		if p.TypesInfo == nil {
			continue
		}
		for id, obj := range p.TypesInfo.Uses {
			if obj.Pkg() == nil || obj.Pkg().Path() != pkgConfigPath {
				continue
			}
			imported = true
			if obj.Parent() != obj.Pkg().Scope() {
				continue // a method, a field: reached through a value, not named
			}
			pos := p.Fset.Position(id.Pos())
			into := prod
			if strings.HasSuffix(pos.Filename, "_test.go") {
				into = test
			}
			site := pos.String()
			if prev, ok := into[obj.Name()]; !ok || site < prev {
				into[obj.Name()] = site
			}
		}
	}
	if t.Failed() {
		t.FailNow() // a package that did not load: its uses are missing
	}
	if !imported || len(prod) == 0 {
		t.Fatalf("harness: no use of %s found in %d loaded packages", pkgConfigPath, len(pkgs))
	}
	return prod, test
}

// readSymbolList reads the [prod] and [test] sections: one name a line,
// sorted, each name in one section only; `#` starts a comment line.
func readSymbolList(t *testing.T, path string) map[string]map[string]bool {
	t.Helper()
	fh, err := os.Open(path)
	if err != nil {
		t.Fatal(err)
	}
	defer fh.Close()
	out := map[string]map[string]bool{"prod": {}, "test": {}}
	section, prev := "", ""
	sc := bufio.NewScanner(fh)
	for n := 1; sc.Scan(); n++ {
		line := sc.Text()
		switch {
		case line == "" || strings.HasPrefix(line, "#"):
			continue
		case line == "[prod]" || line == "[test]":
			section, prev = strings.Trim(line, "[]"), ""
			continue
		case section == "":
			t.Errorf("%s:%d: %q comes before any [prod] / [test] header", path, n, line)
			continue
		case strings.TrimSpace(line) != line || strings.ContainsAny(line, " \t.[]"):
			t.Errorf("%s:%d: %q is not a package-level name", path, n, line)
			continue
		}
		if out["prod"][line] || out["test"][line] {
			t.Errorf("%s:%d: %s is listed twice", path, n, line)
		}
		if line < prev {
			t.Errorf("%s:%d: %s is out of order (after %s): keep each section sorted", path, n, line, prev)
		}
		prev = line
		out[section][line] = true
	}
	if err := sc.Err(); err != nil {
		t.Fatal(err)
	}
	return out
}

func sortedKeys[V any](m map[string]V) []string {
	out := make([]string, 0, len(m))
	for k := range m {
		out = append(out, k)
	}
	sort.Strings(out)
	return out
}
