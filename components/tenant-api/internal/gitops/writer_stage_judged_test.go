package gitops

// stageJudged: a direct write stages its bytes with `git add` itself (from
// a scratch work tree, into the temporary index that holds base), so git
// stores them as a `git add` on base would — the rules `hash-object --path`
// does not know, because they read the index. Tenant ids are fixture names
// (docs/internal/dev-rules.md §2).

import (
	"context"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

// crlfBaseRepo is winRepo with the tenant file committed as a CRLF blob
// before eol normalisation was switched on — by a `* text=auto`
// .gitattributes, or by core.autocrlf=true.
func crlfBaseRepo(t *testing.T, autocrlf bool) (dir, crlfOld string) {
	t.Helper()
	dir = winRepo(t)
	crlfOld = strings.ReplaceAll(winBody(winTenant, "60", ""), "\n", "\r\n")
	// The CRLF blob must be committed as CRLF whatever the user's global
	// config says: a global core.autocrlf=true would normalise it to LF
	// here. Each case then sets the value it is about.
	gitT(t, dir, "config", "core.autocrlf", "false")
	winOutsideCommit(t, dir, winTenant, crlfOld)
	if got := gitT(t, dir, "cat-file", "blob", "HEAD:"+winTenant+".yaml"); got != crlfOld {
		t.Fatalf("fixture: base blob = %q, want the CRLF body", got)
	}
	if autocrlf {
		gitT(t, dir, "config", "core.autocrlf", "true")
	} else {
		if err := os.WriteFile(filepath.Join(dir, ".gitattributes"), []byte("* text=auto\n"), 0o644); err != nil {
			t.Fatal(err)
		}
		gitT(t, dir, "add", ".gitattributes")
		gitT(t, dir, "commit", "-q", "-m", "normalise")
	}
	if st := gitT(t, dir, "status", "--porcelain"); st != "" {
		t.Fatalf("fixture not clean: %q", st)
	}
	return dir, crlfOld
}

// A CRLF body over a CRLF blob already in base, under text=auto or
// core.autocrlf=true: git add stores a path whose index entry already has
// CRLF as it is, so the body commits byte for byte — single and batch
// alike. (`hash-object --path` normalised it and the single write was
// refused as normalized.)
func TestDirectWrite_CRLFAlreadyInBaseIsStoredAsIs(t *testing.T) {
	t.Parallel()
	body := strings.ReplaceAll(winBody(winTenant, "90", ""), "\n", "\r\n")
	for _, autocrlf := range []bool{false, true} {
		for _, batch := range []bool{false, true} {
			dir, _ := crlfBaseRepo(t, autocrlf)
			w := newTestWriter(dir, dir)
			var err error
			if batch {
				_, err = w.WriteBatch(context.Background(), []BatchOp{{TenantID: winTenant,
					Merge: func([]byte) (string, error) { return body, nil }}}, "alice@example.com")
			} else {
				_, err = w.Put(context.Background(), onDisk(w.configDir, PutRequest{TenantID: winTenant, Author: "alice@example.com", Body: body}))
			}
			if err != nil {
				t.Errorf("autocrlf=%v batch=%v: err = %v, want committed", autocrlf, batch, err)
				continue
			}
			if got := gitT(t, dir, "cat-file", "blob", "HEAD:"+winTenant+".yaml"); got != body {
				t.Errorf("autocrlf=%v batch=%v: HEAD's blob = %q, want the body", autocrlf, batch, got)
			}
			if got := winServing(t, dir, winTenant); got != body {
				t.Errorf("autocrlf=%v batch=%v: serving file = %q", autocrlf, batch, got)
			}
			if st := gitT(t, dir, "status", "--porcelain"); st != "" {
				t.Errorf("autocrlf=%v batch=%v: status %q", autocrlf, batch, st)
			}
		}
	}
}

// Under core.fileMode=false git add keeps the index entry's mode: a tenant
// file committed 100755 stays 100755 (it is not reset to 100644).
func TestDirectWrite_FileModeFalseKeepsTheEntryMode(t *testing.T) {
	t.Parallel()
	dir := winRepo(t)
	// The 100755 entry is made in the index, not from the file's mode: on a
	// file system without an exec bit (git init sets core.fileMode=false
	// there) a chmod + git add would commit 100644.
	gitT(t, dir, "config", "core.fileMode", "false")
	gitT(t, dir, "update-index", "--chmod=+x", "--", winTenant+".yaml")
	gitT(t, dir, "commit", "-q", "-m", "exec bit")
	if got := strings.Fields(gitT(t, dir, "ls-tree", "HEAD", "--", winTenant+".yaml")); len(got) == 0 || got[0] != "100755" {
		t.Fatalf("fixture: HEAD's entry = %v, want 100755", got)
	}
	w := newTestWriter(dir, dir)
	body := winBody(winTenant, "90", "")
	if _, err := w.Put(context.Background(), onDisk(w.configDir, PutRequest{TenantID: winTenant, Author: "alice@example.com", Body: body})); err != nil {
		t.Fatal(err)
	}
	if got := strings.Fields(gitT(t, dir, "ls-tree", "HEAD", "--", winTenant+".yaml")); len(got) == 0 || got[0] != "100755" {
		t.Errorf("HEAD's entry = %v, want mode 100755 kept", got)
	}
	if got := gitT(t, dir, "show", "HEAD:"+winTenant+".yaml"); got != body {
		t.Errorf("HEAD holds %q", got)
	}
	if st := gitT(t, dir, "status", "--porcelain"); st != "" {
		t.Errorf("status %q", st)
	}
}

// A path below a directory that is a symlink in the serving worktree is
// refused, as `git add` refuses a path beyond a symbolic link: staged from
// the scratch work tree it would replace the link with a directory.
func TestGitCommitOnto_PathBeyondASymlinkIsRefused(t *testing.T) {
	t.Parallel()
	repo, conf := symRepo(t)
	symWrite(t, filepath.Join(repo, "shared", "tn-dir.yaml"), symBody("tn-dir", "warning"))
	symLink(t, filepath.Join("..", "shared"), filepath.Join(conf, "team"))
	gitT(t, repo, "add", "-A")
	gitT(t, repo, "commit", "-q", "-m", "seed")
	w := newTestWriter(conf, repo)
	head := gitRevParse(t, repo, "HEAD")
	_, err := w.gitCommitOnto(filepath.Join(conf, "team", "tn-dir.yaml"), "tn-dir", "alice@example.com",
		[]byte(symBody("tn-dir", "critical")), nil, head)
	if err == nil || !strings.Contains(err.Error(), "beyond a symbolic link") {
		t.Fatalf("err = %v, want the refusal", err)
	}
	if gitRevParse(t, repo, "HEAD") != head {
		t.Error("HEAD moved")
	}
	if got := strings.Fields(gitT(t, repo, "ls-tree", "HEAD", "--", "conf.d/team")); len(got) == 0 || got[0] != "120000" {
		t.Errorf("conf.d/team in HEAD = %v, want the link", got)
	}
}

// A scratch work tree a killed write left beside the git dir's temporary
// index is removed by PruneCommitIndexes; a directory whose name only
// looks like one is not.
func TestPruneCommitIndexes_RemovesLeftoverScratchWorkTrees(t *testing.T) {
	t.Parallel()
	dir := winRepo(t)
	gitDir := filepath.Join(dir, ".git")
	stale := filepath.Join(gitDir, tempIndexPrefix+"12-34"+tempWorkSuffix)
	keep := filepath.Join(gitDir, tempIndexPrefix+"12-34.workx")
	for _, d := range []string{stale, keep} {
		if err := os.MkdirAll(filepath.Join(d, "sub"), 0o755); err != nil {
			t.Fatal(err)
		}
	}
	if err := newTestWriter(dir, dir).PruneCommitIndexes(); err != nil {
		t.Fatal(err)
	}
	if _, err := os.Lstat(stale); !os.IsNotExist(err) {
		t.Errorf("stale scratch work tree still there (lstat err = %v)", err)
	}
	if _, err := os.Stat(keep); err != nil {
		t.Errorf("a near-miss name was removed: %v", err)
	}
}
