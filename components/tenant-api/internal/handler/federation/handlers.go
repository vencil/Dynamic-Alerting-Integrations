package federation

import (
	"encoding/json"
	"fmt"
	"net/http"
	"time"

	"github.com/vencil/tenant-api/internal/confd"
	"github.com/vencil/tenant-api/internal/errcode"
	"github.com/vencil/tenant-api/internal/errkind"
	"github.com/vencil/tenant-api/internal/federation/history"
	"github.com/vencil/tenant-api/internal/federation/token"
	"github.com/vencil/tenant-api/internal/handler"
	"github.com/vencil/tenant-api/internal/platform"
	"github.com/vencil/tenant-api/internal/rbac"
	"github.com/vencil/threshold-exporter/pkg/strictquery"
)

// CreateFederationTokenRequest is the body of POST /api/v1/federation/tokens.
//
// Capability selects the federation plane (ADR-021): "metrics" (default,
// the ADR-020 behaviour — metrics audience, no account_id) or "logs" (logs
// audience + the tenant's account_id embedded). An ABSENT capability means
// metrics, so a pre-ADR-021 client body issues exactly the token it always
// did — full back-compat.
type CreateFederationTokenRequest struct {
	TenantID    string `json:"tenant_id" validate:"required,min=1,max=128"`
	Description string `json:"description" validate:"max=256"`
	Capability  string `json:"capability" validate:"omitempty,oneof=metrics logs"`
}

// FederationTokenRecord is the listable metadata for one issued token.
// The signed JWT is never included — it is returned exactly once, by
// CreateFederationToken, and is not stored server-side.
//
// Capability + AccountID (ADR-021) are omitempty: a metrics-plane record
// renders exactly as the pre-ADR-021 shape, and AccountID surfaces only
// on a logs-plane token.
type FederationTokenRecord struct {
	TokenID     string `json:"token_id"`
	TenantID    string `json:"tenant_id"`
	IssuedBy    string `json:"issued_by"`
	Description string `json:"description,omitempty"`
	Capability  string `json:"capability,omitempty"`
	AccountID   uint32 `json:"account_id,omitempty"`
	IssuedAt    string `json:"issued_at"`
	ExpiresAt   string `json:"expires_at"`
}

// CreateFederationTokenResponse is the body of a successful POST. The
// `token` field is the compact JWT and is shown only here — it cannot
// be retrieved again.
type CreateFederationTokenResponse struct {
	Token  string                `json:"token"`
	Record FederationTokenRecord `json:"record"`
}

func toFederationTokenRecord(r token.Record) FederationTokenRecord {
	out := FederationTokenRecord{
		TokenID:     r.TokenID,
		TenantID:    r.TenantID,
		IssuedBy:    r.IssuedBy,
		Description: r.Description,
		AccountID:   r.AccountID,
		IssuedAt:    r.IssuedAt.UTC().Format(time.RFC3339),
		ExpiresAt:   r.ExpiresAt.UTC().Format(time.RFC3339),
	}
	// Surface capability ONLY for a logs-plane record. A metrics record (the
	// default / absent capability) keeps the pre-ADR-021 shape: with Capability
	// left empty, `omitempty` drops the field, so the metrics token response is
	// byte-identical to what a pre-ADR-021 client received. Echoing
	// Capability:"metrics" here would break that back-compat contract (struct
	// docstring L34-36). AccountID is already 0 for metrics → omitempty drops it.
	if r.Capability == token.CapLogs {
		out.Capability = string(r.Capability)
	}
	return out
}

