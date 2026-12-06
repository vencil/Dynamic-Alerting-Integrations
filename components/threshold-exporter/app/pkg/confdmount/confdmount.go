// Package confdmount carries a conf.d DIRECTORY TREE through a flat
// ConfigMap (#4266, ADR-016): the assembly encodes each file's conf.d-relative
// path into its ConfigMap key, and every reader of the mounted ConfigMap
// decodes the keys back into a real directory tree before the ONE walker
// (pkg/config.ScanDirTree) reads it. The walker is not changed and never sees
// an encoded name.
//
// ⛔ THE CONTRACT (path-v1), in one place — the assembly side (the Python
// tools, through `da-guard confd-encode`) and the read side (the exporter's
// -config-decode-dir, `da-guard confd-decode`) both call this package:
//
//   - Encoding: the relative path's `/` becomes `..`. `finance/us/_defaults.yaml`
//     is the key `finance..us.._defaults.yaml`. Kubernetes `IsConfigMapKey`
//     forbids only a key that IS `.` or `..` or STARTS with `..`; a `..`
//     inside a key is legal (apimachinery validation.go, hasChDirPrefix).
//   - Every path segment must be non-empty, hold only `[-._a-zA-Z0-9]`, hold
//     no `..`, and neither start nor end with `.`. The whole key is at most
//     253 bytes. Under these rules a `..` in a key can only be a separator,
//     so decoding is `strings.Split(key, "..")` and is unique: `a...b` splits
//     into `a` and `.b`, and `.b` starts with `.` — refused, never guessed.
//   - The set must not collide when compared case-insensitively (two files,
//     or a file and a directory, or two spellings of one directory): a
//     case-insensitive filesystem would fold them into one.
//   - A file is never also a directory (`a.yaml` beside `a.yaml..x.yaml`).
//   - The mount carries the marker key `.da-confd-encoding` holding
//     `path-v1`. The marker is the ONE signal that a mount is encoded: it is
//     written by the one encoder, so no reader guesses from the key shapes
//     (a flat file may legally be called `a..b.yaml`). A mount without it is
//     copied verbatim (mirror) when a decoder reads it, and a reader that
//     does NOT decode refuses a mount that has it (RefuseEncodedRoot).
//
// The decode target is a fixed, real directory (never a symlink) that the
// decoder owns: it holds `.da-confd-decoded` and nothing the decoder did not
// write. Materialize brings it to the mount's content one file at a time —
// a changed file is written to a hidden temporary and renamed over the old
// one, a file the mount no longer has is removed — and leaves a file whose
// bytes did not change untouched (its mtime is the walker's fast path). It
// does not swap the whole tree: the root must stay one real directory so the
// exporter's reload state, keyed by absolute path, stays stable across
// reloads. The caller is responsible for not reading the target while
// Materialize writes it (the exporter serialises the two on reloadMu).
package confdmount

import (
	"bytes"
	"errors"
	"fmt"
	"io/fs"
	"os"
	"path"
	"path/filepath"
	"sort"
	"strings"
)

const (
	// MarkerKey is the ConfigMap key that says "this mount is path-encoded".
	// `.`-prefixed: the walker never reads it, and an exporter that does not
	// decode refuses a root holding it.
	MarkerKey = ".da-confd-encoding"
	// MarkerValue is the marker's content (surrounding whitespace ignored).
	// A different value is an encoding this build does not know: refused.
	MarkerValue = "path-v1"
	// Separator replaces `/` in a key.
	Separator = ".."
	// MaxKeyBytes is the Kubernetes ConfigMap key length limit
	// (validation.IsConfigMapKey: DNS1123SubdomainMaxLength).
	MaxKeyBytes = 253

	// OwnerFile marks a decode target as this package's: Materialize removes
	// whatever else it finds there, so it refuses a non-empty directory
	// without it rather than deleting files it did not write.
	OwnerFile = ".da-confd-decoded"
	// dataLink is the kubelet's generation link inside a ConfigMap volume.
	dataLink = "..data"
	// tmpPrefix names a write in progress (hidden: the walker skips it).
	tmpPrefix = ".da-confd-tmp-"
	// readAttempts bounds the retries when the kubelet swaps `..data` while
	// the mount is being read.
	readAttempts = 5
)

