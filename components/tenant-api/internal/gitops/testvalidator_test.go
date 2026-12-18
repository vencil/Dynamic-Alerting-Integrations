package gitops

import (
	"context"
	"time"

	cfg "github.com/vencil/threshold-exporter/pkg/config"
)

// permissiveValidator passes every judgement. #1535 made the validator
// required — a Writer without one refuses every write (ErrNoValidator) —
// so a test about something other than the generator's verdict installs
// this one (newTestWriter). Tests about the verdict install their own
// (recordingValidator, …) over it. The cross-package twin is
// gitopstest.Permissive; this package's tests cannot import that one
// (gitopstest imports gitops).
type permissiveValidator struct{}

func (permissiveValidator) ValidateWrites(context.Context, string, []ProposedFile) (*Judgement, error) {
	return nil, nil
}

// newTestWriter is NewWriter with permissiveValidator installed.
func newTestWriter(configDir, gitDir string) *Writer {
	w := NewWriter(configDir, gitDir)
	w.SetValidator(permissiveValidator{})
	return w
}

// newScanWriter is a Writer over configDir whose conf.d walks are bounded
// by treeScanTimeout, for the tests that only walk the tree.
func newScanWriter(configDir string, treeScanTimeout time.Duration) *Writer {
	w := NewWriter(configDir, "")
	w.treeScanTimeout = treeScanTimeout
	return w
}

// testTreeWalk is an unbounded walk of dir, for the tests that judge a body
// without a Writer (validate below). ⛔ Test-only: the write paths pass their
// own bounded walk (validateReplacing).
func testTreeWalk(dir string) func() (*cfg.TreeScan, error) {
	return func() (*cfg.TreeScan, error) { return cfg.ScanDirTree(dir, nil, nil, discardScanLogger) }
}

// validate is validateReplacing with the bit off, naming no other tenant, on
// an unbounded walk of configDir — the shape the validation tests judge.
func validate(configDir, tenantID, tenantFilePath, yamlContent string) (errs, notices []string) {
	var walk func() (*cfg.TreeScan, error)
	if configDir != "" {
		walk = testTreeWalk(configDir)
	}
	return validateReplacing(configDir, tenantID, tenantFilePath, yamlContent, false, nil, fixedLoadAt, walk)
}
