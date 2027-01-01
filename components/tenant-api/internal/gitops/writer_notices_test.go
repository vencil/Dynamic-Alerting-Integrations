package gitops

// A write's advisory notices reach its caller on every write entry point, a
// no-op write included, and never block it. The notice here is the one a
// platform file's own problem gives the tenant it names
// (writer_platform_layer_test.go, which covers Put).

import (
	"context"
	"errors"
	"os"
	"os/exec"
	"path/filepath"
	"testing"
)

// noticePlatform is a platform file whose entry for tx elects a profile that
// does not exist: every judged write to tx gets a notice naming it.
const noticePlatform = "tenants:\n  tx:\n    _profile: nope\n"

// noticePRRepo is the PR-mode repo over the platform-layer tree with
// noticePlatform; tx's file, when given, is part of the base.
func noticePRRepo(t *testing.T, txBody string) *Writer {
	t.Helper()
	dir := t.TempDir()
	files := map[string]string{"_defaults.yaml": platformLayerDefaults, "_platform.yaml": noticePlatform}
	if txBody != "" {
		files["tx.yaml"] = txBody
	}
	for name, body := range files {
		if err := os.WriteFile(filepath.Join(dir, name), []byte(body), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	initMainBranchRepo(t, dir)
	addBareRemote(t, dir) // the push must succeed (#1724)
	return newTestWriter(dir, dir)
}

// TestWriteBatchOneOp_ReturnsNotices covers the batch direct path, including
// the idempotent no-op short-circuit: a merge that changes nothing still
// reports the notice.
func TestWriteBatchOneOp_ReturnsNotices(t *testing.T) {
	w, _ := platformLayerRepo(t, noticePlatform)
	merge := func([]byte) (string, error) { return "tenants:\n  tx:\n    mysql_connections: \"91\"\n", nil }
	for _, step := range []string{"write", "byte-identical retry"} {
		notices, err := writeOneMerge(context.Background(), w, "tx", "op@example.com", merge)
		if err != nil {
			t.Fatalf("%s: %v", step, err)
		}
		assertPlatformNotice(t, step, notices, "nope")
	}
}

// initMainBranchRepo builds the PR-mode repo shape (PutPR anchors on a
// "main" base branch; push to the nonexistent origin fails and is swallowed).
func initMainBranchRepo(t *testing.T, dir string) {
	t.Helper()
	initGitRepo(t, dir)
	cmd := exec.Command("git", "-C", dir, "branch", "-M", "main")
	if out, err := cmd.CombinedOutput(); err != nil {
		t.Skipf("git branch -M main failed: %v\n%s", err, out)
	}
	// Commit the seeded files: a PR-mode batch is judged on the base it
	// branches from (#2900, a staging worktree), which holds only what is
	// committed.
	for _, args := range [][]string{{"add", "-A"}, {"commit", "-q", "--allow-empty", "-m", "seed"}} {
		if out, err := exec.Command("git", append([]string{"-C", dir}, args...)...).CombinedOutput(); err != nil {
			t.Fatalf("git %v: %v\n%s", args, err, out)
		}
	}
}

func TestPutPR_ResultCarriesNotices(t *testing.T) {
	t.Parallel()
	w := noticePRRepo(t, "")
	res, err := w.PutPR(context.Background(), PutRequest{TenantID: "tx", Author: "op@example.com", Body: platformLayerTenant})
	if err != nil {
		t.Fatalf("PutPR: %v", err)
	}
	assertPlatformNotice(t, "PutPR", res.Notices, "nope")
}

func TestWritePRBatch_AggregatesNotices(t *testing.T) {
	t.Parallel()
	w := noticePRRepo(t, "")
	res, err := w.WritePRBatch(context.Background(), []PRBatchOp{{TenantID: "tx",
		Merge: func([]byte) (string, error) { return platformLayerTenant, nil }}}, "op@example.com")
	if err != nil {
		t.Fatalf("WritePRBatch: %v", err)
	}
	assertPlatformNotice(t, "WritePRBatch", res.Notices, "nope")
}

// TestWritePRBatch_AllNoOp_PreservesNotices: the all-no-op path returns the
// aggregated notices ALONGSIDE ErrNoChanges, as the direct batch does for a
// merge that changes nothing.
func TestWritePRBatch_AllNoOp_PreservesNotices(t *testing.T) {
	t.Parallel()
	w := noticePRRepo(t, platformLayerTenant)
	// Identity merge: byte-identical to disk → every op is a no-op.
	res, err := w.WritePRBatch(context.Background(), []PRBatchOp{{TenantID: "tx",
		Merge: func(existing []byte) (string, error) { return string(existing), nil }}}, "op@example.com")
	if !errors.Is(err, ErrNoChanges) {
		t.Fatalf("all-no-op batch: want ErrNoChanges, got: %v", err)
	}
	if res == nil {
		t.Fatal("all-no-op batch must still return a result carrying the notices, got nil")
	}
	assertPlatformNotice(t, "all-no-op batch", res.Notices, "nope")
}
