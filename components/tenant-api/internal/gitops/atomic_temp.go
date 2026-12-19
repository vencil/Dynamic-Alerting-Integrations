package gitops

import (
	"errors"
	"fmt"
	"io/fs"
	"log/slog"
	"math/rand/v2"
	"os"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
)

// createAtomicTemp creates writeFileAtomic's temp file for filePath: in
// filePath's own directory (os.Rename does not cross file systems), named
// <base>.<random>.tmp. os.CreateTemp's random part is a decimal number, so
// atomicTempName below matches exactly the names this makes. The one place
// the name is built: PruneAtomicTemps and its test go through here.
func createAtomicTemp(filePath string) (*os.File, error) {
	return os.CreateTemp(filepath.Dir(filePath), filepath.Base(filePath)+".*.tmp")
}

// atomicTempName matches the names createAtomicTemp gives: a non-empty base,
// then a dot, the decimal random part and ".tmp".
var atomicTempName = regexp.MustCompile(`^.+\.[0-9]+\.tmp$`)

// symlinkTempName matches the names createSymlinkTemp gives:
// <base>.<random>.lnk.tmp. It never matches a name atomicTempName does (the
// part before ".tmp" is not all digits), so a symlink is removed only under
// a name this package makes symlinks with.
var symlinkTempName = regexp.MustCompile(`^.+\.[0-9]+\.lnk\.tmp$`)

// createSymlinkTemp makes writeSymlinkAtomic's temp: a symlink to target in
// filePath's own directory, named <base>.<random>.lnk.tmp, and returns its
// name. The one place the name is built.
func createSymlinkTemp(filePath, target string) (string, error) {
	for range 10000 {
		name := filepath.Join(filepath.Dir(filePath),
			filepath.Base(filePath)+"."+strconv.FormatUint(uint64(rand.Uint32()), 10)+".lnk.tmp")
		err := os.Symlink(target, name)
		if err == nil {
			return name, nil
		}
		if !errors.Is(err, fs.ErrExist) {
			return "", err
		}
	}
	return "", fmt.Errorf("create a temp symlink beside %s: no free name", filePath)
}

// writeSymlinkAtomic makes filePath a symlink to target: a temp symlink
// beside it renamed over it, so a reader sees the old entry or the new one,
// never none — as writeFileAtomic does for a regular file.
func writeSymlinkAtomic(filePath, target string) error {
	tmpName, err := createSymlinkTemp(filePath, target)
	if err != nil {
		return fmt.Errorf("create temp symlink: %w", err)
	}
	// No-op once the rename succeeds; cleans up on every error path.
	defer func() { _ = os.Remove(tmpName) }()
	if err := os.Rename(tmpName, filePath); err != nil {
		return fmt.Errorf("rename temp symlink: %w", err)
	}
	return nil
}

// markerTempName is atomicTempName for the publish marker's base alone.
var markerTempName = regexp.MustCompile(`^` + regexp.QuoteMeta(publishMarkerName) + `\.[0-9]+\.tmp$`)

// PruneAtomicTemps removes the temp files writeFileAtomic (and the temp
// symlinks writeSymlinkAtomic) leaves when the process is killed between
// creating the temp and renaming it into place: each removes its own with a
// defer, which SIGKILL / OOMKilled /
// a node crash skips (#1070). With conf.d on a PersistentVolumeClaim (what
// the chart recommends for production) nothing else ever removes them — the
// worktree is not cloned afresh at boot — so they would pile up for good.
//
// writeFileAtomic writes three kinds of file, so it looks in two places:
//
//   - the serving worktree, recursively, below the repository top level:
//     tenant files anywhere in conf.d, and the generator's split shards
//     beside it (syncServingPaths, #4570). Only regular files whose whole
//     name is one createAtomicTemp makes, and symlinks whose whole name is
//     one createSymlinkTemp makes, and only those git does NOT track
//     (a committed file that merely looks like one is the repository's, and
//     removing it would leave the tree dirty). Neither a .git entry nor a
//     directory holding one (a submodule's or nested repository's work
//     tree, whose files the superproject's ls-files does not list) is
//     entered.
//     When git cannot say what it tracks, nothing in the worktree is removed.
//   - the git common dir, top level only: the publish marker's temp
//     (writePublishMarker), and no other name.
//
// Call it once at startup, before serving and outside the writer lock, as
// PruneCommitIndexes: a live write's temp would match too. The chart runs
// one replica with the Recreate strategy, so no other process is writing
// to the same volume while this runs.
func (w *Writer) PruneAtomicTemps() error {
	var errs []error
	if err := w.pruneWorktreeTemps(); err != nil {
		errs = append(errs, err)
	}
	if err := w.pruneMarkerTemps(); err != nil {
		errs = append(errs, err)
	}
	return errors.Join(errs...)
}

