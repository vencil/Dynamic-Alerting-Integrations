package gitops

// #3173: a git command past its own deadline is ErrGitTimeout (not
// context.DeadlineExceeded), and a direct write whose ref update failed is
// decided by reading the branch back — not committed, committed, or (only
// when neither HEAD nor the branch can be read) unknown, with the write's
// publish marker (batch and single-tenant alike) kept for
// RecoverBatchPublish.
//
// The faults: a reference-transaction hook on refs/heads/main that sleeps
// past the Writer's git timeout in the "prepared" state (the ref has not
// moved) or the "committed" state (it has), optionally breaking HEAD and the
// branch ref first; and a git stub (Writer.gitBinary) that fails or hangs
// chosen commands. Every Writer gets its own timeout (no process-wide env).
// Tenant ids are fixture names (docs/internal/dev-rules.md §2).

import (
	"context"
	"errors"
	"io/fs"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"testing"
	"time"

	"github.com/vencil/tenant-api/internal/testutil"
)

const outcomeTimeout = 2 * time.Second

// refTxHook installs a reference-transaction hook in repo that, for a
// transaction touching refs/heads/main in state, runs act (sh; $new is the
// new id) and then sleeps past outcomeTimeout with its output detached, so
// the deadline kill of git returns at once.
func refTxHook(t *testing.T, repo, state, act string) {
	t.Helper()
	if runtime.GOOS == "windows" {
		t.Skip("sh hooks; run on Linux")
	}
	hook := filepath.Join(repo, ".git", "hooks", "reference-transaction")
	if err := os.MkdirAll(filepath.Dir(hook), 0o755); err != nil {
		t.Fatal(err)
	}
	script := "#!/bin/sh\n" +
		"in=$(cat)\n" +
		"line=$(printf '%s\\n' \"$in\" | grep ' refs/heads/main$')\n" +
		"[ -z \"$line\" ] && exit 0\n" +
		"[ \"$1\" = " + state + " ] || exit 0\n" +
		"new=$(printf '%s\\n' \"$line\" | cut -d' ' -f2)\n" +
		act + "\n" +
		"exec sleep 10 >/dev/null 2>&1 </dev/null\n"
	if err := testutil.WriteExecutable(hook, []byte(script), 0o755); err != nil {
		t.Fatal(err)
	}
}

// breakBranchAct is a refTxHook act that saves the new id to saved, points
// HEAD at a branch that does not exist and overwrites the branch ref with
// garbage: neither HEAD nor refs/heads/main can be read afterwards.
func breakBranchAct(repo, saved string) string {
	return "printf '%s\\n' \"$new\" > '" + saved + "'; " +
		"printf 'ref: refs/heads/zz-unreadable\\n' > '" + filepath.Join(repo, ".git", "HEAD") + "'; " +
		"printf 'garbage\\n' > '" + filepath.Join(repo, ".git", "refs", "heads", "main") + "'"
}

// repairBranch undoes breakBranchAct: the branch ref back at id, HEAD on
// main, and the hook removed.
func repairBranch(t *testing.T, repo, id string) {
	t.Helper()
	if err := os.WriteFile(filepath.Join(repo, ".git", "refs", "heads", "main"), []byte(id+"\n"), 0o644); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(repo, ".git", "HEAD"), []byte("ref: refs/heads/main\n"), 0o644); err != nil {
		t.Fatal(err)
	}
	if err := os.Remove(filepath.Join(repo, ".git", "hooks", "reference-transaction")); err != nil {
		t.Fatal(err)
	}
}

func outcomeWriter(t *testing.T, dir string) *Writer {
	t.Helper()
	w := newTestWriter(dir, dir)
	w.SetGitTimeout(outcomeTimeout)
	w.gitWaitDelay = 200 * time.Millisecond
	return w
}

func outcomeBatch(w *Writer, body string) ([]BatchOpOutcome, error) {
	return w.WriteBatch(context.Background(), []BatchOp{{TenantID: winTenant,
		Merge: func([]byte) (string, error) { return body, nil }}}, "alice@example.com")
}

func markerExists(t *testing.T, w *Writer) bool {
	t.Helper()
	p, err := w.publishMarkerPath()
	if err != nil {
		t.Fatal(err)
	}
	_, err = os.Stat(p)
	return err == nil
}