// CreateFederationToken handles POST /api/v1/federation/tokens.
//
// Issues a short-lived RS256 JWT (ADR-020) that the named tenant
// presents to the label-injection proxy to pull its own metrics. The
// caller must hold `admin` on the target tenant — federation is data
// egress, a higher bar than config write. The tenant ID is in the
// body, so that check is here rather than in route middleware.
//
// capability=logs (ADR-021) issues a LOGS-plane token instead: it resolves
// (allocating if needed) the tenant's monotonic account_id, embeds it, and
// binds the token to the logs audience. capability defaults to metrics, so
// a body without the field issues the unchanged ADR-020 metrics token.
//
// @Summary     Issue a tenant federation token
// @Description Mints a short-lived RS256 JWT for the named tenant. capability=metrics (default, ADR-020) → metrics audience, no account_id. capability=logs (ADR-021) → logs audience with the tenant's monotonic account_id embedded (allocated on first use). Requires admin permission on the tenant, and the tenant must be declared by exactly one conf.d file, at any depth (404 when none, 409 when two; checked after the permission, so a caller without admin cannot tell). The signed token is returned once and is not retrievable afterwards.
// @Tags        federation
// @Produce     json
// @Success     201  {object} CreateFederationTokenResponse
// @Failure     400  {object} handler.ErrorResponse
// @Failure     403  {object} handler.ErrorResponse
// @Failure     404  {object} handler.ErrorResponse "no conf.d file declares the tenant"
// @Failure     409  {object} handler.ErrorResponse
// @Failure     413  {object} handler.ErrorResponse
// @Failure     429  {object} handler.ErrorResponse
// @Failure     500  {object} handler.ErrorResponse
// @Failure     503  {object} handler.ErrorResponse
// @Failure     507  {object} handler.ErrorResponse
// @Router      /api/v1/federation/tokens [post]
func CreateFederationToken(d *handler.Deps) *handler.BodyRoute {
	return handler.JSONBody(d.WriteBodyCap(), func(w http.ResponseWriter, r *http.Request, req *CreateFederationTokenRequest) {
		if violations := handler.ValidateStructTags(req); len(violations) > 0 {
			handler.WriteValidationErrors(w, r, violations)
			return
		}
		// Reject path-traversal / non-simple tenant IDs — the same gate
		// the other tenant-scoped handlers use, applied here for
		// consistency and defence-in-depth (the RBAC check below is the
		// real bar).
		if refusal := issuableTenantID(req.TenantID); refusal != "" {
			handler.WriteJSONError(w, r, http.StatusBadRequest, refusal)
			return
		}

		// Federation token issuance is data egress — require admin on
		// the target tenant (ADR-020). Org-scope-aware
		// (ADR-027 §7): an org-scoped rule only grants admin on
		// a tenant inside the caller's org.
		if !handler.OrgAllowed(d.RBAC, d.TenantOrg, rbac.RequestPrincipal(r), req.TenantID, rbac.PermAdmin, handler.WriteScopeMeta(d)) {
			handler.WriteJSONErrorWithCode(w, r, http.StatusForbidden, errcode.Forbidden,
				"admin permission required on tenant "+req.TenantID+" to issue a federation token")
			return
		}
		// #4601: a token names a tenant conf.d declares — in exactly one
		// file, judged by the exporter's own walker. This is the tenant's own
		// declaration, as /effective judges it, not whether the whole tree
		// loads (the exporter refuses a tree with any duplicate). A
		// "prefix-*" admin could otherwise mint for any made-up name in the
		// prefix: each one a fresh per-tenant rate-limit bucket at the
		// gateway and, for logs, a fresh AccountID committed to the
		// registry. Checked after the admin bar, so a caller without admin
		// cannot tell an absent tenant from an existing one.
		if _, err := handler.LocateTenant(d, req.TenantID); err != nil {
			handler.WriteLocateTenantError(w, r, d, req.TenantID, err)
			return
		}

		email := rbac.RequestEmail(r)
		// capability defaults to metrics when absent — back-compat (ADR-021).
		capability := token.Capability(req.Capability)
		if capability == "" {
			capability = token.CapMetrics
		}

		var (
			jwt string
			rec token.Record
			err error
		)
		switch capability {
		case token.CapLogs:
			// Resolve (allocate-if-missing) the tenant's account_id BEFORE
			// signing. This commits to the GitOps registry; a degraded forge
			// or overloaded write plane surfaces as 503 so the client retries
			// rather than getting a token with a bogus id.
			if d.Accounts == nil {
				handler.WriteKind(w, r, errkind.FederationNotConfigured,
					"logs federation is not configured on this server")
				return
			}
			accountID, aerr := d.Accounts.EnsureAccountID(r.Context(), req.TenantID, email)
			if aerr != nil {
				writeFederationGitError(w, r, aerr, "allocate account id: ")
				return
			}
			jwt, rec, err = d.Federation.IssueLogs(req.TenantID, email, req.Description, accountID)
		default:
			jwt, rec, err = d.Federation.Issue(req.TenantID, email, req.Description)
		}
		if err != nil {
			writeIssueError(w, r, err)
			return
		}

		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(http.StatusCreated)
		_ = json.NewEncoder(w).Encode(CreateFederationTokenResponse{
			Token:  jwt,
			Record: toFederationTokenRecord(rec),
		})
	})
}

