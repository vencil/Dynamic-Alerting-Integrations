package gitops

// #4570: a write that commits conf.d changes commits the generator's split
// of the judged tree (Judgement.Rendered) in the same commit — direct single
// (gitCommitOnto), direct batch (commitStaging + publishBatch), PR single
// (gitCommitPaths on the feature branch), PR batch (commitStaging on the
// batch branch) — and a write that does not publish leaves nothing of it.
// The end-to-end check of the invariant the customer's CI holds (re-split =
// committed) is TestRendered_DaGuardResplitMatchesTheCommit.

import (
	"context"
	"errors"
	"io/fs"
	"os"
	"os/exec"
	"path/filepath"
	"slices"
	"sort"
	"strings"
	"testing"
)

const (
	rsConf   = "conf.d"
	rsConfig = "da-render.yaml"
	rsOut    = "kustomize/base/rendered"
	rsTenant = "t-a"
	rsBody   = "tenants:\n  t-a:\n    mysql_threads_running: \"70\"\n"
	rsEmail  = "op@example.com"
)

// rsRepo is a repository laid out for kustomize: conf.d/ below the top
// level, da-render.yaml beside it, and (withSplit) a committed split in
// kustomize/base/rendered/ holding keep.yaml and stale.yaml. remote is a
// bare origin holding main (withOrigin), for the PR paths' push.
type rsRepo struct {
	top, conf, remote, base string
}

