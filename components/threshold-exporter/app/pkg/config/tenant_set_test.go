package config

import (
	"io"
	"log"
	"os"
	"path/filepath"
	"reflect"
	"syscall"
	"testing"
)

func writeTenantSetFile(t *testing.T, root, rel, body string) {
	t.Helper()
	p := filepath.Join(root, rel)
	if err := os.MkdirAll(filepath.Dir(p), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(p, []byte(body), 0o644); err != nil {
		t.Fatal(err)
	}
}

// TestTenantSet_IsTheWalkersSetAndNamesWhatItCouldNotRead pins #4609: IDs is
// what tenant files declare (any depth, several per file, never a file name),
// and every entry that could hide a tenant is in Unread — while the entries
// that cannot (a broken or unreadable `_` file, a config-named real
// directory, which the walk descends) are not.
func TestTenantSet_IsTheWalkersSetAndNamesWhatItCouldNotRead(t *testing.T) {
	t.Parallel()
	root := t.TempDir()
	writeTenantSetFile(t, root, "_defaults.yaml", "defaults:\n  cpu: 80\n")
	writeTenantSetFile(t, root, "alpha.yaml", "tenants:\n  alpha:\n    cpu: \"70\"\n")
	writeTenantSetFile(t, root, "team-a-pair.yaml", "tenants:\n  pa:\n    cpu: \"70\"\n  pb:\n    cpu: \"71\"\n")
	writeTenantSetFile(t, root, "mismatch.yaml", "tenants:\n  other:\n    cpu: \"70\"\n")
	writeTenantSetFile(t, root, "sub/deep.yaml", "tenants:\n  deep:\n    cpu: \"70\"\n")
	writeTenantSetFile(t, root, "_hidden.yaml", "tenants:\n  notatenant:\n    cpu: \"70\"\n")
	writeTenantSetFile(t, root, "empty.yaml", "")
	writeTenantSetFile(t, root, "broken.yaml", "tenants: [\n")
	writeTenantSetFile(t, root, "sub/broken2.yaml", "tenants:\n  x: [1\n")
	writeTenantSetFile(t, root, "_broken-platform.yaml", "defaults: [\n")
	writeTenantSetFile(t, root, "realdir.yaml/inside.yaml", "tenants:\n  indir:\n    cpu: \"70\"\n")
	if err := os.Symlink("nowhere.yaml", filepath.Join(root, "dangling.yaml")); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink("nowhere.yaml", filepath.Join(root, "_dangling-platform.yaml")); err != nil {
		t.Fatal(err)
	}
	outside := t.TempDir()
	writeTenantSetFile(t, outside, "beyond.yaml", "tenants:\n  beyond:\n    cpu: \"70\"\n")
	if err := os.Symlink(outside, filepath.Join(root, "linked")); err != nil {
		t.Fatal(err)
	}
	if err := syscall.Mkfifo(filepath.Join(root, "fifo.yaml"), 0o644); err != nil {
		t.Fatal(err)
	}

	scan, err := ScanDirTree(root, nil, nil, log.New(io.Discard, "", 0))
	if err != nil {
		t.Fatal(err)
	}
	got, err := scan.TenantSet()
	if err != nil {
		t.Fatal(err)
	}
	wantIDs := []string{"alpha", "deep", "indir", "other", "pa", "pb"}
	if !reflect.DeepEqual(got.IDs, wantIDs) {
		t.Errorf("IDs = %v, want %v", got.IDs, wantIDs)
	}
	// IDs is declaredTenantIDs itself, not a copy that could drift.
	decl := declaredTenantIDs(scan)
	if len(decl) != len(got.IDs) {
		t.Errorf("IDs %v != declaredTenantIDs %v", got.IDs, decl)
	}
	for _, id := range got.IDs {
		if _, ok := decl[id]; !ok {
			t.Errorf("IDs holds %q, declaredTenantIDs does not", id)
		}
	}
	wantUnread := []string{"broken.yaml", "dangling.yaml", "fifo.yaml", "linked", "sub/broken2.yaml"}
	if !reflect.DeepEqual(got.Unread, wantUnread) {
		t.Errorf("Unread = %v, want %v", got.Unread, wantUnread)
	}
	if want := []string{"empty.yaml"}; !reflect.DeepEqual(got.Empty, want) {
		t.Errorf("Empty = %v, want %v", got.Empty, want)
	}
	wantDeclaring := map[string][]string{
		"alpha.yaml":               {"alpha"},
		"mismatch.yaml":            {"other"},
		"realdir.yaml/inside.yaml": {"indir"},
		"sub/deep.yaml":            {"deep"},
		"team-a-pair.yaml":         {"pa", "pb"},
	}
	if !reflect.DeepEqual(got.Declaring, wantDeclaring) {
		t.Errorf("Declaring = %v, want %v", got.Declaring, wantDeclaring)
	}
	wantFiles := map[string]string{"alpha": "alpha.yaml", "deep": "sub/deep.yaml", "indir": "realdir.yaml/inside.yaml",
		"other": "mismatch.yaml", "pa": "team-a-pair.yaml", "pb": "team-a-pair.yaml"}
	if !reflect.DeepEqual(got.Files(), wantFiles) {
		t.Errorf("Files = %v, want %v", got.Files(), wantFiles)
	}
	// Files is what Locate answers, under the root.
	for id, key := range got.Files() {
		abs, err := scan.Locate(id)
		if err != nil || abs != filepath.Join(scan.AbsRoot, filepath.FromSlash(key)) {
			t.Errorf("Locate(%s) = %q, %v; Files says %s", id, abs, err, key)
		}
	}
}

// TestTenantSet_DuplicateIsOneTenant: the exporter refuses a tree that
// declares a tenant twice, but the tenant exists; the set holds it once.
func TestTenantSet_DuplicateIsOneTenant(t *testing.T) {
	t.Parallel()
	root := t.TempDir()
	writeTenantSetFile(t, root, "alpha.yaml", "tenants:\n  alpha:\n    cpu: \"70\"\n")
	writeTenantSetFile(t, root, "sub/again.yaml", "tenants:\n  alpha:\n    cpu: \"60\"\n")
	scan, err := ScanDirTree(root, nil, nil, log.New(io.Discard, "", 0))
	if err != nil {
		t.Fatal(err)
	}
	if scan.Conflict == nil {
		t.Fatal("precondition: the walk reports the duplicate")
	}
	got, err := scan.TenantSet()
	if err != nil {
		t.Fatal(err)
	}
	if !reflect.DeepEqual(got.IDs, []string{"alpha"}) || len(got.Unread) != 0 || len(got.Files()) != 0 {
		t.Errorf("TenantSet = %+v, want IDs [alpha], nothing unread and no file of its own", got)
	}
	// Both files are named as declaring it: neither is the one true file.
	want := map[string][]string{"alpha.yaml": {"alpha"}, "sub/again.yaml": {"alpha"}}
	if !reflect.DeepEqual(got.Declaring, want) {
		t.Errorf("Declaring = %v, want %v", got.Declaring, want)
	}
}

// TestTenantSet_WalkErrorAndUnlistableRoot: a directory the walk could not
// list hides whatever is under it, `_` name or not; a root that cannot be
// listed is an error, never an empty set.
func TestTenantSet_WalkErrorAndUnlistableRoot(t *testing.T) {
	t.Parallel()
	if os.Geteuid() == 0 {
		t.Skip("euid 0 ignores permission bits")
	}
	root := t.TempDir()
	writeTenantSetFile(t, root, "alpha.yaml", "tenants:\n  alpha:\n    cpu: \"70\"\n")
	writeTenantSetFile(t, root, "_locked/hidden.yaml", "tenants:\n  h:\n    cpu: \"70\"\n")
	locked := filepath.Join(root, "_locked")
	if err := os.Chmod(locked, 0o000); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = os.Chmod(locked, 0o755) })
	scan, err := ScanDirTree(root, nil, nil, log.New(io.Discard, "", 0))
	if err != nil {
		t.Fatal(err)
	}
	got, err := scan.TenantSet()
	if err != nil {
		t.Fatal(err)
	}
	if !reflect.DeepEqual(got.Unread, []string{"_locked"}) {
		t.Errorf("Unread = %v, want [_locked]", got.Unread)
	}

	scan.RootWalkErr = os.ErrPermission
	if _, err := scan.TenantSet(); err == nil {
		t.Error("TenantSet on an unlistable root: want an error, got none")
	}
}
