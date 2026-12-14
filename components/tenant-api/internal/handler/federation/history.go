package federation

import (
	"encoding/json"
	"errors"
	"net/http"
	"time"

	"github.com/vencil/tenant-api/internal/errcode"
	"github.com/vencil/tenant-api/internal/errkind"
	"github.com/vencil/tenant-api/internal/federation/history"
	"github.com/vencil/tenant-api/internal/handler"
	"github.com/vencil/tenant-api/internal/rbac"
	"github.com/vencil/threshold-exporter/pkg/strictquery"
)

// FederationTokenHistoryEntry is one ended federation token (#4828): revoked
// by an admin, or expired unrevoked. Like FederationTokenRecord it never
// carries the signed JWT, and unlike it, no description.
type FederationTokenHistoryEntry struct {
	TokenID    string `json:"token_id"`
	TenantID   string `json:"tenant_id"`
	Capability string `json:"capability" enums:"metrics,logs"`
	AccountID  uint32 `json:"account_id,omitempty"`
	IssuedBy   string `json:"issued_by"`
	IssuedAt   string `json:"issued_at"`
	ExpiresAt  string `json:"expires_at"`
	EndedAt    string `json:"ended_at"`
	EndReason  string `json:"end_reason" enums:"revoked,expired"`
	// RevokedBy is the email of the admin who revoked it; revoked entries only.
	RevokedBy string `json:"revoked_by,omitempty"`
}

// FederationTokenHistoryResponse is the body of GET
// /api/v1/federation/tokens/history. BestEffort is always true: the history
// is bounded (retention and per-kind caps) and a write that failed is not
// retried, so a token missing from it may still have been revoked or have
// expired.
type FederationTokenHistoryResponse struct {
	Entries    []FederationTokenHistoryEntry `json:"entries"`
	BestEffort bool                          `json:"best_effort"`
}

func toHistoryEntry(e history.Entry) FederationTokenHistoryEntry {
	return FederationTokenHistoryEntry{
		TokenID:    e.TokenID,
		TenantID:   e.TenantID,
		Capability: e.Capability,
		AccountID:  e.AccountID,
		IssuedBy:   e.IssuedBy,
		IssuedAt:   e.IssuedAt.UTC().Format(time.RFC3339),
		ExpiresAt:  e.ExpiresAt.UTC().Format(time.RFC3339),
		EndedAt:    e.EndedAt.UTC().Format(time.RFC3339),
		EndReason:  string(e.EndReason),
		RevokedBy:  e.RevokedBy,
	}
}

// HistoryQuery is the query ListFederationTokenHistory takes: the same
// ?tenant_id= as the live listing.
var HistoryQuery = strictquery.Declare(tokenTenantParam)

// ListFederationTokenHistory handles GET /api/v1/federation/tokens/history?tenant_id=X.
//
// @Summary     List a tenant's ended federation tokens
// @Description Returns the tenant's federation tokens that were revoked or expired recently, newest first (ended_at). Requires admin permission on that tenant, exactly as the live listing. The history is best effort and best_effort is always true: it keeps 7 days by default and at most a fixed number of revoked and of expired entries across all tenants (separately, so expiries never evict a revocation), and a history write that failed is not retried. It is not evidence of a revocation — the revoked set is. 503 FEDERATION_NOT_CONFIGURED when this deployment has no usable history (its ConfigMap is missing or tenant-api has no access to it); the live listing, issuance and revocation are unaffected.
// @Tags        federation
// @Produce     json
// @Success     200 {object} FederationTokenHistoryResponse
// @Failure     400 {object} handler.ErrorResponse
// @Failure     403 {object} handler.ErrorResponse
// @Failure     500 {object} handler.ErrorResponse
// @Failure     503 {object} handler.ErrorResponse
// @Router      /api/v1/federation/tokens/history [get]
func ListFederationTokenHistory(d *handler.Deps) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		tenantID, _ := tokenTenantParam.From(handler.QueryValues(r)) // required: the route refused a request without it

		// The same bar as the live listing (ListFederationTokens): admin on
		// the tenant, org-scope-aware (ADR-027 §7). The history names who
		// issued and who revoked each token.
		if !handler.OrgAllowed(d.RBAC, d.TenantOrg, rbac.RequestPrincipal(r), tenantID, rbac.PermAdmin, handler.WriteScopeMeta(d)) {
			handler.WriteJSONErrorWithCode(w, r, http.StatusForbidden, errcode.Forbidden,
				"admin permission required on tenant "+tenantID)
			return
		}

		entries, err := d.FederationHistory.List(r.Context(), tenantID)
		if errors.Is(err, history.ErrUnavailable) {
			handler.WriteKind(w, r, errkind.FederationNotConfigured,
				"federation token history is not available on this deployment (its ConfigMap is missing or tenant-api has no access to it); tokens, issuance and revocation are unaffected")
			return
		}
		if err != nil {
			handler.WriteJSONError(w, r, http.StatusInternalServerError, "list federation token history: "+err.Error())
			return
		}
		resp := FederationTokenHistoryResponse{Entries: make([]FederationTokenHistoryEntry, 0, len(entries)), BestEffort: true}
		for _, e := range entries {
			resp.Entries = append(resp.Entries, toHistoryEntry(e))
		}

		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(resp)
	}
}