// KeyError is one path or key that breaks the contract.
type KeyError struct {
	Path   string // the conf.d-relative path ("" when only the key is known)
	Key    string // the ConfigMap key ("" when it could not be formed)
	Reason string
}

func (e *KeyError) Error() string {
	switch {
	case e.Path != "" && e.Key != "":
		return fmt.Sprintf("%q (key %q): %s", e.Path, e.Key, e.Reason)
	case e.Path != "":
		return fmt.Sprintf("%q: %s", e.Path, e.Reason)
	default:
		return fmt.Sprintf("key %q: %s", e.Key, e.Reason)
	}
}

// keyRune reports whether r may appear in a ConfigMap key ([-._a-zA-Z0-9]).
func keyRune(r rune) bool {
	switch {
	case r == '-', r == '_', r == '.':
		return true
	case r >= 'a' && r <= 'z', r >= 'A' && r <= 'Z', r >= '0' && r <= '9':
		return true
	}
	return false
}

// segmentProblem is why seg cannot be one segment of an encoded path, or "".
func segmentProblem(seg string) string {
	switch {
	case seg == "":
		return "has an empty path segment"
	case strings.Contains(seg, Separator):
		return fmt.Sprintf("segment %q contains %q, the separator", seg, Separator)
	case strings.HasPrefix(seg, "."):
		return fmt.Sprintf("segment %q starts with '.'", seg)
	case strings.HasSuffix(seg, "."):
		return fmt.Sprintf("segment %q ends with '.' (it would run into the separator)", seg)
	}
	for _, r := range seg {
		if !keyRune(r) {
			return fmt.Sprintf("segment %q holds %q; a ConfigMap key may hold only [-._a-zA-Z0-9]", seg, r)
		}
	}
	return ""
}

// EncodeKey turns a conf.d-relative slash path into its ConfigMap key.
func EncodeKey(rel string) (string, error) {
	if rel == "" || strings.HasPrefix(rel, "/") || path.Clean(rel) != rel {
		return "", &KeyError{Path: rel, Reason: "is not a clean relative slash path"}
	}
	segs := strings.Split(rel, "/")
	for _, s := range segs {
		if why := segmentProblem(s); why != "" {
			return "", &KeyError{Path: rel, Reason: why}
		}
	}
	key := strings.Join(segs, Separator)
	if len(key) > MaxKeyBytes {
		return "", &KeyError{Path: rel, Key: key,
			Reason: fmt.Sprintf("the key is %d bytes, over the %d-byte ConfigMap key limit", len(key), MaxKeyBytes)}
	}
	return key, nil
}

// DecodeKey turns a ConfigMap key back into the conf.d-relative slash path.
// It refuses every key EncodeKey cannot produce, so the two are inverse on
// the keys they accept.
func DecodeKey(key string) (string, error) {
	if len(key) > MaxKeyBytes {
		return "", &KeyError{Key: key,
			Reason: fmt.Sprintf("is %d bytes, over the %d-byte ConfigMap key limit", len(key), MaxKeyBytes)}
	}
	segs := strings.Split(key, Separator)
	for _, s := range segs {
		if why := segmentProblem(s); why != "" {
			return "", &KeyError{Key: key, Reason: why}
		}
	}
	return strings.Join(segs, "/"), nil
}

