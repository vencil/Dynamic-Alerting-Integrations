package main

// Comment hygiene for the whole module: a comment states the current contract
// and the reason for it, and these guards keep the two drift shapes that
// prose alone does not hold.
//
//   - A camelCase word in a comment is a name. It must be declared somewhere in
//     this module (any identifier, vendored third_party included; a file's
//     base name; or a camelCase word in a string literal that holds no white
//     space, such as a subtest name, a struct tag or a field path), or be listed
//     in testdata/comment_name_allowlist.txt as a name this module does not declare (a
//     library API, a product, a Kubernetes kind). A rename that leaves a
//     comment on the old name fails here instead of shipping a pointer to
//     nothing. `Name*` names a family and resolves when a declared name
//     starts with Name.
//   - A Go file name in a comment (goFileRef) names a file of this module:
//     a bare base name matches any file of that name, a path matches the
//     file at that path (from the module root, or written from the repository
//     root as components/threshold-exporter/app/… or app/…). A path that
//     starts with ./ or ../ is read from the commented file's directory and
//     from the module root; one that leaves the module both ways names a file
//     elsewhere in the repository and is not checked. A file outside
//     this module is listed in testdata/comment_name_allowlist.txt with the
//     name as the comment writes it.
//   - A comment never points at a line (a file name, a colon and a line
//     number; goFileLineRef): line numbers move with every edit above them.
//     Name the function instead.
//   - Delivery-history markers (deliveryMarker: pull-request sequence labels,
//     dotted phase labels, planning-section references) are not
//     written in comments at all: they say when something happened, which
//     belongs in the commit body.
//   - Issue numbers in comments are a ratchet with two ceilings, one for
//     non-test files (issueRefCeiling) and one for _test.go files
//     (issueRefCeilingTest). Each count may only go down: above its ceiling
//     fails, and below it fails until the ceiling is lowered to the new
//     count. A test may name the issue it guards; production code keeps one
//     only where the reason cannot be read without it.
//
// The walk reads third_party for its declarations only (vendored comments are
// not ours), and skips testdata and the `.`/`_`-prefixed directories the go
// tool skips.

import (
	"bufio"
	"go/ast"
	"go/parser"
	"go/token"
	"io/fs"
	"os"
	slashpath "path"
	"path/filepath"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"testing"
)

// camelWord matches a lowerCamel or UpperCamel word: a lower-case run, or an
// upper-case letter followed by a lower-case letter, then an upper-case letter
// later on. All-caps words, single words and letter-digit codes such as E2E do
// not match, so prose stays out of it.
var camelWord = regexp.MustCompile(`\b[a-z]+[A-Z][A-Za-z0-9]*\b|\b[A-Z][a-z][a-z0-9]*[A-Z][A-Za-z0-9]*\b`)

// A string literal declares the camelCase words in it only when it holds no
// white space: a subtest or metric name, a path, a struct tag, a field path.
// A sentence in a failure message that mentions a retired function must not
// keep that name alive.

// goFileRef matches a candidate Go file name in a comment, with the
// directories written before it; goFileRefs keeps the candidates that are
// file names.
var goFileRef = regexp.MustCompile(`(?:\.\.?/)*(?:[A-Za-z0-9][A-Za-z0-9_.-]*/)*[A-Za-z0-9][A-Za-z0-9_-]*\.go`)

// goFileRefs returns the Go file names in text. A candidate glued on its left
// to a word, `*` or a path character (`_test.go`, `*_test.go`) is a pattern,
// and one followed by `.` or a word character (pkg.go.dev, x.go.tmpl) is not
// a Go file.
func goFileRefs(text string) []string {
	var out []string
	for _, loc := range goFileRef.FindAllStringIndex(text, -1) {
		if loc[0] > 0 && strings.ContainsRune("*/.-_", rune(text[loc[0]-1])) || loc[0] > 0 && isWordByte(text[loc[0]-1]) {
			continue
		}
		if loc[1] < len(text) && (text[loc[1]] == '.' || isWordByte(text[loc[1]])) {
			continue
		}
		out = append(out, text[loc[0]:loc[1]])
	}
	return out
}

