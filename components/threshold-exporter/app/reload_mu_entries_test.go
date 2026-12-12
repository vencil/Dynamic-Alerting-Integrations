package main

// go/ast guard for reloadMu's contract (the field doc in config.go): it is
// taken only at the outermost reload entries. sync.Mutex is not reentrant and
// the reload internals call each other, so a Lock added lower down
// self-deadlocks on the path that reaches it from an entry — a path a test
// may not drive.

import (
	"go/ast"
	"go/parser"
	"go/token"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"testing"
)

// reloadMuEntries is every function of package main (non-test files) allowed
// to acquire reloadMu, and how.
var reloadMuEntries = map[string]string{
	"ConfigManager.fireDebounced":           "Lock",    // the debounced reload
	"ConfigManager.triggerDebouncedReload":  "Lock",    // window<=0: the synchronous reload
	"ConfigManager.tickSingleFile":          "Lock",    // single-file mode's watch tick
	"ConfigManager.detectChange":            "Lock",    // decode mode: the decode and walk of the mount
	"ConfigManager.retryFailedMergedHashes": "TryLock", // skips the round while a reload runs
}

func TestReloadMuTakenOnlyAtOutermostEntries(t *testing.T) {
	entries, err := os.ReadDir(".")
	if err != nil {
		t.Fatal(err)
	}
	fset := token.NewFileSet()
	found := map[string]map[string]bool{} // function → acquire methods seen
	var stray []string
	for _, e := range entries {
		name := e.Name()
		if e.IsDir() || !strings.HasSuffix(name, ".go") || strings.HasSuffix(name, "_test.go") {
			continue
		}
		f, err := parser.ParseFile(fset, filepath.Join(".", name), nil, parser.SkipObjectResolution)
		if err != nil {
			t.Fatalf("%s: %v", name, err)
		}
		if f.Name.Name != "main" {
			continue
		}
		var fn string
		ast.Inspect(f, func(n ast.Node) bool {
			switch d := n.(type) {
			case *ast.FuncDecl:
				fn = funcDeclName(d)
				return true
			case *ast.GenDecl:
				fn = ""
				return true
			}
			call, ok := n.(*ast.CallExpr)
			if !ok {
				return true
			}
			method, ok := reloadMuAcquire(call)
			if !ok {
				return true
			}
			where := fset.Position(call.Pos()).String()
			if fn == "" {
				stray = append(stray, where+": reloadMu."+method+" outside any function")
				return true
			}
			if found[fn] == nil {
				found[fn] = map[string]bool{}
			}
			found[fn][method] = true
			if want, ok := reloadMuEntries[fn]; !ok || want != method {
				stray = append(stray, where+": "+fn+" calls reloadMu."+method)
			}
			return true
		})
	}
	sort.Strings(stray)
	for _, s := range stray {
		t.Errorf("%s — reloadMu is taken only at the outermost reload entries (reloadMuEntries); "+
			"a lock lower down self-deadlocks when an entry reaches it", s)
	}
	for fn, method := range reloadMuEntries {
		if !found[fn][method] {
			t.Errorf("reloadMuEntries lists %s (%s), which no longer acquires reloadMu that way; drop or fix the entry", fn, method)
		}
	}
}

// reloadMuAcquire reports whether call is `<x>.reloadMu.Lock()` or
// `.TryLock()`, and which.
func reloadMuAcquire(call *ast.CallExpr) (string, bool) {
	sel, ok := call.Fun.(*ast.SelectorExpr)
	if !ok || (sel.Sel.Name != "Lock" && sel.Sel.Name != "TryLock") {
		return "", false
	}
	switch x := sel.X.(type) {
	case *ast.SelectorExpr:
		if x.Sel.Name == "reloadMu" {
			return sel.Sel.Name, true
		}
	case *ast.Ident:
		if x.Name == "reloadMu" {
			return sel.Sel.Name, true
		}
	}
	return "", false
}
