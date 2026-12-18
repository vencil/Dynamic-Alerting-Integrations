package testutil

import (
	"io/fs"
	"testing"
	"testing/fstest"
)

// MapFSCopy copies every regular file of fsys into a MapFS a test may
// change (an embedded fixture set, say) without touching the original.
func MapFSCopy(t testing.TB, fsys fs.FS) fstest.MapFS {
	t.Helper()
	m := fstest.MapFS{}
	err := fs.WalkDir(fsys, ".", func(path string, d fs.DirEntry, err error) error {
		if err != nil || d.IsDir() {
			return err
		}
		data, err := fs.ReadFile(fsys, path)
		m[path] = &fstest.MapFile{Data: data}
		return err
	})
	if err != nil {
		t.Fatal(err)
	}
	return m
}
