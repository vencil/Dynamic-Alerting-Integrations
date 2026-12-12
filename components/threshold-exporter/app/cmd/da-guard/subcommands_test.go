package main

// subcommands_test.go — the dispatch table (`subcommands`) is the one list
// of da-guard's subcommands: the package doc names each entry, and the root
// usage carries each entry's synopsis and sentence.
//
// Seams: none — main.go parsed with go/parser, run() in process.

import (
	"go/parser"
	"go/token"
	"strings"
	"testing"
)

func TestPackageDocNamesEverySubcommand(t *testing.T) {
	t.Parallel()
	f, err := parser.ParseFile(token.NewFileSet(), "main.go", nil, parser.ParseComments|parser.PackageClauseOnly)
	if err != nil {
		t.Fatal(err)
	}
	if f.Doc == nil {
		t.Fatal("main.go carries no package doc")
	}
	doc := f.Doc.Text()
	for _, s := range subcommands {
		if !strings.Contains(doc, "`"+s.name+"`") {
			t.Errorf("the package doc of main.go does not name subcommand `%s`", s.name)
		}
	}
}

func TestRootUsageCarriesEverySummary(t *testing.T) {
	t.Parallel()
	_, _, stderr := runOnce(t, "--help")
	for _, s := range subcommands {
		if !strings.Contains(stderr, "'"+s.name+"' "+s.summary) {
			t.Errorf("root usage has no sentence on subcommand %q", s.name)
		}
	}
}

func TestSubcommandNamesAreUnique(t *testing.T) {
	t.Parallel()
	seen := map[string]bool{}
	for _, s := range subcommands {
		if s.name == defaultMode || seen[s.name] {
			t.Errorf("subcommand name %q is empty or repeated", s.name)
		}
		seen[s.name] = true
	}
}