// CheckSet returns every contract violation of a set of conf.d-relative
// paths that are to become keys of ONE ConfigMap: each path's own
// (EncodeKey), and the collisions of the set — case-insensitive, file
// against file, file against directory, directory spelling against
// directory spelling. Sorted by path; nil when the set is valid.
func CheckSet(rels []string) []*KeyError {
	var out []*KeyError
	files := map[string]string{} // lower → original
	dirs := map[string]string{}  // lower → original spelling
	sorted := append([]string(nil), rels...)
	sort.Strings(sorted)
	for _, rel := range sorted {
		if _, err := EncodeKey(rel); err != nil {
			var ke *KeyError
			if errors.As(err, &ke) {
				out = append(out, ke)
			}
			continue
		}
		low := strings.ToLower(rel)
		if prev, ok := files[low]; ok {
			out = append(out, &KeyError{Path: rel,
				Reason: fmt.Sprintf("collides with %q when case is ignored", prev)})
			continue
		}
		files[low] = rel
		segs := strings.Split(rel, "/")
		for i := 1; i < len(segs); i++ {
			d := strings.Join(segs[:i], "/")
			if prev, ok := dirs[strings.ToLower(d)]; ok && prev != d {
				out = append(out, &KeyError{Path: rel,
					Reason: fmt.Sprintf("its directory %q collides with %q when case is ignored", d, prev)})
				break
			}
			dirs[strings.ToLower(d)] = d
		}
	}
	for low, rel := range files {
		if d, ok := dirs[low]; ok {
			out = append(out, &KeyError{Path: rel,
				Reason: fmt.Sprintf("is a file and also the directory %q of another path", d)})
		}
	}
	sort.Slice(out, func(i, j int) bool {
		if out[i].Path != out[j].Path {
			return out[i].Path < out[j].Path
		}
		return out[i].Reason < out[j].Reason
	})
	return out
}

// EncodedRootError is the refusal of a path-encoded mount by a reader that
// does not decode it.
type EncodedRootError struct{ Dir string }

func (e *EncodedRootError) Error() string {
	return fmt.Sprintf("%s holds %s: it is a path-encoded ConfigMap mount (#4266), "+
		"whose keys stand for files in subdirectories; reading it as a flat tree would "+
		"serve the wrong configuration. Decode it first: threshold-exporter "+
		"-config-decode-dir (chart value thresholdConfig.pathEncoded), "+
		"or `da-guard confd-decode` for a tool", e.Dir, MarkerKey)
}

// RefuseEncodedRoot returns an *EncodedRootError when dir carries the marker
// key, nil otherwise (no marker, or dir not listable: the reader's own walk
// reports that). One Lstat.
func RefuseEncodedRoot(dir string) error {
	if _, err := os.Lstat(filepath.Join(dir, MarkerKey)); err == nil {
		return &EncodedRootError{Dir: dir}
	}
	return nil
}

// Result is what one Materialize did.
type Result struct {
	Encoded    bool     // the mount carried the marker (keys decoded) — else mirrored
	Generation string   // the `..data` target read ("" when the mount has none)
	Files      int      // files the target holds now
	Written    int      // files (re)written
	Removed    int      // entries removed
	Paths      []string // the conf.d-relative paths the target holds, sorted
}

// Changed reports whether the target was modified.
func (r Result) Changed() bool { return r.Written+r.Removed > 0 }

type snapshot struct {
	generation string
	marker     []byte // nil: no marker key
	files      map[string][]byte
}

// MountRootError is the mount itself being unusable, before any key is
// read: Missing when src cannot be statted or is not a directory, else a
// directory (src, or the generation `..data` names) that cannot be listed.
// Its own type so a caller can tell "no mount" from "a key breaks the
// encoding" — the exporter counts these as the plain walk would (#4477).
type MountRootError struct {
	Dir     string
	Missing bool
	Err     error
}

func (e *MountRootError) Error() string {
	if e.Missing {
		return fmt.Sprintf("the ConfigMap mount %s is missing or not a directory: %v", e.Dir, e.Err)
	}
	return fmt.Sprintf("cannot list the ConfigMap mount %s: %v", e.Dir, e.Err)
}

func (e *MountRootError) Unwrap() error { return e.Err }

// statMountRoot is nil when src is a directory, else its MountRootError.
func statMountRoot(src string) error {
	info, err := os.Stat(src)
	if err != nil {
		return &MountRootError{Dir: src, Missing: true, Err: err}
	}
	if !info.IsDir() {
		return &MountRootError{Dir: src, Missing: true, Err: errors.New("not a directory")}
	}
	return nil
}

// readGeneration is the `..data` link's target ("" and false without one).
func readGeneration(src string) (string, bool) {
	t, err := os.Readlink(filepath.Join(src, dataLink))
	if err != nil {
		return "", false
	}
	return t, true
}

// readMount reads one generation of the mount: through `..data` when the
// kubelet made it (one generation directory, re-checked after the read and
// retried when it was swapped meanwhile), else the directory itself.
func readMount(src string) (snapshot, error) { return readMountWith(src, nil) }

