package config

import (
	"fmt"
	"go/parser"
	"go/token"
	"io/fs"
	"path/filepath"
	"regexp"
	"strings"
	"testing"
)

// nolintDirective is golangci-lint's in-source suppression: a `//nolint`
// comment, optionally `:linter[,linter…]`, then a space, a `/` or the end
// (`//nolint:forbidigo//x` still suppresses: the list stops at the `/`). Matched
// loosely (spaces after `//`, any case) so a near-miss spelling is judged
// too. Group 1 is the linter list, "" when none is named.
var nolintDirective = regexp.MustCompile(`(?i)^//\s*nolint(?::([^\s/]*))?(?:\s|/|$)`)

// TestNoForbidigoNolintInPkgConfig: pkg/config reads no wall clock (#4458),
// and forbidigo in .golangci.yml is what holds it. An in-source suppression
// would let one call through without touching that file, so none may name
// forbidigo here — nor be a bare `nolint` or `nolint:all`, which silence it
// too. Every .go file under pkg/config is read, its tests and any
// subpackage included (testdata and the `_`/`.` directories the go tool
// ignores are skipped); the list is the tree walk, not a hand-written one.
func TestNoForbidigoNolintInPkgConfig(t *testing.T) {
	t.Parallel()
	fset := token.NewFileSet()
	files := 0
	err := filepath.WalkDir(".", func(path string, d fs.DirEntry, err error) error {
		if err != nil {
			return err
		}
		if d.IsDir() {
			name := d.Name()
			if path != "." && (name == "testdata" || strings.HasPrefix(name, "_") || strings.HasPrefix(name, ".")) {
				return filepath.SkipDir
			}
			return nil
		}
		if !strings.HasSuffix(path, ".go") {
			return nil
		}
		files++
		f, err := parser.ParseFile(fset, path, nil, parser.ParseComments)
		if err != nil {
			return fmt.Errorf("%s: %w", path, err)
		}
		for _, group := range f.Comments {
			for _, c := range group.List {
				m := nolintDirective.FindStringSubmatch(c.Text)
				if m == nil {
					continue
				}
				if silencesForbidigo(m[1]) {
					t.Errorf("%s: %q silences forbidigo in pkg/config: take the instant from the caller "+
						"instead of reading the wall clock (#4458)", fset.Position(c.Pos()), c.Text)
				}
			}
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
	if files == 0 {
		t.Fatal("harness: no .go file read in pkg/config")
	}
}

// silencesForbidigo reports whether a nolint directive's linter list (""
// when it names none) covers forbidigo.
func silencesForbidigo(list string) bool {
	if strings.TrimSpace(list) == "" {
		return true // bare nolint: every linter
	}
	for _, l := range strings.Split(list, ",") {
		switch strings.ToLower(strings.TrimSpace(l)) {
		case "forbidigo", "all":
			return true
		}
	}
	return false
}

func TestSilencesForbidigo(t *testing.T) {
	t.Parallel()
	for text, want := range map[string]bool{
		"//nolint:forbidigo":                 true,
		"//nolint:errcheck,forbidigo // why": true,
		"//nolint":                           true,
		"//nolint // why":                    true,
		"//nolint:all":                       true,
		"// nolint:FORBIDIGO":                true,
		"//nolint:forbidigo//x":              true,
		"//nolint//x":                        true,
		"//nolint:errcheck":                  false,
		"//nolint:errcheck // forbidigo":     false,
		"// a comment about nolint":          false,
		"// nolintDirective is a name":       false,
	} {
		m := nolintDirective.FindStringSubmatch(text)
		got := m != nil && silencesForbidigo(m[1])
		if got != want {
			t.Errorf("%q: silences forbidigo = %v, want %v", text, got, want)
		}
	}
}
