package config

// layer_direction_test.go — every source file of this package says which
// layer it belongs to, and a reference may point down the layers or across
// one, not up.
//
// The layers, low to high, are value < scan < merge < view:
//
//	value  the value grammar, the key registries and the generated tables
//	scan   reading the conf.d tree: sources, special files, the tree walk
//	merge  building a tenant's config from the layers of the tree
//	view   what is served, resolved, simulated or reported from that config,
//	       and the load entry points (loaddir.go) that run scan and merge
//
// A file declares its layer in a line of its own above the package clause,
// apart from any package doc:
//
//	//config:layer scan
//
//	package config
//
// The generated files get theirs from their generator.
//
// The package is type-checked with go/types (the source importer:
// golang.org/x/tools is not a dependency of this module). Every use of a
// package-level object of this package becomes an edge from the top-level
// declaration it sits in to the object it names. A method counts as part of
// its receiver type, on both ends, and so does a field of a struct type, so a
// method of T written in another file is in T's layer, not that file's. An
// edge whose source is in a lower layer than its target is upward. Each
// upward edge that exists today is listed in
// testdata/layer_upward_edges.txt as `source -> target`, sorted, one a line,
// and the list only shrinks: a new upward edge fails, and so does a listed
// edge that no longer exists (delete its line).
//
// The test also logs, for each layer, the counts a physical split of that
// layer into its own package would face (see logLayerSplitCost), and whether
// they meet the split trigger (layerSplitExportBudget).

import (
	"bufio"
	"fmt"
	"go/ast"
	"go/importer"
	"go/parser"
	"go/token"
	"go/types"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strings"
	"testing"
)

// configLayers are the layers, low to high.
var configLayers = []string{"value", "scan", "merge", "view"}

const layerUpwardEdgesFile = "testdata/layer_upward_edges.txt"

var layerDirective = regexp.MustCompile(`^//config:layer(?:\s+(\S*))?\s*$`)

// layerEdge is one reference between two top-level declarations of the
// package: src uses dst. Names are "f", "T" or "T.m" (a method or a field
// of T); srcNode / dstNode are the declarations that carry the layer (T for
// "T.m").
type layerEdge struct {
	src, dst         string
	srcNode, dstNode string
}

type layerGraph struct {
	fileLayer map[string]int     // file base name -> layer index
	nodeFile  map[string]string  // node -> file that declares it
	edges     map[layerEdge]bool // cross-node edges, deduplicated
	exported  map[string]bool    // name ("f", "T.m") -> exported
	misplaced []string           // methods written outside their receiver type's layer
	files     int
}

func (g *layerGraph) layerOf(node string) int { return g.fileLayer[g.nodeFile[node]] }

func TestPkgConfigLayerDirection(t *testing.T) {
	t.Parallel()
	g := loadLayerGraph(t, ".")

	allowed := readLayerUpwardEdges(t, layerUpwardEdgesFile)
	got := map[string]bool{}
	for e := range g.edges {
		if g.layerOf(e.srcNode) < g.layerOf(e.dstNode) {
			got[e.src+" -> "+e.dst] = true
		}
	}
	var newEdges, stale []string
	for k := range got {
		if !allowed[k] {
			newEdges = append(newEdges, k)
		}
	}
	for k := range allowed {
		if !got[k] {
			stale = append(stale, k)
		}
	}
	sort.Strings(newEdges)
	sort.Strings(stale)
	for _, k := range newEdges {
		src, dst, _ := strings.Cut(k, " -> ")
		t.Errorf("NEW upward reference %s: %s (%s, layer %s) uses %s (%s, layer %s). A layer may use "+
			"its own layer and the ones below it (%s); move the declaration, or the code that "+
			"needs it, so the reference points down (#4741)", k,
			src, g.nodeFile[nodeOf(src)], configLayers[g.layerOf(nodeOf(src))],
			dst, g.nodeFile[nodeOf(dst)], configLayers[g.layerOf(nodeOf(dst))],
			strings.Join(configLayers, " < "))
	}
	for _, k := range stale {
		t.Errorf("STALE entry %q in %s: that upward reference is gone — delete the line (the list only shrinks)",
			k, layerUpwardEdgesFile)
	}

	t.Logf("type-checked %d files: %d cross-declaration edges, %d upward (%d listed)",
		g.files, len(g.edges), len(got), len(allowed))
	logLayerSplitCost(t, g)
}