// The three outcomes of a git timeout at the ref update, single-tenant
// (gitCommitOnto) and batch (publishBatch) alike.
func TestGitTimeoutAtRefUpdate_Outcomes(t *testing.T) {
	t.Parallel()
	oldBody := winBody(winTenant, "60", "")
	newBody := winBody(winTenant, "90", "")
	for _, batch := range []bool{false, true} {
		write := func(w *Writer) error {
			if batch {
				_, err := outcomeBatch(w, newBody)
				return err
			}
			_, err := w.Put(context.Background(), onDisk(w.configDir, PutRequest{TenantID: winTenant, Author: "alice@example.com", Body: newBody}))
			return err
		}
		kind := "single"
		if batch {
			kind = "batch"
		}

		t.Run(kind+"/not committed", func(t *testing.T) {
			t.Parallel()
			dir := winRepo(t)
			base := gitRevParse(t, dir, "HEAD")
			refTxHook(t, dir, "prepared", ":")
			w := outcomeWriter(t, dir)
			err := write(w)
			if !errors.Is(err, ErrGitTimeout) || OutcomeOf(err) != WriteNotCommitted {
				t.Fatalf("err = %v (outcome %d), want ErrGitTimeout, not committed", err, OutcomeOf(err))
			}
			if errors.Is(err, context.DeadlineExceeded) {
				t.Errorf("a git timeout unwraps to context.DeadlineExceeded: %v", err)
			}
			if head := gitRevParse(t, dir, "HEAD"); head != base {
				t.Errorf("HEAD moved to %s", head)
			}
			if got := winServing(t, dir, winTenant); got != oldBody {
				t.Errorf("serving file = %q, want the old bytes", got)
			}
			if markerExists(t, w) {
				t.Error("publish marker left behind a write that did not publish")
			}
		})

		t.Run(kind+"/committed", func(t *testing.T) {
			t.Parallel()
			dir := winRepo(t)
			base := gitRevParse(t, dir, "HEAD")
			refTxHook(t, dir, "committed", ":")
			w := outcomeWriter(t, dir)
			if err := write(w); err != nil {
				t.Fatalf("err = %v, want nil: the ref moved before git was killed", err)
			}
			if head := gitRevParse(t, dir, "HEAD"); head == base {
				t.Fatal("HEAD did not move: the fault did not fire")
			}
			if got := gitT(t, dir, "show", "HEAD:"+winTenant+".yaml"); got != newBody {
				t.Errorf("HEAD holds %q", got)
			}
			if got := winServing(t, dir, winTenant); got != newBody {
				t.Errorf("serving file = %q, want the new bytes", got)
			}
			if markerExists(t, w) {
				t.Error("publish marker left behind a finished write")
			}
		})

		t.Run(kind+"/unknown", func(t *testing.T) {
			t.Parallel()
			dir := winRepo(t)
			saved := filepath.Join(t.TempDir(), "new")
			refTxHook(t, dir, "committed", breakBranchAct(dir, saved))
			w := outcomeWriter(t, dir)
			err := write(w)
			var unknown *WriteOutcomeUnknownError
			if !errors.As(err, &unknown) || OutcomeOf(err) != WriteUnknown {
				t.Fatalf("err = %v, want *WriteOutcomeUnknownError", err)
			}
			if errors.Is(err, ErrGitTimeout) || errors.Is(err, ErrConflict) {
				t.Errorf("an unknown outcome unwraps to its cause: %v", err)
			}
			if !errors.Is(unknown.Cause, ErrGitTimeout) {
				t.Errorf("Cause = %v, want the git timeout recorded", unknown.Cause)
			}
			moved, rerr := os.ReadFile(saved)
			if rerr != nil {
				t.Fatalf("the fault did not fire: %v", rerr)
			}
			if !markerExists(t, w) {
				t.Fatal("publish marker dropped: nothing can bring the worktree up to the branch")
			}
			// The branch did move: once it can be read, the next write's
			// recovery brings the serving file up to it.
			repairBranch(t, dir, strings.TrimSpace(string(moved)))
			if got := gitT(t, dir, "show", "HEAD:"+winTenant+".yaml"); got != newBody {
				t.Fatalf("HEAD holds %q: the ref did not move", got)
			}
			// Single-tenant too (#3173): the serving file was never written
			// (the write is not known to be published), so recovery writes
			// it and resets its index entry to the branch.
			if err := w.RecoverBatchPublish(); err != nil {
				t.Fatalf("RecoverBatchPublish: %v", err)
			}
			if markerExists(t, w) {
				t.Error("publish marker still present after recovery")
			}
			if got := winServing(t, dir, winTenant); got != newBody {
				t.Errorf("serving file = %q after recovery, want the branch's", got)
			}
			if st := gitT(t, dir, "status", "--porcelain", "--", winTenant+".yaml"); st != "" {
				t.Errorf("git status after recovery: %q", st)
			}
		})
	}
}

// refAndHeadFailingGit is a git stub: the batch's `update-ref` exits 1
// (after running it when ranFirst), and after that every `rev-parse HEAD`
// exits 1 — and, when branchToo, every `rev-parse --verify -q refs/heads/…`.
func refAndHeadFailingGit(t *testing.T, ranFirst, branchToo bool) string {
	t.Helper()
	if runtime.GOOS == "windows" {
		t.Skip("sh stub; run on Linux")
	}
	d := t.TempDir()
	flag := filepath.Join(d, "ref-failed")
	onUpdateRef := "touch '" + flag + "'; exit 1"
	if ranFirst {
		onUpdateRef = "git \"$@\"; touch '" + flag + "'; exit 1"
	}
	branchCase := ""
	if branchToo {
		branchCase = "  *rev-parse\\ --verify\\ -q\\ refs/heads/*) [ -e '" + flag + "' ] && exit 1 ;;\n"
	}
	stub := filepath.Join(d, "git")
	script := "#!/bin/sh\n" +
		"case \"$*\" in\n" +
		"  *update-ref*'tenant-api: batch'*) " + onUpdateRef + " ;;\n" +
		"  *rev-parse\\ HEAD) [ -e '" + flag + "' ] && exit 1 ;;\n" +
		branchCase +
		"esac\n" +
		"exec git \"$@\"\n"
	if err := testutil.WriteExecutable(stub, []byte(script), 0o755); err != nil {
		t.Fatal(err)
	}
	return stub
}

// #1535 item 6 / #3173 P2: publishBatch's update-ref fails (not a timeout)
// and HEAD cannot be read afterwards. FIXED(#3173): the branch ref is read
// directly (around the HEAD symref) and decides; only when it cannot be read
// either is the outcome unknown, with the publish marker kept. Before the
// fix every variant was a plain "not committed" error with the marker
// dropped — in the "ref moved" variants the batch was on the branch, the
// handler said nothing was written, and the serving file stayed behind.
func TestPublishBatch_RefFailsAndHeadUnreadable(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name                string
		ranFirst, branchToo bool
	}{
		{"ref unmoved, branch readable", false, false},
		{"ref moved, branch readable", true, false},
		{"ref unmoved, branch unreadable", false, true},
		{"ref moved, branch unreadable", true, true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			dir := winRepo(t)
			w := newTestWriter(dir, dir)
			w.gitBinary = refAndHeadFailingGit(t, tc.ranFirst, tc.branchToo)
			base := gitRevParse(t, dir, "HEAD")
			oldBody := winBody(winTenant, "60", "")
			body := winBody(winTenant, "90", "")
			out, err := outcomeBatch(w, body)
			head := gitRevParse(t, dir, "HEAD")
			if (head != base) != tc.ranFirst {
				t.Fatalf("HEAD moved = %v, want %v: the fault did not fire as meant", head != base, tc.ranFirst)
			}
			switch {
			case tc.branchToo:
				// Unknown: the marker stays, and recovery with a readable
				// HEAD settles it either way.
				var unknown *WriteOutcomeUnknownError
				if !errors.As(err, &unknown) || out != nil || unknown.Commit == "" {
					t.Fatalf("out=%v err=%v; want nil outcomes, *WriteOutcomeUnknownError", out, err)
				}
				if !markerExists(t, w) {
					t.Fatal("publish marker dropped on an unknown outcome")
				}
				if got := winServing(t, dir, winTenant); got != oldBody {
					t.Fatalf("serving file changed before recovery: %q", got)
				}
				w.gitBinary = "git"
				if err := w.RecoverBatchPublish(); err != nil {
					t.Fatalf("RecoverBatchPublish: %v", err)
				}
				if markerExists(t, w) {
					t.Error("publish marker still present after recovery")
				}
				want := oldBody
				if tc.ranFirst {
					want = body
				}
				if got := winServing(t, dir, winTenant); got != want {
					t.Errorf("serving file = %q after recovery, want %q", got, want)
				}
			case tc.ranFirst:
				// Committed, read through the branch ref: a clean success.
				if err != nil || out == nil {
					t.Fatalf("out=%v err=%v; want the batch's outcomes, nil", out, err)
				}
				if got := winServing(t, dir, winTenant); got != body {
					t.Errorf("serving file = %q, want the branch's", got)
				}
				if markerExists(t, w) {
					t.Error("publish marker left behind a finished batch")
				}
			default:
				// Not committed: a plain error, the marker gone.
				if err == nil || OutcomeOf(err) != WriteNotCommitted || errors.Is(err, ErrConflict) || out != nil {
					t.Fatalf("out=%v err=%v; want nil outcomes, a not-committed error", out, err)
				}
				if markerExists(t, w) {
					t.Error("publish marker left behind a batch that did not publish")
				}
				if got := winServing(t, dir, winTenant); got != oldBody {
					t.Errorf("serving file = %q, want the old bytes", got)
				}
			}
		})
	}
}

