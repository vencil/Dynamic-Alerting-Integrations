package gitops

import (
	"bufio"
	"go/types"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"testing"

	"golang.org/x/tools/go/packages"
)

// writerTestOnlyGroup is the group of tests/ops/tenant_api_deadcode_allowlist.txt
// that lists the exported Writer methods production code never uses.
const writerTestOnlyGroup = "[writer-test-only]"

// TestWriterMethodsWithoutProductionUse: deadcode cannot see an unused method
// of Writer — the type is converted to an interface, so every method counts as
// reachable. This test resolves every use in the module's production code
// (go/types, so a Write on an http.ResponseWriter is not a Write on Writer)
// and requires the exported Writer methods with none to be exactly the
// [writer-test-only] group of the deadcode allowlist. A method counts as used
// when production code selects it on a Writer, or calls the method of that
// name on an interface whose methods Writer has (how handler reaches it).
func TestWriterMethodsWithoutProductionUse(t *testing.T) {
	if testing.Short() {
		t.Skip("loads and type-checks the whole module")
	}
	t.Parallel()
	moduleDir, err := filepath.Abs(filepath.Join("..", ".."))
	if err != nil {
		t.Fatal(err)
	}
	unused := writerMethodsWithoutProductionUse(t, moduleDir)

	listPath := filepath.Join(moduleDir, "..", "..", "tests", "ops", "tenant_api_deadcode_allowlist.txt")
	listed := listedWriterMethods(t, listPath)

	var missing, stale []string
	for m := range unused {
		if !listed[m] {
			missing = append(missing, m)
		}
	}
	for m := range listed {
		if !unused[m] {
			stale = append(stale, m)
		}
	}
	sort.Strings(missing)
	sort.Strings(stale)
	if len(missing) > 0 {
		t.Errorf("exported Writer methods production code never uses, not under %s in %s: %s — delete them, or list them there",
			writerTestOnlyGroup, listPath, strings.Join(missing, ", "))
	}
	if len(stale) > 0 {
		t.Errorf("%s in %s names methods production code now uses (or that are gone): %s — delete those lines (the list only shrinks)",
			writerTestOnlyGroup, listPath, strings.Join(stale, ", "))
	}
}

func writerMethodsWithoutProductionUse(t *testing.T, moduleDir string) map[string]bool {
	t.Helper()
	cfg := &packages.Config{
		Mode: packages.NeedName | packages.NeedFiles | packages.NeedSyntax |
			packages.NeedTypes | packages.NeedTypesInfo,
		Dir: moduleDir,
		// The tag tenant-api's .golangci.yml enrols, so its files are read too.
		BuildFlags: []string{"-tags=forge_e2e"},
	}
	pkgs, err := packages.Load(cfg, "./...")
	if err != nil {
		t.Fatalf("loading tenant-api: %v", err)
	}
	const gitopsPath = "github.com/vencil/tenant-api/internal/gitops"

	// name → signature, written with package paths so it compares across
	// packages that each type-checked their own copy of an import.
	exported := map[string]string{}
	for _, p := range pkgs {
		for _, e := range p.Errors {
			t.Errorf("%s: %v", p.ID, e)
		}
		if p.PkgPath != gitopsPath || p.Types == nil {
			continue
		}
		tn, ok := p.Types.Scope().Lookup("Writer").(*types.TypeName)
		if !ok {
			t.Fatal("internal/gitops declares no type Writer")
		}
		ms := types.NewMethodSet(types.NewPointer(tn.Type()))
		for i := 0; i < ms.Len(); i++ {
			if f, ok := ms.At(i).Obj().(*types.Func); ok && f.Exported() {
				exported[f.Name()] = sigString(f)
			}
		}
	}
	if len(exported) == 0 {
		t.Fatal("found no exported Writer method: the package was not loaded")
	}

	used := map[string]bool{}
	for _, p := range pkgs {
		if p.TypesInfo == nil {
			continue
		}
		for _, obj := range p.TypesInfo.Uses {
			f, ok := obj.(*types.Func)
			if !ok || exported[f.Name()] == "" {
				continue
			}
			sig, ok := f.Type().(*types.Signature)
			if !ok || sig.Recv() == nil {
				continue
			}
			recv := sig.Recv().Type()
			if ptr, ok := recv.(*types.Pointer); ok {
				recv = ptr.Elem()
			}
			switch rt := recv.(type) {
			case *types.Named:
				if o := rt.Obj(); o.Pkg() != nil && o.Pkg().Path() == gitopsPath && o.Name() == "Writer" {
					used[f.Name()] = true
				} else if iface, ok := rt.Underlying().(*types.Interface); ok && writerHasAll(iface, exported) {
					used[f.Name()] = true
				}
			case *types.Interface:
				if writerHasAll(rt, exported) {
					used[f.Name()] = true
				}
			}
		}
	}
	unused := map[string]bool{}
	for m := range exported {
		if !used[m] {
			unused[m] = true
		}
	}
	return unused
}

// writerHasAll: every method of iface is an exported Writer method of the
// same name and signature — the interface is one Writer can be behind (an
// io.Writer's Write is not Writer.Write).
func writerHasAll(iface *types.Interface, writer map[string]string) bool {
	if iface.NumMethods() == 0 {
		return false
	}
	for i := 0; i < iface.NumMethods(); i++ {
		m := iface.Method(i)
		if want, ok := writer[m.Name()]; !ok || want != sigString(m) {
			return false
		}
	}
	return true
}

// sigString is f's signature without its receiver, every type qualified by
// its package path.
func sigString(f *types.Func) string {
	sig := f.Type().(*types.Signature)
	return types.TypeString(types.NewSignatureType(nil, nil, nil, sig.Params(), sig.Results(), sig.Variadic()),
		func(p *types.Package) string { return p.Path() })
}

func listedWriterMethods(t *testing.T, path string) map[string]bool {
	t.Helper()
	f, err := os.Open(path)
	if err != nil {
		t.Fatal(err)
	}
	defer f.Close()
	listed := map[string]bool{}
	in := false
	sc := bufio.NewScanner(f)
	for sc.Scan() {
		line := strings.TrimSpace(sc.Text())
		switch {
		case line == "" || strings.HasPrefix(line, "#"):
		case strings.HasPrefix(line, "["):
			in = strings.HasPrefix(line, writerTestOnlyGroup+" ")
		case in:
			pkg, fn, ok := strings.Cut(line, " ")
			if !ok || pkg != "internal/gitops" || !strings.HasPrefix(fn, "Writer.") {
				t.Fatalf("%s: %q under %s is not `internal/gitops Writer.<Method>`", path, line, writerTestOnlyGroup)
			}
			listed[strings.TrimPrefix(fn, "Writer.")] = true
		}
	}
	if err := sc.Err(); err != nil {
		t.Fatal(err)
	}
	return listed
}
