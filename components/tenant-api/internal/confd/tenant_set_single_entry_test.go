package confd

import (
	"go/ast"
	"go/parser"
	"go/token"
	"io/fs"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

// #4609: "which tenants does conf.d hold" has ONE answer in tenant-api, the
// exporter's (cfg.TreeScan.TenantSet), reached through two entries only —
// ScanTenants (a cold walk) and gitops.Writer.Tenants (the Writer's bounded
// walk). Before it, the fleet checks counted root FILE NAMES, so a tenant in
// a subdirectory or a shared file was missing from the empty-fleet guards and
// the orphan detector, and `team-a-pair.yaml` got an AccountID.
//
// Pinned structurally over every production file of the module:
//
//   - `.TenantIDs` (a walked file's declarations) is read nowhere: a loop
//     over it is a second tenant set;
//   - `.TenantSet` is called only by the two entries;
//   - ListTenantFiles — the root files NAMED for a tenant, which is not the
//     tenant set — is called only where a file name is the question, each
//     with its reason below. A new caller must argue its case here.
var listTenantFilesCallers = map[string]string{
	"internal/confd/resolve.go":       "the write plane addresses a tenant by its root file's name, and must still find a file that no longer parses to repair it (#1680)",
	"internal/handler/tenant_list.go": "GET /tenants lists every root tenant file by its name — the files the write plane addresses, a broken one included so it can be repaired (#1680) — beside the tenant set (#4623)",
	"internal/statemigrate/import.go": "the legacy conf.d/_federation/<id>.yaml subset files are named for their tenant; they are not conf.d's tenants",
}

var tenantSetCallers = map[string]bool{
	"internal/confd/enumerate.go":         true,
	"internal/gitops/writer_effective.go": true,
}

func TestTenantSet_OneEntry(t *testing.T) {
	t.Parallel()
	root, err := filepath.Abs("../..")
	if err != nil {
		t.Fatal(err)
	}
	if _, err := os.Stat(filepath.Join(root, "go.mod")); err != nil {
		t.Fatalf("module root not at %s: %v", root, err)
	}
	fset := token.NewFileSet()
	parsed := 0
	seenList := map[string]bool{}
	err = filepath.WalkDir(root, func(p string, d fs.DirEntry, err error) error {
		if err != nil {
			return err
		}
		if d.IsDir() {
			if name := d.Name(); name == "testdata" || (strings.HasPrefix(name, ".") && p != root) {
				return filepath.SkipDir
			}
			return nil
		}
		if !strings.HasSuffix(p, ".go") || strings.HasSuffix(p, "_test.go") {
			return nil
		}
		rel, _ := filepath.Rel(root, p)
		rel = filepath.ToSlash(rel)
		src, err := os.ReadFile(p)
		if err != nil {
			return err
		}
		f, err := parser.ParseFile(fset, p, src, 0)
		if err != nil {
			t.Errorf("%s: %v (cannot check it)", rel, err)
			return nil
		}
		parsed++
		ast.Inspect(f, func(n ast.Node) bool {
			var name string
			switch n := n.(type) {
			case *ast.SelectorExpr:
				switch n.Sel.Name {
				case "TenantIDs":
					name = n.Sel.Name // the field, read or written
				case "TenantSet":
					if x, ok := n.X.(*ast.Ident); ok && x.Name == "cfg" {
						return true // the type cfg.TenantSet, not the method
					}
					name = n.Sel.Name // the method, called or taken as a value
				}
			case *ast.Ident:
				if n.Name == "ListTenantFiles" {
					// Called or taken as a value, qualified (the Sel of a
					// selector is this Ident too) or not, the declaration
					// included (enumerate.go is exempt below).
					name = n.Name
				}
			default:
				return true
			}
			pos := fset.Position(n.Pos())
			switch name {
			case "TenantIDs":
				t.Errorf("%s:%d: reads a walked file's TenantIDs — a second tenant set; use confd.TenantsFunc (#4609)", rel, pos.Line)
			case "TenantSet":
				if !tenantSetCallers[rel] {
					t.Errorf("%s:%d: uses TenantSet outside confd.ScanTenants / gitops.Writer.Tenants; take a confd.TenantsFunc (#4609)", rel, pos.Line)
				}
			case "ListTenantFiles":
				if _, ok := listTenantFilesCallers[rel]; ok {
					seenList[rel] = true
				} else if rel != "internal/confd/enumerate.go" {
					t.Errorf("%s:%d: uses ListTenantFiles — root file names, not the tenant set; use confd.TenantsFunc, or add the file to listTenantFilesCallers with its reason (#4609)", rel, pos.Line)
				}
			}
			return true
		})
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
	if parsed < 50 {
		t.Fatalf("parsed %d production files under %s: the walk measured too little", parsed, root)
	}
	for rel := range listTenantFilesCallers {
		if !seenList[rel] {
			t.Errorf("listTenantFilesCallers names %s, which no longer calls ListTenantFiles: drop it", rel)
		}
	}
}
