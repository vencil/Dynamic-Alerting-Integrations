package main

// source_contract_test.go — two promises the source makes in prose, held by
// go/ast so a change that breaks one turns red instead of drifting:
//
//   - a da-guard file whose comment says "NO SEMANTICS OF ITS OWN" or "NO
//     READING OF ITS OWN" reads no YAML and no file itself: it imports no
//     YAML package and calls no os.ReadFile, but for the exceptions listed
//     with their reason (noOwnReadingExceptions);
//   - the process-global logger is configured only from main() or
//     configureGlobalLog() (#2444): log.SetFlags / log.SetOutput in any
//     other function of a non-test file of this module is a run() that hands
//     every parallel test's output to every other.
//
// Seams: none — the sources parsed with go/parser.

import (
	"go/ast"
	"go/parser"
	"go/token"
	"io/fs"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"testing"
)

// noOwnReadingMarkers are the comment phrases that make the promise.
var noOwnReadingMarkers = []string{"NO SEMANTICS OF ITS OWN", "NO READING OF ITS OWN"}

// noOwnReadingFiles is every file that makes it today; one losing its marker
// (reworded, deleted) turns this red rather than dropping out of the check.
var noOwnReadingFiles = []string{
	"confd_mount.go", "effective.go", "key_refs.go", "key_spellings.go", "key_verdict.go",
	"key_verdict_day.go", "metric_labels.go", "served_values.go", "severity_dedup.go", "threshold_values.go",
}

// noOwnReadingExceptions: file → function allowed to call os.ReadFile, and why.
var noOwnReadingExceptions = map[string]map[string]string{
	"effective.go": {"readOverlay": "reads the caller's --overlay file and hands its bytes to config.EffectiveTreeWith unread"},
}

// importNames is the local name each import path of f is called by.
func importNames(f *ast.File) map[string]string {
	out := map[string]string{}
	for _, imp := range f.Imports {
		p, err := strconv.Unquote(imp.Path.Value)
		if err != nil {
			continue
		}
		name := filepath.Base(p)
		if imp.Name != nil {
			name = imp.Name.Name
		}
		out[p] = name
	}
	return out
}

// callsIn is every call pkg.fn in f (pkg the local name of an import), by
// the name of the top-level function holding it ("" outside one).
func callsIn(f *ast.File, pkg string, fns map[string]bool) map[string][]string {
	out := map[string][]string{}
	for _, d := range f.Decls {
		holder := ""
		if fd, ok := d.(*ast.FuncDecl); ok {
			holder = fd.Name.Name
		}
		ast.Inspect(d, func(n ast.Node) bool {
			call, ok := n.(*ast.CallExpr)
			if !ok {
				return true
			}
			sel, ok := call.Fun.(*ast.SelectorExpr)
			if !ok {
				return true
			}
			if x, ok := sel.X.(*ast.Ident); ok && x.Name == pkg && fns[sel.Sel.Name] {
				out[holder] = append(out[holder], pkg+"."+sel.Sel.Name)
			}
			return true
		})
	}
	return out
}

func TestNoOwnReadingFilesReadNoYAMLAndNoFile(t *testing.T) {
	t.Parallel()
	matches, err := filepath.Glob("*.go")
	if err != nil {
		t.Fatal(err)
	}
	var marked []string
	for _, name := range matches {
		if strings.HasSuffix(name, "_test.go") {
			continue
		}
		f, err := parser.ParseFile(token.NewFileSet(), name, nil, parser.ParseComments)
		if err != nil {
			t.Fatal(err)
		}
		isMarked := false
		for _, cg := range f.Comments {
			for _, m := range noOwnReadingMarkers {
				if strings.Contains(cg.Text(), m) {
					isMarked = true
				}
			}
		}
		if !isMarked {
			continue
		}
		marked = append(marked, name)
		imports := importNames(f)
		for p := range imports {
			if strings.Contains(strings.ToLower(p), "yaml") {
				t.Errorf("%s says it reads nothing of its own but imports %q", name, p)
			}
		}
		if osName, ok := imports["os"]; ok {
			for holder, calls := range callsIn(f, osName, map[string]bool{"ReadFile": true}) {
				if _, ok := noOwnReadingExceptions[name][holder]; ok {
					continue
				}
				t.Errorf("%s says it reads nothing of its own but %s calls %s", name, holder, strings.Join(calls, ", "))
			}
		}
	}
	sort.Strings(marked)
	for _, want := range noOwnReadingFiles {
		if _, found := sort.Find(len(marked), func(i int) int { return strings.Compare(want, marked[i]) }); !found {
			t.Errorf("%s no longer carries a %q marker: update noOwnReadingFiles if it now reads on its own", want, noOwnReadingMarkers)
		}
	}
}

// globalLogConfigurers are the only functions that may configure the
// process-global logger.
var globalLogConfigurers = map[string]bool{"main": true, "configureGlobalLog": true}

func TestGlobalLoggerIsConfiguredOnlyFromMain(t *testing.T) {
	t.Parallel()
	root, err := filepath.Abs(filepath.Join("..", ".."))
	if err != nil {
		t.Fatal(err)
	}
	if _, err := os.Stat(filepath.Join(root, "go.mod")); err != nil {
		t.Fatalf("module root %s: %v", root, err)
	}
	scanned := 0
	err = filepath.WalkDir(root, func(p string, d fs.DirEntry, err error) error {
		if err != nil {
			return err
		}
		if d.IsDir() {
			if p != root && (d.Name() == "testdata" || d.Name() == "third_party" ||
				strings.HasPrefix(d.Name(), ".") || strings.HasPrefix(d.Name(), "_")) {
				return filepath.SkipDir
			}
			return nil
		}
		if !strings.HasSuffix(p, ".go") || strings.HasSuffix(p, "_test.go") {
			return nil
		}
		f, err := parser.ParseFile(token.NewFileSet(), p, nil, 0)
		if err != nil {
			return err
		}
		scanned++
		logName, ok := importNames(f)["log"]
		if !ok {
			return nil
		}
		rel, _ := filepath.Rel(root, p)
		for holder, calls := range callsIn(f, logName, map[string]bool{"SetFlags": true, "SetOutput": true}) {
			if !globalLogConfigurers[holder] {
				t.Errorf("%s: %s calls %s; only main() or configureGlobalLog() may configure the global logger (#2444)",
					filepath.ToSlash(rel), holder, strings.Join(calls, ", "))
			}
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
	if scanned == 0 {
		t.Fatal("no Go source scanned")
	}
}