func isWordByte(b byte) bool {
	return b == '_' || b >= '0' && b <= '9' || b >= 'a' && b <= 'z' || b >= 'A' && b <= 'Z'
}

// relFileRef is a Go file path written relative (./ or ../) in a comment.
type relFileRef struct {
	ref, dir, pos string // as written; the commented file's module-relative directory; position
}

// goFileLineRef matches a file:line pointer.
var goFileLineRef = regexp.MustCompile(`[A-Za-z0-9][A-Za-z0-9_-]*\.go:[0-9]+`)

// deliveryMarker matches the delivery-history markers no comment may carry.
var deliveryMarker = regexp.MustCompile(`\bPR-[0-9A-Z]+\b|\bPhase \.[a-z]|planning §`)

// issueRef matches an issue or planning reference in a comment.
var issueRef = regexp.MustCompile(`#[0-9]{2,}\b|\bTRK-[0-9]+\b`)

// issueRefCeiling is the number of issue references in non-test comments.
// Lower it when the count drops; raising it needs a reason in the commit.
const issueRefCeiling = 390

// issueRefCeilingTest is the number of issue references in _test.go comments.
// Lower it when the count drops; raising it needs a reason in the commit.
const issueRefCeilingTest = 0

type commentScan struct {
	declared         map[string]bool
	words            map[string][]string // camelCase word -> first positions
	goFiles          map[string]bool     // module-relative slash path of every .go file
	fileRefs         map[string][]string // Go file name as written -> first positions
	relRefs          []relFileRef
	lineRefs         []string
	markers          []string
	issueRefsNonTest int
	issueRefsTest    int
}

func scanModuleComments(t *testing.T, root string) commentScan {
	t.Helper()
	s := commentScan{declared: map[string]bool{}, words: map[string][]string{},
		goFiles: map[string]bool{}, fileRefs: map[string][]string{}}
	fset := token.NewFileSet()
	err := filepath.WalkDir(root, func(path string, d fs.DirEntry, err error) error {
		if err != nil {
			return err
		}
		if d.IsDir() {
			name := d.Name()
			if path != root && (name == "testdata" ||
				strings.HasPrefix(name, ".") || strings.HasPrefix(name, "_")) {
				return filepath.SkipDir
			}
			return nil
		}
		if !strings.HasSuffix(path, ".go") {
			return nil
		}
		f, err := parser.ParseFile(fset, path, nil, parser.ParseComments)
		if err != nil {
			return err
		}
		rel, _ := filepath.Rel(root, path)
		s.goFiles[filepath.ToSlash(rel)] = true
		vendored := strings.HasPrefix(filepath.ToSlash(rel), "third_party/")
		s.declared[strings.TrimSuffix(filepath.Base(path), ".go")] = true
		ast.Inspect(f, func(n ast.Node) bool {
			switch n := n.(type) {
			case *ast.Ident:
				s.declared[n.Name] = true
			case *ast.BasicLit:
				if n.Kind == token.STRING {
					if v, err := strconv.Unquote(n.Value); err == nil && !strings.ContainsAny(v, " \t\n") {
						for _, w := range camelWord.FindAllString(v, -1) {
							s.declared[w] = true
						}
					}
				}
			}
			return true
		})
		if vendored {
			return nil // its names count as declared; its comments are not ours
		}
		isTest := strings.HasSuffix(path, "_test.go")
		for _, g := range f.Comments {
			for _, c := range g.List {
				pos := rel + ":" + strconv.Itoa(fset.Position(c.Pos()).Line)
				for _, loc := range camelWord.FindAllStringIndex(c.Text, -1) {
					if loc[0] > 0 && c.Text[loc[0]-1] == '\\' {
						continue // an escape such as \uDBFF, not a name
					}
					w := c.Text[loc[0]:loc[1]]
					if rest := c.Text[loc[1]:]; strings.HasPrefix(rest, "*") && !strings.HasPrefix(rest, "*/") &&
						(loc[0] == 0 || c.Text[loc[0]-1] != '*') {
						w += "*" // a family: Name* stands for every name it prefixes (*name* is emphasis)
					}
					if len(s.words[w]) < 3 {
						s.words[w] = append(s.words[w], pos)
					}
				}
				for _, ref := range goFileRefs(c.Text) {
					if strings.HasPrefix(ref, "./") || strings.HasPrefix(ref, "../") {
						s.relRefs = append(s.relRefs, relFileRef{ref, slashpath.Dir(filepath.ToSlash(rel)), pos})
						continue
					}
					if len(s.fileRefs[ref]) < 3 {
						s.fileRefs[ref] = append(s.fileRefs[ref], pos)
					}
				}
				if m := goFileLineRef.FindString(c.Text); m != "" {
					s.lineRefs = append(s.lineRefs, pos+": "+m)
				}
				if m := deliveryMarker.FindString(c.Text); m != "" {
					s.markers = append(s.markers, pos+": "+m)
				}
				if isTest {
					s.issueRefsTest += len(issueRef.FindAllString(c.Text, -1))
				} else {
					s.issueRefsNonTest += len(issueRef.FindAllString(c.Text, -1))
				}
			}
		}
		return nil
	})
	if err != nil {
		t.Fatalf("walking %s: %v", root, err)
	}
	if len(s.words) == 0 {
		t.Fatal("harness: no camelCase word found in any comment; the walk read nothing")
	}
	if len(s.fileRefs) == 0 {
		t.Fatal("harness: no Go file name found in any comment; goFileRef matches nothing")
	}
	return s
}