func (w *Writer) pruneWorktreeTemps() error {
	loc, err := w.repo()
	if err != nil {
		return fmt.Errorf("locate the serving worktree: %w", err)
	}
	top := loc.top
	var found []string // relative to top, slash-separated
	walkErr := filepath.WalkDir(top, func(p string, d fs.DirEntry, err error) error {
		if err != nil {
			if p == top {
				return err
			}
			// An unreadable subdirectory: skip it, keep the rest.
			slog.Warn("gitops: could not read a directory while looking for leftover temp files", "path", p, "error", err)
			return nil
		}
		if p != top && d.IsDir() {
			// Another repository's work tree (a submodule, a nested clone):
			// the superproject's ls-files does not list its files, so a
			// committed look-alike there would read as untracked. Not ours.
			if _, err := os.Lstat(filepath.Join(p, ".git")); err == nil {
				return filepath.SkipDir
			}
		}
		if d.Name() == ".git" && p != top {
			if d.IsDir() {
				return filepath.SkipDir
			}
			return nil
		}
		ours := (d.Type().IsRegular() && atomicTempName.MatchString(d.Name())) ||
			(d.Type()&fs.ModeSymlink != 0 && symlinkTempName.MatchString(d.Name()))
		if !ours {
			return nil
		}
		rel, err := filepath.Rel(top, p)
		if err != nil {
			return err
		}
		found = append(found, filepath.ToSlash(rel))
		return nil
	})
	if walkErr != nil {
		return fmt.Errorf("look for leftover temp files: %w", walkErr)
	}
	if len(found) == 0 {
		return nil
	}
	// ls-files runs with literal pathspecs (literalPathspecs): a name with
	// glob characters names itself.
	tracked, err := w.git(readAt(top), append([]string{"ls-files", "-z", "--"}, found...)...)
	if err != nil {
		return fmt.Errorf("ask git which leftover temp files it tracks, so none of them is removed: %w", err)
	}
	keep := make(map[string]bool)
	for _, rel := range strings.Split(string(tracked), "\x00") {
		if rel != "" {
			keep[rel] = true
		}
	}
	var errs []error
	for _, rel := range found {
		if keep[rel] {
			continue
		}
		p := filepath.Join(top, filepath.FromSlash(rel))
		if err := os.Remove(p); err != nil && !errors.Is(err, fs.ErrNotExist) {
			errs = append(errs, err)
			continue
		}
		slog.Warn("gitops: removed a temp file left by an earlier process killed mid-write", "path", p)
	}
	return errors.Join(errs...)
}

func (w *Writer) pruneMarkerTemps() error {
	marker, err := w.publishMarkerPath()
	if err != nil {
		return fmt.Errorf("locate the git dir: %w", err)
	}
	dir := filepath.Dir(marker)
	entries, err := os.ReadDir(dir)
	if err != nil {
		return fmt.Errorf("read the git dir: %w", err)
	}
	var errs []error
	for _, e := range entries {
		if !e.Type().IsRegular() || !markerTempName.MatchString(e.Name()) {
			continue
		}
		p := filepath.Join(dir, e.Name())
		if err := os.Remove(p); err != nil && !errors.Is(err, fs.ErrNotExist) {
			errs = append(errs, err)
			continue
		}
		slog.Warn("gitops: removed a publish marker temp file left by an earlier process killed mid-write", "path", p)
	}
	return errors.Join(errs...)
}
