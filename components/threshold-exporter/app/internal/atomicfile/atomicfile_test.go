package atomicfile

import (
	"io/fs"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"testing"
)

func TestWriteFileReplacesAndLeavesNoTemporary(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	p := filepath.Join(dir, "f.yaml")
	if err := os.WriteFile(p, []byte("old"), 0o600); err != nil {
		t.Fatal(err)
	}
	if err := WriteFile(p, []byte("new"), 0o644, ".f.yaml.tmp-"); err != nil {
		t.Fatal(err)
	}
	got, err := os.ReadFile(p)
	if err != nil || string(got) != "new" {
		t.Fatalf("content %q, %v; want \"new\"", got, err)
	}
	if runtime.GOOS != "windows" {
		if fi, err := os.Stat(p); err != nil || fi.Mode().Perm() != 0o644 {
			t.Errorf("mode %v, %v; want 0644", fi.Mode().Perm(), err)
		}
	}
	entries, err := os.ReadDir(dir)
	if err != nil || len(entries) != 1 {
		t.Errorf("directory holds %v (%v); want only f.yaml", entries, err)
	}
}

func TestWriteFileIntoAMissingDirectoryLeavesNothing(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	if err := WriteFile(filepath.Join(dir, "no", "f.yaml"), []byte("x"), 0o600, ".tmp-"); err == nil {
		t.Fatal("WriteFile into a missing directory succeeded")
	}
	if entries, _ := os.ReadDir(dir); len(entries) != 0 {
		t.Errorf("directory holds %v; want nothing", entries)
	}
}

func TestWriteFileOntoADirectoryRemovesTheTemporary(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	target := filepath.Join(dir, "sub")
	if err := os.Mkdir(target, 0o700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(target, "keep"), nil, 0o600); err != nil {
		t.Fatal(err)
	}
	if err := WriteFile(target, []byte("x"), 0o600, ".tmp-"); err == nil {
		t.Fatal("renaming over a non-empty directory succeeded")
	}
	entries, err := os.ReadDir(dir)
	if err != nil || len(entries) != 1 || entries[0].Name() != "sub" {
		t.Errorf("directory holds %v (%v); want only sub", entries, err)
	}
}

func TestWriteTempRunsPrepareAndReturnsAClosedFile(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	var prepared *os.File
	name, err := WriteTemp(dir, ".x-*", []byte("body"), 0o600, func(f *os.File) { prepared = f })
	if err != nil {
		t.Fatal(err)
	}
	if prepared == nil || prepared.Name() != name {
		t.Fatalf("prepare got %v, want the temporary file %s", prepared, name)
	}
	if _, err := prepared.Write([]byte("more")); err == nil {
		t.Error("the temporary file is still open after WriteTemp")
	}
	if got, err := os.ReadFile(name); err != nil || string(got) != "body" {
		t.Errorf("content %q, %v; want \"body\"", got, err)
	}
}

// MkdirAll names what it made, outermost first; RemoveCreated takes back
// only those, innermost first, and stops at one that is no longer empty.
func TestMkdirAllNamesWhatItCreatedAndRemoveCreatedTakesOnlyThose(t *testing.T) {
	t.Parallel()
	base := t.TempDir()
	created, err := MkdirAll(filepath.Join(base, "a", "b"), 0o755)
	if err != nil {
		t.Fatal(err)
	}
	want := []string{filepath.Join(base, "a"), filepath.Join(base, "a", "b")}
	if len(created) != 2 || created[0] != want[0] || created[1] != want[1] {
		t.Fatalf("created %v, want %v", created, want)
	}
	if again, err := MkdirAll(filepath.Join(base, "a", "b"), 0o755); err != nil || again != nil {
		t.Fatalf("an existing dir: created %v (%v), want none", again, err)
	}
	SyncCreated(created)
	RemoveCreated(created)
	if entries, err := os.ReadDir(base); err != nil || len(entries) != 0 {
		t.Fatalf("after RemoveCreated %s holds %v (%v)", base, entries, err)
	}

	created, err = MkdirAll(filepath.Join(base, "a", "b"), 0o755)
	if err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(base, "a", "b", "f"), nil, 0o600); err != nil {
		t.Fatal(err)
	}
	RemoveCreated(created)
	if _, err := os.Stat(filepath.Join(base, "a", "b", "f")); err != nil {
		t.Fatalf("RemoveCreated removed a directory that holds a file: %v", err)
	}
}

