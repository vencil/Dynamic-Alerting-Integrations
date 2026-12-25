package gitops

// The PR-mode writes (prWrite) commit and push in a staging worktree: the
// serving tree is only anchored on base, never checked out at the feature
// branch or written. And a PR batch has no pre-flight: an op that fails
// validation is refused per op, as every other refusal.

import (
	"context"
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

// hookValidator passes every judgement and runs fn while the generator
// judges — mid-write, under the writer lock.
type hookValidator struct{ fn func(ctx context.Context) }

func (v hookValidator) ValidateWrites(ctx context.Context, _ string, _ []ProposedFile) (*Judgement, error) {
	v.fn(ctx)
	return nil, nil
}

// While a PR write is judged, the serving tree is on main with main's
// tenant file; afterwards the write is on origin only. (A single PR write
// used to check its feature branch out in the serving tree and write the
// body there.)
func TestPutPR_ServingTreeStaysOnBaseDuringTheWrite(t *testing.T) {
	t.Parallel()
	dir := seedTreeRepo(t, map[string]string{"t1.yaml": tenantBody("t1")})
	mainHead := gitOut(t, dir, "rev-parse", "main")
	w := NewWriter(dir, dir)
	judged := false
	w.SetValidator(hookValidator{fn: func(context.Context) {
		judged = true
		if got := gitOut(t, dir, "symbolic-ref", "--short", "HEAD"); got != "main" {
			t.Errorf("serving HEAD during the write = %q, want main", got)
		}
		if got, _ := os.ReadFile(filepath.Join(dir, "t1.yaml")); string(got) != tenantBody("t1") {
			t.Errorf("serving t1.yaml during the write = %q, want main's", got)
		}
	}})

	res, err := w.PutPR(context.Background(), onRemote(w.configDir, PutRequest{TenantID: "t1", Author: "op@example.com", Body: silentBody("t1", "critical")}))
	if err != nil {
		t.Fatalf("PutPR: %v", err)
	}
	if !judged {
		t.Fatal("the generator was not asked")
	}
	if res.FilePath != filepath.Join(dir, "t1.yaml") {
		t.Errorf("FilePath = %q, want the serving tree's t1.yaml", res.FilePath)
	}
	if got := gitOut(t, dir, "rev-parse", "main"); got != mainHead {
		t.Errorf("main moved")
	}
	if got := gitOut(t, dir, "ls-remote", "origin", "refs/heads/"+res.BranchName); got == "" {
		t.Errorf("branch %s not on origin", res.BranchName)
	}
	if got := gitOut(t, dir, "for-each-ref", "--format=%(refname:short)", "refs/heads/"); got != "main" {
		t.Errorf("local branches left: %q", got)
	}
	if got := gitOut(t, dir, "worktree", "list", "--porcelain"); strings.Count(got, "worktree ") != 1 {
		t.Errorf("a staging worktree was left:\n%s", got)
	}
	assertCleanOnBase(t, dir, "main", "tenant-api/")
}

// A request cancelled after the commit is made and before the push pushes
// nothing (prWrite checks ctx before the push, for both PR writes).
func TestPutPR_CancelledBeforePushPushesNothing(t *testing.T) {
	t.Parallel()
	dir := seedTreeRepo(t, map[string]string{"t1.yaml": tenantBody("t1")})
	w := NewWriter(dir, dir)
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	w.SetValidator(hookValidator{fn: func(context.Context) { cancel() }})

	if _, err := w.PutPR(ctx, onRemote(w.configDir, PutRequest{TenantID: "t1", Author: "op@example.com", Body: silentBody("t1", "critical")})); !errors.Is(err, context.Canceled) {
		t.Fatalf("PutPR = %v, want context.Canceled", err)
	}
	if got := gitOut(t, dir, "ls-remote", "origin", "refs/heads/tenant-api/*"); got != "" {
		t.Errorf("a cancelled write pushed: %s", got)
	}
	assertCleanOnBase(t, dir, "main", "tenant-api/")
}

// An op whose merged body fails validation rejects the batch per op
// (*BatchRejectedError, ErrValidation in that op's outcome), the other op
// judged too — not a request-wide ErrValidation from a pre-flight.
func TestWritePRBatch_InvalidOpIsRejectedPerOp(t *testing.T) {
	t.Parallel()
	dir := seedTreeRepo(t, map[string]string{"t1.yaml": tenantBody("t1"), "t2.yaml": tenantBody("t2")})
	w := newTestWriter(dir, dir)
	good := func([]byte) (string, error) { return silentBody("t1", "critical"), nil }
	bad := func([]byte) (string, error) { return "{{invalid yaml", nil }

	_, err := w.WritePRBatch(context.Background(), []PRBatchOp{
		{TenantID: "t1", Merge: good},
		{TenantID: "t2", Merge: bad},
	}, "op@example.com")
	var rejected *BatchRejectedError
	if !errors.As(err, &rejected) {
		t.Fatalf("err = %v, want *BatchRejectedError", err)
	}
	if len(rejected.Outcomes) != 2 || rejected.Outcomes[0].Err != nil || !errors.Is(rejected.Outcomes[1].Err, ErrValidation) {
		t.Fatalf("outcomes = %+v, want op 0 accepted and op 1 ErrValidation", rejected.Outcomes)
	}
	if got := gitOut(t, dir, "ls-remote", "origin", "refs/heads/tenant-api/*"); got != "" {
		t.Errorf("a rejected batch pushed: %s", got)
	}
	assertCleanOnBase(t, dir, "main", "tenant-api/batch/")
}

// strandOnPRBranch checks a PR branch with a proposal out in dir's serving
// tree, as a version that wrote PR branches there could leave it.
func strandOnPRBranch(t *testing.T, dir string) {
	t.Helper()
	gitRun(t, dir, "checkout", "-q", "-b", "tenant-api/t9/20260101-000000-0000")
	if err := os.WriteFile(filepath.Join(dir, "t1.yaml"), []byte(silentBody("t1", "disable")), 0o644); err != nil {
		t.Fatal(err)
	}
	gitRun(t, dir, "commit", "-qam", "proposal")
}

// LeavePRBranch at startup puts a stranded tree back on base without
// refusing anything: no request was prepared on the branch yet. The first
// direct write then succeeds.
func TestLeavePRBranch_AtStartupReturnsToBase(t *testing.T) {
	t.Parallel()
	dir := seedTreeRepo(t, map[string]string{"t1.yaml": tenantBody("t1")})
	strandOnPRBranch(t, dir)
	w := newTestWriter(dir, dir)
	if err := w.LeavePRBranch(); err != nil {
		t.Fatalf("LeavePRBranch: %v", err)
	}
	if got := gitOut(t, dir, "symbolic-ref", "--short", "HEAD"); got != "main" {
		t.Fatalf("HEAD = %q, want main", got)
	}
	if _, err := w.Put(context.Background(), onDisk(w.configDir, PutRequest{TenantID: "t1", Author: "op@example.com", Body: silentBody("t1", "critical")})); err != nil {
		t.Fatalf("first direct write after startup: %v", err)
	}
}

// A startup return that fails leaves the check to the first direct write,
// which refuses itself (ErrTreeNotOnBase) as before.
func TestLeavePRBranch_FailedAtStartupLeavesItToTheFirstWrite(t *testing.T) {
	t.Parallel()
	dir := seedTreeRepo(t, map[string]string{"t1.yaml": tenantBody("t1")})
	strandOnPRBranch(t, dir)
	w := newTestWriter(dir, dir)
	lock := filepath.Join(dir, ".git", "index.lock")
	if err := os.WriteFile(lock, nil, 0o644); err != nil {
		t.Fatal(err)
	}
	if err := w.LeavePRBranch(); !errors.Is(err, ErrTreeNotOnBase) {
		t.Fatalf("LeavePRBranch with index.lock held = %v, want ErrTreeNotOnBase", err)
	}
	if err := os.Remove(lock); err != nil {
		t.Fatal(err)
	}
	if _, err := w.Put(context.Background(), onDisk(w.configDir, PutRequest{TenantID: "t1", Author: "op@example.com", Body: silentBody("t1", "critical")})); !errors.Is(err, ErrTreeNotOnBase) {
		t.Fatalf("first direct write = %v, want ErrTreeNotOnBase (tree back on base, retry)", err)
	}
	if got := gitOut(t, dir, "symbolic-ref", "--short", "HEAD"); got != "main" {
		t.Fatalf("HEAD = %q, want main", got)
	}
	if _, err := w.Put(context.Background(), onDisk(w.configDir, PutRequest{TenantID: "t1", Author: "op@example.com", Body: silentBody("t1", "critical")})); err != nil {
		t.Fatalf("retry: %v", err)
	}
}