// statusHangingGit is a git stub whose `status --porcelain…` (the clean
// check, checkTenantFileClean) sleeps past the Writer's git timeout.
func statusHangingGit(t *testing.T) string {
	t.Helper()
	if runtime.GOOS == "windows" {
		t.Skip("sh stub; run on Linux")
	}
	stub := filepath.Join(t.TempDir(), "git")
	script := "#!/bin/sh\n" +
		"case \"$*\" in\n" +
		"  *status\\ --porcelain*) exec sleep 10 >/dev/null 2>&1 </dev/null ;;\n" +
		"esac\n" +
		"exec git \"$@\"\n"
	if err := testutil.WriteExecutable(stub, []byte(script), 0o755); err != nil {
		t.Fatal(err)
	}
	return stub
}

// A timeout in the clean check (#3176's checkTenantFileClean) comes before
// anything is written: ErrGitTimeout, not committed — single and batch.
func TestGitTimeoutInCleanCheck_NotCommitted(t *testing.T) {
	t.Parallel()
	for _, batch := range []bool{false, true} {
		name := "single"
		if batch {
			name = "batch"
		}
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			dir := winRepo(t)
			base := gitRevParse(t, dir, "HEAD")
			w := outcomeWriter(t, dir)
			w.gitBinary = statusHangingGit(t)
			body := winBody(winTenant, "90", "")
			var err error
			if batch {
				_, err = outcomeBatch(w, body)
			} else {
				_, err = w.Put(context.Background(), PutRequest{TenantID: winTenant, Author: "alice@example.com", Body: body})
			}
			if !errors.Is(err, ErrGitTimeout) || OutcomeOf(err) != WriteNotCommitted {
				t.Fatalf("err = %v (outcome %d), want ErrGitTimeout, not committed", err, OutcomeOf(err))
			}
			if !strings.Contains(err.Error(), "check the tenant file against HEAD") {
				t.Errorf("err = %v: not the clean check's timeout", err)
			}
			if head := gitRevParse(t, dir, "HEAD"); head != base {
				t.Errorf("HEAD moved to %s", head)
			}
			if got := winServing(t, dir, winTenant); got != winBody(winTenant, "60", "") {
				t.Errorf("serving file = %q, want the old bytes", got)
			}
		})
	}
}

func TestOutcomeOf(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name string
		err  error
		want WriteOutcome
	}{
		{"nil", nil, WriteCommitted},
		{"batch committed", &BatchCommittedError{Commit: "c", Cause: ErrGitTimeout}, WriteCommitted},
		{"unknown", &WriteOutcomeUnknownError{Commit: "c", Cause: ErrGitTimeout}, WriteUnknown},
		{"unknown, wrapped", errors.Join(errors.New("git commit"), &WriteOutcomeUnknownError{Commit: "c"}), WriteUnknown},
		{"git timeout", errors.Join(errors.New("advance HEAD"), ErrGitTimeout), WriteNotCommitted},
		{"cancelled", context.Canceled, WriteNotCommitted},
		{"conflict", ErrConflict, WriteNotCommitted},
	} {
		if got := OutcomeOf(tc.err); got != tc.want {
			t.Errorf("%s: OutcomeOf(%v) = %d, want %d", tc.name, tc.err, got, tc.want)
		}
	}
}

// What singleRefFailingGit makes unreadable once the ref update failed.
const (
	revParseHEAD  = iota // `rev-parse HEAD` only
	allHEAD              // every command naming HEAD (ls-tree, cat-file, HEAD:<path>), as a real unreadable HEAD
	headAndBranch        // allHEAD, and `rev-parse --verify -q refs/heads/…`
)

// singleRefFailingGit is a git stub for a single-tenant write: its
// `update-ref` exits 1 (after running it when ranFirst). After that what
// unreadable names exits 1; when failIndex, every `update-index` too
// (unsyncIndexEntry cannot put the index entry back).
func singleRefFailingGit(t *testing.T, ranFirst bool, unreadable int, failIndex bool) string {
	t.Helper()
	if runtime.GOOS == "windows" {
		t.Skip("sh stub; run on Linux")
	}
	d := t.TempDir()
	flag := filepath.Join(d, "ref-failed")
	onUpdateRef := "touch '" + flag + "'; exit 1"
	if ranFirst {
		onUpdateRef = "git \"$@\"; touch '" + flag + "'; exit 1"
	}
	headCase := "  *rev-parse\\ HEAD) [ -e '" + flag + "' ] && exit 1 ;;\n"
	if unreadable != revParseHEAD {
		headCase = "  *HEAD*) [ -e '" + flag + "' ] && exit 1 ;;\n"
	}
	if unreadable == headAndBranch {
		headCase += "  *rev-parse\\ --verify\\ -q\\ refs/heads/*) [ -e '" + flag + "' ] && exit 1 ;;\n"
	}
	if failIndex {
		headCase += "  *update-index*) [ -e '" + flag + "' ] && exit 1 ;;\n"
	}
	stub := filepath.Join(d, "git")
	script := "#!/bin/sh\n" +
		"case \"$*\" in\n" +
		"  *update-ref*'tenant-api: tenant/'*) " + onUpdateRef + " ;;\n" +
		headCase +
		"esac\n" +
		"exec git \"$@\"\n"
	if err := testutil.WriteExecutable(stub, []byte(script), 0o755); err != nil {
		t.Fatal(err)
	}
	return stub
}

