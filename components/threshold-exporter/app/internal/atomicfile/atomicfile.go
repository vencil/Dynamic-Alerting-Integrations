// Package atomicfile writes a file so that a reader sees either the old
// content or the new, never part of either, and the new content survives a
// crash once the write returns: the bytes go to a temporary file in the
// target's directory, which is synced, closed and renamed over the target,
// and the directory is synced after the rename.
package atomicfile

import (
	"io/fs"
	"os"
	"path/filepath"
)

// WriteTemp writes b to a new file in dir named by pattern (os.CreateTemp's
// pattern; a pattern starting with `.` keeps the file out of a conf.d walk),
// with mode perm, runs prepare on it when prepare is non-nil (between the
// mode and the sync), syncs and closes it, and returns its name. On any
// failure the file is removed and the name is "".
func WriteTemp(dir, pattern string, b []byte, perm fs.FileMode, prepare func(*os.File)) (string, error) {
	tmp, err := os.CreateTemp(dir, pattern)
	if err != nil {
		return "", err
	}
	name := tmp.Name()
	_, err = tmp.Write(b)
	if err == nil {
		err = tmp.Chmod(perm)
	}
	if err == nil && prepare != nil {
		prepare(tmp)
	}
	if err == nil {
		err = tmp.Sync()
	}
	if cerr := tmp.Close(); err == nil {
		err = cerr
	}
	if err != nil {
		_ = os.Remove(name)
		return "", err
	}
	return name, nil
}

// SyncDir syncs directory dir, so a rename or link made in it survives a
// crash. Best effort: a directory that cannot be opened or synced (some file
// systems refuse to sync one) is not reported — the entry is in place either
// way.
func SyncDir(dir string) {
	d, err := os.Open(dir) // #nosec G304 -- a directory the caller just wrote in
	if err != nil {
		return
	}
	_ = d.Sync()
	_ = d.Close()
}

// WriteFile puts b at path p with mode perm: WriteTemp in p's directory,
// renamed over p, then SyncDir. The directory must exist. On failure p is
// untouched and no temporary file is left.
func WriteFile(p string, b []byte, perm fs.FileMode, pattern string) error {
	dir := filepath.Dir(p)
	name, err := WriteTemp(dir, pattern, b, perm, nil)
	if err != nil {
		return err
	}
	if err := os.Rename(name, p); err != nil {
		_ = os.Remove(name)
		return err
	}
	SyncDir(dir)
	return nil
}
