package gitops

// The generator's split of conf.d, committed with the write (#4570).
//
// A repository laid out for kustomize keeps, beside conf.d, a render config
// (da-render.yaml) and the split da-guard makes of conf.d from it
// (`da-guard confd-split --render-config`, kustomize/base/rendered/). The
// customer's CI splits conf.d again and fails when the committed split
// differs. So every write that commits conf.d changes also commits the split
// of the tree it lands on, IN THE SAME COMMIT, in every mode: the generator
// judges base + write and, on a pass, answers the split of that judged tree
// (Judgement.Rendered); the commit path stages it with stageRendered after
// the tenant paths and before the commit.
//
// ⛔ WHAT IS COMMITTED IS WHAT WAS JUDGED (ADR-036 §4 "驗的和寫的必須是同一份").
// The split's files go into the index byte for byte (hash-object
// --no-filters: no attribute rewrites them), every other entry under its
// out_dir is removed, and stageRendered reads the index back and refuses the
// write when it holds anything else there.
//
// "Nothing to commit" is still decided by the tenant paths alone: when the
// tenant files equal the base, no commit is made, even if the base's own
// split is stale (a split refreshed with no conf.d change is not a tenant
// write's to make).
//
// A nil split (the base commit has no render config, or conf.d is the
// repository's top level) commits exactly as before.

import (
	"bufio"
	"bytes"
	"errors"
	"fmt"
	"io"
	pathpkg "path"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
)

// RenderedFile is one file of a RenderedSplit: Path relative to the
// repository's top level (slash-separated), Content its exact bytes.
type RenderedFile struct {
	Path    string
	Content []byte
}

// RenderedSplit is the generator's split of the judged tree: RenderConfig
// (the render config it was split with) and OutDir relative to the
// repository's top level, Files every file of OutDir, sorted by path.
type RenderedSplit struct {
	RenderConfig string
	OutDir       string
	Files        []RenderedFile
}

// Judgement is a WriteValidator's answer on a write it passes: the key
// verdict (nil: none), and the split of the judged tree to commit with the
// write (nil: none — the write commits its tenant paths alone).
type Judgement struct {
	KeyVerdict *KeyVerdict
	Rendered   *RenderedSplit
}

// ErrRenderedSplitRefused is what a write is refused with (errors.Is) when
// the generator's split cannot be committed as it is: its out_dir is inside
// conf.d or .git, holds conf.d or the render config, its render config is
// not beside conf.d, a file is not below its out_dir, or a file of the
// repository stands where its directory goes. Nothing is committed.
var ErrRenderedSplitRefused = errors.New("gitops: the generator's split of conf.d cannot be committed")

// RenderedSplitRefuser is implemented by a WriteValidator that renders the
// refusal of a split that cannot be committed itself (the generator gate: a
// non-retryable GENERATOR_REJECTED render_config, counted) — what the
// repository's render config or layout makes of a write, not a fault of
// tenant-api. problem is the refusal's text.
type RenderedSplitRefuser interface {
	RefuseRenderedSplit(problem string) error
}

// splitRefusal carries a RenderedSplitRefuser's error through the commit
// path, still ErrRenderedSplitRefused (errors.Is) and the validator's error
// (errors.As).
type splitRefusal struct{ err error }

func (e *splitRefusal) Error() string   { return e.err.Error() }
func (e *splitRefusal) Unwrap() []error { return []error{e.err, ErrRenderedSplitRefused} }

// refuseSplit is err answered in the validator's own terms when it is
// ErrRenderedSplitRefused and the validator is a RenderedSplitRefuser;
// otherwise err itself.
func (w *Writer) refuseSplit(err error) error {
	if err == nil || !errors.Is(err, ErrRenderedSplitRefused) {
		return err
	}
	if r, ok := w.validator.(RenderedSplitRefuser); ok {
		return &splitRefusal{err: r.RefuseRenderedSplit(err.Error())}
	}
	return err
}

// cleanRelPath reports whether p is a clean relative slash-separated path:
// not empty, no leading /, no backslash, no control character (NUL, a line
// break: the publish marker keeps one path per line), no empty, "." or ".."
// segment.
func cleanRelPath(p string) bool {
	if p == "" || strings.HasPrefix(p, "/") || strings.ContainsRune(p, '\\') ||
		strings.IndexFunc(p, func(r rune) bool { return r < 0x20 || r == 0x7f }) >= 0 {
		return false
	}
	for _, seg := range strings.Split(p, "/") {
		if seg == "" || seg == "." || seg == ".." {
			return false
		}
	}
	return true
}