// #3173: a single-tenant write whose update-ref fails while neither HEAD
// nor the branch can be read keeps a publish marker that names its commit
// and path, as a batch does; the serving file is not written until the
// outcome is known, so it holds the old bytes. Recovery, once HEAD can be
// read, brings the file and its index entry up to the branch if the commit
// landed, and resets an index entry still naming the unpublished blob if it
// did not. Known outcomes leave no marker.
func TestGitCommitOnto_RefFailsAndHeadUnreadable(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name                string
		ranFirst, branchToo bool
	}{
		{"ref unmoved, branch readable", false, false},
		{"ref moved, branch readable", true, false},
		{"ref unmoved, branch unreadable", false, true},
		{"ref moved, branch unreadable", true, true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			dir := winRepo(t)
			w := newTestWriter(dir, dir)
			// failIndex: the index entry keeps the unpublished commit's blob,
			// so recovery has to reset it.
			unreadable := revParseHEAD
			if tc.branchToo {
				unreadable = headAndBranch
			}
			w.gitBinary = singleRefFailingGit(t, tc.ranFirst, unreadable, tc.branchToo)
			base := gitRevParse(t, dir, "HEAD")
			oldBody := winBody(winTenant, "60", "")
			body := winBody(winTenant, "90", "")
			_, err := w.Put(context.Background(), onDisk(w.configDir, PutRequest{TenantID: winTenant, Author: "alice@example.com", Body: body}))
			head := gitRevParse(t, dir, "HEAD")
			if (head != base) != tc.ranFirst {
				t.Fatalf("HEAD moved = %v, want %v: the fault did not fire as meant", head != base, tc.ranFirst)
			}
			if !tc.branchToo {
				if tc.ranFirst && err != nil {
					t.Fatalf("err = %v, want nil: the branch ref shows the commit", err)
				}
				if !tc.ranFirst && (err == nil || OutcomeOf(err) != WriteNotCommitted || errors.Is(err, ErrConflict)) {
					t.Fatalf("err = %v, want a not-committed error", err)
				}
				// Not published: the index entry was put back, so the
				// marker goes.
				if markerExists(t, w) {
					t.Error("publish marker left behind a known outcome")
				}
				if got := winServing(t, dir, winTenant); got != map[bool]string{true: body, false: oldBody}[tc.ranFirst] {
					t.Errorf("serving file = %q", got)
				}
				return
			}

			var unknown *WriteOutcomeUnknownError
			if !errors.As(err, &unknown) || unknown.Commit == "" {
				t.Fatalf("err = %v, want *WriteOutcomeUnknownError", err)
			}
			if !markerExists(t, w) {
				t.Fatal("publish marker dropped on an unknown outcome")
			}
			// Not written while the outcome is unknown.
			if got := winServing(t, dir, winTenant); got != oldBody {
				t.Fatalf("serving file = %q, want the old bytes before recovery", got)
			}

			// While HEAD stays unreadable, recovery cannot decide: the
			// marker stays and every write is refused, naming it.
			marker, _ := w.publishMarkerPath()
			_, err = w.Put(context.Background(), onDisk(w.configDir, PutRequest{TenantID: winTenant, Author: "alice@example.com", Body: winBody(winTenant, "75", "")}))
			if err == nil || !strings.Contains(err.Error(), marker) || OutcomeOf(err) != WriteNotCommitted {
				t.Fatalf("write while HEAD is unreadable: err = %v, want a refusal naming %s", err, marker)
			}
			if !markerExists(t, w) {
				t.Fatal("publish marker dropped while HEAD is unreadable")
			}

			w.gitBinary = "git"
			if err := w.RecoverBatchPublish(); err != nil {
				t.Fatalf("RecoverBatchPublish: %v", err)
			}
			if markerExists(t, w) {
				t.Error("publish marker still present after recovery")
			}
			want := oldBody
			if tc.ranFirst {
				want = body
			}
			if got := winServing(t, dir, winTenant); got != want {
				t.Errorf("serving file = %q after recovery, want %q", got, want)
			}
			if st := gitT(t, dir, "status", "--porcelain", "--", winTenant+".yaml"); st != "" {
				t.Errorf("git status after recovery: %q, want clean (worktree and index at HEAD)", st)
			}

			// The tenant is writable again: no TENANT_FILE_DIRTY.
			next := winBody(winTenant, "75", "")
			if _, err := w.Put(context.Background(), onDisk(w.configDir, PutRequest{TenantID: winTenant, Author: "alice@example.com", Body: next})); err != nil {
				t.Fatalf("next write after recovery: %v", err)
			}
			if got := gitT(t, dir, "show", "HEAD:"+winTenant+".yaml"); got != next {
				t.Errorf("HEAD holds %q after the next write", got)
			}
			if markerExists(t, w) {
				t.Error("publish marker left behind a successful write")
			}
		})
	}
}

// The next write runs the recovery itself (lockTreeRecovered): an
// unpublished single-tenant write left by an unknown outcome does not make
// the following write TENANT_FILE_DIRTY.
func TestGitCommitOnto_UnknownUnpublished_NextWriteRecovers(t *testing.T) {
	t.Parallel()
	dir := winRepo(t)
	w := newTestWriter(dir, dir)
	w.gitBinary = singleRefFailingGit(t, false, headAndBranch, false)
	base := gitRevParse(t, dir, "HEAD")
	if _, err := w.Put(context.Background(), onDisk(w.configDir, PutRequest{TenantID: winTenant, Author: "alice@example.com", Body: winBody(winTenant, "90", "")})); OutcomeOf(err) != WriteUnknown {
		t.Fatalf("err = %v, want an unknown outcome", err)
	}
	w.gitBinary = "git"
	// While the outcome is unknown the real index is left as the sync made
	// it (the commit's blob) and the serving file as it was: the marker
	// decides both once HEAD can be read.
	if got := gitT(t, dir, "show", ":"+winTenant+".yaml"); got != winBody(winTenant, "90", "") {
		t.Errorf("index entry = %q, want the unpublished commit's blob, left for recovery", got)
	}
	if got := winServing(t, dir, winTenant); got != winBody(winTenant, "60", "") {
		t.Errorf("serving file = %q, want the old bytes", got)
	}
	next := winBody(winTenant, "75", "")
	if _, err := w.Put(context.Background(), onDisk(w.configDir, PutRequest{TenantID: winTenant, Author: "alice@example.com", Body: next})); err != nil {
		t.Fatalf("next write: %v", err)
	}
	if got := gitRevParse(t, dir, "HEAD~1"); got != base {
		t.Errorf("HEAD~1 = %s, want the base %s: the unpublished commit is not on the branch", got, base)
	}
	if got := winServing(t, dir, winTenant); got != next {
		t.Errorf("serving file = %q", got)
	}
	if markerExists(t, w) {
		t.Error("publish marker left behind")
	}
}

