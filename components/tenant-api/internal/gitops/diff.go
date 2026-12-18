package gitops

import (
	"fmt"
	"os"
	"path/filepath"
	"strings"
)

// PreviewCurrent returns the tenant's current file content for a preview, and
// whether the file exists. It resolves the file through
// previewTenantFilePath: no lock, the #2078 walk shared with concurrent
// previews (see scanTreeForRead).
func (w *Writer) PreviewCurrent(tenantID string) ([]byte, bool, error) {
	filePath, err := w.previewTenantFilePath(tenantID)
	if err != nil {
		return nil, false, err
	}
	existing, err := readTenantFile(filePath) // never blocks on a FIFO (#2939)
	if os.IsNotExist(err) {
		return nil, false, nil
	}
	if err != nil {
		return nil, false, fmt.Errorf("read existing: %w", err)
	}
	return existing, true, nil
}

// DiffTexts is the unified diff from current to proposed, for two texts the
// caller prepared itself (PreviewCurrent's bytes, or the masked preview,
// #1560). exists=false renders proposed as a new file. Equal texts
// give "".
//
// The header names current/<id>.yaml and proposed/<id>.yaml: no conf.d or
// temp-dir path reaches the caller. The tenant id never reaches git or the
// filesystem, though (#3062; CodeQL go/command-injection, go/path-injection):
// the diff runs, from inside a private directory, on two temporary files with
// the fixed names diffCurrentFile / diffProposedFile, and relabelDiffHeader
// then puts the id into the header lines as plain text.
func (w *Writer) DiffTexts(tenantID, current string, exists bool, proposed string) (string, error) {
	if !exists {
		// New file — show the entire proposed content as an addition
		var lines []string
		for _, line := range strings.Split(proposed, "\n") {
			lines = append(lines, "+"+line)
		}
		return strings.Join(lines, "\n"), nil
	}
	if current == proposed {
		return "", nil
	}

	dir, err := os.MkdirTemp("", "tenant-api-diff-*")
	if err != nil {
		return "", fmt.Errorf("create temp dir: %w", err)
	}
	defer func() { _ = os.RemoveAll(dir) }()
	for _, f := range []struct{ sub, text string }{
		{"current", current},
		{"proposed", proposed},
	} {
		if err := os.Mkdir(filepath.Join(dir, f.sub), 0o700); err != nil {
			return "", fmt.Errorf("create temp dir: %w", err)
		}
		if err := os.WriteFile(filepath.Join(dir, f.sub, diffFileName), []byte(f.text), 0o600); err != nil {
			return "", fmt.Errorf("write temp file: %w", err)
		}
	}

	// #3175: --no-ext-diff keeps diff.external / GIT_EXTERNAL_DIFF (a
	// program named only by config or the environment, which the driver
	// check does not cover) from running for a preview; --no-textconv is a
	// second layer behind that check's refusal of diff.*.textconv.
	// git diff exits 1 when there are differences — that's expected, so the error
	// is intentionally discarded. A deadline-killed diff likewise returns empty
	// output here (this is a read-only advisory diff, not a write path: a
	// read, its failure clears no lock).
	out, _ := w.git(gitOpts{cwd: dir, readOnly: true, out: outStdoutQuiet},
		"diff", "--no-index", "--no-ext-diff", "--no-textconv", "--", diffCurrentFile, diffProposedFile)
	return relabelDiffHeader(string(out), tenantID+".yaml"), nil
}

// The fixed temporary file names DiffTexts hands git, relative to its private
// directory. Fixed so that nothing a request carries is a git argument or a
// path component (#3062).
const (
	diffFileName     = "tenant.yaml"
	diffCurrentFile  = "current/" + diffFileName
	diffProposedFile = "proposed/" + diffFileName
)

// relabelDiffHeader renames the fixed file names in a `git diff --no-index`
// output's header (diff --git, ---, +++, a "Binary files" line) to
// current/<shown> and proposed/<shown>. Only the text before the first hunk
// is touched, so a content line that happens to spell a fixed name is kept
// as written.
func relabelDiffHeader(out, shown string) string {
	header, body := out, ""
	if i := strings.Index(out, "\n@@"); i >= 0 {
		header, body = out[:i], out[i:]
	}
	header = strings.NewReplacer(
		diffCurrentFile, "current/"+shown,
		diffProposedFile, "proposed/"+shown,
	).Replace(header)
	return header + body
}