func newRenderedRepo(t *testing.T, withSplit, withOrigin bool) rsRepo {
	t.Helper()
	r := rsRepo{top: t.TempDir()}
	r.conf = filepath.Join(r.top, rsConf)
	files := map[string]string{
		rsConf + "/_defaults.yaml": "defaults:\n  container_cpu: 80\n  container_memory: 85\n  mysql_threads_running: 80\n",
		rsConfig:                   "namespace: monitoring\nname: threshold-config\n",
	}
	if withSplit {
		files[rsOut+"/keep.yaml"] = "keep\n"
		files[rsOut+"/stale.yaml"] = "stale\n"
	}
	for p, c := range files {
		full := filepath.Join(r.top, filepath.FromSlash(p))
		if err := os.MkdirAll(filepath.Dir(full), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(full, []byte(c), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	for _, args := range [][]string{{"init", "-b", "main"}, {"config", "user.email", "t@t.com"},
		{"config", "user.name", "T"}, {"add", "."}, {"commit", "-m", "initial"}} {
		if out, err := exec.Command("git", append([]string{"-C", r.top}, args...)...).CombinedOutput(); err != nil {
			t.Skipf("git %v: %v\n%s", args, err, out)
		}
	}
	if withOrigin {
		r.remote = initBareRemoteOnMain(t)
		gitRun(t, r.top, "remote", "add", "origin", r.remote)
		gitRun(t, r.top, "push", "-q", "origin", "main")
	}
	r.base = gitRevParse(t, r.top, "HEAD")
	return r
}

// fakeSplit is the split the fake generator answers: keep.yaml as the base
// has it, new.yaml naming what was judged, stale.yaml gone.
func fakeSplit(base string, files []ProposedFile) (*RenderedSplit, error) {
	var b strings.Builder
	b.WriteString("judged on " + base + "\n")
	for _, f := range files {
		b.WriteString(f.Path + "\n" + string(f.Content))
	}
	return &RenderedSplit{RenderConfig: rsConfig, OutDir: rsOut, Files: []RenderedFile{
		{Path: rsOut + "/keep.yaml", Content: []byte("keep\n")},
		{Path: rsOut + "/new.yaml", Content: []byte(b.String())},
	}}, nil
}

func (r rsRepo) writer(t *testing.T, v *recordingValidator) *Writer {
	t.Helper()
	w := newTestWriter(r.conf, r.top)
	if v == nil {
		v = &recordingValidator{split: fakeSplit}
	}
	w.SetValidator(v)
	return w
}

// assertOneCommitWithSplit holds rev (in dir) to one commit on base whose
// change is exactly want (`diff --name-status` lines), new.yaml the split
// the fake answered for the write.
func assertOneCommitWithSplit(t *testing.T, dir, base, rev string, want []string) {
	t.Helper()
	if n := gitOut(t, dir, "rev-list", "--count", base+".."+rev); n != "1" {
		t.Fatalf("%s is %s commits past the base, want 1", rev, n)
	}
	if p := gitOut(t, dir, "rev-parse", rev+"^"); p != base {
		t.Fatalf("parent of %s = %s, want the base %s", rev, p, base)
	}
	got := strings.Split(gitOut(t, dir, "diff", "--name-status", "--no-renames", base, rev), "\n")
	sort.Strings(got)
	sort.Strings(want)
	if strings.Join(got, "|") != strings.Join(want, "|") {
		t.Fatalf("commit changes:\n%s\nwant:\n%s", strings.Join(got, "\n"), strings.Join(want, "\n"))
	}
	newShard := gitOut(t, dir, "show", rev+":"+rsOut+"/new.yaml")
	if !strings.Contains(newShard, "judged on "+base) || !strings.Contains(newShard, "t-a.yaml\n"+strings.TrimSpace(rsBody)) {
		t.Errorf("new.yaml is not the split judged for the write:\n%s", newShard)
	}
}

// wantSplitChange is the commit of a write of rsBody over a base with the
// split (withSplit) or without one.
func wantSplitChange(withSplit bool) []string {
	if withSplit {
		return []string{"A\t" + rsConf + "/t-a.yaml", "A\t" + rsOut + "/new.yaml", "D\t" + rsOut + "/stale.yaml"}
	}
	return []string{"A\t" + rsConf + "/t-a.yaml", "A\t" + rsOut + "/keep.yaml", "A\t" + rsOut + "/new.yaml"}
}

// assertServingClean: the serving repository has nothing to report, and the
// split on disk is HEAD's.
func assertServingClean(t *testing.T, r rsRepo) {
	t.Helper()
	if st := gitOut(t, r.top, "status", "--porcelain", "--untracked-files=all"); st != "" {
		t.Fatalf("serving repository not clean:\n%s", st)
	}
	tracked := strings.Split(gitOut(t, r.top, "ls-tree", "-r", "--name-only", "HEAD", "--", rsOut), "\n")
	if tracked[0] == "" {
		tracked = nil
	}
	if got := splitOnDisk(t, r.top); strings.Join(got, "|") != strings.Join(tracked, "|") {
		t.Fatalf("split on disk %v, HEAD has %v", got, tracked)
	}
}

func splitOnDisk(t *testing.T, top string) []string {
	t.Helper()
	var got []string
	err := filepath.WalkDir(filepath.Join(top, filepath.FromSlash(rsOut)), func(p string, d fs.DirEntry, err error) error {
		if err != nil {
			if errors.Is(err, fs.ErrNotExist) {
				return nil
			}
			return err
		}
		if !d.IsDir() {
			rel, _ := filepath.Rel(top, p)
			got = append(got, filepath.ToSlash(rel))
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
	sort.Strings(got)
	return got
}

func mergeTo(body string) MergeFunc { return func([]byte) (string, error) { return body, nil } }

func TestRendered_DirectSingleCommitsTheSplit(t *testing.T) {
	t.Parallel()
	for _, withSplit := range []bool{true, false} {
		for _, merged := range []bool{false, true} {
			r := newRenderedRepo(t, withSplit, false)
			w := r.writer(t, nil)
			var err error
			if merged {
				_, err = writeOneMerge(context.Background(), w, rsTenant, rsEmail, mergeTo(rsBody))
			} else {
				_, err = w.Put(context.Background(), PutRequest{TenantID: rsTenant, Author: rsEmail, Body: rsBody})
			}
			if err != nil {
				t.Fatalf("split %v merged %v: %v", withSplit, merged, err)
			}
			assertOneCommitWithSplit(t, r.top, r.base, "HEAD", wantSplitChange(withSplit))
			assertServingClean(t, r)
			if markerExists(t, w) {
				t.Error("the publish marker outlived a published write")
			}
		}
	}
}

func TestRendered_DirectBatchCommitsTheSplit(t *testing.T) {
	t.Parallel()
	for _, withSplit := range []bool{true, false} {
		r := newRenderedRepo(t, withSplit, false)
		w := r.writer(t, nil)
		if _, err := w.WriteBatch(context.Background(), []BatchOp{{TenantID: rsTenant, Merge: mergeTo(rsBody)}}, rsEmail); err != nil {
			t.Fatalf("split %v: %v", withSplit, err)
		}
		assertOneCommitWithSplit(t, r.top, r.base, "HEAD", wantSplitChange(withSplit))
		assertServingClean(t, r)
		if markerExists(t, w) {
			t.Error("the publish marker outlived a published batch")
		}
	}
}

// assertBackOnBase: a PR write left the serving tree on main at the base,
// clean, with the base's split on disk.
func assertBackOnBase(t *testing.T, r rsRepo) {
	t.Helper()
	if b := gitOut(t, r.top, "symbolic-ref", "--short", "HEAD"); b != "main" {
		t.Fatalf("serving tree on %s, want main", b)
	}
	if h := gitRevParse(t, r.top, "HEAD"); h != r.base {
		t.Fatalf("serving HEAD %s, want the base %s", h, r.base)
	}
	assertServingClean(t, r)
}

func TestRendered_PRSingleCommitsTheSplitOnTheBranch(t *testing.T) {
	t.Parallel()
	r := newRenderedRepo(t, true, true)
	w := r.writer(t, nil)
	res, err := w.PutPR(context.Background(), PutRequest{TenantID: rsTenant, Author: rsEmail, Body: rsBody})
	if err != nil {
		t.Fatal(err)
	}
	assertOneCommitWithSplit(t, r.remote, r.base, res.BranchName, wantSplitChange(true))
	assertBackOnBase(t, r)
}

func TestRendered_PRBatchCommitsTheSplitOnTheBranch(t *testing.T) {
	t.Parallel()
	r := newRenderedRepo(t, true, true)
	w := r.writer(t, nil)
	res, err := w.WritePRBatch(context.Background(), []PRBatchOp{{TenantID: rsTenant, Merge: mergeTo(rsBody)}}, rsEmail)
	if err != nil {
		t.Fatal(err)
	}
	assertOneCommitWithSplit(t, r.remote, r.base, res.BranchName, wantSplitChange(true))
	assertBackOnBase(t, r)
}

// A write whose split is nil commits its tenant file alone, as before
// #4570: the base's split is left as it is, stale or not.
func TestRendered_NoSplitCommitsTheTenantFileAlone(t *testing.T) {
	t.Parallel()
	r := newRenderedRepo(t, true, false)
	w := r.writer(t, &recordingValidator{})
	if _, err := w.Put(context.Background(), PutRequest{TenantID: rsTenant, Author: rsEmail, Body: rsBody}); err != nil {
		t.Fatal(err)
	}
	if got := gitOut(t, r.top, "diff", "--name-status", r.base, "HEAD"); got != "A\t"+rsConf+"/t-a.yaml" {
		t.Fatalf("commit changes %q", got)
	}
	assertServingClean(t, r)
}

// The tenant file equal to the base: nothing is committed, the split not
// either, even though the fake answers one that differs from the base's.
func TestRendered_NothingToCommitIsDecidedByTheTenantFile(t *testing.T) {
	t.Parallel()
	r := newRenderedRepo(t, true, false)
	if err := os.WriteFile(filepath.Join(r.conf, "t-a.yaml"), []byte(rsBody), 0o644); err != nil {
		t.Fatal(err)
	}
	gitRun(t, r.top, "add", ".")
	gitRun(t, r.top, "commit", "-q", "-m", "t-a")
	r.base = gitRevParse(t, r.top, "HEAD")
	w := r.writer(t, nil)
	if _, err := w.WriteBatch(context.Background(), []BatchOp{{TenantID: rsTenant, Merge: mergeTo(rsBody)}}, rsEmail); err != nil {
		t.Fatal(err)
	}
	if h := gitRevParse(t, r.top, "HEAD"); h != r.base {
		t.Fatalf("an unchanged tenant file made a commit %s", h)
	}
	assertServingClean(t, r)
}

// servingState is what a write that does not publish must leave as it was:
// HEAD, the real index, the split on disk.
type servingState struct {
	head, index string
	split       []string
	content     map[string]string
}

func readServingState(t *testing.T, r rsRepo) servingState {
	t.Helper()
	s := servingState{head: gitRevParse(t, r.top, "HEAD"),
		index: gitOut(t, r.top, "ls-files", "-s", "--", rsConf, rsOut), split: splitOnDisk(t, r.top),
		content: map[string]string{}}
	for _, p := range s.split {
		b, err := os.ReadFile(filepath.Join(r.top, filepath.FromSlash(p)))
		if err != nil {
			t.Fatal(err)
		}
		s.content[p] = string(b)
	}
	return s
}

func assertServingState(t *testing.T, r rsRepo, want servingState, head string) {
	t.Helper()
	got := readServingState(t, r)
	if got.head != head {
		t.Errorf("HEAD %s, want %s", got.head, head)
	}
	if got.index != want.index {
		t.Errorf("real index:\n%s\nwant:\n%s", got.index, want.index)
	}
	if strings.Join(got.split, "|") != strings.Join(want.split, "|") {
		t.Errorf("split on disk %v, want %v", got.split, want.split)
	}
	for p, c := range want.content {
		if got.content[p] != c {
			t.Errorf("%s = %q, want %q", p, got.content[p], c)
		}
	}
	if st := gitOut(t, r.top, "status", "--porcelain", "--untracked-files=all"); st != "" {
		t.Errorf("serving repository not clean:\n%s", st)
	}
}

// externalCommit commits outside.txt alone (`commit --only`) in the
// serving repository, as a writer outside the process would; it returns the
// new HEAD.
func externalCommit(t *testing.T, r rsRepo) string {
	t.Helper()
	if err := os.WriteFile(filepath.Join(r.top, "outside.txt"), []byte("x\n"), 0o644); err != nil {
		t.Error(err)
	}
	for _, args := range [][]string{{"add", "outside.txt"}, {"commit", "-q", "-m", "outside", "--", "outside.txt"}} {
		if out, err := exec.Command("git", append([]string{"-C", r.top}, args...)...).CombinedOutput(); err != nil {
			t.Errorf("git %v: %v\n%s", args, err, out)
		}
	}
	out, _ := exec.Command("git", "-C", r.top, "rev-parse", "HEAD").Output()
	return strings.TrimSpace(string(out))
}

// HEAD moves right before the compare-and-swap: the commit with the split
// is not published, and neither the serving worktree nor the real index
// holds any of it.
func TestRendered_DirectSingleConflictLeavesNothing(t *testing.T) {
	t.Parallel()
	r := newRenderedRepo(t, true, false)
	w := r.writer(t, nil)
	before := readServingState(t, r)
	var moved string
	w.hooks.beforeCASAdvance = func() { moved = externalCommit(t, r) }
	if _, err := w.Put(context.Background(), PutRequest{TenantID: rsTenant, Author: rsEmail, Body: rsBody}); !errors.Is(err, ErrConflict) {
		t.Fatalf("err = %v, want ErrConflict", err)
	}
	assertServingState(t, r, before, moved)
	if markerExists(t, w) {
		t.Error("a write that did not publish left its marker")
	}
}

func TestRendered_DirectBatchConflictLeavesNothing(t *testing.T) {
	t.Parallel()
	r := newRenderedRepo(t, true, false)
	var moved string
	v := &recordingValidator{split: func(base string, files []ProposedFile) (*RenderedSplit, error) {
		moved = externalCommit(t, r)
		return fakeSplit(base, files)
	}}
	w := r.writer(t, v)
	before := readServingState(t, r)
	if _, err := w.WriteBatch(context.Background(), []BatchOp{{TenantID: rsTenant, Merge: mergeTo(rsBody)}}, rsEmail); !errors.Is(err, ErrConflict) {
		t.Fatalf("err = %v, want ErrConflict", err)
	}
	assertServingState(t, r, before, moved)
	if markerExists(t, w) {
		t.Error("a batch that did not publish left its marker")
	}
}

func TestRendered_GeneratorRefusalLeavesNothing(t *testing.T) {
	t.Parallel()
	for _, batch := range []bool{false, true} {
		r := newRenderedRepo(t, true, false)
		w := r.writer(t, &recordingValidator{err: errFakeRefusal, split: fakeSplit})
		before := readServingState(t, r)
		var err error
		if batch {
			_, err = w.WriteBatch(context.Background(), []BatchOp{{TenantID: rsTenant, Merge: mergeTo(rsBody)}}, rsEmail)
		} else {
			_, err = w.Put(context.Background(), PutRequest{TenantID: rsTenant, Author: rsEmail, Body: rsBody})
		}
		if !errors.Is(err, errFakeRefusal) {
			t.Fatalf("batch %v: err = %v", batch, err)
		}
		assertServingState(t, r, before, r.base)
	}
}

// A split tenant-api cannot commit as it is refuses the write, in every
// path, and leaves nothing.
func TestRendered_AnUncommittableSplitRefusesTheWrite(t *testing.T) {
	t.Parallel()
	for name, mutate := range map[string]func(s *RenderedSplit){
		"out_dir inside conf.d": func(s *RenderedSplit) {
			s.OutDir = rsConf + "/rendered"
			s.Files = []RenderedFile{{Path: rsConf + "/rendered/x.yaml", Content: []byte("x\n")}}
		},
		"out_dir in .git": func(s *RenderedSplit) {
			s.OutDir = ".git/rendered"
			s.Files = []RenderedFile{{Path: ".git/rendered/x.yaml", Content: []byte("x\n")}}
		},
		"file not below out_dir": func(s *RenderedSplit) {
			s.Files = append(s.Files, RenderedFile{Path: "kustomize/base/other.yaml", Content: []byte("x\n")})
		},
		"render config elsewhere": func(s *RenderedSplit) { s.RenderConfig = "kustomize/da-render.yaml" },
		// The index has a file where the split's directory goes: refused
		// when the split is staged, after the tenant file was written.
		"a file above out_dir": func(s *RenderedSplit) {
			s.OutDir = rsConfig + "/rendered"
			s.Files = []RenderedFile{{Path: rsConfig + "/rendered/x.yaml", Content: []byte("x\n")}}
		},
	} {
		for _, mode := range []string{"single", "batch", "pr", "prbatch"} {
			r := newRenderedRepo(t, true, mode == "pr" || mode == "prbatch")
			w := r.writer(t, &recordingValidator{split: func(base string, files []ProposedFile) (*RenderedSplit, error) {
				s, _ := fakeSplit(base, files)
				mutate(s)
				return s, nil
			}})
			before := readServingState(t, r)
			var err error
			switch mode {
			case "single":
				_, err = w.Put(context.Background(), PutRequest{TenantID: rsTenant, Author: rsEmail, Body: rsBody})
			case "batch":
				_, err = w.WriteBatch(context.Background(), []BatchOp{{TenantID: rsTenant, Merge: mergeTo(rsBody)}}, rsEmail)
			case "pr":
				_, err = w.PutPR(context.Background(), PutRequest{TenantID: rsTenant, Author: rsEmail, Body: rsBody})
			case "prbatch":
				_, err = w.WritePRBatch(context.Background(), []PRBatchOp{{TenantID: rsTenant, Merge: mergeTo(rsBody)}}, rsEmail)
			}
			if !errors.Is(err, ErrRenderedSplitRefused) {
				t.Errorf("%s, %s: err = %v, want ErrRenderedSplitRefused", name, mode, err)
				continue
			}
			assertServingState(t, r, before, r.base)
			if r.remote != "" {
				if refs := gitOut(t, r.remote, "for-each-ref", "--format=%(refname)"); refs != "refs/heads/main" {
					t.Errorf("%s, %s: origin has %q", name, mode, refs)
				}
			}
			if markerExists(t, w) {
				t.Errorf("%s, %s: a refused write left its marker", name, mode)
			}
		}
	}
}

func TestRenderedSplitProblem(t *testing.T) {
	t.Parallel()
	ok := func() *RenderedSplit {
		return &RenderedSplit{RenderConfig: "alerting/da-render.yaml", OutDir: "alerting/kustomize/base/rendered",
			Files: []RenderedFile{{Path: "alerting/kustomize/base/rendered/configmaps.yaml"}}}
	}
	if err := renderedSplitProblem(ok(), "alerting/conf.d"); err != nil {
		t.Fatalf("a clean split refused: %v", err)
	}
	for name, tc := range map[string]struct {
		mutate  func(s *RenderedSplit)
		confRel string
	}{
		"conf.d the top level":    {func(*RenderedSplit) {}, "."},
		"out_dir is conf.d":       {func(s *RenderedSplit) { s.OutDir = "alerting/conf.d" }, "alerting/conf.d"},
		"out_dir inside conf.d":   {func(s *RenderedSplit) { s.OutDir = "alerting/conf.d/r" }, "alerting/conf.d"},
		"out_dir holds conf.d":    {func(s *RenderedSplit) { s.OutDir = "alerting" }, "alerting/conf.d"},
		"out_dir .git":            {func(s *RenderedSplit) { s.OutDir = ".git" }, "alerting/conf.d"},
		"out_dir below .GIT":      {func(s *RenderedSplit) { s.OutDir = ".GIT/x" }, "alerting/conf.d"},
		"out_dir absolute":        {func(s *RenderedSplit) { s.OutDir = "/x" }, "alerting/conf.d"},
		"out_dir dotdot":          {func(s *RenderedSplit) { s.OutDir = "../x" }, "alerting/conf.d"},
		"out_dir holds config":    {func(s *RenderedSplit) { s.RenderConfig = "alerting/kustomize/base/rendered/c.yaml" }, "alerting/conf.d"},
		"config not beside conf":  {func(s *RenderedSplit) { s.RenderConfig = "da-render.yaml" }, "alerting/conf.d"},
		"file outside out_dir":    {func(s *RenderedSplit) { s.Files[0].Path = "alerting/kustomize/base/x.yaml" }, "alerting/conf.d"},
		"file is out_dir prefix":  {func(s *RenderedSplit) { s.Files[0].Path = "alerting/kustomize/base/renderedx/y" }, "alerting/conf.d"},
		"file in a .git":          {func(s *RenderedSplit) { s.Files[0].Path = "alerting/kustomize/base/rendered/.git/config" }, "alerting/conf.d"},
		"file twice":              {func(s *RenderedSplit) { s.Files = append(s.Files, s.Files[0]) }, "alerting/conf.d"},
		"file with dotdot":        {func(s *RenderedSplit) { s.Files[0].Path = "alerting/kustomize/base/rendered/../x" }, "alerting/conf.d"},
		"render config not clean": {func(s *RenderedSplit) { s.RenderConfig = "alerting//da-render.yaml" }, "alerting/conf.d"},
		// The publish marker keeps one path per line.
		"file with a line break": {func(s *RenderedSplit) {
			s.Files[0].Path = "alerting/kustomize/base/rendered/x\nalerting/conf.d/t-b.yaml"
		}, "alerting/conf.d"},
		"out_dir with a control char": {func(s *RenderedSplit) {
			s.OutDir = "alerting/kustomize/base/rendered\x7f"
			s.Files[0].Path = s.OutDir + "/configmaps.yaml"
		}, "alerting/conf.d"},
	} {
		s := ok()
		tc.mutate(s)
		if err := renderedSplitProblem(s, tc.confRel); !errors.Is(err, ErrRenderedSplitRefused) {
			t.Errorf("%s: err = %v, want ErrRenderedSplitRefused", name, err)
		}
	}
}

// The judged = written check of the split (checkRenderedStaged): an index
// holding anything else under out_dir than the split — an extra entry, other
// bytes — refuses the write.
func TestRendered_StagedSplitIsHeldToTheJudgedBytes(t *testing.T) {
	t.Parallel()
	r := newRenderedRepo(t, true, false)
	w := r.writer(t, nil)
	split, _ := fakeSplit(r.base, nil)
	rels, err := w.stageRendered(r.top, nil, split)
	if err != nil {
		t.Fatal(err)
	}
	if strings.Join(rels, " ") != rsOut+"/new.yaml "+rsOut+"/stale.yaml" {
		t.Fatalf("changed = %v, want new.yaml added and stale.yaml removed", rels)
	}
	oids := map[string]string{}
	for _, f := range split.Files {
		oids[f.Path] = gitOut(t, r.top, "rev-parse", ":"+f.Path)
	}
	if err := w.checkRenderedStaged(r.top, nil, split, oids); err != nil {
		t.Fatalf("the split as staged refused: %v", err)
	}
	// An extra entry under out_dir.
	gitRun(t, r.top, "update-index", "--add", "--cacheinfo", "100644,"+oids[rsOut+"/keep.yaml"]+","+rsOut+"/extra.yaml")
	if err := w.checkRenderedStaged(r.top, nil, split, oids); !errors.Is(err, ErrContentNormalized) || !strings.Contains(err.Error(), "extra.yaml") {
		t.Fatalf("an extra entry: err = %v", err)
	}
	gitRun(t, r.top, "update-index", "--force-remove", rsOut+"/extra.yaml")
	// Other bytes at a split path.
	other := gitOut(t, r.top, "rev-parse", "HEAD:"+rsOut+"/stale.yaml")
	gitRun(t, r.top, "update-index", "--cacheinfo", "100644,"+other+","+rsOut+"/new.yaml")
	if err := w.checkRenderedStaged(r.top, nil, split, oids); !errors.Is(err, ErrContentNormalized) || !strings.Contains(err.Error(), "new.yaml") {
		t.Fatalf("other bytes: err = %v", err)
	}
}

// The end-to-end check of what the customer's CI holds (#4570): the split
// committed with a write is byte for byte what da-guard confd-split gives
// for the committed conf.d. The fake validator splits the judged tree (base
// + write) with the real da-guard, as the generator service does; after a
// direct single and a direct batch write, the new HEAD is checked out and
// split again, and the two must be identical.
func TestRendered_DaGuardResplitMatchesTheCommit(t *testing.T) {
	bin := os.Getenv("DA_GUARD_BINARY")
	if bin == "" {
		t.Skip("DA_GUARD_BINARY is not set: build da-guard (sh scripts/ops/go_build.sh components/threshold-exporter/app ./cmd/da-guard <out>) and point DA_GUARD_BINARY at it to run this check")
	}
	t.Parallel()
	r := newRenderedRepo(t, false, false)
	// A real split at the base, plus a stale shard the next split drops.
	base := daGuardSplitOf(t, bin, r.top, r.base, nil)
	for _, f := range append(base.Files, RenderedFile{Path: rsOut + "/old.yaml", Content: []byte("old\n")}) {
		full := filepath.Join(r.top, filepath.FromSlash(f.Path))
		if err := os.MkdirAll(filepath.Dir(full), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(full, f.Content, 0o644); err != nil {
			t.Fatal(err)
		}
	}
	gitRun(t, r.top, "add", ".")
	gitRun(t, r.top, "commit", "-q", "-m", "split")
	v := &recordingValidator{split: func(base string, files []ProposedFile) (*RenderedSplit, error) {
		return daGuardSplitOf(t, bin, r.top, base, files), nil
	}}
	w := r.writer(t, v)
	if _, err := w.Put(context.Background(), PutRequest{TenantID: rsTenant, Author: rsEmail, Body: rsBody}); err != nil {
		t.Fatal(err)
	}
	assertResplitMatches(t, bin, r.top)
	assertServingClean(t, r)
	const bodyB = "tenants:\n  t-b:\n    container_cpu: \"70\"\n"
	if _, err := w.WriteBatch(context.Background(), []BatchOp{{TenantID: "t-b", Merge: mergeTo(bodyB)},
		{TenantID: rsTenant, Merge: mergeTo(strings.Replace(rsBody, "70", "75", 1))}}, rsEmail); err != nil {
		t.Fatal(err)
	}
	assertResplitMatches(t, bin, r.top)
	assertServingClean(t, r)
	if n := gitOut(t, r.top, "rev-list", "--count", "HEAD"); n != "4" {
		t.Errorf("commits = %s, want 4 (initial, split, write, batch)", n)
	}
	if _, err := exec.Command("git", "-C", r.top, "cat-file", "-e", "HEAD:"+rsOut+"/old.yaml").CombinedOutput(); err == nil {
		t.Error("the stale shard is still committed")
	}
}

// daGuardSplitOf is `da-guard confd-split --render-config` of rev's tree in
// repo with files (conf.d-relative) written over it, as RenderedSplit.
func daGuardSplitOf(t *testing.T, bin, repo, rev string, files []ProposedFile) *RenderedSplit {
	t.Helper()
	tree := checkoutTree(t, repo, rev)
	for _, f := range files {
		p := filepath.Join(tree, rsConf, filepath.FromSlash(f.Path))
		if err := os.MkdirAll(filepath.Dir(p), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(p, f.Content, 0o644); err != nil {
			t.Fatal(err)
		}
	}
	split := &RenderedSplit{RenderConfig: rsConfig, OutDir: rsOut}
	for _, p := range resplit(t, bin, tree) {
		b, err := os.ReadFile(filepath.Join(tree, filepath.FromSlash(p)))
		if err != nil {
			t.Fatal(err)
		}
		split.Files = append(split.Files, RenderedFile{Path: p, Content: b})
	}
	return split
}

// checkoutTree extracts rev's tree of repo into a fresh directory.
func checkoutTree(t *testing.T, repo, rev string) string {
	t.Helper()
	dir := t.TempDir()
	tar := filepath.Join(t.TempDir(), "tree.tar")
	gitRun(t, repo, "archive", "-o", tar, rev)
	if out, err := exec.Command("tar", "-xf", tar, "-C", dir).CombinedOutput(); err != nil {
		t.Fatalf("tar: %v\n%s", err, out)
	}
	return dir
}

// resplit removes tree's out dir and splits its conf.d again with bin; it
// returns the out dir's files (top-level-relative, sorted).
func resplit(t *testing.T, bin, tree string) []string {
	t.Helper()
	if err := os.RemoveAll(filepath.Join(tree, filepath.FromSlash(rsOut))); err != nil {
		t.Fatal(err)
	}
	cmd := exec.Command(bin, "confd-split", "--config-dir", filepath.Join(tree, rsConf),
		"--render-config", filepath.Join(tree, rsConfig))
	if out, err := cmd.CombinedOutput(); err != nil {
		t.Fatalf("da-guard confd-split: %v\n%s", err, out)
	}
	return splitOnDisk(t, tree)
}

// assertResplitMatches checks out HEAD twice: the committed split, and a
// copy split again with da-guard; they must be identical, file for file.
func assertResplitMatches(t *testing.T, bin, repo string) {
	t.Helper()
	committed := checkoutTree(t, repo, "HEAD")
	again := checkoutTree(t, repo, "HEAD")
	want := splitOnDisk(t, committed)
	got := resplit(t, bin, again)
	if len(want) == 0 || strings.Join(got, "|") != strings.Join(want, "|") {
		t.Fatalf("re-split files %v, committed %v", got, want)
	}
	for _, p := range want {
		a, err := os.ReadFile(filepath.Join(committed, filepath.FromSlash(p)))
		if err != nil {
			t.Fatal(err)
		}
		b, err := os.ReadFile(filepath.Join(again, filepath.FromSlash(p)))
		if err != nil {
			t.Fatal(err)
		}
		if string(a) != string(b) {
			t.Fatalf("%s: the committed split differs from da-guard's re-split", p)
		}
	}
}

// A publish marker naming the split's paths (a direct write published, but
// its serving worktree not brought up) is settled by RecoverBatchPublish:
// the split's paths outside conf.d are brought up to HEAD, a removed shard
// deleted, a new one's directory created.
func TestRendered_RecoveryBringsTheSplitUp(t *testing.T) {
	t.Parallel()
	r := newRenderedRepo(t, true, false)
	w := r.writer(t, nil)
	if _, err := w.Put(context.Background(), PutRequest{TenantID: rsTenant, Author: rsEmail, Body: rsBody}); err != nil {
		t.Fatal(err)
	}
	// The serving worktree behind the commit: the split's directory gone
	// (as before a first-ever split), the removed shard still in the real
	// index.
	if err := os.RemoveAll(filepath.Join(r.top, "kustomize")); err != nil {
		t.Fatal(err)
	}
	gitRun(t, r.top, "update-index", "--add", "--cacheinfo",
		"100644,"+gitOut(t, r.top, "rev-parse", r.base+":"+rsOut+"/stale.yaml")+","+rsOut+"/stale.yaml")
	if err := w.writePublishMarker(gitRevParse(t, r.top, "HEAD"),
		[]string{rsConf + "/t-a.yaml", rsOut + "/new.yaml", rsOut + "/stale.yaml"}); err != nil {
		t.Fatal(err)
	}
	if err := w.RecoverBatchPublish(); err != nil {
		t.Fatal(err)
	}
	// keep.yaml was not in the marker: put back by hand, as it was.
	gitRun(t, r.top, "checkout", "--", rsOut+"/keep.yaml")
	assertServingClean(t, r)
	if markerExists(t, w) {
		t.Error("the marker outlived its recovery")
	}
}

// A git failure while the split is checked names git's own reason.
func TestRendered_GitFailureCarriesGitsReason(t *testing.T) {
	t.Parallel()
	w := newTestWriter(t.TempDir(), t.TempDir())
	err := w.refuseFileAboveOutDir(t.TempDir(), nil, "kustomize/base/rendered")
	if err == nil || !strings.Contains(err.Error(), "not a git repository") {
		t.Fatalf("err = %v, want git's reason", err)
	}
}

// readMarker is the publish marker's paths, or nil when there is none.
func readMarker(t *testing.T, w *Writer) []string {
	t.Helper()
	p, err := w.publishMarkerPath()
	if err != nil {
		t.Fatal(err)
	}
	raw, err := os.ReadFile(p)
	if errors.Is(err, os.ErrNotExist) {
		return nil
	}
	if err != nil {
		t.Fatal(err)
	}
	_, rels, _, err := parsePublishMarker(raw)
	if err != nil {
		t.Fatal(err)
	}
	return rels
}

// The marker a write itself records before it advances the branch names the
// split's paths it changed, so a write that dies after the ref update (or
// whose serving sync fails) leaves recovery what it needs: replaying that
// very marker over a serving worktree still at the base brings the split up
// to HEAD.
func TestRendered_TheWritesOwnMarkerRecoversTheSplit(t *testing.T) {
	t.Parallel()
	for _, batch := range []bool{false, true} {
		r := newRenderedRepo(t, true, false)
		w := r.writer(t, nil)
		var marked []string
		if batch {
			w.hooks.beforeBatchSync = func() error { marked = readMarker(t, w); return errors.New("sync interrupted") }
			_, err := w.WriteBatch(context.Background(), []BatchOp{{TenantID: rsTenant, Merge: mergeTo(rsBody)}}, rsEmail)
			var committed *BatchCommittedError
			if !errors.As(err, &committed) {
				t.Fatalf("batch: err = %v, want *BatchCommittedError", err)
			}
		} else {
			w.hooks.beforeCASAdvance = func() { marked = readMarker(t, w) }
			if _, err := w.Put(context.Background(), PutRequest{TenantID: rsTenant, Author: rsEmail, Body: rsBody}); err != nil {
				t.Fatal(err)
			}
		}
		for _, p := range []string{rsOut + "/new.yaml", rsOut + "/stale.yaml"} {
			if !slices.Contains(marked, p) {
				t.Fatalf("batch %v: the marker %q does not name %s", batch, marked, p)
			}
		}
		head := gitRevParse(t, r.top, "HEAD")
		if !batch {
			// As if the process died between the ref update and the sync:
			// the serving split and its index entries still the base's.
			gitRun(t, r.top, "checkout", r.base, "--", rsOut)
			if err := os.Remove(filepath.Join(r.top, filepath.FromSlash(rsOut), "new.yaml")); err != nil {
				t.Fatal(err)
			}
			gitRun(t, r.top, "rm", "-q", "--cached", "--", rsOut+"/new.yaml")
			if err := w.writePublishMarker(head, marked); err != nil {
				t.Fatal(err)
			}
		}
		if err := w.RecoverBatchPublish(); err != nil {
			t.Fatalf("batch %v: recover: %v", batch, err)
		}
		assertServingClean(t, r)
		if markerExists(t, w) {
			t.Errorf("batch %v: the marker outlived its recovery", batch)
		}
	}
}

// refuseFileAboveOutDir reads index entries, not `:<path>` revisions: a
// submodule's gitlink above out_dir is refused (as a revision it reads
// "missing"), and an ancestor whose name looks like a stage (`0:k`) is the
// path itself, not stage 0 of `k`.
func TestRendered_AnEntryAboveOutDirIsReadAsAPath(t *testing.T) {
	t.Parallel()
	r := newRenderedRepo(t, false, false)
	w := r.writer(t, nil)
	blob := gitOut(t, r.top, "rev-parse", r.base+":"+rsConfig)
	gitRun(t, r.top, "update-index", "--add", "--cacheinfo", "160000,"+r.base+",g/sub")
	gitRun(t, r.top, "update-index", "--add", "--cacheinfo", "100644,"+blob+",k")
	for outDir, refused := range map[string]bool{
		"g/sub/rendered": true,  // below a gitlink
		"g/sub":          true,  // a gitlink itself
		"k":              true,  // a file itself
		"k/rendered":     true,  // below a file
		"0:k/rendered":   false, // `0:k` is no entry; `k` (stage 0) is
		"g/x/rendered":   false,
	} {
		err := w.refuseFileAboveOutDir(r.top, nil, outDir)
		if got := errors.Is(err, ErrRenderedSplitRefused); got != refused || (!refused && err != nil) {
			t.Errorf("%s: err = %v, want refused %v", outDir, err, refused)
		}
	}
}

// splitRefusingValidator answers a split that cannot be committed in its
// own terms (RenderedSplitRefuser), as the generator gate does.
type splitRefusingValidator struct{ *recordingValidator }

type errSplitRefused struct{ problem string }

func (e *errSplitRefused) Error() string { return "refused: " + e.problem }

func (splitRefusingValidator) RefuseRenderedSplit(problem string) error {
	return &errSplitRefused{problem: problem}
}

// A split that cannot be committed is the validator's refusal in every path
// (the gate's: a 422, not a 500 nor a "git commit" failure), still
// ErrRenderedSplitRefused, and leaves nothing.
func TestRendered_AnUncommittableSplitIsTheValidatorsRefusal(t *testing.T) {
	t.Parallel()
	for _, mode := range []string{"single", "batch", "pr", "prbatch"} {
		for name, mutate := range map[string]func(s *RenderedSplit){
			"checked before staging": func(s *RenderedSplit) { s.RenderConfig = "kustomize/da-render.yaml" },
			"found while staging": func(s *RenderedSplit) {
				s.OutDir = rsConfig + "/rendered"
				s.Files = []RenderedFile{{Path: rsConfig + "/rendered/x.yaml", Content: []byte("x\n")}}
			},
		} {
			r := newRenderedRepo(t, true, mode == "pr" || mode == "prbatch")
			w := newTestWriter(r.conf, r.top)
			w.SetValidator(splitRefusingValidator{&recordingValidator{split: func(base string, files []ProposedFile) (*RenderedSplit, error) {
				s, _ := fakeSplit(base, files)
				mutate(s)
				return s, nil
			}}})
			before := readServingState(t, r)
			var err error
			switch mode {
			case "single":
				_, err = w.Put(context.Background(), PutRequest{TenantID: rsTenant, Author: rsEmail, Body: rsBody})
			case "batch":
				_, err = w.WriteBatch(context.Background(), []BatchOp{{TenantID: rsTenant, Merge: mergeTo(rsBody)}}, rsEmail)
			case "pr":
				_, err = w.PutPR(context.Background(), PutRequest{TenantID: rsTenant, Author: rsEmail, Body: rsBody})
			case "prbatch":
				_, err = w.WritePRBatch(context.Background(), []PRBatchOp{{TenantID: rsTenant, Merge: mergeTo(rsBody)}}, rsEmail)
			}
			var refused *errSplitRefused
			if !errors.As(err, &refused) || !errors.Is(err, ErrRenderedSplitRefused) {
				t.Errorf("%s, %s: err = %v, want the validator's refusal", mode, name, err)
				continue
			}
			if strings.Contains(err.Error(), "git commit") {
				t.Errorf("%s, %s: answered as a git failure: %v", mode, name, err)
			}
			assertServingState(t, r, before, r.base)
		}
	}
}