// readMountWith is readMount with a test seam: between runs after the keys
// of attempt n are read and before `..data` is checked again.
func readMountWith(src string, between func(attempt int)) (snapshot, error) {
	var lastErr error
	for attempt := range readAttempts {
		gen, hasGen := readGeneration(src)
		base := src
		if hasGen {
			if filepath.IsAbs(gen) {
				base = gen
			} else {
				base = filepath.Join(src, gen)
			}
		}
		snap, err := readFlat(base)
		if between != nil {
			between(attempt)
		}
		gen2, hasGen2 := readGeneration(src)
		if hasGen == hasGen2 && gen == gen2 {
			if err != nil {
				return snapshot{}, err
			}
			snap.generation = gen
			return snap, nil
		}
		lastErr = fmt.Errorf("%s: `%s` moved from %q to %q during the read", src, dataLink, gen, gen2)
	}
	return snapshot{}, fmt.Errorf("the mount kept changing over %d reads: %w", readAttempts, lastErr)
}

// readFlat reads every key of one flat directory: the marker, and each
// non-hidden entry (a symlink followed) as a regular file.
func readFlat(base string) (snapshot, error) {
	ents, err := os.ReadDir(base)
	if err != nil {
		return snapshot{}, &MountRootError{Dir: base, Err: err}
	}
	snap := snapshot{files: make(map[string][]byte, len(ents))}
	for _, e := range ents {
		name := e.Name()
		p := filepath.Join(base, name)
		if name != MarkerKey && strings.HasPrefix(name, ".") {
			continue // the kubelet's `..data` / `..<ts>`, and any hidden key
		}
		info, err := os.Stat(p)
		if err != nil {
			return snapshot{}, fmt.Errorf("stat %s: %w", p, err)
		}
		if info.IsDir() {
			return snapshot{}, fmt.Errorf("%s is a directory: a ConfigMap mount to decode must be flat "+
				"(its keys carry the paths); do not mount it with `items` paths", p)
		}
		if !info.Mode().IsRegular() {
			return snapshot{}, fmt.Errorf("%s is not a regular file (%s)", p, info.Mode().Type())
		}
		b, err := os.ReadFile(p) // #nosec G304 -- the mount the operator configured
		if err != nil {
			return snapshot{}, fmt.Errorf("read %s: %w", p, err)
		}
		if name == MarkerKey {
			snap.marker = b
			continue
		}
		snap.files[name] = b
	}
	return snap, nil
}

// decodeSnapshot maps the snapshot's keys to target paths: decoded under the
// marker, verbatim without it.
func decodeSnapshot(snap snapshot) (map[string][]byte, bool, error) {
	if snap.marker == nil {
		return snap.files, false, nil
	}
	if v := strings.TrimSpace(string(snap.marker)); v != MarkerValue {
		return nil, true, &ContractError{Problems: []string{
			fmt.Sprintf("%s says %q; this build decodes only %q", MarkerKey, v, MarkerValue)}}
	}
	want := make(map[string][]byte, len(snap.files))
	rels := make([]string, 0, len(snap.files))
	var bad []string
	for key, b := range snap.files {
		rel, err := DecodeKey(key)
		if err != nil {
			bad = append(bad, err.Error())
			continue
		}
		want[rel] = b
		rels = append(rels, rel)
	}
	for _, ke := range CheckSet(rels) {
		bad = append(bad, ke.Error())
	}
	if len(bad) > 0 {
		sort.Strings(bad)
		return nil, true, &ContractError{Problems: bad}
	}
	return want, true, nil
}

// ContractError is a mount whose keys break the encoding (or whose marker
// names an encoding this build does not know): the CONTENT is wrong, as
// opposed to a mount or target that cannot be read or written.
type ContractError struct{ Problems []string }

func (e *ContractError) Error() string {
	return fmt.Sprintf("%d key(s) break the %s encoding: %s",
		len(e.Problems), MarkerValue, strings.Join(e.Problems, "; "))
}