// nodeOf is the declaration that carries the layer of a name: T for "T.m".
func nodeOf(name string) string {
	node, _, _ := strings.Cut(name, ".")
	return node
}

// layerSplitExportBudget is the split trigger's export budget: a
// layer is worth moving into a package of its own once no upward edge leaves
// or enters it and at most this many unexported names, on both sides of the
// cut together, would have to be exported.
const layerSplitExportBudget = 10

// logLayerSplitCost logs, per layer, what moving that layer into a package
// of its own would cost today: the upward edges leaving
// it and entering it, and the unexported names on either side of the cut
// that would have to be exported (a name of the layer used from outside it,
// a name outside used from it).
func logLayerSplitCost(t *testing.T, g *layerGraph) {
	t.Helper()
	files := make([]int, len(configLayers))
	for _, l := range g.fileLayer {
		files[l]++
	}
	for l, name := range configLayers {
		upOut, upIn := 0, 0
		own, other := map[string]bool{}, map[string]bool{}
		for e := range g.edges {
			sl, dl := g.layerOf(e.srcNode), g.layerOf(e.dstNode)
			if sl < dl && sl == l {
				upOut++
			}
			if sl < dl && dl == l {
				upIn++
			}
			switch {
			case sl != l && dl == l && !g.exported[e.dst]:
				own[e.dst] = true
			case sl == l && dl != l && !g.exported[e.dst]:
				other[e.dst] = true
			}
		}
		ready := upOut == 0 && upIn == 0 && len(own)+len(other) <= layerSplitExportBudget
		t.Logf("layer %-5s %2d files: upward edges out %3d, in %3d; to split it out, export %3d of its "+
			"unexported names and %3d of the other layers'; meets the split trigger: %t",
			name, files[l], upOut, upIn, len(own), len(other), ready)
	}
	if len(g.misplaced) > 0 {
		t.Logf("%d methods sit in a file of another layer than their receiver type (counted in the type's layer)",
			len(g.misplaced))
	}
}