// relResolves reports whether a relative Go file path names a file of this
// module, read from the commented file's directory or from the module root;
// checked is false when both readings leave the module.
func (s commentScan) relResolves(r relFileRef) (ok, checked bool) {
	inModule := false
	for _, p := range []string{slashpath.Join(r.dir, r.ref), slashpath.Clean(r.ref)} {
		if p == ".." || strings.HasPrefix(p, "../") {
			continue
		}
		inModule = true
		if s.goFiles[p] {
			return true, true
		}
	}
	return false, inModule
}

// writesRel reports whether some comment writes ref as a relative path.
func (s commentScan) writesRel(ref string) bool {
	for _, r := range s.relRefs {
		if r.ref == ref {
			return true
		}
	}
	return false
}

// fileResolves reports whether a Go file name written in a comment names a
// file of this module.
func (s commentScan) fileResolves(ref string) bool {
	for _, prefix := range []string{"components/threshold-exporter/app/", "app/"} {
		if rest, ok := strings.CutPrefix(ref, prefix); ok && s.goFiles[rest] {
			return true
		}
	}
	for f := range s.goFiles {
		if f == ref || strings.HasSuffix(f, "/"+ref) {
			return true
		}
	}
	return false
}

// resolves reports whether a comment word names something this module
// declares. A family Name* resolves when some declared name starts with Name.
func (s commentScan) resolves(w string) bool {
	prefix, family := strings.CutSuffix(w, "*")
	if !family {
		return s.declared[w]
	}
	for d := range s.declared {
		if strings.HasPrefix(d, prefix) && d != prefix {
			return true
		}
	}
	return false
}

func readCommentNameAllowlist(t *testing.T, path string) map[string]bool {
	t.Helper()
	f, err := os.Open(path)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = f.Close() }()
	out := map[string]bool{}
	sc := bufio.NewScanner(f)
	for sc.Scan() {
		line := strings.TrimSpace(sc.Text())
		if i := strings.Index(line, "#"); i >= 0 {
			line = strings.TrimSpace(line[:i])
		}
		if line == "" {
			continue
		}
		if out[line] {
			t.Errorf("%s lists %q twice", path, line)
		}
		out[line] = true
	}
	if err := sc.Err(); err != nil {
		t.Fatal(err)
	}
	return out
}

