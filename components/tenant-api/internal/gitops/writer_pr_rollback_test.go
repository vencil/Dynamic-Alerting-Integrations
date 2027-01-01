package gitops

// Rollback / failure-path coverage for PutPR + WritePRBatch (ROI refactor
// R3, E2). The invariant every test here pins: ANY mid-flight failure must
// leave the repo re-anchored on a CLEAN base with the half-built feature
// branch deleted — a failed write for tenant A must never pollute the next
// tenant's PR (dirty tree, stray branch, or half-committed file).
//
// Fault injection follows writer_hardening_test.go's fixture style: real
// local git repos (initRepoOnMain / seedTenantRepo / addBareRemote) with the
// failure induced structurally — an empty commit ident (the in-repo `git
// commit` itself fails after write + add succeeded), or a MergeFunc that
// succeeds at pre-flight and fails under the lock. A tenant-file write
// failure is injected through the per-Writer writeTenantFile seam: since
// #2939 the write replaces the entry by rename, and a tenant file committed
// as a dangling symlink — the structural injection it used to be — is now
// the repair path (pinned below: success, and a clean base afterwards).

import (
	"context"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

// assertCleanOnBase asserts the repo is back on `base` with a clean working
// tree and no leftover feature branch matching branchPrefix — the "next
// tenant is not polluted" invariant shared by every rollback test.
func assertCleanOnBase(t *testing.T, dir, base, branchPrefix string) {
	t.Helper()
	if cur := gitOut(t, dir, "rev-parse", "--abbrev-ref", "HEAD"); cur != base {
		t.Errorf("after failure, HEAD on %q, want %q (tree stranded off base)", cur, base)
	}
	if st := gitOut(t, dir, "status", "--porcelain"); st != "" {
		t.Errorf("after failure, working tree dirty (would pollute the next write):\n%s", st)
	}
	if b := gitOut(t, dir, "branch", "--format=%(refname:short)"); strings.Contains(b, branchPrefix) {
		t.Errorf("after failure, a %s* branch was left behind:\n%s", branchPrefix, b)
	}
}

// commitDanglingTenantLink commits `<id>.yaml` on main as a symlink into a
// directory that does not exist: the resolver names it as the tenant's
// (existing) file, and reading it is ENOENT (a new tenant as far as the
// merge and validators can tell). The write replaces the link with a regular
// file (writeFileAtomic, #2939) instead of writing through it.
func commitDanglingTenantLink(t *testing.T, repo, tenantID string) {
	t.Helper()
	link := filepath.Join(repo, tenantID+".yaml")
	if err := os.Symlink(filepath.Join("no-such-dir", tenantID+".yaml"), link); err != nil {
		t.Skipf("symlink unsupported: %v", err)
	}
	gitRun(t, repo, "add", tenantID+".yaml")
	gitRun(t, repo, "commit", "-m", "dangling tenant link")
}

// TestPutPR_DanglingTenantLinkIsReplacedAndBaseStaysClean: the tenant file
// is a committed dangling symlink → PutPR replaces it on the feature branch
// (#2939's repair path, not a write through the link) and still returns the
// tree to a clean base.
func TestPutPR_DanglingTenantLinkIsReplacedAndBaseStaysClean(t *testing.T) {
	repo := initRepoOnMain(t)
	commitDanglingTenantLink(t, repo, "db-a")
	addBareRemote(t, repo) // the push must succeed (#1724)
	w := newTestWriter(repo, repo)

	res, err := w.PutPR(context.Background(), PutRequest{TenantID: "db-a", Author: "alice@example.com", Body: validTenantYAML})
	if err != nil {
		t.Fatalf("PutPR over a dangling tenant symlink: %v, want the repair accepted", err)
	}
	if ls := gitOut(t, repo, "ls-tree", originRef(res.BranchName), "db-a.yaml"); !strings.HasPrefix(ls, "100644 blob ") {
		t.Errorf("db-a.yaml on %s = %q, want a regular file", res.BranchName, ls)
	}
	if cur := gitOut(t, repo, "rev-parse", "--abbrev-ref", "HEAD"); cur != "main" {
		t.Errorf("HEAD on %q, want main", cur)
	}
	if st := gitOut(t, repo, "status", "--porcelain"); st != "" {
		t.Errorf("working tree dirty after the write:\n%s", st)
	}
}

// errInjectedWrite is the tenant-file write failure the writeTenantFile seam
// injects: under euid 0 nothing structural makes the rename fail once the
// write is reached (a directory or a FIFO is refused earlier, as not a
// regular file).
var errInjectedWrite = errors.New("injected: no space left on device")

// failTenantWrite makes w's tenant-file writes fail (writeTenantFile seam).
func failTenantWrite(w *Writer) {
	w.hooks.writeTenantFile = func(string, []byte, os.FileMode) error { return errInjectedWrite }
}

// TestPutPR_WriteFileFailureRollsBack: the tenant-file write fails AFTER
// the feature branch was created → PutPR must delete the branch and
// re-anchor on a clean base.
func TestPutPR_WriteFileFailureRollsBack(t *testing.T) {
	repo := initRepoOnMain(t)
	w := newTestWriter(repo, repo)
	failTenantWrite(w)

	_, err := w.PutPR(context.Background(), PutRequest{TenantID: "db-a", Author: "alice@example.com", Body: validTenantYAML})
	if !errors.Is(err, errInjectedWrite) {
		t.Fatalf("err = %v, want the injected write failure", err)
	}
	if !strings.Contains(err.Error(), "write file") {
		t.Errorf("error = %q, want it to carry the 'write file' failure semantics", err.Error())
	}
	assertCleanOnBase(t, repo, "main", "tenant-api/")
}

// TestWritePRBatch_WriteFileFailureRollsBack: the per-op write-failure arm —
// branch dropped, base clean, error names the tenant.
func TestWritePRBatch_WriteFileFailureRollsBack(t *testing.T) {
	repo := initRepoOnMain(t)
	w := newTestWriter(repo, repo)
	failTenantWrite(w)

	merge := func(existing []byte) (string, error) {
		return "tenants:\n  db-a:\n    _silent_mode: \"warning\"\n", nil
	}
	_, err := w.WritePRBatch(context.Background(),
		[]PRBatchOp{{TenantID: "db-a", Merge: merge}}, "op@example.com")
	if !errors.Is(err, errInjectedWrite) {
		t.Fatalf("err = %v, want the injected write failure", err)
	}
	if !strings.Contains(err.Error(), "write file for db-a") {
		t.Errorf("error = %q, want 'write file for db-a'", err.Error())
	}
	assertCleanOnBase(t, repo, "main", "tenant-api/batch/")
}

// TestPutPR_CommitFailureRollsBack: the commit-failure arm — the file
// write AND `git add` both succeed in the staging worktree, then the commit
// itself fails (empty author identity → git's "empty ident name" refusal,
// which overrides repo-local config via the inline `-c user.name=`). The
// staging worktree and the branch are removed; the serving tree was never
// written, so it stays clean on base.
func TestPutPR_CommitFailureRollsBack(t *testing.T) {
	repo := initRepoOnMain(t)
	w := newTestWriter(repo, repo)

	// Empty author email → gitCommitPaths' inline `-c user.name=` / `-c
	// user.email=` resolve to empty idents and the commit fails AFTER the
	// in-repo write + add succeeded.
	_, err := w.PutPR(context.Background(), PutRequest{TenantID: "db-a", Author: "", Body: validTenantYAML})
	if err == nil {
		t.Fatal("expected PutPR to fail when the commit ident is empty, got nil")
	}
	if !strings.Contains(err.Error(), "commit on branch") {
		t.Errorf("error = %q, want the 'commit on branch' failure semantics", err.Error())
	}
	assertCleanOnBase(t, repo, "main", "tenant-api/")
}

// TestWritePRBatch_EmptyOps: the guard clause — an empty batch is a hard
// error before any git activity.
func TestWritePRBatch_EmptyOps(t *testing.T) {
	dir := initRepoOnMain(t)
	w := newTestWriter(dir, dir)
	if _, err := w.WritePRBatch(context.Background(), nil, "op@example.com"); err == nil {
		t.Fatal("expected an error for an empty batch, got nil")
	} else if !strings.Contains(err.Error(), "empty batch operations") {
		t.Errorf("error = %q, want 'empty batch operations'", err.Error())
	}
}

// TestWritePRBatch_SecondOpMergeFailureRollsBack: op 1 is written on the
// batch branch's staging tree, then op 2's merge fails under the lock — the
// batch must drop the whole branch including op 1's change, leave the base
// untouched, and propagate the failure.
func TestWritePRBatch_SecondOpMergeFailureRollsBack(t *testing.T) {
	dir := seedTenantRepo(t) // main: db-a.yaml + _defaults.yaml
	w := newTestWriter(dir, dir)
	mainHead := gitOut(t, dir, "rev-parse", "main")

	okMerge := func(existing []byte) (string, error) {
		return string(existing) + "    _silent_mode: warning\n", nil
	}
	sentinel := errors.New("op2 merge blew up under the lock")
	flakyMerge := func(existing []byte) (string, error) {
		return "", sentinel
	}

	_, err := w.WritePRBatch(context.Background(), []PRBatchOp{
		{TenantID: "db-a", Merge: okMerge},
		{TenantID: "db-b", Merge: flakyMerge},
	}, "op@example.com")
	if !errors.Is(err, sentinel) {
		t.Fatalf("WritePRBatch error = %v, want it to propagate the op-2 merge failure", err)
	}

	assertCleanOnBase(t, dir, "main", "tenant-api/batch/")
	// Op 1's commit must have died with the branch: main is unmoved and its
	// db-a.yaml does not carry op 1's patch.
	if head := gitOut(t, dir, "rev-parse", "main"); head != mainHead {
		t.Errorf("main moved %s → %s during a failed batch", mainHead, head)
	}
	if content := gitOut(t, dir, "show", "main:db-a.yaml"); strings.Contains(content, "_silent_mode") {
		t.Errorf("op 1's patch leaked onto main despite the batch failing:\n%s", content)
	}
}

// TestWritePRBatch_DanglingTenantLinkIsReplacedAndBaseStaysClean: the batch
// form — the op replaces the committed dangling link on the batch branch
// (#2939), and the serving tree stays clean on base.
func TestWritePRBatch_DanglingTenantLinkIsReplacedAndBaseStaysClean(t *testing.T) {
	repo := initRepoOnMain(t)
	commitDanglingTenantLink(t, repo, "db-a")
	addBareRemote(t, repo) // the push must succeed (#1724)
	w := newTestWriter(repo, repo)

	merge := func(existing []byte) (string, error) {
		return "tenants:\n  db-a:\n    _silent_mode: \"warning\"\n", nil
	}
	res, err := w.WritePRBatch(context.Background(),
		[]PRBatchOp{{TenantID: "db-a", Merge: merge}}, "op@example.com")
	if err != nil {
		t.Fatalf("WritePRBatch over a dangling tenant symlink: %v, want the repair accepted", err)
	}
	if ls := gitOut(t, repo, "ls-tree", originRef(res.BranchName), "db-a.yaml"); !strings.HasPrefix(ls, "100644 blob ") {
		t.Errorf("db-a.yaml on %s = %q, want a regular file", res.BranchName, ls)
	}
	if cur := gitOut(t, repo, "rev-parse", "--abbrev-ref", "HEAD"); cur != "main" {
		t.Errorf("HEAD on %q, want main", cur)
	}
	if st := gitOut(t, repo, "status", "--porcelain"); st != "" {
		t.Errorf("working tree dirty after the batch:\n%s", st)
	}
}

// TestWritePRBatch_DeletesLocalBranchAfterConfirmedPush mirrors the #641
// single-write regression for the batch path: after a CONFIRMED push the
// local batch branch must be dropped (the remote copy feeds the PR), so the
// long-lived replica doesn't leak one loose ref per batch.
func TestWritePRBatch_DeletesLocalBranchAfterConfirmedPush(t *testing.T) {
	dir := seedTenantRepo(t)
	addBareRemote(t, dir)
	w := newTestWriter(dir, dir)

	merge := func(existing []byte) (string, error) {
		return string(existing) + "    _silent_mode: warning\n", nil
	}
	res, err := w.WritePRBatch(context.Background(),
		[]PRBatchOp{{TenantID: "db-a", Merge: merge}}, "op@example.com")
	if err != nil {
		t.Fatalf("WritePRBatch: %v", err)
	}
	// Local branch gone…
	if b := gitOut(t, dir, "branch", "--format=%(refname:short)"); strings.Contains(b, res.BranchName) {
		t.Errorf("local batch branch %s still present after successful push (#641 leak):\n%s", res.BranchName, b)
	}
	// …remote branch present (the PR needs it) — gitOut aborts the test on miss.
	gitOut(t, dir, "rev-parse", "--verify", fmt.Sprintf("refs/remotes/origin/%s", res.BranchName))
}

// TestPutPR_NoOpBodyReturnsNoChanges: the body is byte-identical to what the
// base branch already holds, so `git add` stages nothing and the feature branch
// would carry no commits. Pushing that branch and asking the forge to open a
// change-free PR/MR is a 422 plus a leaked branch, so PutPR must roll the
// branch back and report ErrNoChanges — the same clean outcome WritePRBatch
// already returns for an all-no-op batch (#1102).
func TestPutPR_NoOpBodyReturnsNoChanges(t *testing.T) {
	repo := initRepoOnMain(t)
	w := newTestWriter(repo, repo)

	// The platform file's entry for tx gives a notice, and the body is
	// byte-identical to the base. The two are orthogonal — validate() runs before anything is staged —
	// so the no-op path is exactly where a dropped notice would go unnoticed.
	// Asserting only `res != nil` would stay green with the notices thrown away.
	const body = "tenants:\n  tx:\n    mysql_threads_running: \"70\"\n"

	// Land the content on the base branch first.
	if err := os.WriteFile(filepath.Join(repo, "_defaults.yaml"),
		[]byte("defaults:\n  mysql_threads_running: 90\n"), 0o644); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(repo, "_platform.yaml"), []byte(noticePlatform), 0o644); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(repo, "tx.yaml"), []byte(body), 0o644); err != nil {
		t.Fatal(err)
	}
	gitRun(t, repo, "add", ".")
	gitRun(t, repo, "commit", "-m", "base content")

	res, err := w.PutPR(context.Background(), onRemote(w.configDir, PutRequest{TenantID: "tx", Author: "alice@example.com", Body: body}))
	if !errors.Is(err, ErrNoChanges) {
		t.Fatalf("err = %v, want ErrNoChanges for a body matching the base", err)
	}
	if res == nil {
		t.Fatal("result is nil; ErrNoChanges must still carry the notices channel")
	}
	assertPlatformNotice(t, "PutPR", res.Notices, "nope")
	assertCleanOnBase(t, repo, "main", "tenant-api/")
}
