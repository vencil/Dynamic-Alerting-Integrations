package handler

import (
	"errors"
	"io"
	"log"
	"log/slog"
	"net/http"

	"github.com/vencil/tenant-api/internal/confd"
	cfg "github.com/vencil/threshold-exporter/pkg/config"
)

// Tenants is conf.d's tenant set as the exporter judges it (#4609): the
// Writer's walk when there is a Writer, else one cold walk of d.ConfigDir —
// LocateTenant's split, for the whole set instead of one tenant.
func Tenants(d *Deps) (cfg.TenantSet, error) {
	if d.Writer != nil {
		return d.Writer.Tenants()
	}
	return confd.ScanTenants(d.ConfigDir)
}

// LocateTenant reports whether tenantID is declared in conf.d, judged by the
// exporter's own walker (#4601): the Writer's read-path walk when there is a
// Writer, else one cold walk of d.ConfigDir — the same split GET
// /tenants/{id}/effective makes. A nil error means exactly one file declares
// it, and the path (absolute) is that file — what GET /tenants/{id} reads
// for a tenant with no root file of its own name (#4623);
// a duplicate of some other tenant does not count against it, although the
// exporter refuses a tree that holds any duplicate.
// Answer a non-nil error with WriteLocateTenantError.
func LocateTenant(d *Deps, tenantID string) (string, error) {
	if d.Writer != nil {
		return d.Writer.LocateTenant(tenantID)
	}
	scan, err := cfg.ScanDirTree(d.ConfigDir, nil, nil, log.New(io.Discard, "", 0))
	if err != nil {
		return "", err
	}
	return scan.Locate(tenantID)
}

// WriteLocateTenantError answers a LocateTenant error: 404 for a tenant no
// file declares, the /effective 409 for one declared twice, and a fixed-text
// 500 (the walk error carries server paths; it goes to the log) otherwise.
func WriteLocateTenantError(w http.ResponseWriter, r *http.Request, d *Deps, tenantID string, err error) {
	var dup *cfg.DuplicateTenantError
	switch {
	case errors.Is(err, cfg.ErrTenantNotFound):
		WriteJSONError(w, r, http.StatusNotFound, "tenant not found: "+tenantID)
	case errors.As(err, &dup):
		k, msg := effectiveDuplicate(d.ConfigDir, tenantID, dup)
		WriteKind(w, r, k, msg)
	default:
		slog.Error("cannot locate tenant in conf.d", "tenant", tenantID, "error", err)
		WriteJSONError(w, r, http.StatusInternalServerError, msgEffectiveUnresolved)
	}
}
