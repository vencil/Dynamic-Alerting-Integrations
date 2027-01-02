package gitops

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"os"
	"time"

	cfg "github.com/vencil/threshold-exporter/pkg/config"

	"github.com/vencil/tenant-api/internal/confd"
)

// PutResolution is what the tree-reading half of a tenant write decided
// (resolvePut): the file the write replaces and what it would commit there.
type PutResolution struct {
	// FilePath is the tenant's file in the tree judged.
	FilePath string
	// Existing is that file's current content; Exists is false when it does
	// not exist (Existing nil).
	Existing []byte
	Exists   bool
	// Content is what the write commits: the body, as sent (#3064: the
	// file is the tenant's alone, so the body replaces it whole).
	Content string
	// Notices is validation's advisory set.
	Notices []string
}

// ErrTenantGitManaged marks (errors.Is) a write refused because the tenant
// is git-managed (#3064): its file is not API-shaped
// (confd.TenantFileManagement) — it is shared with other tenants, declares a
// tenant other than its name, or declares tenants through YAML indirection —
// so tenant-api neither shows it nor writes it.
var ErrTenantGitManaged = errors.New("the tenant is git-managed")

// GitManagedError is a write refused for a git-managed tenant (#3064).
// Reason is confd's fixed reason code; the text names the tenant the write is
// for and nothing else of the file.
type GitManagedError struct {
	TenantID string
	Reason   string
}

func (e *GitManagedError) Error() string {
	return fmt.Sprintf("tenant %s is git-managed (%s): its config file is not one tenant-api writes "+
		"(one YAML document declaring only this tenant, under the file's own name, without anchors, aliases, "+
		"merge keys or tagged keys at the top level or directly under tenants:, nor, for its routing, inside that), so it is changed "+
		"only through git; nothing was written", e.TenantID, e.Reason)
}

// Is makes a GitManagedError ErrTenantGitManaged.
func (e *GitManagedError) Is(target error) bool { return target == ErrTenantGitManaged }

// CheckAPIManaged is the #3064 refusal for a tenant file whose current
// content is existing (nil or blank: no file yet, nothing to refuse).
func CheckAPIManaged(tenantID string, existing []byte) error {
	if reason := confd.TenantFileManagement(existing, tenantID); reason != "" {
		return &GitManagedError{TenantID: tenantID, Reason: reason}
	}
	return nil
}

// resolvePut is the part of a tenant write's refusal sequence that reads the
// tree, written ONCE (#3062): PUT's direct write runs it under the writer
// lock on the serving tree (write), its PR-mode write on the fresh base
// (prResolveOnBase), and the preview — POST /diff and POST /validate — on
// the serving tree without a lock (PreviewPut). Only the tree and its walk
// differ; the steps and their order do not:
//
//  1. resolve the tenant's file (#1673 ambiguity, #2078 placement, #2939
//     unreadable tree) on configDir with walk; then beforeRead on that file
//     before anything reads it (the direct write's check that the file is
//     what HEAD holds, #1535 item 6 — the preview asks it too, without the
//     lock); nil for PR mode, whose fresh base is a clean checkout;
//  2. read it and refuse a git-managed tenant (#3064, CheckAPIManaged) —
//     before step 3, so the X-DA-Base-Hash precondition never answers about
//     a file tenant-api does not show (CONFLICT versus TENANT_GIT_MANAGED
//     would confirm a guessed hash of a shared file);
//  3. afterResolve, the caller's own step on that file: the TreeCheck, then the
//     X-DA-Base-Hash precondition (afterResolveStep), for a write of either
//     mode and its preview alike; nil for a masked preview;
//  4. validate the body against the tree (validateReplacingOver, with req.Carried): errs is its
//     blocking set, returned unwrapped so the dry-run can list it.
//
// err is a refusal from steps 1–3, typed as the write returns it.
func (w *Writer) resolvePut(ctx context.Context, configDir string, req PutRequest,
	walk func() (*cfg.TreeScan, error), beforeRead func(filePath string) error,
	afterResolve func(existing []byte, exists bool) error,
) (res PutResolution, errs []string, err error) {
	tenantID, yamlContent := req.TenantID, req.Body
	at := time.Now() // the PUT's one instant (#4458): the validation's merge decides `expires:` at it
	filePath, err := w.resolveTenantFilePath(configDir, tenantID, walk)
	if err != nil {
		return res, nil, err
	}
	if beforeRead != nil {
		if err := beforeRead(filePath); err != nil {
			return res, nil, err
		}
	}
	// A read error leaves existing nil: never a no-op for the writer.
	existing, rerr := readTenantFile(filePath)
	if rerr != nil && !os.IsNotExist(rerr) {
		return res, nil, fmt.Errorf("%w for %s: %w", errReadTenantFile, tenantID, rerr)
	}
	if err := CheckAPIManaged(tenantID, existing); err != nil {
		return res, nil, err
	}
	if afterResolve != nil {
		if err := afterResolve(existing, rerr == nil); err != nil {
			return res, nil, err
		}
	}
	res.FilePath = filePath
	res.Existing, res.Exists = existing, rerr == nil
	res.Content = yamlContent
	errs, res.Notices = validateReplacingOver(configDir, tenantID, filePath, yamlContent, replaceUnparseableAllowed(ctx), TenantNamesOf(ctx), carriedFile{text: req.Carried}, at, walk)
	return res, errs, nil
}