// Decode reads one generation of the mount src and returns the
// conf.d-relative paths it decodes to (sorted) and whether it carried the
// marker; nothing is written. The same reading and rules as Materialize.
func Decode(src string) ([]string, bool, error) {
	snap, err := readMount(src)
	if err != nil {
		return nil, false, err
	}
	want, encoded, err := decodeSnapshot(snap)
	if err != nil {
		return nil, encoded, err
	}
	rels := make([]string, 0, len(want))
	for rel := range want {
		rels = append(rels, rel)
	}
	sort.Strings(rels)
	return rels, encoded, nil
}

// Materialize brings dst to the content of the ConfigMap mount src: the keys
// decoded into paths when src carries the marker, copied as they are when it
// does not. Nothing is written when the mount cannot be read or a key breaks
// the contract. dst must be a real directory (created when missing) that is
// empty or was made by Materialize (OwnerFile); dst and src must not contain
// one another.
func Materialize(src, dst string) (Result, error) {
	if err := checkPaths(src, dst); err != nil {
		return Result{}, err
	}
	if err := statMountRoot(src); err != nil {
		return Result{}, err
	}
	snap, err := readMount(src)
	if err != nil {
		return Result{}, err
	}
	want, encoded, err := decodeSnapshot(snap)
	if err != nil {
		return Result{Encoded: encoded, Generation: snap.generation}, fmt.Errorf("decode %s: %w", src, err)
	}
	res, err := syncTree(dst, want)
	res.Encoded, res.Generation = encoded, snap.generation
	res.Paths = make([]string, 0, len(want))
	for rel := range want {
		res.Paths = append(res.Paths, rel)
	}
	sort.Strings(res.Paths)
	return res, err
}

func checkPaths(src, dst string) error {
	if src == "" || dst == "" {
		return errors.New("both the mount and the decode directory must be given")
	}
	as, err1 := filepath.Abs(src)
	ad, err2 := filepath.Abs(dst)
	if err1 != nil || err2 != nil {
		return fmt.Errorf("cannot make %q / %q absolute", src, dst)
	}
	as, ad = resolveExisting(as), resolveExisting(ad)
	within := func(a, b string) bool {
		r, err := filepath.Rel(b, a)
		return err == nil && (r == "." || (r != ".." && !strings.HasPrefix(r, ".."+string(filepath.Separator))))
	}
	if within(ad, as) || within(as, ad) {
		return fmt.Errorf("the decode directory %s and the mount %s must not contain one another", dst, src)
	}
	return nil
}

// resolveExisting is the absolute path p with every symlink resolved, also
// when p does not exist yet: its nearest existing ancestor is resolved and
// the missing tail appended. A decode directory still to be created under a
// link into the mount (`/x/link/out`, `link -> mount`) therefore resolves
// INTO the mount, and checkPaths refuses it before MkdirAll would write there.
func resolveExisting(p string) string {
	var tail []string
	cur := p
	for {
		if r, err := filepath.EvalSymlinks(cur); err == nil {
			for i := len(tail) - 1; i >= 0; i-- {
				r = filepath.Join(r, tail[i])
			}
			return r
		}
		parent := filepath.Dir(cur)
		if parent == cur {
			return p
		}
		tail = append(tail, filepath.Base(cur))
		cur = parent
	}
}

// ensureOwned makes dst the decoder's: created when missing, refused when it
// is not a real directory, or holds anything while lacking OwnerFile.
func ensureOwned(dst string) error {
	info, err := os.Lstat(dst)
	switch {
	case errors.Is(err, fs.ErrNotExist):
		if err := os.MkdirAll(dst, 0o755); err != nil { // #nosec G301 -- conf.d is world-readable by convention
			return fmt.Errorf("create %s: %w", dst, err)
		}
	case err != nil:
		return fmt.Errorf("stat %s: %w", dst, err)
	case info.Mode()&fs.ModeSymlink != 0:
		return fmt.Errorf("%s is a symlink: the decode directory must be a real directory, "+
			"so the paths the exporter keys its state on stay the same across reloads", dst)
	case !info.IsDir():
		return fmt.Errorf("%s is not a directory", dst)
	}
	ents, err := os.ReadDir(dst)
	if err != nil {
		return fmt.Errorf("list %s: %w", dst, err)
	}
	owned := false
	for _, e := range ents {
		if e.Name() == OwnerFile {
			owned = true
		}
	}
	if !owned && len(ents) > 0 {
		return fmt.Errorf("%s is not empty and was not made by the decoder (no %s): "+
			"refusing to replace its contents — point the decode directory at an empty one", dst, OwnerFile)
	}
	if !owned {
		note := []byte("Decoded from a path-encoded ConfigMap mount; replaced on every reload. Do not edit.\n")
		if err := os.WriteFile(filepath.Join(dst, OwnerFile), note, 0o644); err != nil { // #nosec G306 -- not a secret
			return fmt.Errorf("mark %s: %w", dst, err)
		}
	}
	return nil
}