// loadLayerGraph parses and type-checks the non-test files of the package in
// dir and builds the reference graph between its top-level declarations.
func loadLayerGraph(t *testing.T, dir string) *layerGraph {
	t.Helper()
	fset := token.NewFileSet()
	entries, err := os.ReadDir(dir)
	if err != nil {
		t.Fatal(err)
	}
	g := &layerGraph{
		fileLayer: map[string]int{},
		nodeFile:  map[string]string{},
		edges:     map[layerEdge]bool{},
		exported:  map[string]bool{},
	}
	var files []*ast.File
	for _, e := range entries {
		name := e.Name()
		if e.IsDir() || !strings.HasSuffix(name, ".go") || strings.HasSuffix(name, "_test.go") {
			continue
		}
		f, err := parser.ParseFile(fset, filepath.Join(dir, name), nil, parser.ParseComments)
		if err != nil {
			t.Fatal(err)
		}
		if f.Name.Name != "config" {
			continue
		}
		files = append(files, f)
		if l, msg := fileLayerOf(f); msg != "" {
			t.Errorf("%s: %s", name, msg)
		} else {
			g.fileLayer[name] = l
		}
	}
	g.files = len(files)
	if g.files < 20 {
		t.Fatalf("harness: only %d source files of package config read in %q", g.files, dir)
	}
	if t.Failed() {
		t.FailNow() // a file without a layer: the graph below would be read against a partial map
	}

	info := &types.Info{
		Uses: map[*ast.Ident]types.Object{},
		Defs: map[*ast.Ident]types.Object{},
	}
	conf := types.Config{Importer: importer.ForCompiler(fset, "source", nil)}
	pkg, err := conf.Check("github.com/vencil/threshold-exporter/pkg/config", fset, files, info)
	if err != nil {
		t.Fatalf("type-checking package config: %v", err)
	}
	scope := pkg.Scope()
	fileOf := func(p token.Pos) string { return filepath.Base(fset.Position(p).Filename) }

	// The owner of every field of a package-level struct type, nested
	// anonymous structs included. Only a type whose own declaration is a
	// struct literal owns fields: `type A B` and `type A = B` share B's
	// *types.Struct, and must not take B's fields over.
	structLit := map[string]bool{}
	for _, f := range files {
		for _, d := range f.Decls {
			gd, ok := d.(*ast.GenDecl)
			if !ok {
				continue
			}
			for _, sp := range gd.Specs {
				if ts, ok := sp.(*ast.TypeSpec); ok && !ts.Assign.IsValid() {
					if _, ok := ts.Type.(*ast.StructType); ok {
						structLit[ts.Name.Name] = true
					}
				}
			}
		}
	}
	fieldOwner := map[*types.Var]string{}
	var walkFields func(owner string, typ types.Type)
	walkFields = func(owner string, typ types.Type) {
		st, ok := typ.(*types.Struct)
		if !ok {
			return
		}
		for i := 0; i < st.NumFields(); i++ {
			f := st.Field(i)
			if _, taken := fieldOwner[f]; !taken {
				fieldOwner[f] = owner
			}
			walkFields(owner, f.Type())
		}
	}
	for _, name := range scope.Names() {
		obj := scope.Lookup(name)
		g.nodeFile[name] = fileOf(obj.Pos())
		g.exported[name] = obj.Exported()
		if tn, ok := obj.(*types.TypeName); ok && !tn.IsAlias() && structLit[name] {
			walkFields(name, tn.Type().Underlying())
		}
	}

	// target names a use: "" when it is not a package-level object of this
	// package (or a method / field of one).
	target := func(obj types.Object) string {
		if obj == nil || obj.Pkg() != pkg {
			return ""
		}
		switch o := obj.(type) {
		case *types.Func:
			o = o.Origin()
			if recv := receiverTypeName(o); recv != "" {
				g.exported[recv+"."+o.Name()] = o.Exported()
				return recv + "." + o.Name()
			}
		case *types.Var:
			if o.IsField() {
				owner, ok := fieldOwner[o.Origin()]
				if !ok {
					return "" // a field of a type local to a function
				}
				g.exported[owner+"."+o.Name()] = o.Exported()
				return owner + "." + o.Name()
			}
		}
		if scope.Lookup(obj.Name()) != obj {
			return "" // local to a function
		}
		return obj.Name()
	}

	// recvOf names a method's receiver type the way target does — through
	// go/types, so an alias or a parenthesised receiver resolves to the
	// declared type on both ends of an edge.
	recvOf := func(fd *ast.FuncDecl) string {
		fn, ok := info.Defs[fd.Name].(*types.Func)
		if !ok {
			t.Fatalf("%s: method %s has no *types.Func", fset.Position(fd.Pos()), fd.Name.Name)
		}
		recv := receiverTypeName(fn.Origin())
		if recv == "" {
			t.Fatalf("%s: method %s: receiver is not a named type of the package", fset.Position(fd.Pos()), fd.Name.Name)
		}
		return recv
	}
	for _, f := range files {
		base := fileOf(f.Pos())
		for _, d := range f.Decls {
			for _, src := range declSources(d, base, recvOf) {
				node := nodeOf(src.name)
				if _, ok := g.nodeFile[node]; !ok {
					g.nodeFile[node] = base // init, "_": declared nowhere else
				}
				if strings.Contains(src.name, ".") && g.nodeFile[node] != base &&
					g.fileLayer[g.nodeFile[node]] != g.fileLayer[base] {
					g.misplaced = append(g.misplaced, src.name+" in "+base)
				}
				ast.Inspect(src.node, func(n ast.Node) bool {
					id, ok := n.(*ast.Ident)
					if !ok {
						return true
					}
					dst := target(info.Uses[id])
					if dst == "" || nodeOf(dst) == node {
						return true
					}
					g.edges[layerEdge{src: src.name, dst: dst, srcNode: node, dstNode: nodeOf(dst)}] = true
					return true
				})
			}
		}
	}
	if len(g.edges) == 0 {
		t.Fatal("harness: no reference between declarations found")
	}
	return g
}

