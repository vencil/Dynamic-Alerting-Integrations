package main

// Code outside the settings table reads no tenant-api variable: internal/**
// gets its settings from main (D6), and cmd/server reads them through the
// table (settings.go), never with its own os.Getenv. A call to os.Getenv,
// os.LookupEnv or syscall.Getenv whose name is a TA_* or TENANT_API_* string
// literal (or a concatenation starting with one) in a non-test file of this
// module fails.
//
// NOT COVERED: a name built any other way (a variable, fmt.Sprintf). The table
// reads through s.Env, which this check cannot tell from such a name, so it
// does not try.

import (
	"go/ast"
	"go/parser"
	"go/token"
	"io/fs"
	"path/filepath"
	"strconv"
	"strings"
	"testing"
)

// envReaders are the calls that read one environment variable by name.
var envReaders = map[string]bool{"os.Getenv": true, "os.LookupEnv": true, "syscall.Getenv": true}

// envReadsOfSettings returns "pos: name" for every read of a TA_* or
// TENANT_API_* variable by literal name in src.
func envReadsOfSettings(fset *token.FileSet, f *ast.File) []string {
	var out []string
	ast.Inspect(f, func(n ast.Node) bool {
		call, ok := n.(*ast.CallExpr)
		if !ok || len(call.Args) == 0 {
			return true
		}
		sel, ok := call.Fun.(*ast.SelectorExpr)
		if !ok {
			return true
		}
		pkg, ok := sel.X.(*ast.Ident)
		if !ok || !envReaders[pkg.Name+"."+sel.Sel.Name] {
			return true
		}
		arg := call.Args[0]
		for {
			be, ok := arg.(*ast.BinaryExpr)
			if !ok {
				break
			}
			arg = be.X
		}
		lit, ok := arg.(*ast.BasicLit)
		if !ok || lit.Kind != token.STRING {
			return true
		}
		name, err := strconv.Unquote(lit.Value)
		if err == nil && (strings.HasPrefix(name, "TA_") || strings.HasPrefix(name, "TENANT_API_")) {
			out = append(out, fset.Position(call.Pos()).String()+": "+name)
		}
		return true
	})
	return out
}

func TestNoSettingIsReadOutsideTheTable(t *testing.T) {
	t.Parallel()
	fset := token.NewFileSet()
	files := 0
	for _, root := range []string{".", filepath.Join("..", "..", "internal"), ".."} {
		err := filepath.WalkDir(root, func(path string, d fs.DirEntry, err error) error {
			if err != nil {
				return err
			}
			if d.IsDir() {
				if d.Name() == "testdata" || (root == ".." && path != ".." && filepath.Base(path) == "server") {
					return filepath.SkipDir
				}
				return nil
			}
			if !strings.HasSuffix(path, ".go") || strings.HasSuffix(path, "_test.go") {
				return nil
			}
			f, err := parser.ParseFile(fset, path, nil, 0)
			if err != nil {
				return err
			}
			files++
			for _, r := range envReadsOfSettings(fset, f) {
				t.Errorf("%s: read it through the settings table (cmd/server/settings.go) and hand it to the code that needs it", r)
			}
			return nil
		})
		if err != nil {
			t.Fatal(err)
		}
	}
	if files < 100 {
		t.Fatalf("only %d files scanned: the walk is broken", files)
	}
}

// The check catches the shapes it claims to.
func TestEnvReadsOfSettings_Catches(t *testing.T) {
	t.Parallel()
	src := `package p
import ("os"; "syscall")
func f(x string) {
	_ = os.Getenv("TA_X")
	_, _ = os.LookupEnv("TENANT_API_Y")
	_, _ = syscall.Getenv("TA_Z")
	_ = os.Getenv("TA_" + x)
	_ = os.Getenv("HOME")
	_ = os.Getenv(x)
}`
	fset := token.NewFileSet()
	f, err := parser.ParseFile(fset, "p.go", src, 0)
	if err != nil {
		t.Fatal(err)
	}
	got := envReadsOfSettings(fset, f)
	if len(got) != 4 {
		t.Fatalf("caught %d reads, want 4: %v", len(got), got)
	}
}