// Recovery of an unpublished single-tenant write resets the path's index
// entry only while it names the unpublished commit's blob: an entry an
// operator staged afterwards is theirs and stays staged — and so does the
// serving file the operator wrote, which the unpublished write never
// touched.
func TestRecoverPublish_UnpublishedLeavesOperatorIndexEntry(t *testing.T) {
	t.Parallel()
	dir := winRepo(t)
	w := newTestWriter(dir, dir)
	w.gitBinary = singleRefFailingGit(t, false, headAndBranch, true)
	if _, err := w.Put(context.Background(), onDisk(w.configDir, PutRequest{TenantID: winTenant, Author: "alice@example.com", Body: winBody(winTenant, "90", "")})); OutcomeOf(err) != WriteUnknown {
		t.Fatalf("err = %v, want an unknown outcome", err)
	}
	w.gitBinary = "git"
	staged := winBody(winTenant, "33", "")
	if err := os.WriteFile(filepath.Join(dir, winTenant+".yaml"), []byte(staged), 0o644); err != nil {
		t.Fatal(err)
	}
	gitT(t, dir, "add", "--", winTenant+".yaml")
	if err := w.RecoverBatchPublish(); err != nil {
		t.Fatalf("RecoverBatchPublish: %v", err)
	}
	if got := winServing(t, dir, winTenant); got != staged {
		t.Errorf("serving file = %q, want the operator's", got)
	}
	if got := gitT(t, dir, "show", ":"+winTenant+".yaml"); got != staged {
		t.Errorf("index holds %q, want the operator's staged bytes", got)
	}
	if markerExists(t, w) {
		t.Error("publish marker still present after recovery")
	}
}

// A marker is one format for both writers: the commit alone on the first
// line. A legacy single-tenant marker (the commit, or legacyNoCommit, then
// legacyServingWritten) is still read; any other first line is an error
// that keeps the marker (never read as a batch's and dropped).
func TestParsePublishMarker(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		raw     string
		commit  string
		rels    []string
		legacy  bool
		wantErr bool
	}{
		{raw: "abc\na.yaml\nb.yaml\n", commit: "abc", rels: []string{"a.yaml", "b.yaml"}},
		{raw: "abc serving-written\nconf.d/a.yaml\n", commit: "abc", rels: []string{"conf.d/a.yaml"}, legacy: true},
		{raw: "abc something-new\na.yaml\n", wantErr: true},
		{raw: "\n", wantErr: true},
		{raw: "- serving-written\nconf.d/a.yaml\n", commit: "", rels: []string{"conf.d/a.yaml"}, legacy: true},
		{raw: "-\na.yaml\n", wantErr: true},
	} {
		commit, rels, legacy, err := parsePublishMarker([]byte(tc.raw))
		if (err != nil) != tc.wantErr {
			t.Errorf("%q: err = %v, wantErr %v", tc.raw, err, tc.wantErr)
			continue
		}
		if tc.wantErr {
			continue
		}
		if commit != tc.commit || legacy != tc.legacy || strings.Join(rels, ",") != strings.Join(tc.rels, ",") {
			t.Errorf("%q: got (%q, %q, %v), want (%q, %q, %v)", tc.raw, commit, rels, legacy, tc.commit, tc.rels, tc.legacy)
		}
	}
}

// The marker a single-tenant write writes is the batch's shape: the commit
// alone on the first line, then the tenant file's path.
func TestGitCommitOnto_MarkerIsTheCommitAndItsPaths(t *testing.T) {
	t.Parallel()
	dir := winRepo(t)
	w := newTestWriter(dir, dir)
	var raw []byte
	w.hooks.beforeCASAdvance = func() {
		p, _ := w.publishMarkerPath()
		raw, _ = os.ReadFile(p)
	}
	if _, err := w.Put(context.Background(), onDisk(w.configDir, PutRequest{TenantID: winTenant, Author: "alice@example.com", Body: winBody(winTenant, "90", "")})); err != nil {
		t.Fatal(err)
	}
	if want := gitRevParse(t, dir, "HEAD") + "\n" + winTenant + ".yaml\n"; string(raw) != want {
		t.Errorf("marker before the ref update = %q, want %q", raw, want)
	}
}

// HEAD unreadable but the branch ref readable after a failed ref update:
// positively NOT published (a known outcome) — the serving file was never
// written, the index entry is put back, no marker stays and the next write
// goes through. (Published with the same fault: a success, no marker.)
func TestGitCommitOnto_NotPublishedHeadUnreadable_LeavesNothing(t *testing.T) {
	t.Parallel()
	for _, ranFirst := range []bool{false, true} {
		name := "ref unmoved"
		if ranFirst {
			name = "ref moved"
		}
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			dir := winRepo(t)
			w := newTestWriter(dir, dir)
			w.gitBinary = singleRefFailingGit(t, ranFirst, allHEAD, false)
			base := gitRevParse(t, dir, "HEAD")
			body := winBody(winTenant, "90", "")
			_, err := w.Put(context.Background(), onDisk(w.configDir, PutRequest{TenantID: winTenant, Author: "alice@example.com", Body: body}))
			if ranFirst {
				if err != nil {
					t.Fatalf("err = %v, want nil: the branch ref shows the commit", err)
				}
				if markerExists(t, w) {
					t.Error("publish marker left behind a published write")
				}
				if got := winServing(t, dir, winTenant); got != body {
					t.Errorf("serving file = %q, want the published bytes", got)
				}
				return
			}
			if err == nil || OutcomeOf(err) != WriteNotCommitted || errors.Is(err, ErrConflict) {
				t.Fatalf("err = %v, want a not-committed error", err)
			}
			if got := winServing(t, dir, winTenant); got != winBody(winTenant, "60", "") {
				t.Fatalf("serving file = %q, want the old bytes", got)
			}
			if markerExists(t, w) {
				t.Fatal("publish marker left behind a write that did not publish")
			}
			w.gitBinary = "git"
			if st := gitT(t, dir, "status", "--porcelain", "--", winTenant+".yaml"); st != "" {
				t.Errorf("git status = %q, want clean", st)
			}
			next := winBody(winTenant, "75", "")
			if _, err := w.Put(context.Background(), onDisk(w.configDir, PutRequest{TenantID: winTenant, Author: "alice@example.com", Body: next})); err != nil {
				t.Fatalf("next write: %v", err)
			}
			if got := gitRevParse(t, dir, "HEAD~1"); got != base {
				t.Errorf("HEAD~1 = %s, want the base %s", got, base)
			}
		})
	}
}

