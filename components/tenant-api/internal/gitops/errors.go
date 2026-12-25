package gitops

import (
	"errors"
	"fmt"
)

// ErrConflict is returned when the git HEAD moved during a write operation.
var ErrConflict = errors.New("conflict: repository was updated concurrently, please refresh and retry")

// ErrPrecondition reports that a caller-supplied base hash no longer describes
// the tenant file on disk: someone else wrote it between the caller's read and
// this write, so overwriting would silently drop their change. Callers match it
// with errors.Is; errors.As on *PreconditionError also yields the hash the file
// actually has, so a client can refresh against the right base.
var ErrPrecondition = errors.New("precondition failed: the tenant configuration changed since it was read")

// PreconditionError carries both sides of a failed base-hash check.
//
// Current is the hash the file has NOW; it is empty when the tenant file does
// not exist at all (deleted, or never created), which is reported the same way
// — a caller holding a base hash for a file that is gone is just as stale as
// one holding an outdated hash, and both need a fresh read before retrying.
type PreconditionError struct {
	TenantID string
	Expected string
	Current  string
}

func (e *PreconditionError) Error() string {
	current := e.Current
	if current == "" {
		current = "<no such tenant file>"
	}
	return fmt.Sprintf("%s (tenant %s: expected base %s, on disk %s)",
		ErrPrecondition.Error(), e.TenantID, e.Expected, current)
}

// NoHashSent reports that the write named no base for a file that exists.
func (e *PreconditionError) NoHashSent() bool { return e.Expected == "" }

// Unwrap makes errors.Is(err, ErrPrecondition) hold for the typed error.
func (e *PreconditionError) Unwrap() error { return ErrPrecondition }

// ErrForgeDegraded is returned when the in-lock base fetch exceeds
// TA_GIT_FETCH_TIMEOUT — the forge is unreachable or too slow to refresh the
// local base. The writer mutex is released as the caller returns and the
// handler maps this to a 503 so the client retries, rather than the write
// silently proceeding from a STALE base (which would risk rolling back a shared
// file another tenant already merged remotely).
var ErrForgeDegraded = errors.New("forge degradation: base fetch timed out — write lock released")

// ErrValidation wraps a schema/structural validation failure of the incoming
// YAML. It lets handlers distinguish a CLIENT error (malformed body → HTTP 400)
// from a server-side write failure (500), in direct and PR mode alike.
// Returned by Put / PutPR / WritePRBatch via
// fmt.Errorf("%w: …", ErrValidation, …), so errors.Is(err, ErrValidation) holds.
var ErrValidation = errors.New("validation failed")

// ErrNoChanges is returned by PutPR when the single body is a byte-identical
// no-op, and by WritePRBatch when EVERY op is one (an idempotent batch / a
// client retry): the feature branch would carry no commits beyond base, so
// pushing it and opening a PR/MR would yield a change-free PR (or a forge
// 422). The handler maps this to a clean "no changes" success — the PR-mode
// analogue of the direct writes' no-op short-circuit. Unusually for a Go error
// return, the accompanying *PRWriteResult is NON-nil in this case: it carries
// the per-op deprecation notices so the no-changes 200 keeps the migration signal, matching
// the direct writes' "no-op still returns notices" invariant.
var ErrNoChanges = errors.New("no changes: batch produced no commits")

// ErrReservedTenantID is a defense-in-depth backstop for the tenant write
// methods: it fires when an id's {id}.yaml is a reserved conf.d control file
// (_*, .*) — i.e. an id that confd.ValidateTenantID rejects at the handler. Every
// current write path validates the id first, so reaching this means a caller
// bypassed that gate (a programming error): the writer refuses rather than let
// a tenant write clobber platform config. See internal/confd for
// the single "what counts as a tenant file" predicate shared with the scanners.
var ErrReservedTenantID = errors.New("reserved tenant id: names a conf.d control file")

// ErrInvalidTenantID refuses a tenant write to an id the tenant-id rule
// refuses (ADR-202: pkg/tenantid, a DNS-1123 label) — the route generator
// refuses a conf.d tree that declares such an id, in every mode. Raised by
// guardTenantID, so it covers every tenant write method and the dry-runs;
// the handlers' confd.ValidateWritableTenantID refuses the same ids first with an
// early 400, and the handlers map this one to 400 too. Reads never call
// guardTenantID's rule (confd.IsAddressableTenantID stays as it is), so an
// existing tenant with such an id can still be read.
var ErrInvalidTenantID = errors.New("invalid tenant id")