// A `..` in the path names every directory made; a mkdir that fails
// partway leaves none of the ones it made.
func TestMkdirAllDotDotAndPartialFailure(t *testing.T) {
	t.Parallel()
	base := t.TempDir()
	created, err := MkdirAll(filepath.Join(base, "a")+"/b/../c", 0o755)
	if err != nil {
		t.Fatal(err)
	}
	RemoveCreated(created)
	if entries, err := os.ReadDir(base); err != nil || len(entries) != 0 {
		t.Fatalf("`..` path: created %v, %s still holds %v (%v)", created, base, entries, err)
	}
	long := filepath.Join(base, "new", strings.Repeat("x", 300))
	if got, err := MkdirAll(long, 0o755); err == nil {
		t.Fatalf("a %d-byte name: created %v, want an error", 300, got)
	}
	if entries, err := os.ReadDir(base); err != nil || len(entries) != 0 {
		t.Fatalf("failed mkdir: %s still holds %v (%v)", base, entries, err)
	}
}

// A level another process makes between the walk and the mkdir: a
// directory is used and not named; anything else fails the call, which
// removes only what it made itself and leaves the other process's file.
func TestMkdirAllNeverNamesALevelItDidNotMake(t *testing.T) {
	// Not parallel: it swaps the package's mkdir.
	t.Cleanup(func() { mkdir = os.Mkdir })
	base := t.TempDir()
	a, b, c := filepath.Join(base, "a"), filepath.Join(base, "a", "b"), filepath.Join(base, "a", "b", "c")

	mkdir = func(d string, perm fs.FileMode) error {
		if d == b {
			if err := os.Mkdir(d, perm); err != nil {
				t.Fatal(err)
			}
		}
		return os.Mkdir(d, perm)
	}
	created, err := MkdirAll(c, 0o755)
	if err != nil {
		t.Fatal(err)
	}
	if len(created) != 2 || created[0] != a || created[1] != c {
		t.Fatalf("created %v, want [%s %s]", created, a, c)
	}
	RemoveCreated(created)
	if err := os.RemoveAll(a); err != nil {
		t.Fatal(err)
	}

	mkdir = func(d string, perm fs.FileMode) error {
		if d == b {
			if err := os.WriteFile(d, []byte("theirs"), 0o600); err != nil {
				t.Fatal(err)
			}
		}
		return os.Mkdir(d, perm)
	}
	if got, err := MkdirAll(c, 0o755); err == nil {
		t.Fatalf("a file in the way: created %v, want an error", got)
	}
	if body, err := os.ReadFile(b); err != nil || string(body) != "theirs" {
		t.Fatalf("the other process's file: %q (%v), want it untouched", body, err)
	}
	if _, err := os.Stat(c); err == nil {
		t.Fatalf("%s was made past a file", c)
	}

	// The last level turning up as a file fails the call too.
	if err := os.Remove(b); err != nil {
		t.Fatal(err)
	}
	mkdir = func(d string, perm fs.FileMode) error {
		if d == c {
			if err := os.WriteFile(d, []byte("theirs"), 0o600); err != nil {
				t.Fatal(err)
			}
		}
		return os.Mkdir(d, perm)
	}
	if got, err := MkdirAll(c, 0o755); err == nil {
		t.Fatalf("a file where the directory goes: created %v, want an error", got)
	}
	if body, err := os.ReadFile(c); err != nil || string(body) != "theirs" {
		t.Fatalf("the other process's file: %q (%v), want it untouched", body, err)
	}
}

// A path that is already a file is an error, as os.MkdirAll has it.
func TestMkdirAllOntoAFileFails(t *testing.T) {
	t.Parallel()
	f := filepath.Join(t.TempDir(), "f")
	if err := os.WriteFile(f, nil, 0o600); err != nil {
		t.Fatal(err)
	}
	if got, err := MkdirAll(f, 0o755); err == nil {
		t.Fatalf("created %v, want an error", got)
	}
}