// within reports whether p is dir or below it (clean relative paths).
func within(p, dir string) bool {
	return p == dir || strings.HasPrefix(p, dir+"/")
}

// hasGitSegment reports whether a segment of p is .git (any case).
func hasGitSegment(p string) bool {
	for _, seg := range strings.Split(p, "/") {
		if strings.EqualFold(seg, ".git") {
			return true
		}
	}
	return false
}

// renderedSplitProblem is why split cannot be committed in a repository
// whose conf.d is at confRel (top-level-relative, slash-separated; "." the
// top level), or nil.
func renderedSplitProblem(split *RenderedSplit, confRel string) error {
	bad := func(format string, a ...any) error {
		return fmt.Errorf("%w: "+format, append([]any{ErrRenderedSplitRefused}, a...)...)
	}
	switch {
	case !cleanRelPath(split.OutDir):
		return bad("out_dir %q is not a clean path relative to the repository's top level", split.OutDir)
	case !cleanRelPath(split.RenderConfig):
		return bad("render_config %q is not a clean path relative to the repository's top level", split.RenderConfig)
	case hasGitSegment(split.OutDir):
		return bad("out_dir %q is inside .git", split.OutDir)
	case confRel == "." || confRel == "":
		return bad("conf.d is the repository's top level, so out_dir %q is inside it", split.OutDir)
	case within(split.OutDir, confRel):
		return bad("out_dir %q is inside conf.d (%s)", split.OutDir, confRel)
	case within(confRel, split.OutDir):
		return bad("out_dir %q holds conf.d (%s)", split.OutDir, confRel)
	case within(split.RenderConfig, split.OutDir):
		return bad("out_dir %q holds the render config %q", split.OutDir, split.RenderConfig)
	case pathpkg.Dir(split.RenderConfig) != pathpkg.Dir(confRel):
		return bad("render_config %q is not in conf.d's parent directory (conf.d is %s)", split.RenderConfig, confRel)
	}
	seen := make(map[string]bool, len(split.Files))
	for _, f := range split.Files {
		switch {
		case !cleanRelPath(f.Path) || !strings.HasPrefix(f.Path, split.OutDir+"/"):
			return bad("file %q is not a clean path below out_dir %q", f.Path, split.OutDir)
		case hasGitSegment(f.Path):
			return bad("file %q is inside a .git directory", f.Path)
		case seen[f.Path]:
			return bad("file %q is in the split twice", f.Path)
		}
		seen[f.Path] = true
	}
	return nil
}

// checkRenderedSplit is renderedSplitProblem against this Writer's conf.d;
// nil for a nil split.
func (w *Writer) checkRenderedSplit(split *RenderedSplit) error {
	if split == nil {
		return nil
	}
	_, rel, err := w.confTopRel()
	if err != nil {
		return err
	}
	return w.refuseSplit(renderedSplitProblem(split, filepath.ToSlash(rel)))
}

// renderedEntry is one `ls-files -s` entry.
type renderedEntry struct {
	mode, oid, stage string
}

