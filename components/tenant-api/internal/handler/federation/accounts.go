package federation

// AccountID backfill endpoint (ADR-021 / #609).
//
// Lazy allocation (CreateFederationToken with capability=logs) assigns an
// account_id the first time a tenant mints a logs token. Backfill is the
// one-shot companion: a platform admin POSTs once to assign ids to the
// WHOLE existing fleet up front, so log partitioning is in place before any
// tenant's first logs token rather than trickling in.
//
// It is an admin-only HTTP endpoint (not a separate cmd / startup
// reconcile) for three reasons: it reuses the live RBAC manager and the
// same commit-on-write GitOps audit trail as every other write; it runs
// against the running service with no pod restart; and a startup reconcile
// would commit on every replica boot and race sibling replicas. The single
// committed registry write is serialised by the gitops writer mutex, so
// concurrent backfill + lazy allocation cannot collide.

import (
	"context"
	"encoding/json"
	"net/http"

	"github.com/vencil/tenant-api/internal/errcode"
	"github.com/vencil/tenant-api/internal/errkind"
	"github.com/vencil/tenant-api/internal/handler"
	"github.com/vencil/tenant-api/internal/rbac"
)

// BackfillAccountsResponse reports what a backfill pass did.
type BackfillAccountsResponse struct {
	Status string `json:"status"`
	// Allocated lists the tenants that received a NEW account_id, in
	// allocation (id-ascending) order.
	Allocated []string `json:"allocated"`
	// AllocatedCount is len(Allocated) — convenient for the operator.
	AllocatedCount int `json:"allocated_count"`
	// AlreadyPresent is how many scanned tenants already held an id (so a
	// re-run shows 0 newly allocated and every tenant already present).
	AlreadyPresent int `json:"already_present"`
	// Unread lists the conf.d files (root-relative paths) that cannot be
	// read for the tenants they declare — a file threshold-exporter rejects,
	// an unreadable or special file, a directory that cannot be listed, a
	// directory symlink the walk does not enter — so
	// no tenant of theirs was allocated (#4609). Empty when every file was
	// read; repair them and run the backfill again.
	Unread []string `json:"unread"`
	// Skipped lists the declared tenant ids no federation token could be
	// issued for (longer than the token request's 128, not a bare file-name
	// stem, `_`-prefixed, or the id the batch PR branches reserve), so none
	// got an account_id (#4609).
	Skipped []string `json:"skipped"`
}

// BackfillAccounts handles POST /api/v1/federation/accounts/backfill.
//
// Assigns a monotonic account_id to every tenant in conf.d that does not
// already have one, in a single committed registry write. Idempotent: a
// second call allocates nothing. Requires a NON-org-scoped PLATFORM admin
// (rbac.PlatformAdminNonOrgScoped: a "*"-scoped admin rule with no
// org-scope; #3160) — it touches the whole fleet's partitioning, the same
// bar as editing the platform federation whitelist.
//
// @Summary     Backfill account IDs for all existing tenants
// @Description Assigns a monotonic account_id (ADR-021) to every conf.d tenant lacking one, in one committed registry write: the tenants conf.d's files declare, at any depth and several to a file, as threshold-exporter reads them. A file that cannot be read for its tenants allocates nothing and is listed in unread; a declared id no federation token could be issued for is listed in skipped. Idempotent. Requires a non-org-scoped platform admin (an org-scoped "*" admin rule is refused).
// @Tags        federation
// @Produce     json
// @Success     200 {object} BackfillAccountsResponse
// @Failure     403 {object} handler.ErrorResponse
// @Failure     409 {object} handler.ErrorResponse
// @Failure     500 {object} handler.ErrorResponse
// @Failure     503 {object} handler.ErrorResponse
// @Router      /api/v1/federation/accounts/backfill [post]
func BackfillAccounts(d *handler.Deps) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		// Platform-wide change — require a NON-org-scoped "*" admin rule
		// (#3160), the same bar as PutFederationPolicy and the /audit
		// endpoints. An org-scoped "*" admin must not touch every tenant's
		// AccountID.
		if !d.RBAC.PlatformAdminNonOrgScoped(rbac.RequestPrincipal(r)) {
			handler.WriteJSONErrorWithCode(w, r, http.StatusForbidden, errcode.Forbidden,
				"platform admin (non-org-scoped) permission required to backfill account IDs")
			return
		}
		if d.Accounts == nil {
			handler.WriteKind(w, r, errkind.FederationNotConfigured,
				"logs federation is not configured on this server")
			return
		}

		// #4609: the tenants conf.d's files declare, as the exporter reads
		// them — not one per root file name. A file the walk cannot read
		// for its tenants allocates nothing (no id can be read from it) and
		// is named in the response, so the operator repairs it and runs the
		// backfill again; the tenants it may hide get their id then, or at
		// their first logs token.
		tenants, err := handler.Tenants(d)
		if err != nil {
			handler.WriteJSONError(w, r, http.StatusInternalServerError,
				"enumerate tenants: "+err.Error())
			return
		}
		// A declared id no logs token could ever be issued for (the
		// exporter reads any YAML key as a tenant: `a/b`, `_x`, the batch
		// reservation) gets no AccountID: one would be committed to the
		// ledger for good and never used. Listed in the response.
		tenantIDs := make([]string, 0, len(tenants.IDs))
		skipped := []string{}
		for _, id := range tenants.IDs {
			if issuableTenantID(id) != "" {
				skipped = append(skipped, id)
				continue
			}
			tenantIDs = append(tenantIDs, id)
		}

		// Run the GitOps backfill on a context DETACHED from the request's
		// deadline (the global chi middleware.Timeout caps requests at 30s).
		// Backfill enumerates the whole fleet and does a single committed
		// registry write — on a large fleet / slow forge that can exceed 30s
		// before the operator-tuned --write-timeout would. WithoutCancel keeps
		// the request's values (request_id for log correlation) while dropping
		// its deadline+cancellation; we then bound it by d.BackfillTimeout()
		// (wired from --write-timeout) so the write still can't run unbounded.
		// The gitops writer's own per-command timeout + admission control remain
		// the inner safety net. A client disconnect no longer aborts a half-done
		// allocation — acceptable here: Backfill is idempotent (a re-run
		// allocates nothing) and a severed commit would otherwise leave a dirty
		// tree, mirroring the writer's acquireWrite once-committed boundary.
		ctx, cancel := context.WithTimeout(context.WithoutCancel(r.Context()), d.BackfillTimeout())
		defer cancel()

		res, err := d.Accounts.Backfill(ctx, tenantIDs, rbac.RequestEmail(r))
		if err != nil {
			writeFederationGitError(w, r, err, "backfill account ids: ")
			return
		}

		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(BackfillAccountsResponse{
			Status:         "ok",
			Allocated:      res.Allocated,
			AllocatedCount: len(res.Allocated),
			AlreadyPresent: res.AlreadyPresent,
			Unread:         tenants.Unread,
			Skipped:        skipped,
		})
	}
}