// syncTree makes the files under dst exactly want (plus OwnerFile).
func syncTree(dst string, want map[string][]byte) (Result, error) {
	var res Result
	if err := ensureOwned(dst); err != nil {
		return res, err
	}
	neededDirs := map[string]bool{}
	for rel := range want {
		for d := path.Dir(rel); d != "."; d = path.Dir(d) {
			neededDirs[d] = true
		}
	}
	// 1. Remove what the mount no longer has (and anything that is neither a
	// regular file nor a directory) BEFORE writing, so a path that changes
	// between file and directory is free when its write comes.
	type entry struct {
		rel string
		dir bool
	}
	var existing []entry
	err := filepath.WalkDir(dst, func(p string, d fs.DirEntry, err error) error {
		if err != nil {
			return err
		}
		if p == dst {
			return nil
		}
		rel, err := filepath.Rel(dst, p)
		if err != nil {
			return err
		}
		rel = filepath.ToSlash(rel)
		if rel == OwnerFile {
			return nil
		}
		existing = append(existing, entry{rel: rel, dir: d.IsDir()})
		return nil
	})
	if err != nil {
		return res, fmt.Errorf("walk %s: %w", dst, err)
	}
	// Deepest first, so a directory is emptied before it is considered.
	sort.Slice(existing, func(i, j int) bool {
		return strings.Count(existing[i].rel, "/") > strings.Count(existing[j].rel, "/")
	})
	for _, e := range existing {
		p := filepath.Join(dst, filepath.FromSlash(e.rel))
		if e.dir {
			if neededDirs[e.rel] {
				continue
			}
		} else if _, ok := want[e.rel]; ok {
			if info, err := os.Lstat(p); err == nil && info.Mode().IsRegular() {
				continue
			}
		}
		if err := os.RemoveAll(p); err != nil {
			return res, fmt.Errorf("remove %s: %w", p, err)
		}
		res.Removed++
	}
	// 2. Write each file whose bytes differ: a hidden temporary in the same
	// directory, renamed over the old one (one atomic step per file).
	rels := make([]string, 0, len(want))
	for rel := range want {
		rels = append(rels, rel)
	}
	sort.Strings(rels)
	for _, rel := range rels {
		p := filepath.Join(dst, filepath.FromSlash(rel))
		if cur, err := os.ReadFile(p); err == nil && bytes.Equal(cur, want[rel]) { // #nosec G304 -- inside the decode directory
			continue
		}
		if err := writeAtomic(p, want[rel]); err != nil {
			return res, err
		}
		res.Written++
	}
	res.Files = len(want)
	return res, nil
}

func writeAtomic(p string, b []byte) error {
	dir := filepath.Dir(p)
	if err := os.MkdirAll(dir, 0o755); err != nil { // #nosec G301 -- conf.d is world-readable by convention
		return fmt.Errorf("create %s: %w", dir, err)
	}
	tmp, err := os.CreateTemp(dir, tmpPrefix+"*")
	if err != nil {
		return fmt.Errorf("write %s: %w", p, err)
	}
	name := tmp.Name()
	_, werr := tmp.Write(b)
	cerr := tmp.Close()
	if werr == nil {
		werr = cerr
	}
	if werr == nil {
		werr = os.Chmod(name, 0o644) // #nosec G302 -- conf.d is world-readable by convention
	}
	if werr == nil {
		werr = os.Rename(name, p)
	}
	if werr != nil {
		_ = os.Remove(name)
		return fmt.Errorf("write %s: %w", p, werr)
	}
	return nil
}