// stageRendered makes the index of dir (env: a temporary index's
// GIT_INDEX_FILE, or nil for dir's own) hold exactly split under
// split.OutDir: each file's blob written byte for byte (hash-object -w
// --no-filters) with mode 100644, and every other entry under OutDir
// removed, in ONE `update-index --index-info`. It returns the
// top-level-relative paths it changed — added, modified or removed, sorted —
// which the caller records in the publish marker and brings up in the
// serving worktree. A nil split changes nothing.
//
// Nothing is written before the split is checked (checkRenderedSplit, and no
// file of the index where a directory of OutDir goes). After the update, the
// index is read back: every file's blob must be the split's bytes and no
// other entry may be under OutDir, or the write is refused as one whose
// staged bytes are not the judged ones (refuseStaged). The worktree of dir
// is not touched. Caller holds w.mu.
func (w *Writer) stageRendered(dir string, env []string, split *RenderedSplit) ([]string, error) {
	if split == nil {
		return nil, nil
	}
	if err := w.checkRenderedSplit(split); err != nil {
		return nil, err
	}
	out, err := w.gitOutputEnv(dir, env, "rev-parse", "--show-toplevel")
	if err != nil {
		return nil, fmt.Errorf("locate the repository top level: %w", err)
	}
	top := strings.TrimSpace(string(out))
	if err := w.refuseFileAboveOutDir(top, env, split.OutDir); err != nil {
		return nil, w.refuseSplit(err)
	}
	format, err := w.gitOutputEnv(top, env, "rev-parse", "--show-object-format")
	if err != nil {
		return nil, fmt.Errorf("read the repository's object format: %w", err)
	}
	zeroOID := strings.Repeat("0", 40)
	if strings.TrimSpace(string(format)) == "sha256" {
		zeroOID = strings.Repeat("0", 64)
	}

	oids := make(map[string]string, len(split.Files))
	for _, f := range split.Files {
		oid, err := w.hashBlob(top, env, f.Content)
		if err != nil {
			return nil, err
		}
		oids[f.Path] = oid
	}
	current, err := w.renderedEntries(top, env, split.OutDir)
	if err != nil {
		return nil, err
	}

	var in bytes.Buffer
	var rels []string
	for p := range current {
		if _, kept := oids[p]; !kept {
			// Stale: a mode-0 line removes the path, whatever stages it has.
			in.WriteString("0 " + zeroOID + "\t" + p + "\x00")
			rels = append(rels, p)
		}
	}
	for _, f := range split.Files {
		oid := oids[f.Path]
		entries := current[f.Path]
		if len(entries) == 1 && entries[0] == (renderedEntry{mode: "100644", oid: oid, stage: "0"}) {
			continue // unchanged
		}
		if len(entries) > 0 {
			in.WriteString("0 " + zeroOID + "\t" + f.Path + "\x00")
		}
		in.WriteString("100644 " + oid + "\t" + f.Path + "\x00")
		rels = append(rels, f.Path)
	}
	if len(rels) > 0 {
		cmd, ctx, cancel := w.gitIndexCmd(env, "-C", top, "update-index", "-z", "--index-info")
		defer cancel()
		cmd.Stdin = &in
		if out, err := cmd.CombinedOutput(); err != nil {
			return nil, w.gitErr(ctx, "update-index", err, out)
		}
	}
	if err := w.checkRenderedStaged(top, env, split, oids); err != nil {
		return nil, err
	}
	sort.Strings(rels)
	return rels, nil
}

// refuseFileAboveOutDir refuses a split whose out_dir is, or would go below,
// an entry of the index that is no directory — a file (`kustomize/base` a
// file, the split in `kustomize/base/rendered`) or a submodule's gitlink:
// `update-index --index-info` would take both and leave an index no tree
// can be written from. The entries are read with ls-files (literal
// pathspecs), never as `:<path>` revisions, whose syntax a path can bend
// (`0:x` is a stage) and whose answer for a gitlink is `missing`.
func (w *Writer) refuseFileAboveOutDir(top string, env []string, outDir string) error {
	ancestors := map[string]bool{}
	args := []string{"ls-files", "-s", "-z", "--full-name", "--"}
	// out_dir itself too: a file or a gitlink there would otherwise be
	// taken for a stale entry of the split and removed.
	for d := outDir; d != "." && d != "/"; d = pathpkg.Dir(d) {
		ancestors[d] = true
		args = append(args, d)
	}
	if len(ancestors) == 0 {
		return nil
	}
	out, err := w.gitOutputEnv(top, env, args...)
	if err != nil {
		return fmt.Errorf("list out_dir's parent directories in the index: %w", err)
	}
	for _, rec := range strings.Split(string(out), "\x00") {
		_, path, ok := strings.Cut(rec, "\t")
		if ok && ancestors[path] {
			return fmt.Errorf("%w: %s is a file of the repository (or a submodule), and out_dir %q is it or below it",
				ErrRenderedSplitRefused, path, outDir)
		}
	}
	return nil
}

// hashBlob writes content as a blob, byte for byte (no attribute, filter or
// eol conversion applies), and returns its object id.
func (w *Writer) hashBlob(top string, env []string, content []byte) (string, error) {
	cmd, ctx, cancel := w.gitIndexCmd(env, "-C", top, "hash-object", "-w", "--no-filters", "--stdin")
	defer cancel()
	cmd.Stdin = bytes.NewReader(content)
	var stderr bytes.Buffer
	cmd.Stderr = &stderr
	out, err := cmd.Output()
	if err != nil {
		return "", w.gitErr(ctx, "hash-object", err, append(out, stderr.Bytes()...))
	}
	return strings.TrimSpace(string(out)), nil
}

