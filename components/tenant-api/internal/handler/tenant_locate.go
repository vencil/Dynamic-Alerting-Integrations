package handler

import (
	"errors"
	"log/slog"
	"net/http"

	cfg "github.com/vencil/threshold-exporter/pkg/config"
)

// Tenants is conf.d's tenant set as the exporter judges it (#4609): the
// Writer's shared read walk, as LocateTenant uses for one tenant.
func Tenants(d *Deps) (cfg.TenantSet, error) {
	return d.Writer.Tenants()
}

// LocateTenant reports whether tenantID is declared in conf.d, judged by the
// exporter's own walker (#4601): the Writer's read-path walk, the one GET
// /tenants/{id}/effective resolves on. A nil error means exactly one file declares
// it, and the path (absolute) is that file — what GET /tenants/{id} reads
// for a tenant with no root file of its own name (#4623);
// a duplicate of some other tenant does not count against it, although the
// exporter refuses a tree that holds any duplicate.
// RequireDeclaredTenant answers a non-nil error.
func LocateTenant(d *Deps, tenantID string) (string, error) {
	return d.Writer.LocateTenant(tenantID)
}

// RequireDeclaredTenant reports whether LocateTenant finds tenantID; when it
// does not, it has answered w (writeWalkError).
func RequireDeclaredTenant(w http.ResponseWriter, r *http.Request, d *Deps, tenantID string) bool {
	if _, err := LocateTenant(d, tenantID); err != nil {
		writeWalkError(w, r, d, tenantID, err, "cannot locate tenant in conf.d")
		return false
	}
	return true
}

// writeWalkError answers an error of the exporter's walker about one tenant
// (LocateTenant, Writer.ResolveEffective): 404 for a tenant no file
// declares, the /effective 409 for one declared twice, and a fixed-text 500
// (the walk error carries server paths; it goes to the log, under logMsg)
// otherwise. The duplicate's typed error carries both files' absolute paths:
// they go to the log only (#2511: they used to reach the body as a 500).
func writeWalkError(w http.ResponseWriter, r *http.Request, d *Deps, tenantID string, err error, logMsg string) {
	var dup *cfg.DuplicateTenantError
	switch {
	case errors.Is(err, cfg.ErrTenantNotFound):
		WriteJSONError(w, r, http.StatusNotFound, "tenant not found: "+tenantID)
	case errors.As(err, &dup):
		slog.Warn("tenant declared by more than one conf.d file", "tenant", tenantID, "error", err)
		k, msg := effectiveDuplicate(d.ConfigDir, tenantID, dup)
		WriteKind(w, r, k, msg)
	default:
		slog.Error(logMsg, "tenant", tenantID, "error", err)
		WriteJSONError(w, r, http.StatusInternalServerError, msgEffectiveUnresolved)
	}
}