// A conflict (HEAD moved outside while the write ran) is not published:
// the serving file was never written, so no marker is left.
func TestGitCommitOnto_ConflictLeavesNoMarker(t *testing.T) {
	t.Parallel()
	dir := winRepo(t)
	w := newTestWriter(dir, dir)
	w.hooks.beforeCASAdvance = func() { outsideCommit(t, dir, "landed in the window") }
	_, err := w.Put(context.Background(), onDisk(w.configDir, PutRequest{TenantID: winTenant, Author: "alice@example.com", Body: winBody(winTenant, "90", "")}))
	if !errors.Is(err, ErrConflict) {
		t.Fatalf("err = %v, want ErrConflict", err)
	}
	if got := winServing(t, dir, winTenant); got != winBody(winTenant, "60", "") {
		t.Errorf("serving file = %q, want the old bytes", got)
	}
	if markerExists(t, w) {
		t.Error("publish marker left behind a conflict")
	}
}

// ⛔ The serving file never holds what no commit holds (G-C3): a reader at
// the last moment before the ref update — an exporter scan, a GET that
// takes no lock — sees the old bytes, whether the compare-and-swap then
// fails or succeeds; the new bytes appear only once HEAD holds them.
// Before, the file was written ahead of the commit, and a write refused at
// the compare-and-swap had served content that was never committed.
func TestDirectWrite_ServingFileNeverHoldsUncommittedContent(t *testing.T) {
	t.Parallel()
	oldBody := winBody(winTenant, "60", "")
	body := winBody(winTenant, "90", "")
	for _, conflict := range []bool{true, false} {
		dir := winRepo(t)
		w := newTestWriter(dir, dir)
		var seen string
		w.hooks.beforeCASAdvance = func() {
			seen = winServing(t, dir, winTenant)
			if conflict {
				outsideCommit(t, dir, "landed in the window")
			}
		}
		_, err := w.Put(context.Background(), onDisk(w.configDir, PutRequest{TenantID: winTenant, Author: "alice@example.com", Body: body}))
		if conflict != errors.Is(err, ErrConflict) || (!conflict && err != nil) {
			t.Fatalf("conflict=%v: err = %v", conflict, err)
		}
		if seen != oldBody {
			t.Errorf("conflict=%v: a reader before the ref update saw %q, want the committed %q", conflict, seen, oldBody)
		}
		want := oldBody
		if !conflict {
			want = body
		}
		if got := winServing(t, dir, winTenant); got != want {
			t.Errorf("conflict=%v: serving file = %q, want %q", conflict, got, want)
		}
	}
}

// A published write whose serving file cannot be written afterwards is a
// success (HEAD holds it); the marker stays, and the next write's recovery
// brings the file up to the branch. Before, the file was written first and
// its failure was the write's ("write file").
func TestDirectWrite_ServingSyncFailsAfterPublish(t *testing.T) {
	t.Parallel()
	dir := winRepo(t)
	w := newTestWriter(dir, dir)
	w.hooks.writeTenantFile = func(string, []byte, os.FileMode) error { return errors.New("injected") }
	body := winBody(winTenant, "90", "")
	if _, err := w.Put(context.Background(), onDisk(w.configDir, PutRequest{TenantID: winTenant, Author: "alice@example.com", Body: body})); err != nil {
		t.Fatalf("err = %v, want nil: the write is published", err)
	}
	if got := gitT(t, dir, "show", "HEAD:"+winTenant+".yaml"); got != body {
		t.Fatalf("HEAD holds %q", got)
	}
	if got := winServing(t, dir, winTenant); got != winBody(winTenant, "60", "") {
		t.Fatalf("serving file = %q: the fault did not fire", got)
	}
	if !markerExists(t, w) {
		t.Fatal("publish marker dropped: nothing brings the serving file up")
	}
	w.hooks.writeTenantFile = nil
	if err := w.RecoverBatchPublish(); err != nil {
		t.Fatalf("RecoverBatchPublish: %v", err)
	}
	if got := winServing(t, dir, winTenant); got != body {
		t.Errorf("serving file = %q after recovery", got)
	}
	if st := gitT(t, dir, "status", "--porcelain"); st != "" {
		t.Errorf("git status after recovery: %q", st)
	}
	if markerExists(t, w) {
		t.Error("publish marker still present after recovery")
	}
}

// commitTreeFailingGit is a git stub whose `commit-tree` exits 1 — a
// failure before the write has a commit.
func commitTreeFailingGit(t *testing.T) string {
	t.Helper()
	if runtime.GOOS == "windows" {
		t.Skip("sh stub; run on Linux")
	}
	stub := filepath.Join(t.TempDir(), "git")
	script := "#!/bin/sh\n" +
		"case \"$*\" in\n" +
		"  *commit-tree*) exit 1 ;;\n" +
		"esac\n" +
		"exec git \"$@\"\n"
	if err := testutil.WriteExecutable(stub, []byte(script), 0o755); err != nil {
		t.Fatal(err)
	}
	return stub
}

// A write that fails before it has a commit has touched nothing: the
// serving file and the index are as they were, no marker is written, and
// the next write goes through.
func TestCommitFileChange_FailsBeforeCommit_LeavesNothing(t *testing.T) {
	t.Parallel()
	dir := winRepo(t)
	w := newTestWriter(dir, dir)
	w.gitBinary = commitTreeFailingGit(t)
	base := gitRevParse(t, dir, "HEAD")
	indexBefore := gitT(t, dir, "ls-files", "-s", "--", winTenant+".yaml")
	_, err := w.Put(context.Background(), onDisk(w.configDir, PutRequest{TenantID: winTenant, Author: "alice@example.com", Body: winBody(winTenant, "90", "")}))
	if err == nil || OutcomeOf(err) != WriteNotCommitted {
		t.Fatalf("err = %v, want a not-committed error", err)
	}
	if got := winServing(t, dir, winTenant); got != winBody(winTenant, "60", "") {
		t.Errorf("serving file = %q, want the old bytes", got)
	}
	if got := gitT(t, dir, "ls-files", "-s", "--", winTenant+".yaml"); got != indexBefore {
		t.Errorf("index entry %q, was %q", got, indexBefore)
	}
	if markerExists(t, w) {
		t.Error("publish marker written by a write that never had a commit")
	}
	w.gitBinary = "git"
	next := winBody(winTenant, "75", "")
	if _, err := w.Put(context.Background(), onDisk(w.configDir, PutRequest{TenantID: winTenant, Author: "alice@example.com", Body: next})); err != nil {
		t.Fatalf("next write: %v", err)
	}
	if got := gitRevParse(t, dir, "HEAD~1"); got != base {
		t.Errorf("HEAD~1 = %s, want the base %s", got, base)
	}
}