// renderedEntries is every entry the index holds under outDir, by
// top-level-relative path (all stages).
func (w *Writer) renderedEntries(top string, env []string, outDir string) (map[string][]renderedEntry, error) {
	out, err := w.gitOutputEnv(top, env, "ls-files", "-s", "-z", "--full-name", "--", outDir)
	if err != nil {
		return nil, fmt.Errorf("list the split's directory in the index: %w", err)
	}
	entries := map[string][]renderedEntry{}
	for _, rec := range bytes.Split(bytes.TrimSuffix(out, []byte{0}), []byte{0}) {
		if len(rec) == 0 {
			continue
		}
		meta, p, ok := bytes.Cut(rec, []byte("\t"))
		f := strings.Fields(string(meta))
		if !ok || len(f) != 3 {
			return nil, fmt.Errorf("unreadable ls-files entry %q", rec)
		}
		entries[string(p)] = append(entries[string(p)], renderedEntry{mode: f[0], oid: f[1], stage: f[2]})
	}
	return entries, nil
}

// checkRenderedStaged is the judged = written check of the split (ADR-036
// §4): the index holds under split.OutDir exactly the split's paths, each
// one stage-0 regular-file entry whose blob is the split's bytes. Anything
// else refuses the write (refuseStaged), naming the paths that differ.
func (w *Writer) checkRenderedStaged(top string, env []string, split *RenderedSplit, oids map[string]string) error {
	staged, err := w.renderedEntries(top, env, split.OutDir)
	if err != nil {
		return err
	}
	var differ []string
	want := make(map[string][]byte, len(split.Files))
	for _, f := range split.Files {
		want[f.Path] = f.Content
	}
	for p := range staged {
		if _, ok := want[p]; !ok {
			differ = append(differ, p)
		}
	}
	var in bytes.Buffer
	var asked []RenderedFile
	for _, f := range split.Files {
		e := staged[f.Path]
		if len(e) != 1 || e[0].stage != "0" || e[0].mode != "100644" || e[0].oid != oids[f.Path] {
			differ = append(differ, f.Path)
			continue
		}
		in.WriteString(e[0].oid + "\n")
		asked = append(asked, f)
	}
	if len(asked) > 0 {
		out, err := w.gitBatch(top, env, "--batch", &in)
		if err != nil {
			return err
		}
		rd := bufio.NewReader(bytes.NewReader(out))
		for _, f := range asked {
			got, err := readBatchBlob(rd)
			if err != nil {
				return fmt.Errorf("read the staged split back: %w", err)
			}
			if !bytes.Equal(got, f.Content) {
				differ = append(differ, f.Path)
			}
		}
	}
	if len(differ) == 0 {
		return nil
	}
	sort.Strings(differ)
	return w.refuseStaged(differ)
}

// gitBatch runs the read-only `cat-file <mode>` in top with in as its
// requests and returns its answers; a failure carries git's stderr.
func (w *Writer) gitBatch(top string, env []string, mode string, in *bytes.Buffer) ([]byte, error) {
	cmd, ctx, cancel := w.gitIndexCmd(env, "--no-optional-locks", "-C", top, "cat-file", mode)
	defer cancel()
	cmd.Stdin = in
	var stderr bytes.Buffer
	cmd.Stderr = &stderr
	out, err := cmd.Output()
	if err != nil {
		return nil, w.gitReadErr(ctx, "cat-file", err, stderr.Bytes())
	}
	return out, nil
}

// readBatchBlob reads one `cat-file --batch` answer ("<oid> <type>
// <size>\n<content>\n") and returns its content.
func readBatchBlob(rd *bufio.Reader) ([]byte, error) {
	header, err := rd.ReadString('\n')
	if err != nil {
		return nil, err
	}
	f := strings.Fields(header)
	if len(f) != 3 || f[1] != "blob" {
		return nil, fmt.Errorf("unexpected cat-file answer %q", strings.TrimSpace(header))
	}
	size, err := strconv.Atoi(f[2])
	if err != nil {
		return nil, err
	}
	content := make([]byte, size+1)
	if _, err := io.ReadFull(rd, content); err != nil {
		return nil, err
	}
	return content[:size], nil
}
