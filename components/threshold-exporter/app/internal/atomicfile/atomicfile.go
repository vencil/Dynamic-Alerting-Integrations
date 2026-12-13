// Package atomicfile writes a file so that a reader sees either the old
// content or the new, never part of either, and the new content survives a
// crash once the write returns: the bytes go to a temporary file in the
// target's directory, which is synced, closed and renamed over the target,
// and the directory is synced after the rename.
package atomicfile

import (
	"errors"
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

// mkdir is os.Mkdir; a test swaps it to make a directory level appear
// between the walk and the mkdir, as another process can.
var mkdir = os.Mkdir

// MkdirAll is os.MkdirAll(dir, perm) that also returns the directories it
// created, outermost first (nil when dir already existed). It makes one
// level at a time and names a level only when its own mkdir made it: a
// level another process makes in the meantime is used if it is a
// directory and never named, so nothing this call did not make is ever
// handed to RemoveCreated. On failure it removes the directories it
// created before failing and returns none. A caller that writes into them
// passes the list to SyncCreated once its files are in place, so the new
// directory entries survive a crash too, or to RemoveCreated when nothing
// was written, so a failed run leaves no empty directory behind.
func MkdirAll(dir string, perm fs.FileMode) ([]string, error) {
	// One spelling for the walk and the mkdir: os.MkdirAll on `a/b/../c`
	// makes `a/b` too, which a walk of the cleaned `a/c` never names.
	dir = filepath.Clean(dir)
	var missing []string
	for d := dir; ; {
		if _, err := os.Lstat(d); err == nil {
			break
		}
		missing = append(missing, d)
		parent := filepath.Dir(d)
		if parent == d {
			break
		}
		d = parent
	}
	if len(missing) == 0 {
		// Already there: os.MkdirAll's answer, a directory or an error.
		return nil, os.MkdirAll(dir, perm)
	}
	var created []string
	for i := len(missing) - 1; i >= 0; i-- {
		d := missing[i]
		err := mkdir(d, perm)
		if err == nil {
			created = append(created, d)
			continue
		}
		if errors.Is(err, fs.ErrExist) {
			if fi, serr := os.Stat(d); serr == nil && fi.IsDir() {
				continue
			}
		}
		RemoveCreated(created)
		return nil, err
	}
	return created, nil
}

// SyncCreated syncs the parent of each directory MkdirAll created, so each
// new entry survives a crash (SyncDir: best effort).
func SyncCreated(created []string) {
	for _, d := range created {
		SyncDir(filepath.Dir(d))
	}
}

// RemoveCreated removes the directories MkdirAll created, innermost first.
// os.Remove removes only an empty directory, so one that has since
// received an entry stays, and so does every directory above it.
func RemoveCreated(created []string) {
	for i := len(created) - 1; i >= 0; i-- {
		if os.Remove(created[i]) != nil {
			return
		}
	}
}