// PreviewPut answers, without writing, what a direct-mode Write of
// yamlContent would do: the same refusal sequence — guardTenantID, the
// body-only pre-flight, then resolvePut — on the serving tree without the
// writer lock, the walk shared with concurrent previews (scanTreeForRead,
// through previewTenantFilePath's resolver). errs is the blocking validation
// set the write would wrap in ErrValidation (the pre-flight's, or else
// validateReplacing's); err a refusal before validation, typed as the write returns
// it. With neither, res is what the write would commit.
//
// ctx carries what the write's would: the #2405 bit and the caller's
// TenantNames; req is the write's (Author aside). masked is for a caller who
// may not write the tenant and is only shown the change: neither BaseHash nor
// Check is judged. The write is judged again, under the lock, on the tree it
// lands on.
func (w *Writer) PreviewPut(ctx context.Context, req PutRequest, masked bool) (res PutResolution, errs []string, err error) {
	tenantID, yamlContent := req.TenantID, req.Body
	if err := guardTenantID(tenantID); err != nil {
		return res, nil, err
	}
	if errs := validateBodyOnly(tenantID, yamlContent, req.Carried); len(errs) > 0 {
		return res, errs, nil
	}
	// #3175: the check below runs `git status`, which runs a clean filter
	// the git config names — here for a caller with read permission only.
	// A driver found refuses the preview as it refuses the write, before
	// git touches a file. A config git cannot read at all
	// (ErrGitConfigUnreadable) is, for the preview, one more way git
	// fails: the HEAD check is skipped (git status would fail on the same
	// config, running nothing) and the write refuses it under the lock.
	gateErr := w.CheckGitDrivers()
	var driverErr *GitDriverError
	if errors.As(gateErr, &driverErr) {
		return res, nil, gateErr
	}
	// #1535 item 6: the write's TENANT_FILE_DIRTY verdict, when git gives
	// one. Anything else that keeps the check from deciding (no repository,
	// git failing) does not stop the preview: it answers the rest, and the
	// write itself fails on it (its HEAD sample, or the check, under the
	// lock). Logged, since the preview then says less than the write will.
	dirty := func(filePath string) error {
		if gateErr != nil {
			slog.Warn("tenant preview: could not check the git config; previewing without the HEAD check",
				"tenant", tenantID, "error", gateErr)
			return nil
		}
		err := w.checkTenantFileClean(filePath)
		if errors.Is(err, ErrTenantFileDirty) {
			return err
		}
		if err != nil {
			slog.Warn("tenant preview: could not check the tenant file and the root platform files against HEAD; previewing without it",
				"tenant", tenantID, "error", err)
		}
		return nil
	}
	// The write's step 3 (afterResolveStep): check, then the
	// base-hash precondition, on the serving tree (no lock: a preview, so the verdict a
	// write would get now).
	var afterResolve func([]byte, bool) error
	if !masked {
		afterResolve = afterResolveStep(w.configDir, tenantID, req.BaseHash, req.Check)
	}
	return w.resolvePut(ctx, w.configDir, req, w.scanTreeForRead, dirty, afterResolve)
}
