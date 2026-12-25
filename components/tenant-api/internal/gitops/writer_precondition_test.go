package gitops

// Optimistic-concurrency coverage for Put's BaseHash: the base-hash check
// runs under the writer lock, and a failed check must leave the file exactly
// as it was.

import (
	"context"
	"errors"
	"os"
	"path/filepath"
	"testing"

	cfg "github.com/vencil/threshold-exporter/pkg/config"
)

const (
	preconditionSeed   = "tenants:\n  db-a:\n    mysql_threads_running: \"70\"\n"
	preconditionUpdate = "tenants:\n  db-a:\n    mysql_threads_running: \"75\"\n"
)

// seedTenant writes an initial tenant file through the writer and returns its
// path plus the source hash a client would have read back from GET.
func seedTenant(t *testing.T, w *Writer, dir, tenantID string) (path, hash string) {
	t.Helper()
	if _, err := w.Put(context.Background(), PutRequest{TenantID: tenantID, Author: "op@example.com", Body: preconditionSeed}); err != nil {
		t.Fatalf("seed write: %v", err)
	}
	path = filepath.Join(dir, tenantID+".yaml")
	raw, err := os.ReadFile(path)
	if err != nil {
		t.Fatalf("read seeded file: %v", err)
	}
	return path, cfg.ComputeSourceHash(raw)
}

func TestPutBaseHash_CurrentBaseWrites(t *testing.T) {
	t.Parallel()
	dir := initRepoWithDefaults(t)
	w := newTestWriter(dir, dir)
	path, hash := seedTenant(t, w, dir, "db-a")

	if _, err := w.Put(context.Background(), PutRequest{TenantID: "db-a", Author: "op@example.com", Body: preconditionUpdate, BaseHash: hash}); err != nil {
		t.Fatalf("write with the current base hash: %v", err)
	}
	got, err := os.ReadFile(path)
	if err != nil {
		t.Fatalf("read back: %v", err)
	}
	if string(got) != preconditionUpdate {
		t.Errorf("file = %q, want the updated body", got)
	}
}

func TestPutBaseHash_StaleBaseRejectsAndLeavesFileAlone(t *testing.T) {
	t.Parallel()
	dir := initRepoWithDefaults(t)
	w := newTestWriter(dir, dir)
	path, stale := seedTenant(t, w, dir, "db-a")

	// Somebody else's write lands first; `stale` now describes nothing.
	if _, err := w.Put(context.Background(), onDisk(w.configDir, PutRequest{TenantID: "db-a", Author: "other@example.com", Body: "tenants:\n  db-a:\n    mysql_threads_running: \"90\"\n"})); err != nil {
		t.Fatalf("competing write: %v", err)
	}
	before, err := os.ReadFile(path)
	if err != nil {
		t.Fatalf("read after competing write: %v", err)
	}

	_, err = w.Put(context.Background(), PutRequest{TenantID: "db-a", Author: "op@example.com", Body: preconditionUpdate, BaseHash: stale})

	if !errors.Is(err, ErrPrecondition) {
		t.Fatalf("stale base: err = %v, want ErrPrecondition", err)
	}
	var pre *PreconditionError
	if !errors.As(err, &pre) {
		t.Fatalf("err = %T, want *PreconditionError", err)
	}
	if pre.Expected != stale {
		t.Errorf("Expected = %q, want the stale hash %q", pre.Expected, stale)
	}
	if want := cfg.ComputeSourceHash(before); pre.Current != want {
		t.Errorf("Current = %q, want the on-disk hash %q", pre.Current, want)
	}

	// The rejected write must not have touched the file — a precondition that
	// reports failure after writing would be worse than none at all.
	after, err := os.ReadFile(path)
	if err != nil {
		t.Fatalf("read after rejection: %v", err)
	}
	if string(after) != string(before) {
		t.Errorf("file changed despite the rejection:\n got %q\nwant %q", after, before)
	}
}

// No base hash says the caller saw no file: over one that exists it is refused,
// never an unconditional overwrite.
func TestPutBaseHash_EmptyBaseIsRejected(t *testing.T) {
	t.Parallel()
	dir := initRepoWithDefaults(t)
	w := newTestWriter(dir, dir)
	path, _ := seedTenant(t, w, dir, "db-a")

	_, err := w.Put(context.Background(), PutRequest{TenantID: "db-a", Author: "op@example.com", Body: preconditionUpdate, BaseHash: ""})
	if !errors.Is(err, ErrPrecondition) {
		t.Fatalf("empty base hash: err = %v, want ErrPrecondition", err)
	}
	got, err := os.ReadFile(path)
	if err != nil {
		t.Fatalf("read back: %v", err)
	}
	if string(got) != preconditionSeed {
		t.Errorf("file = %q, want the untouched seed", got)
	}
}