// tokenTenantParam is ?tenant_id= of GET /federation/tokens: the tenant whose
// tokens to list.
var tokenTenantParam = handler.IDParam("tenant_id", handler.TenantRead).Required().
	Describe("Tenant ID")

// ListTokensQuery is the query ListFederationTokens takes.
var ListTokensQuery = strictquery.Declare(tokenTenantParam)

// ListFederationTokens handles GET /api/v1/federation/tokens?tenant_id=X.
//
// @Summary     List a tenant's federation tokens
// @Description Returns the non-expired federation token records for the tenant named by the tenant_id query parameter. Requires admin permission on that tenant. The signed JWTs themselves are not returned.
// @Tags        federation
// @Produce     json
// @Success     200 {array}  FederationTokenRecord
// @Failure     400 {object} handler.ErrorResponse
// @Failure     403 {object} handler.ErrorResponse
// @Failure     500 {object} handler.ErrorResponse
// @Router      /api/v1/federation/tokens [get]
func ListFederationTokens(d *handler.Deps) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		tenantID, _ := tokenTenantParam.From(handler.QueryValues(r)) // required: the route refused a request without it

		// Org-scope-aware (ADR-027 §7) even though this is a GET:
		// token records are an enumeration oracle for federation activity,
		// so the list gate matches the issue/revoke gates.
		if !handler.OrgAllowed(d.RBAC, d.TenantOrg, rbac.RequestPrincipal(r), tenantID, rbac.PermAdmin, handler.WriteScopeMeta(d)) {
			handler.WriteJSONErrorWithCode(w, r, http.StatusForbidden, errcode.Forbidden,
				"admin permission required on tenant "+tenantID)
			return
		}

		recs, err := d.Federation.List(tenantID)
		if err != nil {
			handler.WriteJSONError(w, r, http.StatusInternalServerError, "list federation tokens: "+err.Error())
			return
		}
		resp := make([]FederationTokenRecord, 0, len(recs))
		for _, rec := range recs {
			resp = append(resp, toFederationTokenRecord(rec))
		}

		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(resp)
	}
}

// writeTokenNotFound is the one answer for a token that does not exist OR that
// the caller may not revoke (#3123), so the two stay byte-identical.
func writeTokenNotFound(w http.ResponseWriter, r *http.Request, tokenID string) {
	handler.WriteJSONError(w, r, http.StatusNotFound, "federation token not found: "+tokenID)
}