// Markers an older version wrote for a single-tenant write that wrote the
// serving file before its commit can be on the volume at upgrade. Recovery
// still reads them: when not published, the serving file is put back as
// HEAD has it (else the tenant stays TENANT_FILE_DIRTY), and an index
// entry still naming the unpublished blob is reset; published, the paths
// are brought up to the branch. The next write then goes through.
func TestRecoverPublish_LegacySingleTenantMarkers(t *testing.T) {
	t.Parallel()
	oldBody := winBody(winTenant, "60", "")
	body := winBody(winTenant, "90", "")
	for _, tc := range []struct {
		name string
		// state leaves the repository as the older version did, and
		// returns the marker's first line.
		state func(t *testing.T, dir string) string
		want  string
	}{
		{"no commit", func(t *testing.T, dir string) string {
			winOutsideEdit(t, dir, winTenant, body) // the file written, never staged
			return "- serving-written"
		}, oldBody},
		{"commit not published", func(t *testing.T, dir string) string {
			winOutsideEdit(t, dir, winTenant, body)
			gitT(t, dir, "commit", "-q", "-am", "unpublished")
			c := gitRevParse(t, dir, "HEAD")
			gitT(t, dir, "reset", "-q", "--soft", "HEAD~1") // index synced, HEAD not moved
			return c + " serving-written"
		}, oldBody},
		{"commit published", func(t *testing.T, dir string) string {
			winOutsideEdit(t, dir, winTenant, body)
			gitT(t, dir, "commit", "-q", "-am", "published")
			winOutsideEdit(t, dir, winTenant, oldBody) // the worktree behind
			return gitRevParse(t, dir, "HEAD") + " serving-written"
		}, body},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			dir := winRepo(t)
			w := newTestWriter(dir, dir)
			first := tc.state(t, dir)
			p, err := w.publishMarkerPath()
			if err != nil {
				t.Fatal(err)
			}
			if err := os.WriteFile(p, []byte(first+"\n"+winTenant+".yaml\n"), 0o644); err != nil {
				t.Fatal(err)
			}
			if err := w.RecoverBatchPublish(); err != nil {
				t.Fatalf("RecoverBatchPublish: %v", err)
			}
			if markerExists(t, w) {
				t.Error("publish marker still present after recovery")
			}
			if got := winServing(t, dir, winTenant); got != tc.want {
				t.Errorf("serving file = %q, want %q", got, tc.want)
			}
			if st := gitT(t, dir, "status", "--porcelain"); st != "" {
				t.Errorf("git status after recovery: %q", st)
			}
			next := winBody(winTenant, "75", "")
			if _, err := w.Put(context.Background(), onDisk(w.configDir, PutRequest{TenantID: winTenant, Author: "alice@example.com", Body: next})); err != nil {
				t.Fatalf("next write: %v", err)
			}
		})
	}
}

// A successful write, and a write git finds unchanged (committed=false in
// commitFileChange), leave no marker.
func TestCommitFileChange_SuccessAndNoChangeLeaveNoMarker(t *testing.T) {
	t.Parallel()
	dir := winRepo(t)
	w := newTestWriter(dir, dir)
	body := winBody(winTenant, "90", "")
	if _, err := w.Put(context.Background(), onDisk(w.configDir, PutRequest{TenantID: winTenant, Author: "alice@example.com", Body: body})); err != nil {
		t.Fatalf("write: %v", err)
	}
	if markerExists(t, w) {
		t.Error("publish marker left behind a successful write")
	}

	head := gitRevParse(t, dir, "HEAD")
	if err := w.lockTreeRecovered(); err != nil {
		t.Fatal(err)
	}
	err := w.commitFileChange(filepath.Join(dir, winTenant+".yaml"), winTenant, "alice@example.com", []byte(body), nil, head)
	w.unlockTree()
	if err != nil {
		t.Fatalf("no-change commitFileChange: %v", err)
	}
	if got := gitRevParse(t, dir, "HEAD"); got != head {
		t.Fatalf("HEAD moved to %s: not the no-change path", got)
	}
	if markerExists(t, w) {
		t.Error("publish marker left behind a no-change write")
	}
}

// A no-change write whose bytes differ from the serving file only as
// .gitattributes allows (an LF body over an `eol=crlf` CRLF checkout of the
// same LF blob) is a success with no commit, and leaves the serving file
// holding the body — the committed blob's own bytes. When HEAD moved off
// the judged base meanwhile, it is ErrConflict and nothing is written.
func TestCommitFileChange_NoChangeOverANormalisedCheckout(t *testing.T) {
	t.Parallel()
	lf := winBody(winTenant, "60", "")
	for _, moved := range []bool{false, true} {
		dir, crlf := winCRLFRepo(t)
		w := newTestWriter(dir, dir)
		base := gitRevParse(t, dir, "HEAD")
		if moved {
			outsideCommit(t, dir, "landed meanwhile")
		}
		if err := w.lockTreeRecovered(); err != nil {
			t.Fatal(err)
		}
		err := w.commitFileChange(filepath.Join(dir, winTenant+".yaml"), winTenant, "alice@example.com", []byte(lf), nil, base)
		w.unlockTree()
		want := lf
		if moved {
			want = crlf
			if !errors.Is(err, ErrConflict) {
				t.Errorf("moved: err = %v, want ErrConflict", err)
			}
		} else if err != nil {
			t.Errorf("err = %v", err)
		}
		if got := winServing(t, dir, winTenant); got != want {
			t.Errorf("moved=%v: serving file = %q, want %q", moved, got, want)
		}
		if markerExists(t, w) {
			t.Errorf("moved=%v: marker left behind", moved)
		}
	}
}

// A not-published write whose index entry unsyncIndexEntry could not put
// back: the serving file was never written, the index is not clean, so the
// marker stays and recovery resets the entry.
func TestGitCommitOnto_NotPublishedIndexNotPutBack_MarkerKept(t *testing.T) {
	t.Parallel()
	dir := winRepo(t)
	w := newTestWriter(dir, dir)
	w.gitBinary = singleRefFailingGit(t, false, revParseHEAD, true)
	_, err := w.Put(context.Background(), onDisk(w.configDir, PutRequest{TenantID: winTenant, Author: "alice@example.com", Body: winBody(winTenant, "90", "")}))
	if err == nil || OutcomeOf(err) != WriteNotCommitted {
		t.Fatalf("err = %v, want a not-committed error", err)
	}
	if got := winServing(t, dir, winTenant); got != winBody(winTenant, "60", "") {
		t.Fatalf("serving file = %q, want the old bytes", got)
	}
	if st := gitT(t, dir, "status", "--porcelain", "--", winTenant+".yaml"); st == "" {
		t.Fatal("index clean: the update-index fault did not fire")
	}
	if !markerExists(t, w) {
		t.Fatal("publish marker dropped although the index still holds the unpublished blob")
	}
	w.gitBinary = "git"
	next := winBody(winTenant, "75", "")
	if _, err := w.Put(context.Background(), onDisk(w.configDir, PutRequest{TenantID: winTenant, Author: "alice@example.com", Body: next})); err != nil {
		t.Fatalf("next write: %v", err)
	}
	if markerExists(t, w) {
		t.Error("publish marker left behind")
	}
}