func TestCommentHygiene(t *testing.T) {
	t.Parallel()
	root := exporterModuleRoot(t)
	s := scanModuleComments(t, root)
	allowPath := filepath.Join(root, "testdata", "comment_name_allowlist.txt")
	allow := readCommentNameAllowlist(t, allowPath)

	t.Run("names resolve", func(t *testing.T) {
		t.Parallel()

		var missing []string
		for w, pos := range s.words {
			if !s.resolves(w) && !allow[w] {
				missing = append(missing, w+" ("+strings.Join(pos, ", ")+")")
			}
		}
		sort.Strings(missing)
		for _, m := range missing {
			t.Errorf("comment names %s, which this module does not declare: "+
				"point it at the current name, or list it in testdata/comment_name_allowlist.txt "+
				"if it names something outside this module", m)
		}
	})

	t.Run("file names resolve", func(t *testing.T) {
		t.Parallel()
		var missing []string
		for ref, pos := range s.fileRefs {
			if !s.fileResolves(ref) && !allow[ref] {
				missing = append(missing, ref+" ("+strings.Join(pos, ", ")+")")
			}
		}
		for _, r := range s.relRefs {
			if ok, checked := s.relResolves(r); checked && !ok && !allow[r.ref] {
				missing = append(missing, r.ref+" ("+r.pos+")")
			}
		}
		sort.Strings(missing)
		for _, m := range missing {
			t.Errorf("comment names the file %s, which this module does not have: "+
				"point it at the current file, or list it in testdata/comment_name_allowlist.txt "+
				"if it names a file outside this module", m)
		}
	})

	t.Run("no file:line pointers", func(t *testing.T) {
		t.Parallel()
		for _, m := range s.lineRefs {
			t.Errorf("%s: a comment points at a line number, which moves with every edit "+
				"above it; name the function instead", m)
		}
	})

	t.Run("allowlist is tight", func(t *testing.T) {
		t.Parallel()

		var stale []string
		for w := range allow {
			if strings.HasSuffix(w, ".go") {
				switch {
				case s.fileResolves(w):
					stale = append(stale, w+": now a file of this module, so the entry is not needed")
				case s.fileRefs[w] == nil && !s.writesRel(w):
					stale = append(stale, w+": no comment names it any more")
				}
				continue
			}
			switch {
			case s.resolves(w):
				stale = append(stale, w+": now declared in this module, so the entry is not needed")
			case s.words[w] == nil:
				stale = append(stale, w+": no comment names it any more")
			}
		}
		sort.Strings(stale)
		for _, m := range stale {
			t.Errorf("remove %s from testdata/comment_name_allowlist.txt", m)
		}
	})

	t.Run("no delivery markers", func(t *testing.T) {
		t.Parallel()

		for _, m := range s.markers {
			t.Errorf("%s: delivery-history marker in a comment; state the current "+
				"contract and move the history to the commit body", m)
		}
	})

	t.Run("issue references only go down", func(t *testing.T) {
		t.Parallel()

		switch n := s.issueRefsNonTest; {
		case n > issueRefCeiling:
			t.Errorf("non-test comments carry %d issue references, ceiling %d: keep one "+
				"only where the reason cannot be read without it", n, issueRefCeiling)
		case n < issueRefCeiling:
			t.Errorf("non-test comments carry %d issue references, below the ceiling %d: "+
				"lower issueRefCeiling to %d so the drop holds", n, issueRefCeiling, n)
		}
	})

	t.Run("test issue references only go down", func(t *testing.T) {
		t.Parallel()

		switch n := s.issueRefsTest; {
		case n > issueRefCeilingTest:
			t.Errorf("test comments carry %d issue references, ceiling %d: keep one "+
				"only where the test cannot be read without it", n, issueRefCeilingTest)
		case n < issueRefCeilingTest:
			t.Errorf("test comments carry %d issue references, below the ceiling %d: "+
				"lower issueRefCeilingTest to %d so the drop holds", n, issueRefCeilingTest, n)
		}
	})
}
