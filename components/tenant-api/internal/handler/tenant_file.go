package handler

import (
	"errors"
	"io/fs"

	"github.com/vencil/tenant-api/internal/confd"
)

// tenantFileState is what reading a tenant's own conf.d file (the root file
// of its name, confd.ResolveTenantFile) came to.
type tenantFileState uint8

const (
	// tenantFileRead: the file was read; data holds its bytes, not judged.
	tenantFileRead tenantFileState = iota
	// tenantFileAbsent: no root file of the tenant's name.
	tenantFileAbsent
	// tenantFileAmbiguous: more than one file claims the name (err).
	tenantFileAmbiguous
	// tenantFileUnresolved: the name was not resolved for any other reason,
	// an unsafe id among them (err).
	tenantFileUnresolved
	// tenantFileGone: resolved, then not there to read — deleted since, or a
	// dangling link (err wraps fs.ErrNotExist).
	tenantFileGone
	// tenantFileNotRegular: not a regular file; refused without reading
	// (err wraps confd.ErrNotRegularFile).
	tenantFileNotRegular
	// tenantFileUnreadable: any other read failure (err).
	tenantFileUnreadable
)

// tenantFile is one read of a tenant's own conf.d file: its state, the
// resolved path (set from tenantFileGone on), the bytes (tenantFileRead
// only) and the error behind any state but tenantFileRead and
// tenantFileAbsent.
type tenantFile struct {
	state tenantFileState
	path  string
	data  []byte
	err   error
}

// readTenantFile resolves the tenant's own file in configDir and reads it
// as confd.ReadRegularFile does: opened without blocking, a special file
// refused on the opened fd.
func readTenantFile(configDir, tenantID string) tenantFile {
	path, err := confd.ResolveTenantFile(configDir, tenantID)
	switch {
	case errors.Is(err, confd.ErrTenantFileNotFound):
		return tenantFile{state: tenantFileAbsent}
	case errors.Is(err, confd.ErrAmbiguousTenantFile):
		return tenantFile{state: tenantFileAmbiguous, err: err}
	case err != nil:
		return tenantFile{state: tenantFileUnresolved, err: err}
	}
	data, err := confd.ReadRegularFile(path)
	switch {
	case err == nil:
		return tenantFile{state: tenantFileRead, path: path, data: data}
	case errors.Is(err, fs.ErrNotExist):
		return tenantFile{state: tenantFileGone, path: path, err: err}
	case errors.Is(err, confd.ErrNotRegularFile):
		return tenantFile{state: tenantFileNotRegular, path: path, err: err}
	default:
		return tenantFile{state: tenantFileUnreadable, path: path, err: err}
	}
}

// problem is confd.ReadTenantFile's verdict on the same file, for a file
// that was resolved (any state from tenantFileGone on, or tenantFileRead):
// ProblemNone only when it was read and its bytes parse as YAML.
func (f tenantFile) problem() confd.FileProblem {
	switch f.state {
	case tenantFileRead:
		return confd.YAMLProblem(f.data)
	case tenantFileNotRegular:
		return confd.ProblemNotRegularFile
	default:
		return confd.ProblemUnreadable
	}
}

// usable is the file's bytes when confd.ReadTenantFile would hand them back
// (problem is ProblemNone).
func (f tenantFile) usable() ([]byte, bool) {
	if f.problem() != confd.ProblemNone {
		return nil, false
	}
	return f.data, true
}