// DeleteFederationToken handles DELETE /api/v1/federation/tokens/{id}.
//
// Revokes the token (ADR-020 §Token): the bookkeeping record is
// removed and the token id is added to the revoked set the API gateway
// consults. Revocation is eventually consistent — it propagates to the
// gateway within the ConfigMap projected-volume sync window (~1-2 min).
//
// @Summary     Revoke a federation token
// @Description Revokes a federation token — removes its record and adds it to the gateway revoked set. NOTE: revocation is eventually consistent and propagates to the gateway within ~1-2 minutes (ADR-020 §Token). Requires admin permission on the token's tenant.
// @Description A caller without that permission gets the same 404 as for a token that does not exist, so a token id reveals nothing about its tenant.
// @Tags        federation
// @Produce     json
// @Param       id path string true "Token ID"
// @Success     200 {object} map[string]string
// @Failure     404 {object} handler.ErrorResponse "No such token, or the caller lacks admin permission on its tenant (indistinguishable)"
// @Failure     500 {object} handler.ErrorResponse
// @Router      /api/v1/federation/tokens/{id} [delete]
func DeleteFederationToken(d *handler.Deps) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		tokenID := handler.PathID(r)

		rec, ok, err := d.Federation.Get(tokenID)
		if err != nil {
			handler.WriteJSONError(w, r, http.StatusInternalServerError, "look up federation token: "+err.Error())
			return
		}
		if !ok {
			writeTokenNotFound(w, r, tokenID)
			return
		}

		// Org-scope-aware (ADR-027 §7) — same bar as issuance.
		// #3123: refused exactly like a missing token. The route only checks
		// read on some tenant (#2520), so nearly any caller reaches this point; a 403
		// naming rec.TenantID resolved any token id to its tenant, and even a
		// bare 403 would confirm the id exists.
		if !handler.OrgAllowed(d.RBAC, d.TenantOrg, rbac.RequestPrincipal(r), rec.TenantID, rbac.PermAdmin, handler.WriteScopeMeta(d)) {
			writeTokenNotFound(w, r, tokenID)
			return
		}

		deleted, err := d.Federation.Delete(tokenID, rec.ExpiresAt)
		if err != nil {
			handler.WriteJSONError(w, r, http.StatusInternalServerError, "revoke federation token: "+err.Error())
			return
		}
		if !deleted {
			writeTokenNotFound(w, r, tokenID)
			return
		}
		// #4828: the token history, written only now that the revocation has
		// committed. Best effort and off the safety path: Record is bounded
		// by its timeout, recovers a panic and never returns an error, so the
		// answer below is the same whatever the history does.
		d.FederationHistory.Record("revoked", []history.Entry{history.Revoked(rec, rbac.RequestEmail(r), time.Now())})

		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]string{
			"status":   "revocation_initiated",
			"token_id": tokenID,
			"detail":   "revocation propagates to the gateway within ~2 minutes",
		})
	}
}

// maxIssuableTenantIDLen is the longest tenant id a federation token is
// issued for: CreateFederationTokenRequest's `max=128` tag. A test holds the
// tag to this value.
const maxIssuableTenantIDLen = 128

// issuableTenantID is the id rule a federation credential is held to: ""
// when tenantID may be issued for, else why not. Token issuance refuses with
// it and the AccountID backfill skips by it (#4609), so the backfill never
// commits an id for a tenant that could never hold a logs token.
//
//   - at most maxIssuableTenantIDLen bytes: the token request's own cap
//     (its `max=128` tag), which confd.ValidateTenantID does not hold. A longer
//     declared id would get an AccountID no token could ever use (#4625
//     review).
//   - confd.ValidateTenantID: a bare, non-reserved file-name stem.
//   - #3123: not the id reserved by the batch PR branch namespace. Only the
//     reservation, not all of confd.ValidateWritableTenantID: its tenant-id rule
//     (ADR-035) refuses ids an existing tenant may still carry, and
//     reads/issuance keep accepting those. Revoking an existing token stays
//     allowed.
func issuableTenantID(tenantID string) string {
	if len(tenantID) > maxIssuableTenantIDLen {
		return fmt.Sprintf("tenant ID is %d bytes long; a federation token is issued for at most %d", len(tenantID), maxIssuableTenantIDLen)
	}
	if err := confd.ValidateTenantID(tenantID); err != nil {
		return err.Error()
	}
	if platform.ReservedTenantID(tenantID) {
		return "tenant ID \"" + tenantID + "\" is reserved: tenant-api names its batch PR branches " + platform.BatchBranchPrefix + "<timestamp>"
	}
	return ""
}