// ErrTenantDeclaredElsewhere refuses a tenant write to `<configDir>/<id>.yaml`
// (or its `.yml` spelling) when some OTHER conf.d file declares the id — a
// subdirectory file (`team/x.yaml`) or a shared top-level file whose
// `tenants:` map carries it. confd.TenantFilePathForWrite only looks
// for `<id>.yaml|.yml` at the top level, so without this guard the write
// "succeeds" and leaves one id in two files: the running exporter keeps the
// old config (the new value never takes effect) and the next restart exits
// with `config rejected (mixed-mode duplicate tenant)`. It applies whether or
// not `<id>.yaml` already exists: an existing file need not declare the id.
//
// Also returned (wrapping the *cfg.DuplicateTenantError) when the id is
// ALREADY declared by two or more files — including `<id>.yaml` itself plus
// another: the exporter rejects that tree already, so even an update of
// `<id>.yaml` is refused until the other declaration is removed.
//
// `_`-prefixed platform files are not declarations (the walker never parses
// them for tenants), so a `tenants:` block in `_extra.yaml` does NOT trip this.
//
// ⛔ The wrapped message names the other file(s) and is for the server log
// only; handlers render a fixed message (a caller restricted by RBAC must not
// learn other files' names). Handlers map it to 409.
var ErrTenantDeclaredElsewhere = errors.New("tenant is already declared by another conf.d file")

// ErrTenantTreeScan reports that the conf.d walk the ErrTenantDeclaredElsewhere
// guard depends on could not run or did not finish in time (see scanTree). The
// guard fails CLOSED: when it cannot tell whether the write would duplicate a
// declaration, nothing is written. It is a server-side condition (configDir
// unreadable, or a file whose read never returns), so handlers map it to 500
// with a fixed message.
var ErrTenantTreeScan = errors.New("cannot scan conf.d to check where the tenant is declared")

// ErrTreeNotOnBase reports that the git worktree is not on a clean base
// branch — a PR branch checked out in it, or a change the loader would read
// uncommitted. Readers must not treat such a tree as the configuration, and
// until the tree is settled (at startup, or by the first check that
// succeeds) a direct write that finds it on a PR branch refuses itself
// (leavePRBranch).
var ErrTreeNotOnBase = errors.New("config worktree is not on the base branch")

// ErrMergeNoOp is what a MergeFunc returns (errors.Is) when the edit it was
// given changes nothing in the file — e.g. a batch op that only removes keys
// from a tenant that does not exist, or that does not carry them.
// It is NOT a failure: WriteBatch and WritePRBatch skip the op like a
// byte-identical merge (WriteBatch reports it NoOp; an all-no-op PR batch
// is ErrNoChanges). Needed because the existing
// byte-compare cannot express "nothing to write" for a file that does not
// exist: any content written there creates the tenant. The existing file is
// still validated for its notices, as a byte-identical merge is.
var ErrMergeNoOp = errors.New("merge changes nothing")

// ErrMergeBaseNotLoadable is what a MergeFunc's error wraps (errors.Is) when it
// refuses the EXISTING file as its base because the file cannot be loaded as
// a tenant config. It is a verdict on the file's content, taken on
// the tree the write lands on.
var ErrMergeBaseNotLoadable = errors.New("merge base cannot be loaded as a tenant config")

// errReadTenantFile wraps (errors.Is) readMerge's and resolvePut's failure
// to read the tenant file (on the tree the write lands on, judgeTree refuses
// an unreadable tenant file with TargetUnreadableError instead). Its text is
// the prefix of every such message.
var errReadTenantFile = errors.New("read current tenant file")

// ErrMergeFailed wraps (errors.Is) every error a caller's MergeFunc returned,
// as readMerge reports it. A merge error describes the patch against the
// file's content, which the caller is meant to read; the other errors out of
// a write (reading the file, the temp file, git) describe the server and
// carry its paths. The batch handler tells the two apart with this. Its text
// is the prefix of every such message.
var ErrMergeFailed = errors.New("merge tenant config")