// receiverTypeName is the name of a method's receiver type, "" for a
// function or a method of an unnamed interface.
func receiverTypeName(fn *types.Func) string {
	sig, ok := fn.Type().(*types.Signature)
	if !ok || sig.Recv() == nil {
		return ""
	}
	typ := types.Unalias(sig.Recv().Type())
	if p, ok := typ.(*types.Pointer); ok {
		typ = types.Unalias(p.Elem())
	}
	if n, ok := typ.(*types.Named); ok {
		return n.Origin().Obj().Name()
	}
	return ""
}

type declSource struct {
	name string
	node ast.Node
}

// declSources splits a top-level declaration into the names that own the
// references inside it: "f", "T.m", "T", the names of a var / const spec.
// A method's receiver is named by recvOf, the go/types resolution target
// uses too. An init function and a blank var are named after their file,
// which is where they live.
func declSources(d ast.Decl, file string, recvOf func(*ast.FuncDecl) string) []declSource {
	switch d := d.(type) {
	case *ast.FuncDecl:
		name := d.Name.Name
		if d.Recv != nil && len(d.Recv.List) > 0 {
			name = recvOf(d) + "." + name
		} else if name == "init" {
			name = "init(" + strings.TrimSuffix(file, ".go") + ")"
		}
		return []declSource{{name, d}}
	case *ast.GenDecl:
		var out []declSource
		for _, s := range d.Specs {
			switch s := s.(type) {
			case *ast.TypeSpec:
				out = append(out, declSource{s.Name.Name, s})
			case *ast.ValueSpec:
				var names []string
				for _, n := range s.Names {
					names = append(names, n.Name)
				}
				name := strings.Join(names, ",")
				if name == "_" {
					name = "_(" + strings.TrimSuffix(file, ".go") + ")"
				}
				out = append(out, declSource{name, s})
			}
		}
		return out
	}
	return nil
}

// fileLayerOf reads the one `//config:layer <name>` line of a file: above
// the package clause, outside the package doc.
func fileLayerOf(f *ast.File) (int, string) {
	found := -1
	var problems []string
	for _, cg := range f.Comments {
		for _, c := range cg.List {
			m := layerDirective.FindStringSubmatch(c.Text)
			if m == nil {
				continue
			}
			switch {
			case c.Pos() > f.Package:
				problems = append(problems, "the //config:layer line must sit above the package clause")
			case cg == f.Doc:
				problems = append(problems, "the //config:layer line is part of the package doc: "+
					"leave a blank line between it and the package clause")
			case found >= 0:
				problems = append(problems, "more than one //config:layer line")
			default:
				found = layerIndex(m[1])
				if found < 0 {
					problems = append(problems, fmt.Sprintf("unknown layer %q: one of %s",
						m[1], strings.Join(configLayers, ", ")))
				}
			}
		}
	}
	if found < 0 && len(problems) == 0 {
		problems = append(problems, fmt.Sprintf("no //config:layer line: add one above the package clause, "+
			"naming the layer of the file (%s)", strings.Join(configLayers, " < ")))
	}
	if len(problems) > 0 {
		return -1, strings.Join(problems, "; ")
	}
	return found, ""
}

func layerIndex(name string) int {
	for i, l := range configLayers {
		if l == name {
			return i
		}
	}
	return -1
}

// readLayerUpwardEdges reads the allowlist: `source -> target` a line,
// sorted, no duplicates; `#` starts a comment.
func readLayerUpwardEdges(t *testing.T, path string) map[string]bool {
	t.Helper()
	fh, err := os.Open(path)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = fh.Close() }()
	out := map[string]bool{}
	prev := ""
	sc := bufio.NewScanner(fh)
	for n := 1; sc.Scan(); n++ {
		line := sc.Text()
		if strings.HasPrefix(line, "#") || strings.TrimSpace(line) == "" {
			continue
		}
		src, dst, ok := strings.Cut(line, " -> ")
		if !ok || src == "" || dst == "" || strings.TrimSpace(line) != line || strings.Contains(dst, " -> ") {
			t.Errorf("%s:%d: %q is not `source -> target`", path, n, line)
			continue
		}
		if out[line] {
			t.Errorf("%s:%d: %q listed twice", path, n, line)
		}
		if line < prev {
			t.Errorf("%s:%d: %q is out of order (after %q): keep the list sorted", path, n, line, prev)
		}
		prev = line
		out[line] = true
	}
	if err := sc.Err(); err != nil {
		t.Fatal(err)
	}
	return out
}