// A legacy marker's path that HEAD holds as a symbolic link — a dangling
// one — comes back as that link, not as a regular file holding its target
// (which git would report modified, leaving the tenant TENANT_FILE_DIRTY);
// a path HEAD does not have is removed, a link there as well, not what it
// points to.
func TestRecoverPublish_LegacyMarkerKeepsASymlinkAndRemovesWhatHEADLacks(t *testing.T) {
	t.Parallel()
	const linkTarget = "../shared/missing.yaml" // never created: dangling
	for _, published := range []bool{false, true} {
		name := "no commit"
		if published {
			name = "commit not published"
		}
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			repo, conf := symRepo(t)
			link := filepath.Join(conf, "tn-link.yaml")
			symLink(t, linkTarget, link)
			keep := filepath.Join(repo, "shared", "keep.yaml")
			symWrite(t, keep, symBody("tn-keep", "warning"))
			gitT(t, repo, "add", "-A")
			gitT(t, repo, "commit", "-q", "-m", "seed")
			head := gitRevParse(t, repo, "HEAD")

			// What the older version left: the link replaced by a regular
			// file, and a new tenant file HEAD has no entry for (here a link
			// pointing at a file that must survive).
			if err := os.Remove(link); err != nil {
				t.Fatal(err)
			}
			symWrite(t, link, symBody("tn-link", "critical"))
			fresh := filepath.Join(conf, "tn-new.yaml")
			symLink(t, filepath.Join("..", "shared", "keep.yaml"), fresh)
			first := "- serving-written"
			if published {
				gitT(t, repo, "add", "--", "conf.d/tn-link.yaml", "conf.d/tn-new.yaml")
				gitT(t, repo, "commit", "-q", "-m", "unpublished")
				first = gitRevParse(t, repo, "HEAD") + " serving-written"
				gitT(t, repo, "reset", "-q", "--soft", head) // index synced, HEAD not moved
			}

			w := newTestWriter(conf, repo)
			p, err := w.publishMarkerPath()
			if err != nil {
				t.Fatal(err)
			}
			if err := os.WriteFile(p, []byte(first+"\nconf.d/tn-link.yaml\nconf.d/tn-new.yaml\n"), 0o644); err != nil {
				t.Fatal(err)
			}
			if err := w.RecoverBatchPublish(); err != nil {
				t.Fatalf("RecoverBatchPublish: %v", err)
			}
			if markerExists(t, w) {
				t.Error("publish marker still present after recovery")
			}
			if got, err := os.Readlink(link); err != nil || got != linkTarget {
				t.Errorf("tn-link.yaml: Readlink = %q, %v; want the link to %q back", got, err, linkTarget)
			}
			if _, err := os.Lstat(fresh); !errors.Is(err, fs.ErrNotExist) {
				t.Errorf("tn-new.yaml: Lstat err = %v, want removed (HEAD has no such path)", err)
			}
			if got, err := os.ReadFile(keep); err != nil || string(got) != symBody("tn-keep", "warning") {
				t.Errorf("the removed link's target = %q, %v; want it untouched", got, err)
			}
			if st := gitT(t, repo, "status", "--porcelain"); st != "" {
				t.Errorf("git status after recovery: %q", st)
			}
		})
	}
}

// HEAD moved outside tenant-api between the index sync and the
// compare-and-swap onto a commit that holds the written blob (an outside
// `git commit` took the synced real index): the write still answers
// ErrConflict, but the serving file is brought up to HEAD — a later read
// sees what HEAD holds and the next write is not TENANT_FILE_DIRTY. An
// operator's edit of the serving file in the same window is kept.
func TestGitCommitOnto_OutsideCommitOfTheWrittenBlobAlignsTheServingFile(t *testing.T) {
	t.Parallel()
	oldBody := winBody(winTenant, "60", "")
	body := winBody(winTenant, "90", "")
	operator := winBody(winTenant, "77", "")
	for _, edited := range []bool{false, true} {
		name := "serving file untouched"
		if edited {
			name = "serving file edited by an operator"
		}
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			dir := winRepo(t)
			w := newTestWriter(dir, dir)
			w.hooks.beforeCASAdvance = func() {
				gitT(t, dir, "commit", "-q", "-m", "outside commit of the synced index")
				if edited {
					winOutsideEdit(t, dir, winTenant, operator)
				}
			}
			_, err := w.Put(context.Background(), onDisk(w.configDir, PutRequest{TenantID: winTenant, Author: "alice@example.com", Body: body}))
			if !errors.Is(err, ErrConflict) {
				t.Fatalf("err = %v, want ErrConflict", err)
			}
			if got := gitT(t, dir, "show", "HEAD:"+winTenant+".yaml"); got != body {
				t.Fatalf("fixture: HEAD holds %q, want the written blob", got)
			}
			if markerExists(t, w) {
				t.Error("publish marker left behind")
			}
			if edited {
				if got := winServing(t, dir, winTenant); got != operator {
					t.Errorf("serving file = %q, want the operator's edit kept", got)
				}
				return
			}
			got, ok, err := w.PreviewCurrent(winTenant)
			if err != nil || !ok || string(got) != body {
				t.Errorf("read after the conflict = %q, %v, %v; want HEAD's %q (was %q)", got, ok, err, body, oldBody)
			}
			if st := gitT(t, dir, "status", "--porcelain"); st != "" {
				t.Errorf("git status = %q, want clean", st)
			}
			w.hooks.beforeCASAdvance = nil
			next := winBody(winTenant, "75", "")
			if _, err := w.Put(context.Background(), onDisk(w.configDir, PutRequest{TenantID: winTenant, Author: "alice@example.com", Body: next})); err != nil {
				t.Fatalf("next write: %v (want committed, not TENANT_FILE_DIRTY)", err)
			}
			if got := winServing(t, dir, winTenant); got != next {
				t.Errorf("serving file after the next write = %q", got)
			}
		})
	}
}