// #5106: PR mode judges the hash on the branch point, the remote base as
// fetched for this write: values read before a merge are not written over it.
func TestPutPR_JudgesTheBaseHashOnTheFreshBase(t *testing.T) {
	f := newBaseSyncFixture(t)
	read := cfg.ComputeSourceHash([]byte(f.read(t, "db-a.yaml")))
	put := func(id, hash string) error {
		_, err := f.w.PutPR(context.Background(), PutRequest{TenantID: id, Author: "op@example.com", BaseHash: hash,
			Body: "tenants:\n  " + id + ":\n    mysql_threads_running: \"75\"\n"})
		return err
	}
	if err := put("db-a", read); err != nil {
		t.Fatalf("the current hash: %v", err)
	}
	writeFileInDir(t, f.author, "db-a.yaml", mergedTenantYAML)
	f.merge(t)
	merged := cfg.ComputeSourceHash([]byte(mergedTenantYAML))
	for name, hash := range map[string]string{"stale": read, "none": ""} {
		var pre *PreconditionError
		if err := put("db-a", hash); !errors.As(err, &pre) || pre.Current != merged {
			t.Errorf("%s: err = %v, want *PreconditionError with the merged hash", name, err)
		}
	}
	if err := put("db-a", merged); err != nil {
		t.Errorf("the merged hash: %v", err)
	}
	if err := put("db-new", ""); err != nil {
		t.Errorf("a new tenant without a hash: %v", err)
	}
	if err := put("db-new2", read); !errors.Is(err, ErrPrecondition) {
		t.Errorf("a hash for a file that is not there: %v, want ErrPrecondition", err)
	}
}

// The hash GET shows is over the file as checked out; the branch point is
// checked out under the same attributes.
func TestPutPR_BaseHashUnderEOLAttributes(t *testing.T) {
	f := newBaseSyncFixture(t)
	writeFileInDir(t, f.author, ".gitattributes", "*.yaml text eol=crlf\n")
	writeFileInDir(t, f.author, "db-a.yaml", mergedTenantYAML)
	f.atRemoteAfter(t, f.merge(t))
	served := f.read(t, "db-a.yaml")
	if served == mergedTenantYAML {
		t.Fatal("db-a.yaml has no CRLF: this test proves nothing")
	}
	if _, err := f.w.PutPR(context.Background(), PutRequest{TenantID: "db-a", Author: "op@example.com",
		Body: preconditionUpdate, BaseHash: cfg.ComputeSourceHash([]byte(served))}); err != nil {
		t.Errorf("the hash of the served file: %v", err)
	}
}

// The same when a merge changes the attributes alone, in both directions: the
// served file is written again though its blob did not change.
func TestPutPR_BaseHashAfterAnAttributesOnlyMerge(t *testing.T) {
	f := newBaseSyncFixture(t)
	plain := f.read(t, "db-a.yaml")
	put := func(step string) {
		t.Helper()
		if _, err := f.w.PutPR(context.Background(), PutRequest{TenantID: "db-a", Author: "op@example.com",
			Body: preconditionUpdate, BaseHash: cfg.ComputeSourceHash([]byte(f.read(t, "db-a.yaml")))}); err != nil {
			t.Errorf("%s: the hash of the served file: %v", step, err)
		}
	}
	writeFileInDir(t, f.author, ".gitattributes", "*.yaml text eol=crlf\n")
	f.atRemoteAfter(t, f.merge(t))
	if f.read(t, "db-a.yaml") == plain {
		t.Error("the served file kept its line endings")
	}
	put("eol=crlf added")
	if err := os.Remove(filepath.Join(f.author, ".gitattributes")); err != nil {
		t.Fatal(err)
	}
	f.atRemoteAfter(t, f.merge(t))
	if f.read(t, "db-a.yaml") != plain {
		t.Error("the served file kept its CRLF")
	}
	put("removed again")
}

// A base hash quoted for a tenant file that is not there is just as stale as an
// outdated one; Current is empty because there is nothing to hash.
func TestPutBaseHash_MissingFileReportsEmptyCurrent(t *testing.T) {
	t.Parallel()
	dir := initRepoWithDefaults(t)
	w := newTestWriter(dir, dir)

	_, err := w.Put(context.Background(), PutRequest{TenantID: "db-a", Author: "op@example.com", Body: preconditionUpdate, BaseHash: "0123456789abcdef"})

	var pre *PreconditionError
	if !errors.As(err, &pre) {
		t.Fatalf("err = %v (%T), want *PreconditionError", err, err)
	}
	if pre.Current != "" {
		t.Errorf("Current = %q, want empty for a missing tenant file", pre.Current)
	}
	if _, statErr := os.Stat(filepath.Join(dir, "db-a.yaml")); !os.IsNotExist(statErr) {
		t.Errorf("rejected write created the file: stat err = %v", statErr)
	}
}
